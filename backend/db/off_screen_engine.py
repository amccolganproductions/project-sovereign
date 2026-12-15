"""
off_screen_engine.py - THE OVERNIGHT ROLL (Crimes & Punishment C3, plan 2b).

The idle engine runs only where the player is. The rest of the world runs on
traits and rolls, overnight: this is the roll. Once per game day, for every
county, every settlement (the keep, the town, the villages) EXCEPT the one
the player stands in:

  1. roll a COUNT of deeds (0..OFFSCREEN_MAX_PER_SETTLEMENT) from the number
     of souls who live there x BASE_RATE, ONE keyed die per settlement-day
     (f"offs|{place}|{d_ord}") - never a loop that rolls every soul;
  2. for each deed pick the doer (enriched souls weigh full, placeholders
     PLACEHOLDER_DOER_WEIGHT - see below), then what they did by nature:
       theft    Thief / Greedy / Deceitful lean to it, the Honest do not;
       an affair  intimacy with someone not their spouse (Adulterer, Lustful;
                  the facts are deeds.intimacy_facts' - married_other);
       a killing  RARE: a rival of the doer, or the Murderer / Sadistic /
                  Vengeful - through death_engine.kill with killer_cid, so
                  the kill gate records its own deed;
  3. record it (deeds.record, the overnight ids deed_<kind>_<cid>_<d_ord>) at
     a keyed hour of the NIGHT BEFORE the day (so a pressed case reaches
     that same day's moot), roll whether it was SEEN and by which co-resident
     (a theft's victim notices on their own account), and let each witness
     CHOOSE (deeds.witness_choice, one keyed die) and ACT (deed_witness.
     resolve): press -> the case goes 'accused' and waits for the lord's
     moot; tell -> the betrayed learn it, and the lord when it is a crime in
     his county; leverage -> a memory; confront / silent -> nothing here (a
     burst-in needs the live bubble).

DETERMINISM. Every die is keyed; the only inputs are STABLE columns (traits,
station, marriages, rivalries, who lives where) - never needs or drink - and
the day's work is capped in COUNTS (OFFSCREEN_MAX_DEEDS_PER_DAY, the player's
county served first), never wall-clock. So N daily passes == one N-day jump
(the invariant every justice probe gates on): same deed ids, same cases.

The cursor rides GameState.off_screen_state (the justice_state / lifecycle
pattern): CATCHUP_MAX_DAYS, and a "skipped N days" print past it.

THE KNOBS (plan: a typical county ~1-3 PRESSED cases a week, the player's
county's landing at HIS weekly moot):
  BASE_RATE / LAMBDA_MAX    deeds per resident per day, and its ceiling
  PLACEHOLDER_DOER_WEIGHT   see _doer_pool
  P_VICTIM_NOTICES / P_EYE  who sees
"""
import datetime
import json
import math
import zlib

from db import deeds
from db import deed_witness
from db import contact_engine
from db import pass_memo

CATCHUP_MAX_DAYS = 14                 # never grind more than a fortnight
OFFSCREEN_MAX_PER_SETTLEMENT = 2      # deeds per settlement per day, hard cap
# The day's work, in COUNTS. A committed deed costs ~50 queries (record, the
# witnesses' react + choice, a press) - about 70 ms - so 12 a day is about
# 0.8 s on the request thread, the weight of the affect decay beside it.
OFFSCREEN_MAX_DEEDS_PER_DAY = 12

# --- the dials -------------------------------------------------------------
# A settlement's expected deeds a night is SATURATING in its size, so a
# town of 491 does not outrun the day's work and a keep of nine still feels
# the rate:  lambda = LAMBDA_MAX * (1 - exp(-souls * BASE_RATE / LAMBDA_MAX)).
BASE_RATE = 0.0105                    # per resident per day, while small
LAMBDA_MAX = 0.35                     # the most a settlement does in a night
# The world is small (a median county holds ~11 souls, ~1 of them enriched; 44
# of 98 counties hold none): enriched-only doers would leave nearly half the
# realm lawless and make one soul the thief of the whole county. Placeholders
# may do deeds, at this weight against an enriched soul's 1.0. (Flip
# ONLY_ENRICHED_DOERS for the strict reading: placeholders only as victims
# and witnesses.)
PLACEHOLDER_DOER_WEIGHT = 0.35
ONLY_ENRICHED_DOERS = False
ADULT_AGE = 16                        # nobody under this does a deed
KILL_BASE = 0.03                      # a killing is RARE: per-deed weight
MAX_WITNESSES = 2
P_VICTIM_NOTICES = 0.6                # a theft's victim finds the loss
P_EYE = {"theft": 0.14, "intimacy": 0.10, "kill": 0.12}   # per co-resident
NIGHT_START = 19 * 60                 # deeds fall in the night before the day
NIGHT_SPAN = 10 * 60                  # 19:00 -> 05:00, before the 9:00 moot

_PLACE_TYPES = ("Fortification", "Settlement", "Village")

_ALTERS = ["ALTER TABLE GameState ADD off_screen_state STRING DEFAULT ''"]
_configured = {"done": False}


def configure(conn):
    if conn.__dict__.get("_sov_ddl_off_screen_engine"):
        return
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    _configured["done"] = True
    conn.__dict__["_sov_ddl_off_screen_engine"] = True


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.off_screen_state")
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.off_screen_state = $s",
                 {"s": json.dumps(state)})


# ---------------------------------------------------------------------------
# The world as the roll sees it (read once a day; all of it sorted)
# ---------------------------------------------------------------------------

@pass_memo.memo("offs.places", r"LocationNode|CONTAINS|\btype\b")
def _places(conn):
    """{place_id: county_id} - every keep, town and village."""
    return {pid: cid for pid, cid in _rows(
        conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
              "(p:LocationNode) WHERE p.type IN $t RETURN p.id, c.id "
              "ORDER BY p.id", {"t": list(_PLACE_TYPES)})}


@pass_memo.memo("offs.anchor_sub", r"LocationNode|CONTAINS|\btype\b")
def _anchor_sub(conn):
    """{structure_or_room_id: place_id} for all structures and rooms under places."""
    m, structs = {}, {}
    for sid, pid in _rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                  "WHERE p.type IN $t AND s.type = 'Structure' "
                  "RETURN s.id, p.id ORDER BY s.id", {"t": list(_PLACE_TYPES)}):
        structs[sid] = pid
        m[sid] = pid
    for rid, sid in _rows(
            conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                  "WHERE s.type = 'Structure' AND r.type = 'Room' "
                  "RETURN r.id, s.id ORDER BY r.id"):
        if sid in structs:
            m[rid] = structs[sid]
    return m


def _anchor_map(conn, places):
    """{location_id: place_id} for the places, their structures and rooms."""
    m = {p: p for p in places}
    m.update(_anchor_sub(conn))
    return m


def _age(dob, day):
    if not dob:
        return None
    try:
        return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
    except Exception:
        return None


def _residents(conn, places, d_ord):
    """({place_id: [soul dicts sorted by id]}, {cid: soul}, player_id)."""
    anchor = _anchor_map(conn, places)
    where = {}
    for cid, lid in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN c.id, l.id ORDER BY c.id, l.id"):
        if cid not in where and lid in anchor:
            where[cid] = anchor[lid]
    day = datetime.date.fromordinal(int(d_ord))
    by_place, souls, player = {}, {}, None
    for (cid, name, ph, noble, vis, hid, dob, gender, home, is_player) in \
            _rows(conn,
                  "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.name, coalesce(c.is_placeholder, false), "
                  "coalesce(c.is_noble, false), c.visible_traits, "
                  "c.hidden_traits, c.dob, coalesce(c.gender, ''), "
                  "coalesce(c.home_id, ''), 'Player' IN c.roles "
                  "ORDER BY c.id"):
        if is_player:
            player = cid
            continue
        place = where.get(cid) or anchor.get(home)
        s = {"id": cid, "name": name or cid, "ph": bool(ph),
             "noble": bool(noble), "traits": set(vis or []) | set(hid or []),
             "age": _age(dob, day), "gender": gender, "place": place}
        souls[cid] = s
        if place:
            by_place.setdefault(place, []).append(s)
    return by_place, souls, player


def _pairs(conn, table):
    out = {}
    for a, b in _rows(conn, f"MATCH (x:Character)-[:{table}]-(y:Character) "
                            "RETURN x.id, y.id ORDER BY x.id, y.id"):
        out.setdefault(a, set()).add(b)
    return out


def _marriages(conn):
    from db import kin
    g = kin.graph(conn)
    return g.mar if g is not None else _pairs(conn, "MARRIED_TO")


def _rivals(conn):
    from db import kin
    sg = kin.social(conn)
    return sg.rival if sg is not None else _pairs(conn, "IS_RIVAL")


def _titled(conn):
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN DISTINCT c.id ORDER BY c.id")}


def _is_adult(s):
    return s["age"] is not None and s["age"] >= ADULT_AGE


# ---------------------------------------------------------------------------
# Picking - every choice a keyed weighted draw over a SORTED list
# ---------------------------------------------------------------------------

def _pick(items, weights, key):
    total = sum(max(0.0, w) for w in weights)
    if not items or total <= 0:
        return None
    roll = h01(key) * total
    acc = 0.0
    for it, w in zip(items, weights):
        acc += max(0.0, w)
        if roll < acc:
            return it
    return items[-1]


def lambda_of(souls):
    """Expected deeds in one settlement-night: saturating in its size."""
    return LAMBDA_MAX * (1.0 - math.exp(-souls * BASE_RATE / LAMBDA_MAX))


def count_of(lam, u):
    """The Poisson(lam) count for one die u, capped: 0, 1 or 2."""
    p0 = math.exp(-lam)
    if u < p0:
        return 0
    if u < p0 * (1.0 + lam) or OFFSCREEN_MAX_PER_SETTLEMENT <= 1:
        return 1
    return min(2, OFFSCREEN_MAX_PER_SETTLEMENT)


def _doer_pool(souls):
    pool = [s for s in souls if _is_adult(s)]
    if ONLY_ENRICHED_DOERS:
        pool = [s for s in pool if not s["ph"]]
    weights = [1.0 if not s["ph"] else PLACEHOLDER_DOER_WEIGHT for s in pool]
    return pool, weights


def _theft_weight(s):
    t = s["traits"]
    w = 1.0 + 3.0 * ("Thief" in t) + 1.2 * ("Greedy" in t) \
        + 1.0 * ("Deceitful" in t)
    if "Honest" in t:
        w *= 0.35
    if "Just" in t:
        w *= 0.5
    if "Generous" in t:
        w *= 0.6
    return w


def _affair_weight(s, married):
    t = s["traits"]
    w = (0.30 + 0.9 * bool(married)) \
        * (1.0 + 3.0 * ("Adulterer" in t) + 1.5 * ("Lustful" in t))
    if "Chaste" in t:
        w *= 0.2
    return w


def _kill_weight(s):
    t = s["traits"]
    return KILL_BASE * (1.0 + 6.0 * ("Murderer" in t) + 3.0 * ("Sadistic" in t)
                        + 2.0 * ("Vengeful" in t) + 1.5 * ("Wrathful" in t))


def _night_minute(d_ord, key):
    return (int(d_ord) - 1) * 1440 + NIGHT_START \
        + int(h01(key + "|min") * NIGHT_SPAN)


# ---------------------------------------------------------------------------
# One deed
# ---------------------------------------------------------------------------

def _witnesses(souls, doers, victim, kind, key):
    """Who saw it: a theft's victim finds the loss (keyed), and each
    co-resident who is neither a doer nor the victim may have an eye on it
    (keyed per soul); at most MAX_WITNESSES, in id order."""
    seen = []
    if kind == "theft" and victim and h01(f"{key}|victim") < P_VICTIM_NOTICES:
        seen.append(victim)
    p_eye = P_EYE.get(kind, 0.1)
    for s in souls:
        if len(seen) >= MAX_WITNESSES:
            break
        if s["id"] in doers or s["id"] == victim or s["id"] in seen:
            continue
        if s["age"] is not None and s["age"] < 8:
            continue
        if h01(f"{key}|eye|{s['id']}") < p_eye:
            seen.append(s["id"])
    return seen[:MAX_WITNESSES]


def _act_on(conn, did, witnesses, minute, stats, *, doers=None, player=None,
            sctx=None):
    """Each witness learns it and CHOOSES; the choice is executed."""
    if not witnesses:
        return
    if sctx is None:
        sctx = {}
    if player is not None and "pid" not in sctx:
        sctx["pid"] = player
    for w in witnesses:
        if not deeds.learn(conn, w, did, "saw", minute, queue=False, sctx=sctx):
            continue
        stats["seen"] += 1
        res = deed_witness.resolve(
            conn, w, did, minute,
            deed=sctx.get("deed") if sctx.get("id") == did else None,
            doers=doers, via="saw", player_id=player, sctx=sctx)
        pick = res.get("choice")
        if pick:
            stats[pick] = stats.get(pick, 0) + 1
        if res.get("case_id"):
            stats["pressed"] += 1


def _do_theft(conn, place, county, souls, doer, d_ord, k, key, stats,
              player=None):
    others = [s for s in souls if s["id"] != doer["id"]]
    victim = _pick(others, [1.0] * len(others), key + "|victim")
    if not victim:
        return False
    minute = _night_minute(d_ord, key)
    sctx = {"pid": player} if player is not None else {}
    did = deeds.record(
        conn, "theft", doer["id"], victim_id=victim["id"], place_id=place,
        fort_id=place, county_id=county, minute=minute, origin="overnight",
        deed_id=f"deed_theft_{doer['id']}_{int(d_ord)}", sctx=sctx)
    if not did:
        return False
    stats["theft"] += 1
    _act_on(conn, did,
            _witnesses(souls, {doer["id"]}, victim["id"], "theft", key),
            minute, stats, doers=[doer["id"]], player=player, sctx=sctx)
    return True


def _do_affair(conn, place, county, souls, doer, d_ord, k, key, stats,
               marriages, player=None, today_ord=None):
    mine = marriages.get(doer["id"], set())
    cands, weights = [], []
    for s in souls:
        if s["id"] == doer["id"] or not _is_adult(s):
            continue
        if s["id"] in mine:
            continue                      # their own spouse is no affair
        theirs = marriages.get(s["id"], set())
        if not ((mine - {s["id"]}) or (theirs - {doer["id"]})):
            continue                      # neither is wed: not an affair
        w = _affair_weight(s, theirs)
        if s["gender"] and doer["gender"] and s["gender"] == doer["gender"]:
            w *= 0.25
        cands.append(s)
        weights.append(w)
    partner = _pick(cands, weights, key + "|partner")
    if not partner:
        return False
    da, pa = doer["age"], partner["age"]
    near_today = (today_ord is not None and 0 <= today_ord - int(d_ord) <= CATCHUP_MAX_DAYS)
    facts = deeds.intimacy_facts(
        conn, doer["id"], partner["id"], marriages=marriages,
        ages=({doer["id"]: da, partner["id"]: pa} if near_today else None))
    if "married_other" not in facts:
        return False
    if near_today and da is not None and pa is not None:
        if da < 17 or pa < 17 or (today_ord == int(d_ord) and (da < 18 or pa < 18)):
            return False
        if (da < 18 or pa < 18) and contact_engine.romance_barred(conn, doer["id"], partner["id"]):
            return False
    elif contact_engine.romance_barred(conn, doer["id"], partner["id"]):
        return False
    minute = _night_minute(d_ord, key)
    sctx = {"pid": player} if player is not None else {}
    did = deeds.record(
        conn, "intimacy", doer["id"], partner_ids=[partner["id"]],
        place_id=place, fort_id=place, county_id=county, minute=minute,
        facts=facts, origin="overnight",
        deed_id=f"deed_intimacy_{doer['id']}_{int(d_ord)}", sctx=sctx)
    if not did:
        return False
    p_mar = marriages.get(partner["id"], set())
    deeds.intimacy_traits(
        conn, doer["id"], partner["id"],
        wed={doer["id"]: bool(mine - {partner["id"]}),
             partner["id"]: bool(p_mar - {doer["id"]})},
        sex={doer["id"]: str(doer["gender"] or "").strip().lower()[:1],
             partner["id"]: str(partner["gender"] or "").strip().lower()[:1]},
        kin=("kin" in facts), bound=("unwed" not in facts))   # P7: the bed leaves its marks
    stats["affair"] += 1
    _act_on(conn, did,
            _witnesses(souls, {doer["id"], partner["id"]}, "", "intimacy",
                       key),
            minute, stats, doers=[doer["id"], partner["id"]], player=player,
            sctx=sctx)
    return True


def _do_kill(conn, place, county, souls, doer, d_ord, k, key, stats,
             rivals, titled, player=None):
    vt = doer["traits"]
    pool = [s for s in souls if s["id"] != doer["id"]
            and s["id"] not in titled]       # a lord's death is a bigger story
    rv = [s for s in pool if s["id"] in rivals.get(doer["id"], set())]
    if rv:
        pool = rv
    elif not ("Murderer" in vt or "Sadistic" in vt):
        return False
    victim = _pick(pool, [1.0] * len(pool), key + "|victim")
    if not victim:
        return False
    minute = _night_minute(d_ord, key)
    try:
        from db import death_engine
        r = death_engine.kill(conn, victim["id"], "slain", at_minute=minute,
                              killer_cid=doer["id"])
    except Exception as exc:
        print(f"[offscreen] kill skipped: {exc}")
        return False
    if not r or r.get("deferred") or r.get("player_death"):
        return False
    stats["kill"] += 1
    did = deeds.death_id(victim["id"])
    # the kill gate recorded the deed (killer_cid) - give it its county and
    # who saw it
    deeds.record(conn, "murder", doer["id"], victim_id=victim["id"],
                 place_id=place, fort_id=place, county_id=county,
                 minute=minute, deed_id=did, origin="overnight")
    seen = _witnesses(souls, {doer["id"]}, victim["id"], "kill", key)
    _act_on(conn, did, seen, minute, stats, doers=[doer["id"]], player=player)
    if not seen:
        # CASES C8: a killing no one saw, found - the lord is told, an inquiry stands
        from db import case_trail
        case_trail.found_slain(conn, victim["id"], doer["id"], place=place, county=county,
                               minute=minute, present=())   # an overnight pass has no live room roster
    return True


def _one_deed(conn, place, county, souls, d_ord, k, used, marriages, rivals,
              titled, stats, player=None, today_ord=None):
    key = f"offs|{place}|{d_ord}|{k}"
    pool, weights = _doer_pool(souls)
    pool_w = [(s, w) for s, w in zip(pool, weights) if s["id"] not in used]
    if not pool_w:
        return False
    doer = _pick([s for s, _w in pool_w], [w for _s, w in pool_w],
                 key + "|doer")
    if not doer:
        return False
    married = marriages.get(doer["id"], set())
    rv = [s for s in souls if s["id"] in rivals.get(doer["id"], set())]
    kill_w = _kill_weight(doer) if (
        rv or "Murderer" in doer["traits"] or "Sadistic" in doer["traits"]) \
        else 0.0
    kinds = ["theft", "affair", "kill"]
    kw = [_theft_weight(doer), _affair_weight(doer, married), kill_w]
    kind = _pick(kinds, kw, key + "|kind")
    ok = False
    if kind == "theft":
        ok = _do_theft(conn, place, county, souls, doer, d_ord, k, key, stats,
                       player=player)
    elif kind == "affair":
        ok = _do_affair(conn, place, county, souls, doer, d_ord, k, key,
                        stats, marriages, player=player, today_ord=today_ord)
    elif kind == "kill":
        ok = _do_kill(conn, place, county, souls, doer, d_ord, k, key, stats,
                      rivals, titled, player=player)
    used.add(doer["id"])                 # one deed a night, per soul
    return ok


# ---------------------------------------------------------------------------
# The day, and the cursor
# ---------------------------------------------------------------------------

def new_stats():
    return {"days": 0, "places": 0, "rolled": 0, "deeds": 0, "theft": 0,
            "affair": 0, "kill": 0, "seen": 0, "pressed": 0, "press": 0,
            "tell": 0, "confront": 0, "leverage": 0, "silent": 0}


def _day(conn, d_ord, stats, today_ord=None):
    """One night's roll for every settlement but the player's. Returns the
    number of deeds committed (capped at OFFSCREEN_MAX_DEEDS_PER_DAY)."""
    places = _places(conn)
    by_place, souls_by_id, player = _residents(conn, places, d_ord)
    skip = None
    if player:
        try:
            from db import word
            skip = word.lord_place(conn, player)
        except Exception:
            skip = None
    pcounty = deed_witness.player_county(conn)
    marriages = _marriages(conn)
    rivals = _rivals(conn)
    titled = _titled(conn)
    pid = player or ""
    # The player's county first (the court he sits is the one this feeds),
    # then every other county in a keyed order - so a capped day is fair and
    # still a pure function of (world, d_ord).
    order = sorted(places, key=lambda p: (
        places[p] != pcounty, h01(f"offs-order|{places[p]}|{d_ord}"), p))
    committed = 0
    stats["days"] += 1
    for place in order:
        if place == skip:
            continue                     # the idle engine lives there
        souls = by_place.get(place) or []
        if len(souls) < 2:
            continue
        stats["places"] += 1
        lam = lambda_of(len(souls))
        n = count_of(lam, h01(f"offs|{place}|{d_ord}"))
        stats["rolled"] += n
        used = set()
        for k in range(n):
            if committed >= OFFSCREEN_MAX_DEEDS_PER_DAY:
                return committed
            try:
                if _one_deed(conn, place, places[place], souls, d_ord, k,
                             used, marriages, rivals, titled, stats,
                             player=pid, today_ord=today_ord):
                    committed += 1
                    stats["deeds"] += 1
            except Exception as exc:
                print(f"[offscreen] a deed at {place} skipped: {exc}")
    return committed


def night_at(conn, place, d_ord, max_deeds=1, stats=None):
    """ONE settlement's night, outside _day's world loop — The Span's home roll
    for the lord's own settlement, which _day skips because the live idle engine
    covers it (plans/the-span.md §4). Same souls, kinds, weights, witnesses and
    keys as _day (the place is never rolled there, so no key is used twice);
    capped at `max_deeds`; never touches the world cap or the cursor. Returns
    the number of deeds committed."""
    stats = stats if stats is not None else new_stats()
    places = _places(conn)
    if place not in places:
        return 0
    by_place, _souls_by_id, player = _residents(conn, places, d_ord)
    souls = by_place.get(place) or []
    if len(souls) < 2:
        return 0
    marriages = _marriages(conn)
    rivals = _rivals(conn)
    titled = _titled(conn)
    n = min(int(max_deeds), count_of(lambda_of(len(souls)),
                                     h01(f"offs|{place}|{d_ord}")))
    used, committed = set(), 0
    pid = player or ""
    for k in range(n):
        try:
            if _one_deed(conn, place, places[place], souls, d_ord, k, used,
                         marriages, rivals, titled, stats, player=pid):
                committed += 1
        except Exception as exc:
            print(f"[offscreen] a home deed at {place} skipped: {exc}")
    return committed


def daily_pass(conn, today_ord, events=None):
    """Advance the cursor: roll every missed night (at most CATCHUP_MAX_DAYS).
    Returns the day's stats dict. Cursor-guarded and replay-equivalent."""
    configure(conn)
    stats = new_stats()
    state = _load_state(conn)
    cursor = int(state.get("day") or 0)
    if cursor >= today_ord:
        return stats
    if cursor == 0 or today_ord - cursor > CATCHUP_MAX_DAYS:
        skipped = max(0, today_ord - CATCHUP_MAX_DAYS - cursor) if cursor \
            else 0
        cursor = today_ord - 1 if cursor == 0 else today_ord - CATCHUP_MAX_DAYS
        if skipped:
            print(f"[offscreen] catch-up clamped; {skipped} days skipped")
    for d_ord in range(cursor + 1, today_ord + 1):
        _day(conn, d_ord, stats, today_ord=today_ord)
    state["day"] = today_ord
    _save_state(conn, state)
    return stats
