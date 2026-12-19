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
BASE_RATE = 0.003                     # per resident per day, while small
LAMBDA_MAX = 0.08                     # the most a settlement does in a night
SCANDAL_SCALE = {"sleepy": 0.5, "ordinary": 1.0, "lurid": 1.5}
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
POISON_BASE = 0.02                    # covert poisoning mystery weight
DISPUTE_BASE = 0.16                   # poaching / boundary disputes in rural places
MAX_WITNESSES = 2
P_VICTIM_NOTICES = 0.50               # a theft's victim finds the loss
P_DETECT = {"theft": 0.15, "intimacy": 0.18, "kill": 0.25, "poison": 0.12, "trespass": 0.35}
P_EYE = P_DETECT                      # legacy alias
P_SECOND_EYE = 0.18                   # conditional chance of a 2nd bystander when detected
NIGHT_START = 19 * 60                 # deeds fall in the night before the day
NIGHT_SPAN = 10 * 60                  # 19:00 -> 05:00, before the 9:00 moot
_CUPBEARER_ROLES = frozenset({
    "cupbearer", "butler", "pantler", "cook", "cellarer", "taster",
    "chamberlain", "steward", "servant", "maid", "brewer", "tavern keeper",
})
_APOTHECARY_ROLES = frozenset({
    "apothecary", "herbalist", "physician", "healer", "wise woman", "midwife",
})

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


def scandal_level_of(conn=None):
    """World's scandal_level ('sleepy'|'ordinary'|'lurid'): GameState override, else params.json."""
    lvl = ""
    if conn is not None:
        try: lvl = str((_load_state(conn) or {}).get("scandal_level") or "").strip().lower()
        except Exception: lvl = ""
    if not lvl:
        try:
            from db import world_paths
            pp = world_paths.params_path()
            if pp:
                with open(pp, "r", encoding="utf-8") as fh:
                    lvl = str(((json.load(fh) or {}).get("player") or {}).get("scandal_level") or "").strip().lower()
        except Exception: lvl = ""
    return lvl if lvl in SCANDAL_SCALE else "ordinary"


def scandal_scale(conn=None, level=None):
    """Cadence multiplier: sleepy 0.5x, ordinary 1.0x, lurid 1.5x."""
    return float(SCANDAL_SCALE.get(str(level).strip().lower() if level is not None else scandal_level_of(conn), 1.0))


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


@pass_memo.memo("offs.place_types", r"LocationNode|CONTAINS|\btype\b")
def _place_types(conn):
    return {pid: str(pt or "") for pid, pt in _rows(
        conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode) "
              "WHERE p.type IN $t RETURN p.id, p.type ORDER BY p.id", {"t": list(_PLACE_TYPES)})}


def _county_lords(conn):
    out = {}
    for cid, lid in _rows(
            conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
                  "MATCH (h:Character)-[:HOLDS_TITLE]->(t) WHERE NOT coalesce(h.is_dead, false) "
                  "RETURN c.id, h.id ORDER BY c.id, h.id"):
        out.setdefault(cid, lid)
    return out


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
    for (cid, name, ph, noble, vis, hid, dob, gender, home, roles) in \
            _rows(conn,
                  "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.name, coalesce(c.is_placeholder, false), "
                  "coalesce(c.is_noble, false), c.visible_traits, "
                  "c.hidden_traits, c.dob, coalesce(c.gender, ''), "
                  "coalesce(c.home_id, ''), c.roles "
                  "ORDER BY c.id"):
        if "Player" in (roles or ()):
            player = cid
            continue
        place = where.get(cid) or anchor.get(home)
        s = {"id": cid, "name": name or cid, "ph": bool(ph),
             "noble": bool(noble), "traits": set(vis or []) | set(hid or []),
             "roles": [str(r).strip().lower() for r in (roles or ()) if r],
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


def _lovers(conn):
    try: return _pairs(conn, "IS_LOVER")
    except Exception: return {}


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


def lambda_of(souls, scale=1.0):
    """Expected deeds in one settlement-night: saturating in its size, scaled by scandal_level."""
    sc = max(0.0, float(scale))
    if sc <= 0.0 or LAMBDA_MAX <= 0.0 or BASE_RATE <= 0.0: return 0.0
    return (LAMBDA_MAX * sc) * (1.0 - math.exp(-souls * BASE_RATE / LAMBDA_MAX))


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


def _affair_weight(s, married, has_lover=False):
    t = s["traits"]
    proclivity = ("Adulterer" in t) or ("Lustful" in t) or bool(has_lover)
    base = (0.80 if married else 0.30) if proclivity else (0.18 if married else 0.05)
    w = base * (1.0 + 3.5 * ("Adulterer" in t) + 2.0 * ("Lustful" in t)
                + 2.5 * bool(has_lover) + 0.4 * ("Fickle" in t) + 0.3 * ("Deceitful" in t))
    if "Chaste" in t: w *= 0.08
    if "Honest" in t: w *= 0.25
    if "Loyal" in t: w *= 0.30
    return w


def _kill_weight(s):
    t = s["traits"]
    return KILL_BASE * (1.0 + 6.0 * ("Murderer" in t) + 3.0 * ("Sadistic" in t)
                        + 2.0 * ("Vengeful" in t) + 1.5 * ("Wrathful" in t))


def _poison_weight(s, has_rival=False):
    t = s["traits"]
    if not (has_rival or t & {"Deceitful", "Schemer", "Vengeful", "Witch", "Murderer", "Envious"}): return 0.0
    return POISON_BASE * (1.0 + 3.0 * ("Schemer" in t) + 2.5 * ("Deceitful" in t) + 2.5 * ("Witch" in t)
                          + 2.0 * ("Vengeful" in t) + 1.5 * ("Envious" in t) + 1.5 * bool(has_rival))


def _dispute_weight(s, place_type=""):
    if place_type not in ("Village", "Settlement"): return 0.0
    t = s["traits"]
    w = (DISPUTE_BASE if place_type == "Village" else DISPUTE_BASE * 0.45) * (
        1.0 + 1.5 * ("Greedy" in t) + 1.2 * ("Arbitrary" in t) + 1.0 * ("Stubborn" in t) + 0.8 * ("Wrathful" in t))
    return w * (0.4 if "Honest" in t else 1.0) * (0.5 if "Just" in t else 1.0)


def _night_minute(d_ord, key):
    return (int(d_ord) - 1) * 1440 + NIGHT_START \
        + int(h01(key + "|min") * NIGHT_SPAN)


# ---------------------------------------------------------------------------
# One deed
# ---------------------------------------------------------------------------

def _witnesses(souls, doers, victim, kind, key):
    """Settlement-wide detection roll (never scaling with town size): picks 1 witness
    (rarely 2 at P_SECOND_EYE) on hit; theft/boundary victims notice independently."""
    seen = []
    if victim and (kind == "theft" or (kind == "trespass" and any(s["id"] == victim for s in souls))):
        if h01(f"{key}|victim") < P_VICTIM_NOTICES:
            seen.append(victim)
    cands = sorted((s for s in souls if s["id"] not in doers and s["id"] != victim
                    and s["id"] not in seen and (s["age"] is None or s["age"] >= 8)),
                   key=lambda s: s["id"])
    if cands and len(seen) < MAX_WITNESSES and h01(f"{key}|detect") < P_DETECT.get(kind, 0.15):
        w1 = _pick(cands, [1.0] * len(cands), f"{key}|eye1")
        if w1:
            seen.append(w1["id"])
            rest = [s for s in cands if s["id"] != w1["id"]]
            if rest and len(seen) < MAX_WITNESSES and h01(f"{key}|detect2") < P_SECOND_EYE:
                w2 = _pick(rest, [1.0] * len(rest), f"{key}|eye2")
                if w2: seen.append(w2["id"])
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
               marriages, lovers=None, player=None, today_ord=None):
    mine = marriages.get(doer["id"], set())
    my_lovers = (lovers or {}).get(doer["id"], set())
    cands, weights = [], []
    for s in souls:
        if s["id"] == doer["id"] or not _is_adult(s):
            continue
        if s["id"] in mine:
            continue                      # their own spouse is no affair
        theirs = marriages.get(s["id"], set())
        if not ((mine - {s["id"]}) or (theirs - {doer["id"]})):
            continue                      # neither is wed: not an affair
        their_lovers = (lovers or {}).get(s["id"], set())
        w = _affair_weight(s, theirs, has_lover=bool(their_lovers))
        if s["id"] in my_lovers:
            w *= 4.0                      # existing secret lovers keep meeting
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


def _poison_clues(conn, victim_id, souls, pre_grudges):
    """Zero-oracle observable leads: cupbearers/service, apothecaries/herb-holders & visible grudges."""
    from db import witch_law as wl
    cup = sorted(s["id"] for s in souls if s["id"] != victim_id and (set(s.get("roles") or ()) & _CUPBEARER_ROLES))[:4]
    apo = sorted(s["id"] for s in souls if s["id"] != victim_id and (
        (set(s.get("roles") or ()) & _APOTHECARY_ROLES) or wl._carries_herbs(conn, s["id"])))[:4]
    return {"means": "poison", "cupbearers": cup, "apothecaries": apo,
            "grudges": sorted(c for c in set(pre_grudges or ()) if c and c != victim_id)[:4]}


def stage_poison_mystery(conn, place, county, souls, doer, victim, d_ord, key,
                         stats, rivals=None, player=None):
    """Covert poisoning mystery: death_engine.kill('poison') + existing 'poison' deed +
    case_trail.found_slain(means='poison') with zero-oracle cupbearer/apothecary/grudge clues."""
    pre_grudges = set((rivals or {}).get(victim["id"], set()))
    try:
        pre_grudges |= {oid for (oid,) in _rows(
            conn, "MATCH (a:Character)-[o:OPINION_OF]->(v:Character {id: $v}) WHERE o.score <= -35 "
                  "AND NOT coalesce(a.is_dead, false) AND NOT 'Player' IN a.roles RETURN a.id ORDER BY a.id",
            {"v": victim["id"]}) if oid and oid != victim["id"]}
    except Exception: pass
    minute = _night_minute(d_ord, key)
    try:
        from db import death_engine
        # Kill via 'slain' so life_deeds.on_death does not stamp 'death_natural' or leak to crowd,
        # then re-stamp the death deed + death_cause cleanly to 'poison'.
        r = death_engine.kill(conn, victim["id"], "slain", at_minute=minute, killer_cid=doer["id"])
    except Exception as exc:
        print(f"[offscreen] poison skipped: {exc}"); return False
    if not r or r.get("deferred") or r.get("player_death"):
        return False
    stats["poison"] = stats.get("poison", 0) + 1
    did = deeds.death_id(victim["id"])
    sev = int(deeds.severity_of("poison", "poison"))
    deeds.record(conn, "poison", doer["id"], victim_id=victim["id"], place_id=place, fort_id=place,
                 county_id=county, minute=minute, deed_id=did,
                 facts=["unnatural_death", "cause:poison"], origin="overnight")
    conn.execute(
        "MATCH (d:Deed {id: $d}) SET d.kind = 'poison', d.crime_key = 'poison', d.forum = 'secular', "
        "d.severity = $sev, d.facts = 'unnatural_death,cause:poison', d.place_id = $p, d.fort_id = $p, "
        "d.county_id = $c, d.origin = 'overnight'",
        {"d": did, "sev": sev, "p": place or "", "c": county or ""})
    try:
        conn.execute("MATCH (c:Character {id: $v}) SET c.death_cause = 'poison'", {"v": victim["id"]})
    except Exception: pass
    seen = _witnesses(souls, {doer["id"]}, victim["id"], "poison", key)
    _act_on(conn, did, seen, minute, stats, doers=[doer["id"]], player=player)
    if not seen:
        from db import case_trail, justice_engine as je
        others = sorted((s for s in souls if s["id"] not in (victim["id"], doer["id"]) and _is_adult(s)),
                        key=lambda s: (0 if (set(s.get("roles") or ()) & _CUPBEARER_ROLES) else 1,
                                       h01(f"{key}|roster|{s['id']}"), s["id"]))
        roster = [s["id"] for s in others[:4]] + [doer["id"]] if len(others) >= 2 else []
        pclues = _poison_clues(conn, victim["id"], souls, pre_grudges)
        cid = case_trail.found_slain(conn, victim["id"], doer["id"], place=place, county=county,
                                     minute=minute, present=roster, means="poison", deed_id=did,
                                     extra_clues={"quarrels": pclues.get("grudges") or ()})
        if cid and (kase := je.case_of(conn, cid)):
            det = dict(kase.get("detail_obj") or {})
            det["poison_clues"] = pclues
            je.save_case_detail(conn, cid, je._fit_detail(det))
    return True


def _do_poison(conn, place, county, souls, doer, d_ord, k, key, stats, rivals, titled, player=None):
    pool = [s for s in souls if s["id"] != doer["id"] and s["id"] not in titled and _is_adult(s)]
    rv = [s for s in pool if s["id"] in rivals.get(doer["id"], set())]
    if rv: pool = rv
    elif not (doer["traits"] & {"Deceitful", "Schemer", "Witch", "Murderer", "Vengeful"}): return False
    victim = _pick(pool, [1.0] * len(pool), key + "|pvictim")
    return bool(victim) and stage_poison_mystery(conn, place, county, souls, doer, victim, d_ord, key,
                                                 stats, rivals=rivals, player=player)


def _do_rural_dispute(conn, place, county, souls, doer, d_ord, k, key, stats, county_lord="", player=None):
    """Organic poaching (lord's woods) or rural boundary dispute surfacing to the hall docket."""
    if h01(key + "|disp_kind") < 0.50 and county_lord and county_lord != doer["id"]:
        victim_id, facts = county_lord, ["poaching", "lord_woods"]
    else:
        others = [s for s in souls if s["id"] != doer["id"] and _is_adult(s)]
        nb = _pick(others, [1.0] * len(others), key + "|neighbour")
        if not nb: return False
        victim_id, facts = nb["id"], ["boundary_dispute", "matter:boundary"]
    minute = _night_minute(d_ord, key)
    sctx = {"pid": player} if player is not None else {}
    did = deeds.record(conn, "trespass", doer["id"], victim_id=victim_id, place_id=place, fort_id=place,
                       county_id=county, minute=minute, facts=facts, origin="overnight",
                       deed_id=f"deed_trespass_{doer['id']}_{int(d_ord)}", sctx=sctx)
    if not did: return False
    stats["dispute"] = stats.get("dispute", 0) + 1
    _act_on(conn, did, _witnesses(souls, {doer["id"]}, victim_id, "trespass", key),
            minute, stats, doers=[doer["id"]], player=player, sctx=sctx)
    return True


def _one_deed(conn, place, county, souls, d_ord, k, used, marriages, rivals,
              titled, stats, player=None, today_ord=None, lovers=None,
              place_type="", county_lord=""):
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
    has_lover = bool((lovers or {}).get(doer["id"]))
    rv = [s for s in souls if s["id"] in rivals.get(doer["id"], set())]
    kill_w = _kill_weight(doer) if (
        rv or "Murderer" in doer["traits"] or "Sadistic" in doer["traits"]) \
        else 0.0
    kinds = ["theft", "affair", "kill", "poison", "dispute"]
    kw = [_theft_weight(doer), _affair_weight(doer, married, has_lover=has_lover),
          kill_w, _poison_weight(doer, has_rival=bool(rv)), _dispute_weight(doer, place_type)]
    kind = _pick(kinds, kw, key + "|kind")
    ok = (
        _do_theft(conn, place, county, souls, doer, d_ord, k, key, stats, player=player) if kind == "theft"
        else _do_affair(conn, place, county, souls, doer, d_ord, k, key, stats, marriages,
                        lovers=lovers, player=player, today_ord=today_ord) if kind == "affair"
        else _do_kill(conn, place, county, souls, doer, d_ord, k, key, stats, rivals, titled, player=player) if kind == "kill"
        else _do_poison(conn, place, county, souls, doer, d_ord, k, key, stats, rivals, titled, player=player) if kind == "poison"
        else _do_rural_dispute(conn, place, county, souls, doer, d_ord, k, key, stats,
                               county_lord=county_lord, player=player) if kind == "dispute" else False
    )
    used.add(doer["id"])                 # one deed a night, per soul
    return ok


# ---------------------------------------------------------------------------
# The day, and the cursor
# ---------------------------------------------------------------------------

def new_stats():
    return {"days": 0, "places": 0, "rolled": 0, "deeds": 0, "theft": 0,
            "affair": 0, "kill": 0, "poison": 0, "dispute": 0, "seen": 0,
            "pressed": 0, "press": 0, "tell": 0, "confront": 0, "leverage": 0,
            "silent": 0}


def _day(conn, d_ord, stats, today_ord=None):
    """One night's roll for every settlement but the player's. Returns the
    number of deeds committed (capped at OFFSCREEN_MAX_DEEDS_PER_DAY)."""
    places = _places(conn)
    ptypes = _place_types(conn)
    clords = _county_lords(conn)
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
    lovers = _lovers(conn)
    titled = _titled(conn)
    scale = scandal_scale(conn)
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
        lam = lambda_of(len(souls), scale=scale)
        n = count_of(lam, h01(f"offs|{place}|{d_ord}"))
        stats["rolled"] += n
        used = set()
        for k in range(n):
            if committed >= OFFSCREEN_MAX_DEEDS_PER_DAY:
                return committed
            try:
                if _one_deed(conn, place, places[place], souls, d_ord, k,
                             used, marriages, rivals, titled, stats,
                             player=pid, today_ord=today_ord, lovers=lovers,
                             place_type=ptypes.get(place, ""),
                             county_lord=clords.get(places[place], "")):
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
    ptypes = _place_types(conn)
    clords = _county_lords(conn)
    by_place, _souls_by_id, player = _residents(conn, places, d_ord)
    souls = by_place.get(place) or []
    if len(souls) < 2:
        return 0
    marriages = _marriages(conn)
    rivals = _rivals(conn)
    lovers = _lovers(conn)
    titled = _titled(conn)
    scale = scandal_scale(conn)
    n = min(int(max_deeds), count_of(lambda_of(len(souls), scale=scale),
                                     h01(f"offs|{place}|{d_ord}")))
    used, committed = set(), 0
    pid = player or ""
    for k in range(n):
        try:
            if _one_deed(conn, place, places[place], souls, d_ord, k, used,
                         marriages, rivals, titled, stats, player=pid,
                         lovers=lovers, place_type=ptypes.get(place, ""),
                         county_lord=clords.get(places[place], "")):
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
