"""
shire_session.py — THE SHIRE SITS (Crimes & Punishment C7).

WHAT THIS IS
------------
The shire is the court of PEERS, bigger than the ruler: every crime a noble
does (the player included), every accusation against the lord, on the four
quarter days, in the county town's Town Hall. It is the lord's moot's own
machinery with a different chair, a different room and a VOTE instead of a
judge:

  * the chair is the SHERIFF - a placeholder officer of the liege, stamped one
    per county on the clergy_gen pattern (deterministic ids, idempotent, every
    STRING column written - Kuzu law 10), fleshed out on approach;
  * the county's nobles are the DOOMSMEN - they vote, each by a keyed roll of
    the moot's own die (justice_engine.proof_of) weighted by his regard of the
    accused and his stake; the sheriff pronounces the majority;
  * the player is a doomsman, the accuser, a witness - or the accused.

THE ARITHMETIC SHIRE STAYS (justice_engine._shire_pass): when nobody attends,
the iron is the keyed dice it always was. The one change: on the quarter day
itself the matters the lord has a STAKE in (his own, his household's) are HELD
for the sitting he may ride in to (player_stake; justice_engine
_shire_held_due dooms them on the first pass after the day if he never came).

THE C0 RULE, KEPT. No die hangs the lord. A shire he SAT BEFORE may: the rope
is on the menu for a capital wrong (jm.CAPITAL_SEVERITY) only when he is
present at his own hearing, and the case then carries `attended`
(justice_engine._execute). Walk out, or never come, and every path caps at
outlawry.

KIN SUMMONED. A soul of the lord's household who is a party or a witness to a
matter before the shire or the church court on its sitting day is AWAY from
dawn to dusk - an `away` set the castle tick honours the way it honours a
journey party (tick_engine), sent out ON FOOT when the lord is in the building
(idle_engine.send_to's off-the-map walk, the walk-only law) and brought back
the same way at dusk.

THE ACCUSATION. When a witness presses a deed of the lord's (deeds.press), the
accuser's act is told to him as the law tells it: a sealed SUMMONS to the next
quarter day (a post_engine instrument, fixed narration) and, if the accuser is
of his household, the word by mouth.
"""
import datetime
import json
import zlib

from db import clergy_gen
from db import justice_engine as je
from db import justice_model as jm
from db import moot_session as ms
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

h01 = je.h01                      # held in a module name so a probe can pin it

EVENT_TYPE = "shire_sitting"
EV_PREFIX = "ev_shire_"
SHERIFF_ROLE = "Sheriff"
SHIRE_WITNESS_CAP = 2             # witnesses a shire or church sitting calls per case (the moot calls WITNESS_CAP)
HALL_SUBCATS = ("Town Hall", "City Hall")

KIN_OUT_HOUR = 6                  # the summoned are gone from dawn...
KIN_BACK_HOUR = 18                # ...to dusk
KIN_LOOK_EVERY_MIN = 30           # the tick looks for new kin this often
KIN_AWAY_KEY = "kin_away"

# The doom menu the doomsmen choose among, mildest first (a tie goes to the
# milder). 'fine' is the class's own price (bot and wite, or the blood-price).
DOOM_ORDER = ("fine", "gaol", "banish", "outlaw", "hang")
_BASE_WEIGHT = {"fine": 4.0, "gaol": 2.0, "banish": 1.0, "outlaw": 0.8,
                "hang": 0.5}
_HARSH = ("gaol", "banish", "outlaw", "hang")
# a hearsay-only matter (cases C5g-1): each doomsman clears it at least this often. Below
# OATH_CLEAR_MAX, so regard and kin still differ voter to voter; five such voters acquit ~85-90%.
SHIRE_HEARSAY_VOTER_FLOOR = 0.70
KIN_CLEAR_BONUS = 0.15            # a doomsman's kin in the dock / on the other side
VOTE_VERBS = ("vote_clear", "vote_fine", "vote_gaol", "vote_banish",
              "vote_outlaw", "vote_hang", "vote_none", "vote_trial")
TRIAL_BY_COMBAT_DEMANDED = False  # session-level flag the player's chip can set


def demand_trial_by_combat(case_id="*", flag=True):
    """Set or clear the session-level trial-by-combat flag for `case_id`."""
    global TRIAL_BY_COMBAT_DEMANDED
    TRIAL_BY_COMBAT_DEMANDED = bool(flag)
    try:
        from db import fight_law
        fight_law.demand_trial_by_combat(case_id, bool(flag))
    except Exception:
        pass


def trial_by_combat_for_case(conn, case, now_min, locations=None,
                             court_room=None):
    """If `case` is eligible for trial by combat at the shire and the accused
    demands it (NPC by nature: Brave/Wrathful/Proud with martial >= accuser's;
    Player via session flag), run `fight_law.trial_by_combat` and return its
    verdict dict, else None."""
    global TRIAL_BY_COMBAT_DEMANDED
    try:
        from db import fight_law
    except Exception:
        return None
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not case:
        return None
    if TRIAL_BY_COMBAT_DEMANDED:
        fight_law.demand_trial_by_combat(case["id"], True)
        TRIAL_BY_COMBAT_DEMANDED = False
    if not fight_law.should_trial_by_combat(conn, case, locations=locations,
                                            court_room=court_room):
        return None
    return fight_law.trial_by_combat(conn, case["id"], int(now_min))

_rows = je._rows
_one = je._one


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _player_id(conn):
    return ms._player_id(conn)


def _alive(conn, cid):
    return ms._alive(conn, cid) if cid else False


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0] if row and row[0] else None


def _node_type(conn, node_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
               {"id": node_id}) if node_id else None
    return row[0] if row else None


def _climb(conn, node_id, hops=6):
    """[(id, type)] from `node_id` up the CONTAINS chain, itself first, ending
    at the County (LOCATED_IN does not nest, CONTAINS does)."""
    out, cur = [], node_id
    for _ in range(hops):
        if not cur:
            break
        t = _node_type(conn, cur)
        if t is None:
            break
        out.append((cur, t))
        if t == "County":
            break
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode "
                        "{id: $id}) RETURN p.id ORDER BY p.id", {"id": cur})
        cur = up[0] if up else None
    return out


# ---------------------------------------------------------------------------
# the sheriff - a placeholder officer of the liege, one per county
# ---------------------------------------------------------------------------

def _hall_subcat(kind):
    return "City Hall" if kind == "City" else "Town Hall"


def _find_sheriff(conn, county_id):
    """(living sheriff id | None, first free id to mint under | None). A dead
    sheriff is passed over - the next salted id is his replacement."""
    for salt in range(8):
        cid = clergy_gen._cid("sheriff", county_id, salt)
        row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                    {"id": cid})
        if not row:
            return None, cid
        if SHERIFF_ROLE in (row[0][0] or []) and clergy_gen._alive(conn, cid):
            return cid, cid
        # a dead sheriff (his successor is the next id), or an unrelated
        # soul that happens to hold this id: try the next salt
    return None, None


def _mint_sheriff(conn, cid, county_id, loc_id):
    """One placeholder sheriff: a man of middle years, the county faith's,
    anchored at loc_id. insert_placeholder_char writes every STRING column."""
    import random
    from db import religion
    from db import religion_catalog
    from db.placeholder_generator import (MALE_NAMES, PEASANT_SURNAMES,
                                          generate_dob, insert_placeholder_char)
    rng = random.Random(zlib.crc32(f"sheriff|{county_id}".encode("utf-8")))
    first = clergy_gen.draw_first_name(
        rng, MALE_NAMES, clergy_gen.taken_first_names(conn, county_id, cid))
    name = f"{first} {rng.choice(PEASANT_SURNAMES)}"
    age = rng.randint(34, 58)
    faith = None
    try:
        faith = religion_catalog.resolve_id(
            religion.county_faith(conn, county_id))
    except Exception:
        faith = None
    today = _today(conn) or datetime.date(1066, 1, 1)
    insert_placeholder_char(conn, cid, name, generate_dob(age, today), "Male",
                            is_noble=False, roles=["Resident", SHERIFF_ROLE],
                            piety=60, religion_id=faith)
    if faith:
        religion.follow(conn, cid, faith)
    clergy_gen._locate(conn, cid, loc_id)


def ensure_sheriff(conn, county_id):
    """Stamp THE county's sheriff if there is none (idempotent: a second call
    finds him). None when the county has no town to hold a shire in."""
    have, free = _find_sheriff(conn, county_id)
    if have:
        return have
    if not free:
        return None
    town = clergy_gen._county_town(conn, county_id)
    if not town:
        return None
    sid, _name, kind = town
    where = clergy_gen._target(conn, sid, _hall_subcat(kind))
    _mint_sheriff(conn, free, county_id, where)
    if where != sid and _wp is not None and hasattr(_wp, "set_workplace"):
        _wp.set_workplace(conn, free, where, role=SHERIFF_ROLE)
    return free


def sheriff_of(conn, county_id, create=True):
    """The county's sheriff (character id) or None. Stamps him on first ask
    for a world that predates the stamp (an old save needs no doctor)."""
    if not county_id:
        return None
    have, _free = _find_sheriff(conn, county_id)
    if have or not create:
        return have
    try:
        return ensure_sheriff(conn, county_id)
    except Exception as exc:
        print(f"[shire] no sheriff could be stamped for {county_id}: {exc}")
        return None


def ensure_sheriffs(conn):
    """Every county's sheriff - the BIRTH doctor (world_doctors._birth_sheriffs)
    and an old world's backfill. Returns the number minted by THIS run."""
    made = 0
    for (county_id,) in _rows(
            conn, "MATCH (co:LocationNode) WHERE co.type = 'County' "
                  "RETURN co.id ORDER BY co.id"):
        have, free = _find_sheriff(conn, county_id)
        if have or not free:
            continue
        if ensure_sheriff(conn, county_id):
            made += 1
    return made


def seat_stamped(conn, structure_id, subcategory):
    """A Town Hall / City Hall is being populated (placeholder_generator):
    move the stamped sheriff in from the settlement. Returns the roles now
    standing in it from the stamp."""
    if subcategory not in HALL_SUBCATS:
        return []
    up = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode "
                     "{id: $id}) WHERE s.type = 'Settlement' "
                     "RETURN s.id ORDER BY s.id", {"id": structure_id})
    if not up:
        return []
    sid = up[0][0]
    county = clergy_gen._county_above(conn, sid)
    sheriff = sheriff_of(conn, county, create=False) if county else None
    if not sheriff:
        return []
    wp = _wp.workplace_of(conn, sheriff) if _wp is not None else None
    loc = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id",
                {"id": sheriff})
    if loc and loc[0][0] == sid:
        clergy_gen._locate(conn, sheriff, structure_id,
                           workplace_id=structure_id, work_role=SHERIFF_ROLE)
        return [SHERIFF_ROLE]
    if (loc and loc[0][0] == structure_id) or wp == structure_id:
        if wp != structure_id and _wp is not None and hasattr(_wp, "set_workplace"):
            _wp.set_workplace(conn, sheriff, structure_id, role=SHERIFF_ROLE)
        return [SHERIFF_ROLE]
    return []


# ---------------------------------------------------------------------------
# where the shire sits
# ---------------------------------------------------------------------------

def hall_of(conn, county_id):
    """{county_id, settlement_id, town_name, kind, subcategory, structure_id,
    sheriff_id} - the county town's Town Hall (City Hall in a city). The
    structure is '' while the town is unbuilt."""
    town = clergy_gen._county_town(conn, county_id) if county_id else None
    if not town:
        return None
    sid, name, kind = town
    sub = _hall_subcat(kind)
    ids = clergy_gen._structures_of(conn, sid).get(sub, [])
    return {"county_id": county_id, "settlement_id": sid, "town_name": name,
            "kind": kind, "subcategory": sub,
            "structure_id": ids[0] if ids else "",
            "sheriff_id": sheriff_of(conn, county_id, create=False)}


def hall_at_room(conn, room_id):
    """The county town's Town Hall this ROOM is part of (hall_of's dict), or
    None - the room is in another building, or in a town that is not its
    county's seat."""
    if not room_id:
        return None
    from db import idle_engine as ie
    struct = ie._room_struct(conn, room_id)
    if not struct:
        return None
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob",
               {"id": struct})
    try:
        sub = (json.loads(row[0] or "{}") or {}).get("charter_subcategory")
    except Exception:
        sub = None
    if sub not in HALL_SUBCATS:
        return None
    up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode "
                    "{id: $id}) WHERE s.type = 'Settlement' RETURN s.id "
                    "ORDER BY s.id", {"id": struct})
    if not up:
        return None
    county = clergy_gen._county_above(conn, up[0])
    hall = hall_of(conn, county) if county else None
    if not hall or hall["settlement_id"] != up[0] \
            or hall["structure_id"] != struct:
        return None
    return hall


# ---------------------------------------------------------------------------
# the calendar and the docket
# ---------------------------------------------------------------------------

def sitting_window(d_ord):
    """(opens_abs, ends_abs) of the shire's sitting on day `d_ord`."""
    at = int(d_ord) * 1440 + jm.SHIRE_HOUR * 60
    return at, at + jm.SHIRE_DURATION_MIN


def event_id(county_id, d_ord):
    return f"{EV_PREFIX}{county_id}_{int(d_ord)}"


def is_shire_ev(ev_id):
    return str(ev_id or "").startswith(EV_PREFIX)


def next_sitting_day(now_min):
    """The first quarter day whose sitting has not yet risen at `now_min`."""
    d = int(now_min) // 1440
    for day in range(d, d + 120):
        if jm.is_shire_day(day) and (day > d
                                     or now_min < sitting_window(day)[1]):
            return day
    return d


def quarter_name(d_ord):
    from db import finance_model as fm
    return fm.quarter_day_of(datetime.date.fromordinal(int(d_ord))) or ""


def hearing_day(conn, now_min=None, county_id="", stake=True, case_id=""):
    """The quarter day whose sitting will HEAR a case bound over at `now_min`.
    `stake` (player_stake: the lord's own matters, HELD for the sitting he may
    attend): docket()'s own cutoff - the next quarter day not yet risen, unless
    its sitting is already open (open_sitting fixes heard/read once), when the
    case waits for the quarter day after; a case ALREADY on that open sitting's
    heard/read list (`case_id`) is heard that day. Any other matter is doomed by
    the quarter day's daily pass (justice_engine._shire_pass), which runs as the
    day BEGINS (the midnight crossing): once today's pass has run (the justice
    cursor has reached today), a case bound now waits for the next quarter day."""
    now = int(de_now(conn) if now_min is None else now_min)
    if not stake:
        d = start = now // 1440
        if jm.is_shire_day(d):
            try:
                if int(je._load_state(conn).get("day") or 0) >= d:
                    start = d + 1
            except Exception:
                start = d + 1
        return next((x for x in range(start, start + 120) if jm.is_shire_day(x)), start)
    day = next_sitting_day(now)
    try:
        sit = sitting_for(conn, county_id, day) if county_id else None
        if sit:
            det = sit.get("detail") or {}
            on_it = bool(case_id) and case_id in ((det.get("heard") or []) + (det.get("read") or []))
            if not (on_it and now < sitting_window(day)[1]):
                day = next_sitting_day(sitting_window(day)[1])
    except Exception as exc:
        print(f"[shire] the sitting was not read: {exc}")
    return int(day)


def sitting_words(conn, now_min=None, county_id="", stake=True, case_id=""):
    """The day the shire will hear a case bound over now (hearing_day), in the
    game's date words led by the quarter day's name: 'Lady Day, 25 March'."""
    from db import matters as mt
    day = hearing_day(conn, now_min, county_id, stake, case_id)
    name, date = quarter_name(day), mt._date_words(day)
    return f"{name}, {date}" if name and date else (name or date)


def _as_sitting(row):
    eid, fort_id, abs_min, dur, rid, rname, state, detail = row
    try:
        det = json.loads(detail or "{}")
    except (TypeError, ValueError):
        det = {}
    return {"id": eid, "county_id": (det or {}).get("county_id") or "",
            "abs_minute": int(abs_min), "duration": int(dur or 0),
            "ends_abs": int(abs_min) + int(dur or 0), "room_id": rid or "",
            "room_name": rname or "", "state": state,
            "detail": det if isinstance(det, dict) else {}}


_COLS = ("e.id, e.fort_id, e.abs_minute, e.duration_min, e.room_id, "
         "e.room_name, e.state, e.detail")


def sitting_of(conn, ev_id):
    row = _one(conn, f"MATCH (e:EventNode {{id: $id}}) "
                     f"WHERE e.type = '{EVENT_TYPE}' RETURN {_COLS}",
               {"id": ev_id})
    return _as_sitting(row) if row else None


def sitting_for(conn, county_id, d_ord):
    return sitting_of(conn, event_id(county_id, d_ord))


def _save_detail(conn, ev_id, det):
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev_id, "d": json.dumps(det)})


def _household_member(conn, cid, seat):
    if not (cid and seat):
        return False
    try:
        from db import post_engine
        return post_engine.place_of_char(conn, cid) == seat
    except Exception:
        return False


def player_stake(conn, case):
    """Does the lord have a stake in this matter: is he the accused or the
    accuser, or is either a soul of his household? Those are the matters HELD
    for the sitting he may attend."""
    pid = _player_id(conn)
    if not pid:
        return False
    parties = [c for c in (case.get("accused_id"), case.get("accuser_id")) if c]
    if pid in parties:
        return True
    try:
        from db import word
        seat = word.seat_of(conn, pid)
    except Exception:
        seat = None
    return any(_household_member(conn, c, seat) for c in parties)


def docket(conn, county_id, before_minute=None):
    """The shire's docket for a county: matters BOUND OVER to it against a
    named soul, undoomed, not absconded. The lord's own come first, then the
    gravest, then the oldest."""
    if not county_id:
        return []
    params = {"c": county_id}
    where = ("k.state = 'bound_over' AND k.court = 'shire' "
             "AND k.county_id = $c AND k.accused_id <> ''")
    if before_minute is not None:
        where += " AND k.minted_minute < $before"
        params["before"] = int(before_minute)
    out = []
    for (cid,) in _rows(conn, f"MATCH (k:CaseNode) WHERE {where} "
                              f"RETURN k.id ORDER BY k.id", params):
        case = je.case_of(conn, cid)
        det = (case or {}).get("detail_obj") or {}
        if case and not det.get("doom_applied") and not det.get("absconded"):
            out.append(case)
    out.sort(key=lambda k: (0 if player_stake(conn, k) else 1,
                            -int(jm.classify(k["crime"])["severity"]),
                            int(k.get("minted_minute") or 0), k["id"]))
    return out


def split_docket(cases):
    """(heard, read): the first SHIRE_HEARD_PER_SITTING go before the
    doomsmen, the rest are read out and doomed by the sheriff's iron."""
    n = jm.SHIRE_HEARD_PER_SITTING
    return list(cases[:n]), list(cases[n:])


# ---------------------------------------------------------------------------
# who sits: the sheriff, the doomsmen, the parties
# ---------------------------------------------------------------------------

def doomsmen_of(conn, hall, parties=(), locations=None, cap=None):
    """The county's nobles who sit as DOOMSMEN, never a party to the matter:
    those standing in the county town first, then holders of titles, then by
    id - capped (jm.DOOMSMEN_CAP). Deterministic. The player is never in this
    list (he is a doomsman by role, not by roll)."""
    cap = jm.DOOMSMEN_CAP if cap is None else int(cap)
    county = hall["county_id"]
    skip = {c for c in parties if c}
    if hall.get("sheriff_id"):
        skip.add(hall["sheriff_id"])
    dob_map = {}
    ids = []
    for cid, dob in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_noble, false) = true "
              "AND coalesce(c.is_dead, false) = false "
              "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id"):
        ids.append(cid)
        dob_map[cid] = dob
    titled = set()
    for cid, dob in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "WHERE coalesce(c.is_dead, false) = false "
              "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id, c.dob"):
        titled.add(cid)
        dob_map.setdefault(cid, dob)
    today_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today_dt = today_row[0] if today_row and today_row[0] else None

    def _is_minor(cid):
        dob = dob_map.get(cid)
        if not (dob and today_dt):
            return False
        try:
            age = today_dt.year - dob.year - ((today_dt.month, today_dt.day) < (dob.month, dob.day))
            return age < 16
        except Exception:
            return False

    ids = [c for c in sorted(set(ids) | titled) if not _is_minor(c)]
    locations = locations or {}
    homes = {}
    need = [c for c in ids if c not in skip and c not in locations]
    for i in range(0, len(need), 400):
        for cid, lid in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                      "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id, l.id",
                {"ids": need[i:i + 400]}):
            homes.setdefault(cid, lid)
    chains = {}
    cands = []
    for cid in ids:
        if cid in skip:
            continue
        node = locations.get(cid) or homes.get(cid)
        if not node:
            continue
        if node not in chains:
            chains[node] = {i for i, _t in _climb(conn, node)}
        chain = chains[node]
        if county not in chain:
            continue
        cands.append((0 if hall["settlement_id"] in chain else 1,
                      0 if cid in titled else 1, cid))
    cands.sort()
    return [c for _p, _t, c in cands[:cap]]


def player_role(conn, case, pid=None):
    """'accused' | 'accuser' | 'witness' | 'doomsman' - what the lord is at
    this matter. He is always noble, so he is a doomsman unless a party."""
    pid = pid or _player_id(conn)
    if not pid:
        return "spectator"
    if case.get("accused_id") == pid:
        return "accused"
    if pid in (case.get("accuser_id"), case.get("victim_id")):
        return "accuser"
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did and pid in deeds.seen_by(conn, did):
            return "witness"
    except Exception:
        pass
    return "doomsman"


def cast_cids(conn, hall, cases, doomsmen):
    """Everyone the sitting calls, in order: the sheriff, the doomsmen, then
    each heard case's accuser, accused and witnesses. Never the player."""
    pid = _player_id(conn)
    order = []

    def add(cid):
        if cid and cid != pid and cid not in order and _alive(conn, cid):
            order.append(cid)

    add(hall.get("sheriff_id"))
    for c in doomsmen:
        add(c)
    for case in cases:
        cc = ms.case_cast(conn, case, SHIRE_WITNESS_CAP)
        add(cc["accuser"])
        add(cc["accused"])
        for w in cc["witnesses"]:
            add(w)
    return order


# ---------------------------------------------------------------------------
# the vote
# ---------------------------------------------------------------------------

def doom_options(conn, case, attended=False):
    """The dooms the shire may speak over this accused, mildest first. A
    noble is fined, gaoled, banished - and for a wrong at jm.OUTLAW_SEVERITY
    or above may be put outside the law, at jm.CAPITAL_SEVERITY or above
    hanged. The LORD is neither gaoled nor banished (no court he did not
    attend; the cell is the arm of the law's, not a vote's), and the rope is
    his only when he stands at his own hearing (`attended`)."""
    spec = jm.classify(case["crime"])
    sev = int(spec["severity"])
    is_player = je._is_player_cid(conn, case["accused_id"])
    # The menu is the justice engine's OWN (C9's station rule lives in it: a
    # noble is never stocked, flogged or branded; a slaying is never
    # banished): the shire picks among what it allows, and adds only the
    # wolf's head - a power of the shire alone.
    menu = set(je.dooms_for(case, conn))
    opts = []
    if spec["class"] != jm.GRAVE_CLASS and menu & {"doom_bot", "doom_wergild"}:
        opts.append("fine")
    if not is_player and "doom_gaol" in menu:
        opts.append("gaol")
    if not is_player and "doom_banish" in menu:
        opts.append("banish")
    if sev >= jm.OUTLAW_SEVERITY:
        opts.append("outlaw")
    if sev >= jm.CAPITAL_SEVERITY and "doom_hang" in menu \
            and (not is_player or attended):
        opts.append("hang")
    return [o for o in DOOM_ORDER if o in opts]


def _opinion(conn, voter, accused):
    try:
        from db import challenge as ch
        return int(ch._rel(conn, voter, accused)["opinion"] or 0)
    except Exception:
        return 0


def _pick_weights(options, opinion, kin_of_accused, stake_against):
    """Each option's weight for one doomsman: his regard of the accused
    softens or hardens him; his kin in the dock soften him, his kin on the
    other side harden him."""
    hostility = max(-1.0, min(1.0, -float(opinion) / 100.0))
    harsh = max(0.1, 1.0 + 0.8 * hostility)
    fine = max(0.3, 1.0 - 0.3 * hostility)
    if kin_of_accused:
        harsh *= 0.3
    if stake_against:
        harsh *= 1.8
    return [(o, _BASE_WEIGHT[o] * (harsh if o in _HARSH else fine))
            for o in options]


def tally(conn, case, doomsmen, player_vote=None, attended=False, proof=None):
    """THE DOOMSMEN'S VOTE on one matter - a pure function of the world, the
    case and the (keyed) dice. Two questions, asked in order:

      1. CLEAR OR FIND AGAINST? Each doomsman clears when his keyed roll
         (h01 of case|shire|clear|voter) falls under the moot's own p_clear
         (jm.oath_clear_p over the noble-weighted oaths and the eyewitnesses,
         shifted by HIS regard of the accused), nudged by his stake. The
         majority carries; an even house clears (the doubt is the accused's).
      2. WHICH DOOM? Each who found against picks one of the options (a keyed
         weighted draw: harsher for a doomsman who dislikes the accused, softer
         for his kin); the plurality carries, a tie going to the milder.

    `player_vote` is the lord's own voice when he sits as a doomsman: 'clear',
    a doom key, or None (he abstains). It is ignored when he is the accused.
    Returns {'verdict': 'clear'|'guilty'|'none', 'doom': key|None, 'clear',
    'guilty', 'options', 'voters': [...], 'sworn', 'weight', 'seen'}."""
    sworn, weight, seen = proof if proof else je.proof_of(conn, case)
    needed = int(jm.classify(case["crime"])["oaths"])
    accused = case["accused_id"]
    options = doom_options(conn, case, attended=attended)
    stakes = [c for c in (case.get("victim_id"), case.get("accuser_id")) if c]
    hearsay = je.hearsay_only(conn, case)   # cases C5g-1: a claim nobody claims to have seen
    voters = []
    for v in doomsmen:
        op = _opinion(conn, v, accused)
        kin_acc = je._is_kin(conn, v, accused)
        against = any(je._is_kin(conn, v, s) for s in stakes)
        p = jm.oath_clear_p(weight, needed, seen, op)
        p += KIN_CLEAR_BONUS if kin_acc else 0.0
        p -= KIN_CLEAR_BONUS if against else 0.0
        p = max(jm.OATH_CLEAR_FLOOR, min(jm.OATH_CLEAR_MAX, p))
        if hearsay:
            p = max(p, SHIRE_HEARSAY_VOTER_FLOOR)
        clear = h01(f"{case['id']}|shire|clear|{v}") < p
        pick = None
        if not clear and options:
            wts = _pick_weights(options, op, kin_acc, against)
            total = sum(w for _o, w in wts)
            r = h01(f"{case['id']}|shire|doom|{v}") * total
            acc = 0.0
            for o, w in wts:
                acc += w
                if r < acc:
                    pick = o
                    break
            pick = pick or wts[-1][0]
        voters.append({"cid": v, "clear": clear, "doom": pick, "p_clear": round(p, 3),
                       "player": False})
    pv = (player_vote or "").strip()
    if pv and not je._is_player_cid(conn, accused):
        pid = _player_id(conn)
        if pv == "clear":
            voters.append({"cid": pid, "clear": True, "doom": None,
                           "p_clear": 1.0, "player": True})
        elif pv in options:
            voters.append({"cid": pid, "clear": False, "doom": pv,
                           "p_clear": 0.0, "player": True})
    n_clear = sum(1 for x in voters if x["clear"])
    n_guilty = len(voters) - n_clear
    if not voters:
        verdict, doom = "none", None
    elif n_clear >= n_guilty:
        verdict, doom = "clear", None
    else:
        verdict = "guilty"
        count = {o: 0 for o in options}
        for x in voters:
            if not x["clear"] and x["doom"] in count:
                count[x["doom"]] += 1
        doom = max(options, key=lambda o: (count[o], -DOOM_ORDER.index(o))) \
            if options else None
    return {"verdict": verdict, "doom": doom, "clear": n_clear,
            "guilty": n_guilty, "options": options, "voters": voters,
            "sworn": list(sworn), "weight": weight, "seen": seen}


_PHRASE = {"gaol": "the cells", "fine": "the fine the law names",
           "banish": "banishment from the county",
           "outlaw": "the wolf's head", "hang": "the rope",
           "acquitted": "cleared of it"}


def phrase_of(doom, key=None):
    """The doom, said plainly (fixed narration; nobody speaks it)."""
    kind = (doom or {}).get("kind") or ""
    if kind == "gaol":
        days = int((doom or {}).get("days") or 0)
        return f"{days} nights in the cells" if days else "the cells"
    if kind in ("stocks", "flog", "brand", "banish", "executed", "outlawed",
                "guilty", "guilty_wergild", "condemned", "acquitted"):
        return ms.doom_phrase(doom)
    return _PHRASE.get(key or kind) or ms.doom_phrase(doom)


def _outlaw(conn, case, county_id, d_ord, events):
    """The shire speaks the old words: the wolf's head (the same writ the
    arithmetic shire and justice_engine._execute's player branch write)."""
    accused = case["accused_id"]
    je.record_perjury(conn, case, None, d_ord)
    je.declare_outlaw(conn, accused, d_ord, events, county_id=county_id)
    je._settle(conn, case, "outlawed", d_ord, by="shire")
    je._court_word(conn, case, county_id, d_ord,
                   f"The shire has spoken the old words over "
                   f"{je._tok(accused)}: let them bear the wolf's head; "
                   f"any hand may take them.")


def pronounce(conn, case, d_ord, events, doomsmen, player_vote=None,
              player_present=False, at_abs=None):
    """THE SHERIFF PRONOUNCES what the doomsmen voted: ONE choke point for the
    shire's judgment on a matter bound over to it. A dead accused is beyond
    the doom of men; a house with no voice at all (no doomsman, no lord's
    vote) falls back to the arithmetic iron (je._try_case).

    The rope over the LORD is spoken only when he is `player_present` at his
    own hearing - the case then carries `attended` (justice_engine._execute).
    Every doom writes the deed's outcome (apply_doom / _settle) and is read
    to the court (those present learn the deed via 'moot').

    Returns {'ok', 'verdict': 'clear'|'guilty'|'iron', 'doom': key|None,
    'kind', 'phrase', 'clear', 'guilty', 'tally'}."""
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not case or case["state"] != "bound_over":
        return {"ok": False, "reason": "the matter is not before the shire"}
    detail = case.get("detail_obj") or {}
    if detail.get("doom_applied"):
        return {"ok": False, "reason": "the doom is already given"}
    accused = case["accused_id"]
    if not _alive(conn, accused):
        je._set_case(conn, case["id"], state="moot")
        return {"ok": False, "kind": "moot",
                "reason": "the accused is beyond the doom of men"}
    county_id = case.get("county_id") or ""
    at = int(at_abs) if at_abs else int(d_ord) * 1440 + jm.SHIRE_HOUR * 60
    accused_is_player = je._is_player_cid(conn, accused)
    accuser_cid = case.get("accuser_id") or case.get("victim_id") or ""
    player_is_party = bool(accused_is_player or (accuser_cid and je._is_player_cid(conn, accuser_cid)))
    attended = bool(accused_is_player and player_present)
    player_demanded_trial = bool(
        (player_vote or "").strip() == "trial"
        or TRIAL_BY_COMBAT_DEMANDED
        or detail.get("trial_by_combat_demanded")
    )
    if (player_vote or "").strip() == "trial":
        demand_trial_by_combat(case["id"], True)
    try:
        from db import fight_law as _fl_sh
        if _fl_sh.is_trial_demanded(case["id"]):
            player_demanded_trial = True
    except Exception:
        pass
    tbc = trial_by_combat_for_case(conn, case, at)
    if (tbc and tbc.get("trial_pending")) or (player_is_party and player_demanded_trial):
        return {"ok": True, "verdict": "trial_pending", "case_id": case["id"]}
    if tbc and tbc.get("ok"):
        verdict = "clear" if tbc["verdict"] == "acquitted" else "guilty"
        fresh = je.case_of(conn, case["id"]) or case
        doom = (fresh.get("detail_obj") or {}).get("doom") or {}
        t_synth = {"verdict": verdict, "doom": doom.get("kind"),
                   "clear": 1 if verdict == "clear" else 0,
                   "guilty": 0 if verdict == "clear" else 1,
                   "options": [], "voters": [], "sworn": [],
                   "weight": 0.0, "seen": 0}
        try:
            from db import punishments
            aud = punishments.case_audience(conn, fresh, tuple(doomsmen or ()))
            punishments._learn_all(conn, fresh, aud, at)
        except Exception as exc:
            print(f"[shire] the court did not carry the word: {exc}")
        return {"ok": True, "verdict": verdict, "doom": doom.get("kind"),
                "kind": doom.get("kind") or "",
                "phrase": phrase_of(doom),
                "days": int(doom.get("days") or 0),
                "clear": t_synth["clear"], "guilty": t_synth["guilty"],
                "tally": t_synth, "trial_by_combat": tbc}
    # the oath on the stand before the vote: a knowing liar may crack (C5g-1)
    _sheriff = ""
    try:
        _sheriff = sheriff_of(conn, county_id, create=False) or ""
    except Exception as exc:
        print(f"[shire] sheriff unread: {exc}")
    je.waver_at_hearing(conn, case, d_ord, minute=at, judge_id=_sheriff,
                        audience=[c for c in (doomsmen or ()) if c])
    detail = case.get("detail_obj") or detail      # it may carry the crack now
    t = tally(conn, case, doomsmen, player_vote=player_vote,
              attended=attended)
    retracted = je.retracted(conn, case)
    if retracted:
        t["verdict"], t["doom"] = "clear", None     # the accuser took back his word: all acquit
        # (its word goes AFTER the doom below, so it carries the doom's public record)
    detail["shire"] = {"clear": t["clear"], "guilty": t["guilty"],
                       "verdict": t["verdict"], "doom": t["doom"],
                       "voters": [{"cid": x["cid"], "clear": x["clear"],
                                   "doom": x["doom"]} for x in t["voters"]],
                       "day": int(d_ord)}
    case["detail_obj"] = detail
    je._save_case_detail(conn, case)
    out = {"ok": True, "verdict": t["verdict"], "doom": t["doom"],
           "clear": t["clear"], "guilty": t["guilty"], "tally": t}
    unspoken = ""       # a doom apply_doom gave here with no word of its own to the lord (its key)
    if t["verdict"] == "none":
        je._try_case(conn, case, county_id, d_ord, events, court="shire")
        out["verdict"] = "iron"
    elif t["verdict"] == "clear":
        if je.apply_doom(conn, case, "acquit", by="shire", at_abs=at).get("ok"):
            unspoken = "acquit"
    else:
        key = t["doom"]
        if key == "hang" and accused_is_player and attended:
            detail["attended"] = True          # the one door the C0 guard has
            je._save_case_detail(conn, case)
        if key == "fine":
            je.shire_doom_guilty(conn, case, county_id, d_ord, events,
                                 sworn=t["sworn"])
        elif key == "outlaw":
            _outlaw(conn, case, county_id, d_ord, events)
        elif key in ("gaol", "banish", "hang"):
            res = je.apply_doom(conn, case, key, by="shire", at_abs=at)
            if res.get("ok") and (key != "hang" or res.get("dawn")):
                unspoken = key      # (a rope through _execute sends its own word)
            if not res.get("ok"):
                # the law refused the doom the house chose (a station rule):
                # the matter is not left hanging - the milder price stands
                print(f"[shire] {key} refused: {res.get('reason')}")
                je.shire_doom_guilty(conn, case, county_id, d_ord, events,
                                     sworn=t["sworn"])
        else:
            je._try_case(conn, case, county_id, d_ord, events, court="shire")
    fresh = je.case_of(conn, case["id"]) or case
    doom = (fresh.get("detail_obj") or {}).get("doom") or {}
    out["kind"] = doom.get("kind") or ""
    out["phrase"] = phrase_of(doom, t["doom"])
    out["days"] = int(doom.get("days") or 0)
    # the court heard it: those who sat learn the deed
    try:
        from db import punishments
        folk = [c for c in [x["cid"] for x in t["voters"] if not x["player"]]]
        aud = punishments.case_audience(conn, fresh, tuple(folk))
        punishments._learn_all(conn, fresh, aud, at)
    except Exception as exc:
        print(f"[shire] the court did not carry the word: {exc}")
        aud = []
    _judgement_heard(conn, case, county_id, d_ord, at, aud, player_present, unspoken, retracted)
    return out


def _judgement_heard(conn, case, county_id, d_ord, at, aud, player_present, unspoken, retracted):
    """The doom's public record (justice_engine._record_far_judgement minted it, teaching no one) reaches
    the people of THIS sitting: with the lord in the hall those who sat SAW it and he holds it; without
    him, word of it goes to him as every other shire doom's does (_court_word, only when it concerns his
    people). An AI-only sitting teaches nobody here (no reactions across a world of distant courts)."""
    try:
        jdid = case.get("_judgement_deed") or ""
        accused = case.get("accused_id") or ""
        if jdid and player_present:
            from db import deeds
            pid = je._player_cid(conn)
            judge = sheriff_of(conn, county_id, create=False) or ""     # the record's doer is not its witness
            sctx = {}
            for c in aud or ():
                if c and c not in (accused, pid, judge):
                    deeds.learn(conn, c, jdid, "saw", at, queue=False, sctx=sctx)
            if pid:
                deeds.learn(conn, pid, jdid, "moot", at, queue=False, sctx=sctx)
        if retracted:
            je._court_word(conn, case, county_id, d_ord, je.RETRACTED_WORD)
        elif unspoken and not player_present:
            if unspoken == "hang" and je._county_lord_is_player(conn, county_id):
                return      # his own county's rope: the sheriff writes of it (public_justice.tell_lord)
            fresh = je.case_of(conn, case["id"]) or case
            doom = (fresh.get("detail_obj") or {}).get("doom") or {}
            court, crime = je._the_court("shire"), jm.case_word(case.get("crime") or "")
            # WORD FACTS (model data) in the shape _doom_guilty / _try_case already send
            fact = (f"{court.capitalize()} acquitted {je._tok(accused)} in the matter of the {crime}."
                    if unspoken == "acquit" else
                    f"{court.capitalize()} found against {je._tok(accused)} in the matter of the "
                    f"{crime}: {phrase_of(doom, unspoken)}.")
            je._court_word(conn, case, county_id, d_ord, fact)
    except Exception as exc:
        print(f"[shire] the doom's record did not reach the lord: {exc}")


# ---------------------------------------------------------------------------
# the sitting
# ---------------------------------------------------------------------------

def convene_check(conn, room_id, now_min):
    """May the shire be opened from this room, now? {'ok': True, 'hall',
    'd_ord', 'opens', 'ends', 'cases', 'sitting'} or {'ok': False, 'reason'}.
    The shire convenes ONLY with the lord in the county town's Town Hall, on
    a quarter day, between the hour and the rising."""
    hall = hall_at_room(conn, room_id)
    if not hall:
        return {"ok": False, "reason": "No shire sits here."}
    d_ord = int(now_min) // 1440
    if not jm.is_shire_day(d_ord):
        return {"ok": False, "reason": "The shire does not sit today."}
    opens, ends = sitting_window(d_ord)
    if now_min < opens:
        return {"ok": False, "reason": "The shire has not yet been called."}
    if now_min >= ends:
        return {"ok": False, "reason": "The shire has risen."}
    sitting = sitting_for(conn, hall["county_id"], d_ord)
    if sitting and sitting["state"] != "scheduled":
        return {"ok": False, "reason": "The shire has risen."}
    cases = docket(conn, hall["county_id"], before_minute=ends)
    if not cases and not sitting:
        return {"ok": False, "reason": "Nothing is before the shire."}
    return {"ok": True, "hall": hall, "d_ord": d_ord, "opens": opens,
            "ends": ends, "cases": cases, "sitting": sitting}


def offer_for(conn, room_id, now_min):
    """The `shire` field of /api/room: what the lord is shown when he stands
    in a Town Hall on a quarter day, or None. Cheap when it is not one."""
    d_ord = int(now_min) // 1440
    if not jm.is_shire_day(d_ord):
        return None
    hall = hall_at_room(conn, room_id)
    if not hall:
        return None
    opens, ends = sitting_window(d_ord)
    if now_min >= ends:
        return None
    sitting = sitting_for(conn, hall["county_id"], d_ord)
    if sitting and sitting["state"] != "scheduled":
        return None
    cases = docket(conn, hall["county_id"], before_minute=ends)
    if not cases and not sitting:
        return None
    heard, read = split_docket(cases)
    sheriff = hall.get("sheriff_id")
    names = ms._names(conn, [sheriff]) if sheriff else {}
    return {"ev_id": event_id(hall["county_id"], d_ord),
            "county_id": hall["county_id"], "town_name": hall["town_name"],
            "open": now_min >= opens, "live": bool(sitting),
            "heard": len(heard) if not sitting
            else len((sitting["detail"] or {}).get("heard") or []),
            "read": len(read) if not sitting
            else len((sitting["detail"] or {}).get("read") or []),
            "chair_name": names.get(sheriff, ""),
            "opens_abs": opens, "ends_abs": ends}


def place_outsiders(conn, cast, hall_room_id, now_min, locations):
    """Set down at the Town Hall's threshold every called soul who is not
    under its roof, so the summons has someone to walk. A KEPT PLACEMENT, as
    the moot's: a doomsman from the next castle has no body in the town's
    bubble to walk with. Recorded ({cid: the room they stood in, '' for none})
    and UNDONE at the rise (ms.send_home). Returns that record."""
    from db import idle_engine as ie
    gate, gate_name = ms.gate_room(conn, hall_room_id)
    if not gate:
        return {}
    hall_struct = ie._room_struct(conn, hall_room_id)
    names = ms._names(conn, cast)
    placed = {}
    for cid in cast:
        here = locations.get(cid)
        if here and hall_struct and ie._room_struct(conn, here) == hall_struct:
            continue                               # already under this roof
        try:
            res = ie.send_to(conn, "", cid, names.get(cid, ""), gate,
                             gate_name, locations, now_min,
                             why="shire_summoned")
        except Exception as exc:
            print(f"[shire] {names.get(cid) or cid} could not be set at the "
                  f"door: {exc}")
            continue
        if res in ("placed", "already"):
            placed[cid] = here or ""
    return placed


def open_sitting(conn, chk, now_min, room_id, room_name, locations=None):
    """OPEN the shire (or find it open): mint the EventNode, split the docket,
    name the doomsmen, call the cast (placed at the door, summoned on foot) and
    warm the thin souls. Idempotent for the same county and day. Returns the
    sitting dict (its detail: heard, read, doomsmen, cast, outsiders...)."""
    hall, d_ord = chk["hall"], chk["d_ord"]
    county = hall["county_id"]
    ev_id = event_id(county, d_ord)
    sheriff = sheriff_of(conn, county) or ""
    hall = dict(hall, sheriff_id=sheriff or None)
    locations = ms._locations() if locations is None else locations
    existing = sitting_of(conn, ev_id)
    heard, read = split_docket(chk["cases"])
    parties = set()
    for c in heard:
        parties.update(x for x in (c["accused_id"], c.get("accuser_id"),
                                   c.get("victim_id")) if x)
    pool = doomsmen_of(conn, hall, parties, locations,
                       cap=jm.DOOMSMEN_CAP + 3)
    cast = cast_cids(conn, hall, heard, pool)
    names = ms._names(conn, [sheriff] if sheriff else [])
    det = (existing or {}).get("detail") or {}
    det.update({"county_id": county, "d_ord": d_ord, "sheriff_id": sheriff,
                "chair_id": sheriff, "chair_name": names.get(sheriff, ""),
                "heard": [c["id"] for c in heard] if not existing
                else (det.get("heard") or [c["id"] for c in heard]),
                "read": [c["id"] for c in read] if not existing
                else (det.get("read") or []),
                "doomsmen": pool, "cast": cast, "town": hall["town_name"],
                "flags": {"shire": True}})
    if not existing:
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: $type, "
            "fort_id: $f, room_id: $r, room_name: $rn, subject_id: $subj, "
            "target_id: '', thread_id: '', template_key: 'shire_sitting', "
            "state: 'scheduled', juiciness: 5, is_public: true, "
            "abs_minute: $abs, duration_min: $dur, created_date: $day, "
            "rumor_t0: 0, detail: $detail})",
            {"id": ev_id, "type": EVENT_TYPE,
             "d": f"The shire sits at {hall['town_name']}.",
             "f": hall["settlement_id"], "r": room_id, "rn": room_name or "",
             "subj": sheriff, "abs": int(chk["opens"]),
             "dur": jm.SHIRE_DURATION_MIN,
             "day": datetime.date.fromordinal(d_ord),
             "detail": json.dumps(det)})
        print(f"[shire] {datetime.date.fromordinal(d_ord).isoformat()} "
              f"{jm.SHIRE_HOUR:02d}:00 - the shire of {county} sits at "
              f"{hall['town_name']}: {len(heard)} to be heard, "
              f"{len(read)} to be read out, {len(pool)} doomsmen")
    outs = dict(det.get("outsiders") or {})
    # A commoner bound over to the shire may lie in the castle cell: the
    # gaoler brings him up first (court_cast_probe), then he is set at the
    # hall's door like any outsider; the rise takes him back ONLY if he is
    # still held (ms.return_prisoners), so he is kept out of `outsiders`
    # (send_home would send him back to the cell whatever the doom).
    prisoners = dict(det.get("prisoners") or {})
    _names_c = ms._names(conn, cast)
    prisoners.update(ms.bring_up_prisoners(
        conn, "", [{"cid": c, "name": _names_c.get(c, "")} for c in cast
                   if c not in prisoners], now_min, locations))
    det["prisoners"] = prisoners
    fresh = {c: h for c, h in place_outsiders(
        conn, [c for c in cast if c not in outs], room_id, now_min,
        locations).items()}
    for c in prisoners:
        fresh.pop(c, None)
    outs.update(fresh)
    det["outsiders"] = outs
    sit_cast = [{"cid": c, "name": n} for c, n in ms._names(conn, cast).items()]
    try:
        from db import council_session as cs
        out = cs.summon(conn, "", sit_cast, room_id, room_name or "", now_min,
                        locations=locations,
                        minutes=max(cs.MIN_SUMMON_MIN,
                                    chk["ends"] - int(now_min)),
                        respect_parley=False)
        det["called"] = int(now_min)
        det["stuck"] = list(out.get("stuck") or [])
    except Exception as exc:
        print(f"[shire] the summons failed: {exc}")
    _save_detail(conn, ev_id, det)
    ms._warm_cast(conn, cast)
    return sitting_of(conn, ev_id)


def read_out(conn, sitting, events=None):
    """The READ cases of a sitting, doomed by the sheriff's iron in one beat
    (the convene calls this once). Returns [{'case_id','crime','word',
    'accused_id','kind','phrase'}] - the caller narrates it in ONE fixed line.
    The C0 guard on the lord stands (the arithmetic caps at outlawry)."""
    det = sitting["detail"]
    d_ord = int(det.get("d_ord") or sitting["abs_minute"] // 1440)
    out = []
    for case_id in det.get("read") or []:
        case = je.case_of(conn, case_id)
        if not case or case["state"] != "bound_over" \
                or (case.get("detail_obj") or {}).get("doom_applied"):
            continue
        je._try_case(conn, case, case.get("county_id") or "", d_ord, events,
                     court="shire")
        fresh = je.case_of(conn, case_id) or case
        doom = (fresh.get("detail_obj") or {}).get("doom") or {}
        if not doom.get("kind"):
            continue
        out.append({"case_id": case_id, "crime": case["crime"],
                    "word": jm.case_word(case["crime"]),
                    "accused_id": case["accused_id"], "kind": doom["kind"],
                    "phrase": phrase_of(doom)})
    det["read_done"] = [o["case_id"] for o in out]
    _save_detail(conn, sitting["id"], det)
    return out


def doomsmen_for_case(conn, sitting, case):
    """The sitting's doomsmen for ONE matter: the pool minus that matter's
    parties, capped."""
    pool = (sitting["detail"] or {}).get("doomsmen") or []
    parties = {case["accused_id"], case.get("accuser_id") or "",
               case.get("victim_id") or ""}
    return [c for c in pool if c not in parties and _alive(conn, c)][
        :jm.DOOMSMEN_CAP]


def rise(conn, sitting, now_min, locations=None, events=None,
         close_register=True):
    """THE SHIRE RISES. Every matter the doomsmen did not reach (a hearing the
    lord walked out of, or the clock) is doomed by the sheriff's iron
    (je._try_case - the C0 guard caps the lord at outlawry), the sitting is
    resolved, the hall's hold on the cast is lifted and the called-in
    outsiders go home. Returns {'ev_id','doomed','released'}."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return {"ev_id": "", "doomed": [], "released": 0}
    det = sitting["detail"]
    d_ord = int(det.get("d_ord") or sitting["abs_minute"] // 1440)
    doomed = []
    for case_id in (det.get("heard") or []) + (det.get("read") or []):
        case = je.case_of(conn, case_id)
        if not case or case["state"] != "bound_over" \
                or (case.get("detail_obj") or {}).get("doom_applied"):
            continue
        je._try_case(conn, case, case.get("county_id") or "", d_ord, events,
                     court="shire")
        doomed.append(case_id)
    ms.close(conn, sitting["id"],
             {"doomed_at_rise": doomed, "closed_abs": int(now_min),
              "account": "The shire rose."}, now_min,
             close_register=close_register)
    released = 0
    try:
        from db import council_session as cs
        if sitting["room_id"]:
            released = cs.release_the_hall(conn, sitting["room_id"])
    except Exception as exc:
        print(f"[shire] the hall was not released: {exc}")
    ms.send_home(conn, "", det.get("outsiders"), now_min, locations)
    ms.return_prisoners(conn, "", det.get("prisoners"), now_min, locations)
    print(f"[shire] {sitting['id']} rose: {len(doomed)} doomed by the "
          f"sheriff's iron, {released} orders spent")
    return {"ev_id": sitting["id"], "doomed": doomed, "released": released}


# ---------------------------------------------------------------------------
# the accusation of the lord: the summons and the word
# ---------------------------------------------------------------------------

SUMMONS_FORM = ("By order of the shire: the lord stands accused in the matter "
                "of the {word}. The lord is to appear before the sheriff and "
                "the doomsmen at {town} on {day}, or be taken for an outlaw's "
                "road.")


def on_pressed(conn, case_id, accuser_id):
    """A witness has PRESSED a deed of the lord's and the matter is bound over
    to the shire: the law tells him so - a sealed SUMMONS (a post_engine
    instrument, above the mail's caps) to the next quarter day, and, if the
    accuser is of his household, the word by mouth that they have gone to the
    liege's court against him. Idempotent per case. Returns what was sent."""
    case = je.case_of(conn, case_id)
    if not case or case["court"] != "shire" \
            or case["state"] != "bound_over":
        return None
    accused = case["accused_id"]
    if not je._is_player_cid(conn, accused):
        return None
    detail = case.get("detail_obj") or {}
    if detail.get("summons_sent"):
        return None
    now = de_now(conn)
    day = hearing_day(conn, now, case.get("county_id") or "")
    county = case.get("county_id") or ""
    hall = hall_of(conn, county) if county else None
    sheriff = sheriff_of(conn, county) if county else None
    town = (hall or {}).get("town_name") or "the county town"
    d = datetime.date.fromordinal(day)
    qname = quarter_name(day)
    day_text = (f"{qname}, the {d.day}{_ordinal(d.day)} of "
                f"{d.strftime('%B')}" if qname else d.isoformat())
    out = {"letter": None, "word": None, "day": day}
    try:
        from db import instrument_cover
        # The summons is the clerk's sealed form (narration, not the
        # sheriff's voice); his own words are the model-written cover.
        out["letter"] = instrument_cover.mint_sealed(
            conn, "shire_summons", sheriff or accuser_id or "", accused,
            SUMMONS_FORM.format(word=jm.case_word(case["crime"]), town=town,
                                day=day_text),
            intent="court_summons", drama_ev=case_id)
    except Exception as exc:
        print(f"[shire] summons letter skipped: {exc}")
    try:
        from db import word
        seat = word.seat_of(conn, accused)
        if accuser_id and accuser_id != accused \
                and _household_member(conn, accuser_id, seat):
            bearer = word.steward_of(conn, seat)
            out["word"] = word.send_word(
                conn,
                facts=[f"{word.tok(accuser_id)} has gone to the liege's court "
                       f"against you."],
                subjects=[accuser_id], origin_id=seat, scope=word.HOUSEHOLD,
                kind="accusation",
                bearer=bearer if bearer and bearer != accuser_id else None)
    except Exception as exc:
        print(f"[shire] word of the accusation skipped: {exc}")
    detail["summons_sent"] = True
    detail["summons_for"] = int(day)
    case["detail_obj"] = detail
    je._save_case_detail(conn, case)
    return out


def _ordinal(n):
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(
        n % 10, "th")


def de_now(conn):
    from db import drama_engine as de
    return de.now_abs(conn)


# ---------------------------------------------------------------------------
# kin summoned: the household's souls are away for the sitting day
# ---------------------------------------------------------------------------

def kin_summoned(conn, d_ord):
    """{cid: {'case','court','county'}} - the lord's HOUSEHOLD souls who are a
    party or a witness to a matter before the shire or the church court on
    its sitting day `d_ord`. Empty on any other day."""
    shire = jm.is_shire_day(d_ord)
    try:
        from db import church_court
        church = church_court.is_church_day(d_ord)
    except Exception:
        church = False
    if not (shire or church):
        return {}
    pid = _player_id(conn)
    if not pid:
        return {}
    try:
        from db import word
        seat = word.seat_of(conn, pid)
    except Exception:
        seat = None
    if not seat:
        return {}
    cases = []
    if shire:
        cases += [r[0] for r in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.court = 'shire' "
                  "AND k.state = 'bound_over' AND k.accused_id <> '' "
                  "RETURN k.id ORDER BY k.id")]
    if church:
        cases += [r[0] for r in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.court = 'church' "
                  "AND k.state = 'accused' AND k.accused_id <> '' "
                  "RETURN k.id ORDER BY k.id")]
    out = {}
    for case_id in cases:
        case = je.case_of(conn, case_id)
        if not case or (case.get("detail_obj") or {}).get("doom_applied"):
            continue
        # accused, accuser and the witnesses the court would call (those who
        # SAW it; _witnesses_of leaves the accuser to his own role)
        people = [case["accused_id"], case.get("accuser_id") or ""]
        try:
            people += ms._witnesses_of(conn, case, SHIRE_WITNESS_CAP)
        except Exception as exc:
            print(f"[shire] witnesses unread: {exc}")
        for cid in people:
            if (cid and cid != pid and cid not in out
                    and _alive(conn, cid)
                    and _household_member(conn, cid, seat)):
                out[cid] = {"case": case_id, "court": case["court"],
                            "county": case.get("county_id") or ""}
    return out


def away_cids(conn):
    """Household souls away at the court town today: the castle tick treats
    them as it treats a journey party (they are not stood at their posts)."""
    try:
        return set((je._load_state(conn).get(KIN_AWAY_KEY) or {}).keys())
    except Exception:
        return set()


_kin_last = {"at": -10 ** 9}


def kin_tick(conn, fort_id, now_min, locations=None, force=False):
    """The per-tick look at the household: souls bound for a sitting today go
    OUT (on foot when the lord is in the building - idle_engine.send_to's
    off-the-map walk - or at once when he is elsewhere) between dawn and dusk;
    those whose day is done come back the same way. Cheap on every day that is
    not a sitting day. Returns {'out': [...], 'home': [...]}."""
    done = {"out": [], "home": []}
    d_ord, hour = int(now_min) // 1440, (int(now_min) % 1440) // 60
    state = je._load_state(conn)
    away = dict(state.get(KIN_AWAY_KEY) or {})
    sitting_day = jm.is_shire_day(d_ord)
    if not sitting_day:
        try:
            from db import church_court
            sitting_day = church_court.is_church_day(d_ord)
        except Exception:
            sitting_day = False
    if not away and not sitting_day:
        return done
    locations = ms._locations() if locations is None else locations
    from db import idle_engine as ie
    names = ms._names(conn, list(away))
    changed = False
    # 1. dusk (or a day gone by): they come home, on foot where he can see
    for cid, rec in list(away.items()):
        due = int(rec.get("day") or 0) < d_ord or (
            int(rec.get("day") or 0) == d_ord and hour >= KIN_BACK_HOUR)
        if not due:
            continue
        home = rec.get("home")
        if home and cid not in locations:
            res = ie.send_to(conn, fort_id, cid, names.get(cid, ""), home, "",
                             locations, now_min, why="shire_home")
            if res == "held":
                continue                    # a door is shut: look again
        del away[cid]
        changed = True
        done["home"].append(cid)
    # 2. dawn to dusk: the summoned go out
    if sitting_day and KIN_OUT_HOUR <= hour < KIN_BACK_HOUR:
        if force or now_min - _kin_last["at"] >= KIN_LOOK_EVERY_MIN \
                or any(c in locations for c in away):
            _kin_last["at"] = int(now_min)
            kin = kin_summoned(conn, d_ord)
            knames = ms._names(conn, list(kin))
            for cid, info in sorted(kin.items()):
                if cid not in locations:
                    continue                # not on the map: nothing to walk
                try:
                    from db import council_session as cs
                    if cs.in_the_lords_talk(cid):
                        continue            # the lord's talk comes first
                except Exception:
                    pass
                home = (away.get(cid) or {}).get("home") or locations.get(cid)
                res = ie.send_to(conn, fort_id, cid, knames.get(cid, ""),
                                 None, "", locations, now_min,
                                 why="shire_summoned")
                if cid not in away:
                    away[cid] = {"day": d_ord, "home": home or "",
                                 "case": info["case"], "court": info["court"]}
                    changed = True
                    done["out"].append(cid)
                if res == "held":
                    continue
    if changed:
        state[KIN_AWAY_KEY] = away
        je._save_state(conn, state)
    return done


def on_tick(conn, fort_id, locations=None):
    """The hook drama_engine.on_tick calls beside the moot's: only at the
    lord's own seat (the household is his)."""
    try:
        from db import drama_engine as de
        from db import word
        pid = _player_id(conn)
        if not pid or word.seat_of(conn, pid) != fort_id:
            return None
        return kin_tick(conn, fort_id, de.now_abs(conn), locations)
    except Exception as exc:
        print(f"[shire] kin tick skipped: {exc}")
        return None


def day_pass(state, d_ord):
    """The daily pass's housekeeping (a pure function of the state): a record
    of kin away from a day gone by is struck - nobody is left abroad for ever
    by a long jump. Returns how many were struck."""
    away = state.get(KIN_AWAY_KEY) or {}
    stale = [c for c, r in away.items() if int(r.get("day") or 0) < int(d_ord)]
    for c in stale:
        del away[c]
    if stale:
        state[KIN_AWAY_KEY] = away
    return len(stale)
