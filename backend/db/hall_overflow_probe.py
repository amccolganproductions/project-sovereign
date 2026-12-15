"""
Hall overflow probe (2026-11-15, bug 20261109-195209-people-are-coming-in-and-out-of-the-hall)
— deterministic, world-copy, no LLM.

Pins the natural mechanisms that stop an 85-soul castle cycling in and out of a
Great Hall:
  1. Decision paths (`venue_resolver._fort_venue`, `idle_engine._company_room`,
     and `idle_engine._execute`'s `resolve` / `_rearm_parked_word`) count a
     room's present occupants PLUS souls already walking there (`goto` targeting
     it) against its capacity (`ROOM_CAP` / `ROLE_CAP`) and do NOT start a walk
     into an already-full room — falling back to another room for the same
     purpose (Kitchen / Buttery / Pantry / Yard) or acting in place.
  2. `tick_engine._castle_pass` seats incumbents ahead of newcomers regardless
     of UUID order, stamps a per-soul in-memory cooldown (`OVERFLOW_COOLDOWN_MIN`)
     on live (`walk=True`) passes when overflow evicts someone (leaving
     `walk=False` settle passes cooldown-free), and never flips any soul in/out
     twice across repeated passes.
  3. Player's-eye priority & exemptions: the lord himself and his company, a
     soul the lord ORDERED or SUMMONED to the hall, and a hall servant serving
     the meal still get in when 20 ordinary diners fill the hall, while `goto`
     orders remain cap-governed when `ROOM_CAP = 1` (order_probe O3d).
  4. Below-capacity revolving door (Round 2): a soul who is `last_at_the_post`
     (`order_engine._role_headcount_guard`) does NOT start a venue walk
     (`seek_company` / `seek_drink` / `eat`) away from her post; and a castle
     venue arrival (`eat` / `drink` / `company`) stamps `venue_hold` so
     `_castle_pass` leaves her where she arrived until `next_after` lapses.

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe hall_overflow_probe
"""
import datetime
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import errand_engine as ee  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import needs  # noqa: E402
from db import npc_scene  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import sneak_state  # noqa: E402
from db import venue_resolver as vr  # noqa: E402
from db.household_generator import _fort_around, role_key_of  # noqa: E402
from db.roster import fort_roster  # noqa: E402
from db.schedule_model import build_castle_pools  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def q_rows(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob_of(raw):
    if isinstance(raw, str) and raw:
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def now():
    return int(de.now_abs(conn))


def set_clock(minute_of_day):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute_of_day)})


def date_key():
    return de.date_of_abs(now()).isoformat()


def clear_lanes():
    ie._notes.clear()
    ie._barred_cd.clear()
    tick_engine._OVERFLOW_CD.clear()
    with ee._LOCK:
        ee._errands.clear()


pid = q_rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
             "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]

# ---------------------------------------------------------------------------
# Stage: find a Fortification with a Great Hall and connected keep rooms.
# ---------------------------------------------------------------------------
home_fort = _fort_around(conn, pid)
fort = struct = HALL = HALL_NAME = None
keep_rooms = []

cand_forts = [r[0] for r in q_rows(
    "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
    "RETURN f.id ORDER BY f.id")]
cand_forts.sort(key=lambda fid: (fid != home_fort, fid))

for fid in cand_forts:
    by_role, _ch = build_castle_pools(conn, fid)
    halls = by_role.get("great_hall") or []
    if not halls:
        continue
    h_id = halls[0]
    s_row = q_rows(
        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
        "WHERE s.type = 'Structure' RETURN s.id, r.name ORDER BY s.id LIMIT 1",
        {"r": h_id})
    if not s_row:
        continue
    s_id, h_name = s_row[0][0], s_row[0][1] or "Great Hall"
    rms = [r[0] for r in q_rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id",
        {"s": s_id})]
    adj = [r for r in rms if r != h_id
           and ie._first_step(conn, r, h_id) is not None]
    if adj:
        fort, struct, HALL, HALL_NAME = fid, s_id, h_id, h_name
        keep_rooms = rms
        break

check("substrate: fort with a reachable Great Hall found",
      bool(fort and HALL and keep_rooms), f"{fort} {HALL}")
if not fort or not HALL:
    sys.exit(1)

# Silence scheduled drama beats in this fort so random story staging cannot
# move probe subjects mid-assertion.
de.ensure_seeded(conn, fort)
conn.execute(
    "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_beat' "
    "AND e.state = 'scheduled' SET e.state = 'stale'",
    {"f": fort})
de.bump_pin_epoch()

room_names = {r: (nm or "") for r, nm in q_rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) "
    "WHERE s.type = 'Structure' AND r.type = 'Room' "
    "RETURN r.id, r.name ORDER BY r.id", {"f": fort})}

# Pick a starting room that can walk to HALL and is NOT itself a food/drink/hall
# room by name (so eat/drink/company genuinely look elsewhere).
_venue_words = set(vr.EAT_ROOM_WORDS) | set(vr.DRINK_ROOM_WORDS) | set(vr.COMPANY_ROOM_WORDS)
START_ROOM = next(
    (r for r in keep_rooms
     if r != HALL
     and ie._first_step(conn, r, HALL) is not None
     and not any(w in room_names.get(r, "").lower() for w in _venue_words)),
    next(r for r in keep_rooms
         if r != HALL and ie._first_step(conn, r, HALL) is not None))
QUIET_ROOMS = [r for r in keep_rooms if r != HALL]

# Ensure enough grown non-exempt residents (and at least one Hall Servant)
# exist on any world, even a small keep.
CAP = tick_engine.fort_room_cap(conn, HALL, fort_id=fort)
roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
need_extra = max(0, (CAP + 10) - len(roster))
for i in range(need_extra):
    cid_new = f"probe_hall_res_{i:02d}"
    bed_r = QUIET_ROOMS[i % len(QUIET_ROOMS)]
    probe_fixtures.create_full(conn, "Character", {
        "id": cid_new,
        "name": f"Probe Resident {i}",
        "roles": ["Resident", "Household", "Courtier"],
        "gender": "Female" if i % 2 else "Male",
        "dob": datetime.date(1038, 5, 1),
        "is_dead": False,
        "is_placeholder": False,
    })
    conn.execute(
        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
        "CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid_new, "s": struct})
    conn.execute(
        "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
        "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": cid_new, "b": bed_r})

# Ensure a Hall Servant on shift today (not on a half-day outing or story hold)
# exists in the fort for exemption testing.
from db import dungeon, outings  # noqa: E402
_story_held = set(de.live_overrides(conn, fort) or {}) | set(
    dungeon.room_overrides(conn, fort) or {})
try:
    _gone_out, _off_out = outings.now_sets(conn, fort)
except Exception:
    _gone_out, _off_out = set(), set()
_unavail = _story_held | _gone_out | _off_out

roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
hall_servants = [r["id"] for r in roster
                 if role_key_of(r["roles"] or []) == "hall_servant"
                 and r["id"] not in _unavail]
if not hall_servants:
    srv_cid = "probe_hall_servant_01"
    probe_fixtures.create_full(conn, "Character", {
        "id": srv_cid,
        "name": "Probe Hall Servant",
        "roles": ["Resident", "Household", "Hall Servant"],
        "gender": "Female",
        "dob": datetime.date(1042, 3, 10),
        "is_dead": False,
        "is_placeholder": False,
    })
    conn.execute(
        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
        "CREATE (c)-[:LOCATED_IN]->(s)", {"c": srv_cid, "s": struct})
    conn.execute(
        "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
        "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": srv_cid, "b": QUIET_ROOMS[0]})
    roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
    hall_servants = [srv_cid]

all_hall_servants = {r["id"] for r in roster
                     if role_key_of(r["roles"] or []) == "hall_servant"}

# Non-servant grown residents (not story-held or out on half-day) for diner pools.
today = de.date_of_abs(now())
diners = []
for r in roster:
    c = r["id"]
    if c in all_hall_servants or c in _unavail:
        continue
    dob_row = q_rows("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": c})
    dob = dob_row[0][0] if dob_row else None
    if dob and hasattr(dob, "year") and (today.year - dob.year) < 16:
        continue
    diners.append(r)

if len(diners) < CAP + 6:
    for j in range((CAP + 6) - len(diners)):
        cid_new = f"probe_hall_diner_{j:02d}"
        bed_r = QUIET_ROOMS[j % len(QUIET_ROOMS)]
        probe_fixtures.create_full(conn, "Character", {
            "id": cid_new,
            "name": f"Probe Diner {j}",
            "roles": ["Resident", "Household", "Courtier"],
            "gender": "Female" if j % 2 else "Male",
            "dob": datetime.date(1038, 5, 1),
            "is_dead": False,
            "is_placeholder": False,
        })
        conn.execute(
            "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
            "CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid_new, "s": struct})
        conn.execute(
            "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
            "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": cid_new, "b": bed_r})
    roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
    diners = [r for r in roster
              if r["id"] not in all_hall_servants and r["id"] not in _unavail
              and not (lambda d: d and hasattr(d, "year") and (today.year - d.year) < 16)(
                  (q_rows("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": r["id"]}) or [[None]])[0][0])]

check("substrate: enough non-servant diners for a full Great Hall + extras",
      len(diners) >= CAP + 6, f"have {len(diners)}, cap={CAP}")
if len(diners) < CAP + 6:
    sys.exit(1)

idle_roster = [{"cid": r["id"], "name": r["name"], "roles": r["roles"]}
               for r in roster]


# _snapshot_context reads the drama roster's full member (traits, ...); the
# thin idle roster is enough for _advance_gotos only (orchestrator fix,
# 2026-11-15: the builder passed thin dicts and the probe crashed on 'traits').
def _full_roster():
    return de._load_roster(conn, fort) or []


def _mem(cid, name):
    m = next((x for x in _full_roster() if x.get("cid") == cid), None)
    return m or {"cid": cid, "name": name, "traits": [], "roles": []}


def clear_all_orders():
    for r in roster:
        oe.clear(conn, r["id"])


# ===========================================================================
# 1. Decision paths do NOT start a walk into a full Great Hall
#    (present occupants + armed gotos targeting it >= capacity).
# ===========================================================================
print("\n1. Decision paths refuse to start a walk into a full Great Hall")
clear_lanes()
clear_all_orders()
set_clock(11 * 60)
move_engine._write_both(pid, QUIET_ROOMS[0])

# Park everyone in quiet rooms first, then put (CAP - 2) occupants in HALL and
# arm 2 walkers in START_ROOM with gotos targeting HALL -> total = CAP.
for idx, r in enumerate(roster):
    LOCS[r["id"]] = QUIET_ROOMS[idx % len(QUIET_ROOMS)]

seated_18 = [r["id"] for r in diners[:CAP - 2]]
walkers_2 = [diners[CAP - 2], diners[CAP - 1]]
extra_diner = diners[CAP]

for c in seated_18:
    LOCS[c] = HALL
for w in walkers_2:
    LOCS[w["id"]] = START_ROOM
    res_w = ie._begin_goto(conn, fort, w["id"], w["name"], HALL, HALL_NAME,
                           LOCS, now())
    ie._notes[w["id"]]["goto"]["purpose"] = "eat"
    assert res_w == "goto:begin", f"walker setup failed: {res_w}"

LOCS[extra_diner["id"]] = START_ROOM
dcid = extra_diner["id"]
dname = extra_diner["name"]

check("1a 18 occupants + 2 inbound walkers marks the Great Hall full for the 21st diner",
      tick_engine.room_is_full_for(conn, fort, dcid, HALL, LOCS, now()))

eat_dest = vr.venue_for(conn, dcid, "eat", fort,
                        {"locations": LOCS, "now_min": now()})
check("1b venue_for('eat') does not send the extra diner into the full Great Hall",
      eat_dest != HALL, f"got {eat_dest}")

drink_dest = vr.venue_for(conn, dcid, "drink", fort,
                          {"locations": LOCS, "now_min": now()})
check("1c venue_for('drink') does not send the extra diner into the full Great Hall",
      drink_dest != HALL, f"got {drink_dest}")

co_dest = ie._company_room(conn, fort, dcid, LOCS, now())
check("1d _company_room skips the full Great Hall even when it is the busiest room",
      co_dest is None or co_dest[0] != HALL, f"got {co_dest}")

# Full _execute turns: eat, seek_company, and eat + resolve naming Great Hall.
ie._notes.pop(dcid, None)
ctx_eat = ie._snapshot_context(conn, fort, _mem(dcid, dname),
                               _full_roster(), LOCS, pid, now())
app_eat = ie._execute(
    conn, fort, ctx_eat,
    {"intent": "eat", "target": None, "doing": f"{dname} looks for food.",
     "opening": None, "note_to_self": None, "why": "hungry"},
    LOCS, pid, [])
check("1e _execute('eat') never arms a goto to the full Great Hall",
      ie.goto_dest_of(dcid) != HALL and LOCS.get(dcid) != HALL,
      f"applied={app_eat} goto={ie._notes.get(dcid)}")

ie._notes.pop(dcid, None)
LOCS[dcid] = START_ROOM
ctx_co = ie._snapshot_context(conn, fort, _mem(dcid, dname),
                              _full_roster(), LOCS, pid, now())
app_co = ie._execute(
    conn, fort, ctx_co,
    {"intent": "seek_company", "target": None,
     "doing": f"{dname} looks for company.",
     "opening": None, "note_to_self": None, "why": "lonely"},
    LOCS, pid, [])
check("1f _execute('seek_company') never arms a goto to the full Great Hall",
      ie.goto_dest_of(dcid) != HALL and LOCS.get(dcid) != HALL,
      f"applied={app_co} goto={ie._notes.get(dcid)}")

ie._notes.pop(dcid, None)
oe.clear(conn, dcid)
LOCS[dcid] = START_ROOM
ctx_res = ie._snapshot_context(conn, fort, _mem(dcid, dname),
                               _full_roster(), LOCS, pid, now())
app_res = ie._execute(
    conn, fort, ctx_res,
    {"intent": "eat", "target": None,
     "doing": f"{dname} means to dine in the hall.",
     "opening": None, "note_to_self": None, "why": "hungry",
     "resolve": {"place": HALL_NAME, "here": False, "room_id": HALL,
                 "minutes": 45, "because": "to dine"}},
    LOCS, pid, [])
check("1g resolve naming the full Great Hall is withheld and does not hijack fallback walk",
      ie.goto_dest_of(dcid) != HALL
      and oe.self_order(conn, dcid, now()) is None
      and LOCS.get(dcid) != HALL,
      f"applied={app_res} goto={ie._notes.get(dcid)} order={oe.self_order(conn, dcid, now())}")


# ===========================================================================
# 2. _castle_pass: incumbents keep their seats, overflow evictions cool down,
#    and no soul flips in/out twice across repeated passes.
# ===========================================================================
print("\n2. _castle_pass: incumbents first, eviction cooldown, no cycling")
clear_lanes()
clear_all_orders()
set_clock(11 * 60)
move_engine._write_both(pid, QUIET_ROOMS[0])

# Sort diners by cid; put the LAST `CAP` (highest UUIDs) inside HALL as
# incumbents, and give all CAP + 4 a self-authored (`by == cid`) goto record
# targeting HALL so all CAP + 4 want HALL while staying cap-governed.
sorted_diners = sorted(diners, key=lambda r: r["id"])
newcomers_low_id = [r["id"] for r in sorted_diners[:4]]
incumbents_high_id = [r["id"] for r in sorted_diners[4:4 + CAP]]

for idx, r in enumerate(roster):
    LOCS[r["id"]] = QUIET_ROOMS[idx % len(QUIET_ROOMS)]
# Keep hall servants busy in parley for 2a so pure incumbent vs newcomer order
# on `CAP` slots is isolated cleanly.
parley_hold = set(all_hall_servants)

oe.ensure_schema(conn)
t0 = now()
blob_orders = {}
for c in newcomers_low_id + incumbents_high_id:
    blob_orders[c] = {
        "kind": "goto", "room": HALL, "room_name": HALL_NAME,
        "since": t0, "until": t0 + 180, "by": c, "dwell": 180,
        "arrived_min": t0 if c in incumbents_high_id else None,
        "not_before": None, "origin": "decided", "why": "dining",
        "day_key": date_key(), "spent_today": 30,
    }
oe._save(conn, blob_orders)

for c in incumbents_high_id:
    LOCS[c] = HALL
for c in newcomers_low_id:
    LOCS[c] = START_ROOM

rng = random.Random(7)
tick_engine._castle_pass(fort, 11, date_key(), LOCS, parley_hold, [], rng)

kept = [c for c in incumbents_high_id if LOCS.get(c) == HALL]
bumped_in = [c for c in newcomers_low_id if LOCS.get(c) == HALL]
check("2a all incumbents in the Great Hall keep their places over lower-UUID newcomers",
      len(kept) == CAP and not bumped_in,
      f"kept={len(kept)}/{CAP}, bumped_in={bumped_in}")

# 2b: Settle passes (`walk=False`) do NOT stamp `_OVERFLOW_CD` (preserving
# order_probe O3d -> O4b), while live passes (`walk=True`) with CAP + 4
# non-exempt souls inside HALL evict the 4 excess souls once, stamp cooldown on
# each, and never flip any soul in/out twice.
clear_lanes()
for c in newcomers_low_id + incumbents_high_id:
    LOCS[c] = HALL
tick_engine._castle_pass(fort, 11, date_key(), LOCS, parley_hold, [], rng,
                         walk=False)
check("2b_settle walk=False settle pass never stamps _OVERFLOW_CD",
      not tick_engine._OVERFLOW_CD, f"cd={tick_engine._OVERFLOW_CD}")

clear_lanes()
move_engine._write_both(pid, QUIET_ROOMS[0])
for c in newcomers_low_id + incumbents_high_id:
    LOCS[c] = HALL

def in_hall(c):
    """Seated in HALL, not crossing it: a soul whose walk runs on to another
    room (a butler's rota way to the Buttery through the hall and the Screens
    Passage) passes through in one minute - a thoroughfare, not the in/out
    cycling these checks pin (bugs-1129c: 2g flaked on exactly that walk)."""
    if LOCS.get(c) != HALL:
        return False
    dest = ie.goto_dest_of(c)
    return dest is None or dest == HALL


history = {r["id"]: [in_hall(r["id"])] for r in roster}
for step in range(12):
    set_clock(11 * 60 + step)
    tick_engine._castle_pass(fort, 11, date_key(), LOCS, parley_hold, [], rng,
                             walk=True)
    ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
    for r in roster:
        cid_r = r["id"]
        in_now = in_hall(cid_r)
        if history[cid_r][-1] != in_now:
            history[cid_r].append(in_now)

flips_twice = {c: seq for c, seq in history.items() if len(seq) > 2}
evicted_cids = [c for c in (newcomers_low_id + incumbents_high_id)
                if LOCS.get(c) != HALL]
check("2b live overflow evicts the 4 excess souls and stamps cooldown on each",
      len(evicted_cids) == 4
      and all(tick_engine.overflow_cooled(c, HALL, now()) for c in evicted_cids),
      f"evicted={evicted_cids}")
check("2c no soul flips in/out twice across 12 consecutive live _castle_pass runs",
      not flips_twice, f"flipped={flips_twice}")

# Open 2 seats in HALL while cooldown is still active: evicted souls stay out!
freed = [c for c in (newcomers_low_id + incumbents_high_id)
         if LOCS.get(c) == HALL][:2]
for f_cid in freed:
    oe.clear(conn, f_cid)
    LOCS[f_cid] = START_ROOM
    parley_hold.add(f_cid)

set_clock(11 * 60 + 20)
tick_engine._castle_pass(fort, 11, date_key(), LOCS, parley_hold, [], rng,
                         walk=True)
ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
check("2d evicted souls do not bounce back into the hall when a seat opens mid-cooldown",
      all(LOCS.get(c) != HALL and ie.goto_dest_of(c) != HALL
          for c in evicted_cids),
      f"locs={[LOCS.get(c) for c in evicted_cids]}")
check("2e decision path also respects the eviction cooldown when a seat opens",
      tick_engine.room_is_full_for(conn, fort, evicted_cids[0], HALL, LOCS, now()))

# Advance past OVERFLOW_COOLDOWN_MIN (60m): cooldown lapses cleanly.
set_clock(11 * 60 + 20 + tick_engine.OVERFLOW_COOLDOWN_MIN + 5)
check("2f overflow cooldown expires after OVERFLOW_COOLDOWN_MIN game minutes",
      not tick_engine.overflow_cooled(evicted_cids[0], HALL, now()))

# Also verify live walking passes (`walk=True` with the player on stage): no
# soul enters, leaves, and re-enters HALL across 12 live minutes.
clear_lanes()
clear_all_orders()
set_clock(11 * 60)
move_engine._write_both(pid, HALL)
for idx, r in enumerate(roster):
    LOCS[r["id"]] = QUIET_ROOMS[idx % len(QUIET_ROOMS)]
for c in incumbents_high_id:
    LOCS[c] = HALL

walk_hist = {r["id"]: [in_hall(r["id"])] for r in roster}
for step in range(12):
    set_clock(11 * 60 + step)
    tick_engine._castle_pass(fort, 11, date_key(), LOCS, set(), [], rng,
                             walk=True)
    ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
    for r in roster:
        cid_r = r["id"]
        in_now = in_hall(cid_r)
        if walk_hist[cid_r][-1] != in_now:
            walk_hist[cid_r].append(in_now)

walk_flips = {c: seq for c, seq in walk_hist.items() if len(seq) > 2}
check("2g live walk=True passes + _advance_gotos never cycle any soul in/out twice",
      not walk_flips, f"walk_flips={walk_flips}")


# ===========================================================================
# 3. Player's-eye exemptions when the Great Hall is already at capacity:
#    lord + company, lord's ordered/summoned soul, and hall-serving staff.
# ===========================================================================
print("\n3. Player's-eye exemptions admit the lord's people and hall servers")
clear_lanes()
clear_all_orders()
set_clock(11 * 60)
move_engine._write_both(pid, HALL)

for idx, r in enumerate(roster):
    LOCS[r["id"]] = QUIET_ROOMS[idx % len(QUIET_ROOMS)]
for c in seated_18 + [walkers_2[0]["id"], walkers_2[1]["id"]]:
    LOCS[c] = HALL

ordered_soul = diners[CAP + 1]["id"]
summoned_soul = diners[CAP + 2]["id"]
companion_soul = diners[CAP + 3]["id"]
# Pick the servant AT THIS CLOCK: outings.now_sets depends on the hour, so a
# servant free at fixture time may be out on a half-day by 11:00 (holloway-b56ab6
# sent the first one out, and _is_hall_server rightly refuses an outing soul).
try:
    _gone_3, _off_3 = outings.now_sets(conn, fort)
except Exception:
    _gone_3, _off_3 = set(), set()
_free_3 = [c for c in hall_servants + sorted(all_hall_servants)
           if c not in _story_held and c not in _gone_3 and c not in _off_3]
servant_soul = _free_3[0] if _free_3 else hall_servants[0]

# 3a: Ordered to the Great Hall by the lord (even with a prior eviction cooldown).
LOCS[ordered_soul] = START_ROOM
tick_engine.note_overflow_eviction(ordered_soul, HALL, now())
oe.give_order(conn, ordered_soul, "goto", HALL, HALL_NAME, 60, now(),
              by_cid=pid)
check("3a lord's ordered soul is not refused for capacity (clears cooldown too)",
      not tick_engine.room_is_full_for(conn, fort, ordered_soul, HALL, LOCS, now()))
tick_engine._castle_pass(fort, 11, date_key(), LOCS, set(), [], rng)
check("3b _castle_pass admits the lord's ordered soul into the full Great Hall",
      LOCS.get(ordered_soul) == HALL, f"got {LOCS.get(ordered_soul)}")
oe.clear(conn, ordered_soul)

# 3b: Summoned by the lord via a live fetch errand while the lord stands in HALL.
LOCS[summoned_soul] = START_ROOM
with ee._LOCK:
    ee._errands["probe_fetch_1"] = {
        "id": "probe_fetch_1", "kind": "fetch", "stage": "summon",
        "principal": pid, "principal_room": HALL,
        "actor": diners[CAP + 4]["id"], "target": summoned_soul,
        "outcome": None,
    }
check("3c lord's summoned soul (live fetch errand) is never refused for capacity",
      not tick_engine.room_is_full_for(conn, fort, summoned_soul, HALL, LOCS, now()))
with ee._LOCK:
    ee._errands.clear()

# 3c: Lord himself and his following company are never blocked or evicted.
LOCS[companion_soul] = HALL
ie._notes.setdefault(companion_soul, {})["follow"] = {
    "t_cid": pid, "t_name": "the lord", "is_player": True,
    "seeker_name": "companion", "reason": None, "on_lost": "seek",
    "stalls": 0, "started_min": now(), "last_step_min": now(),
    "last_step_tick": 0, "started_tick": 0, "abreast": False,
    "max_min": 10 ** 6,
}
check("3d the lord and his company are exempt from hall capacity",
      not tick_engine.room_is_full_for(conn, fort, pid, HALL, LOCS, now())
      and not tick_engine.room_is_full_for(conn, fort, companion_soul, HALL, LOCS, now()))
tick_engine._castle_pass(fort, 11, date_key(), LOCS, set(), [], rng)
check("3e _castle_pass never evicts the lord or his company from a full hall",
      LOCS.get(pid) == HALL and LOCS.get(companion_soul) == HALL,
      f"pid={LOCS.get(pid)} comp={LOCS.get(companion_soul)}")
ie._notes.pop(companion_soul, None)

# 3d: Hall servant serving the meal still goes in when the hall is full.
LOCS[servant_soul] = START_ROOM
check("3f a hall servant on shift is not refused by room_is_full_for",
      not tick_engine.room_is_full_for(conn, fort, servant_soul, HALL, LOCS, now()))
tick_engine._castle_pass(fort, 11, date_key(), LOCS, set(), [], rng)
check("3g _castle_pass posts the hall servant into the Great Hall despite capacity",
      LOCS.get(servant_soul) == HALL, f"got {LOCS.get(servant_soul)}")

# 3e: Argon's ROOM_CAP = 1 check (order_probe O3d parity): when ROOM_CAP = 1
# and the lord already occupies HALL, a goto order IS still diverted by the cap.
_cap_saved, _role_saved = tick_engine.ROOM_CAP, dict(tick_engine.ROLE_CAP)
LOCS[pid] = HALL
LOCS[ordered_soul] = START_ROOM
oe.give_order(conn, ordered_soul, "goto", HALL, HALL_NAME, 60, now())
tick_engine.ROOM_CAP = 1
tick_engine.ROLE_CAP.clear()
try:
    tick_engine._castle_pass(fort, 11, date_key(), LOCS, set(), [], rng)
finally:
    tick_engine.ROOM_CAP = _cap_saved
    tick_engine.ROLE_CAP.update(_role_saved)
# Reversed by the orchestrator 11-15: O3d is an AVOID order (the overflow never
# lands in a room she was ordered OUT of), not a goto. A goto order from another
# hand outranks capacity (diff review: a soul the lord summoned into his study,
# cap 2, was evicted each minute), and the lord never counts against the cap.
check("3h a goto order outranks the cap (ROOM_CAP = 1): she stands where ordered",
      LOCS.get(ordered_soul) == HALL, f"got {LOCS.get(ordered_soul)}")
oe.clear(conn, ordered_soul)


# ===========================================================================
# 4. Round 2 revolving door (below capacity):
#    - a last-at-post soul choosing seek_company / eat / seek_drink stays put;
#    - a castle venue arrival stamps venue_hold and is not dragged back by
#      _castle_pass until next_after lapses.
# ===========================================================================
print("\n4. Round 2: last_at_the_post stays put; castle venue_hold holds arrivals")
clear_lanes()
clear_all_orders()
set_clock(14 * 60)   # 14:00: afternoon shift, non-meal hour

# 4a/4b: Find or mint a sole @bed office holder ("Antiquarian", shift 9..17 ->
# post is START_ROOM != HALL) so order_engine._role_headcount_guard is True.
roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
_role_counts = {}
for _r in roster:
    _rk = role_key_of(_r["roles"] or [])
    if _rk:
        _role_counts[_rk] = _role_counts.get(_rk, 0) + 1

sole_cid = "probe_sole_antiquarian_01"
sole_name = "Probe Antiquarian"
if _role_counts.get("antiquarian", 0) == 0:
    probe_fixtures.create_full(conn, "Character", {
        "id": sole_cid,
        "name": sole_name,
        "roles": ["Resident", "Household", "Antiquarian"],
        "gender": "Male",
        "dob": datetime.date(1034, 4, 12),
        "is_dead": False,
        "is_placeholder": False,
    })
    conn.execute(
        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
        "CREATE (c)-[:LOCATED_IN]->(s)", {"c": sole_cid, "s": struct})
    conn.execute(
        "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
        "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": sole_cid, "b": START_ROOM})
else:
    # Demote any extra antiquarians on the world copy to Courtier so exactly 1
    # Antiquarian remains, and point her bed at START_ROOM.
    _ants = [r for r in roster if role_key_of(r["roles"] or []) == "antiquarian"]
    sole_cid, sole_name = _ants[0]["id"], _ants[0]["name"]
    for _extra_a in _ants[1:]:
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.roles = ['Resident', 'Household', 'Courtier']",
            {"c": _extra_a["id"]})
    conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->() DELETE s",
                 {"c": sole_cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
        "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": sole_cid, "b": START_ROOM})
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d, "
                 "c.is_placeholder = false",
                 {"c": sole_cid, "d": datetime.date(1034, 4, 12)})

# Also mint TWO Astrologers (shift 9..17 -> @bed == START_ROOM != HALL) so each
# has a peer (`_role_headcount_guard == False`) while `_castle_pass` at 14:00
# still schedules them to START_ROOM.
for _ai in (1, 2):
    _acid = f"probe_astro_venue_{_ai:02d}"
    probe_fixtures.create_full(conn, "Character", {
        "id": _acid,
        "name": f"Probe Astrologer {_ai}",
        "roles": ["Resident", "Household", "Astrologer"],
        "gender": "Female" if _ai == 1 else "Male",
        "dob": datetime.date(1036, 7, 1),
        "is_dead": False,
        "is_placeholder": False,
    })
    conn.execute(
        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
        "CREATE (c)-[:LOCATED_IN]->(s)", {"c": _acid, "s": struct})
    conn.execute(
        "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
        "CREATE (c)-[:SLEEPS_AT]->(b)", {"c": _acid, "b": START_ROOM})

roster = fort_roster(conn, fort, with_beds=True, exclude_player=True)
idle_roster = [{"cid": r["id"], "name": r["name"], "roles": r["roles"]}
               for r in roster]

# Place only 6 awake diners in HALL (well below CAP = 20, matching the reported
# session's present=9..11) and keep START_ROOM clear of others so HALL is the
# busiest room for seek_company.
_other_quiet = [r for r in QUIET_ROOMS if r != START_ROOM] or [START_ROOM]
move_engine._write_both(pid, _other_quiet[0])
for idx, r in enumerate(roster):
    LOCS[r["id"]] = _other_quiet[idx % len(_other_quiet)]
for d_m in diners[:6]:
    LOCS[d_m["id"]] = HALL
LOCS[sole_cid] = START_ROOM

check("4a_guard sole antiquarian on shift triggers _role_headcount_guard",
      oe._role_headcount_guard(conn, sole_cid, now()))

# Seed comfortable live energy and a known stress baseline so a brood penalty
# would visibly move stress if charged (M1 vitals 2026-12-07: ease bar retired).
needs.set_level(conn, sole_cid, now(), energy=80)
conn.execute(
    "MATCH (c:Character {id: $c}) SET c.needs_live = true, c.stress = 10",
    {"c": sole_cid})

ctx_sole = ie._snapshot_context(conn, fort, _mem(sole_cid, sole_name),
                                _full_roster(), LOCS, pid, now())
app_sole_co = ie._execute(
    conn, fort, ctx_sole,
    {"intent": "seek_company", "target": None,
     "doing": f"{sole_name} goes to the {HALL_NAME} for company.",
     "opening": None, "note_to_self": None, "why": "lonely",
     "resolve": {"place": HALL_NAME, "here": False, "room_id": HALL,
                 "minutes": 45, "because": "company"}},
    LOCS, pid, [])
check("4a last-at-post soul choosing seek_company does not walk away from post",
      ie.goto_dest_of(sole_cid) is None
      and LOCS.get(sole_cid) == START_ROOM
      and oe.self_order(conn, sole_cid, now()) is None,
      f"applied={app_sole_co} goto={ie._notes.get(sole_cid)}")

sole_stress_after = int(q_rows(
    "MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)",
    {"c": sole_cid})[0][0])
sole_energy_after = (needs.read(conn, sole_cid, now()) or {}).get("energy")
check("4a_quiet alone at post seek_company idles quietly with no brood stress penalty",
      app_sole_co == "brood"
      and sole_stress_after == 10
      and sole_energy_after == 80,
      f"applied={app_sole_co} stress={sole_stress_after} energy={sole_energy_after}")

# With an awake companion standing at her post while a busier room exists
# elsewhere, a last-at-post soul choosing seek_company talks in place!
ie._notes.pop(sole_cid, None)
npc_scene.close_for_exit("probe")
LOCS["probe_astro_venue_01"] = START_ROOM
try:
    ctx_sole_talk = ie._snapshot_context(
        conn, fort, _mem(sole_cid, sole_name),
        _full_roster(), LOCS, pid, now())
    app_sole_talk = ie._execute(
        conn, fort, ctx_sole_talk,
        {"intent": "seek_company", "target": None,
         "doing": f"{sole_name} goes to the {HALL_NAME} for company.",
         "opening": None, "note_to_self": None, "why": "lonely"},
        LOCS, pid, [])
    check("4a_talk last-at-post soul with awake company at post talks in place",
          app_sole_talk in ("talk:scene", "talk:meet")
          and ie.goto_dest_of(sole_cid) is None
          and LOCS.get(sole_cid) == START_ROOM,
          f"applied={app_sole_talk} goto={ie._notes.get(sole_cid)}")
finally:
    npc_scene.close_for_exit("probe")
    LOCS["probe_astro_venue_01"] = _other_quiet[0]

ie._notes.pop(sole_cid, None)
eat_v_sole = vr.venue_for(conn, sole_cid, "eat", fort,
                          {"locations": LOCS, "now_min": now()})
if eat_v_sole and eat_v_sole != START_ROOM:
    ctx_sole_eat = ie._snapshot_context(
        conn, fort, _mem(sole_cid, sole_name),
        _full_roster(), LOCS, pid, now())
    app_sole_eat = ie._execute(
        conn, fort, ctx_sole_eat,
        {"intent": "eat", "target": None,
         "doing": f"{sole_name} goes to eat.",
         "opening": None, "note_to_self": None, "why": "hungry"},
        LOCS, pid, [])
    check("4b last-at-post soul choosing eat eats in place without arming a walk",
          app_sole_eat == "eat:30m"
          and ie.goto_dest_of(sole_cid) is None
          and LOCS.get(sole_cid) == START_ROOM,
          f"applied={app_sole_eat} goto={ie._notes.get(sole_cid)}")

# 4c-4f: Non-sole resident ("probe_astro_venue_01") walks to HALL for company
# (and to the food room for eat), stamps venue_hold on arrival, is NOT dragged
# out by _castle_pass while held, and returns once next_after lapses.
astro_cid = "probe_astro_venue_01"
astro_name = "Probe Astrologer 1"
clear_lanes()
clear_all_orders()
set_clock(14 * 60)
for idx, r in enumerate(roster):
    LOCS[r["id"]] = _other_quiet[idx % len(_other_quiet)]
for d_m in diners[:6]:
    LOCS[d_m["id"]] = HALL

check("4c_baseline unheld astrologer in HALL is pulled back to post by _castle_pass",
      not oe._role_headcount_guard(conn, astro_cid, now()))
LOCS[astro_cid] = HALL
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng)
check("4c_pull without venue_hold _castle_pass returns astrologer to START_ROOM",
      LOCS.get(astro_cid) == START_ROOM, f"got {LOCS.get(astro_cid)}")

# Now walk astro_cid to HALL via seek_company and step _advance_gotos to arrival.
clear_lanes()
set_clock(14 * 60)
for d_m in diners[:6]:
    LOCS[d_m["id"]] = HALL
LOCS[astro_cid] = START_ROOM
ctx_astro = ie._snapshot_context(
    conn, fort, _mem(astro_cid, astro_name),
    _full_roster(), LOCS, pid, now())
app_ac = ie._execute(
    conn, fort, ctx_astro,
    {"intent": "seek_company", "target": None,
     "doing": f"{astro_name} goes to the {HALL_NAME} to find company.",
     "opening": None, "note_to_self": None, "why": "lonely"},
    LOCS, pid, [])
# The company room is the busiest fort room (_company_room), not always the
# hall: on some world copies it is the Courtyard (orchestrator fix 2026-11-15).
CO_ROOM = ie.goto_dest_of(astro_cid)
check("4c peer-backed astrologer starts seek_company:walk to the company room",
      app_ac == "seek_company:walk" and CO_ROOM not in (None, START_ROOM),
      f"applied={app_ac} goto={ie._notes.get(astro_cid)}")

for step in range(1, 20):
    set_clock(14 * 60 + step)
    ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
    if LOCS.get(astro_cid) == CO_ROOM and ie.goto_dest_of(astro_cid) is None:
        break

check("4d castle company arrival stamps venue_hold on the company room",
      LOCS.get(astro_cid) == CO_ROOM
      and (ie._notes.get(astro_cid) or {}).get("venue_hold") == {"room": CO_ROOM}
      and astro_cid in ie.venue_held(LOCS, now()),
      f"loc={LOCS.get(astro_cid)} note={ie._notes.get(astro_cid)}")

# Next _castle_pass (both settle and live walk=True) while held leaves her in HALL!
arr_min = now() % 1440
set_clock(arr_min + 2)
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng)
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng, walk=True)
check("4e _castle_pass leaves the venue-held soul in the company room while hold is live",
      LOCS.get(astro_cid) == CO_ROOM and ie.goto_dest_of(astro_cid) is None,
      f"loc={LOCS.get(astro_cid)} goto={ie.goto_dest_of(astro_cid)}")

# Once next_after passes, venue_held drops the hold and _castle_pass reclaims her.
hold_until = int((ie._notes.get(astro_cid) or {}).get("next_after") or 0)
after_mod = (hold_until % 1440) + 1
set_clock(after_mod)
tick_engine._castle_pass(fort, after_mod // 60, date_key(), LOCS, set(), [], rng)
check("4f once venue_hold expires _castle_pass returns her to her post",
      "venue_hold" not in (ie._notes.get(astro_cid) or {})
      and LOCS.get(astro_cid) == START_ROOM,
      f"loc={LOCS.get(astro_cid)} note={ie._notes.get(astro_cid)}")

# Also verify castle `eat` arrival stamps venue_hold and holds against _castle_pass.
clear_lanes()
set_clock(14 * 60)
LOCS[astro_cid] = START_ROOM
eat_v_astro = vr.venue_for(conn, astro_cid, "eat", fort,
                           {"locations": LOCS, "now_min": now()})
if eat_v_astro and eat_v_astro != START_ROOM:
    ctx_ae = ie._snapshot_context(
        conn, fort, _mem(astro_cid, astro_name),
        _full_roster(), LOCS, pid, now())
    app_ae = ie._execute(
        conn, fort, ctx_ae,
        {"intent": "eat", "target": None,
         "doing": f"{astro_name} goes to eat.",
         "opening": None, "note_to_self": None, "why": "hungry"},
        LOCS, pid, [])
    for step in range(1, 20):
        set_clock(14 * 60 + step)
        ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
        if LOCS.get(astro_cid) == eat_v_astro and ie.goto_dest_of(astro_cid) is None:
            break
    set_clock((now() % 1440) + 5)
    tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng)
    check("4g castle eat arrival stamps venue_hold and holds against _castle_pass",
          app_ae == "eat:walk"
          and LOCS.get(astro_cid) == eat_v_astro
          and astro_cid in ie.venue_held(LOCS, now()),
          f"app={app_ae} loc={LOCS.get(astro_cid)} want={eat_v_astro}")

# 4h-4i (Round 3): An earlier self_order (by == her own cid) for another room
# does NOT outrank or cut short a castle venue_hold; only an order from ANOTHER
# hand (by != cid) does.
clear_lanes()
clear_all_orders()
set_clock(14 * 60)
for idx, r in enumerate(roster):
    LOCS[r["id"]] = _other_quiet[idx % len(_other_quiet)]
for d_m in diners[:6]:
    LOCS[d_m["id"]] = HALL
LOCS[astro_cid] = START_ROOM

rec_self = oe.set_self_order(
    conn, astro_cid, START_ROOM, room_names.get(START_ROOM, "Chamber"),
    120, now(), why="study", origin="decided")
ctx_as = ie._snapshot_context(
    conn, fort, _mem(astro_cid, astro_name),
    _full_roster(), LOCS, pid, now())
app_as = ie._execute(
    conn, fort, ctx_as,
    {"intent": "seek_company", "target": None,
     "doing": f"{astro_name} goes to find company.",
     "opening": None, "note_to_self": None, "why": "lonely"},
    LOCS, pid, [])
CO_ROOM_SELF = ie.goto_dest_of(astro_cid)
for step in range(1, 20):
    set_clock(14 * 60 + step)
    ie._advance_gotos(conn, fort, LOCS, idle_roster, pid, [], now())
    if LOCS.get(astro_cid) == CO_ROOM_SELF and ie.goto_dest_of(astro_cid) is None:
        break

set_clock((now() % 1440) + 2)
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng)
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng, walk=True)
check("4h castle venue_hold does NOT yield to the soul's own earlier self_order",
      isinstance(rec_self, dict)
      and oe.self_order(conn, astro_cid, now()) is not None
      and LOCS.get(astro_cid) == CO_ROOM_SELF
      and ie.goto_dest_of(astro_cid) is None
      and astro_cid in ie.venue_held(LOCS, now()),
      f"self={rec_self} loc={LOCS.get(astro_cid)} note={ie._notes.get(astro_cid)}")

# Her own resolve named START_ROOM too; give_order keeps the SAME word's
# earlier record (and its by) rather than shorten it, so clear hers first or
# the lord's word reads as her own (orchestrator fix 2026-11-15).
oe.clear(conn, astro_cid)
oe.give_order(conn, astro_cid, "goto", START_ROOM,
              room_names.get(START_ROOM, "Chamber"), 60, now(), by_cid=pid)
tick_engine._castle_pass(fort, 14, date_key(), LOCS, set(), [], rng)
check("4i castle venue_hold DOES yield to a goto order from another hand (by != cid)",
      LOCS.get(astro_cid) == START_ROOM
      and "venue_hold" not in (ie._notes.get(astro_cid) or {}),
      f"loc={LOCS.get(astro_cid)} note={ie._notes.get(astro_cid)}")

clear_lanes()
clear_all_orders()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
