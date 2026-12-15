"""
Arm-of-the-law probe - the hue for NPC quarries, the seizure walk, sanctuary
on the old clock (Crimes & Punishment C8).

THE LAWS THIS PINS
------------------------------------------------------------------------------
  H  THE HUE FOR NPC QUARRIES   crime_actions.raise_hue is actor-agnostic;
     crime_actions.on_pump (called from idle_engine._pump beside the errand
     and door engines) answers it once per pulse:
       * a guard in the quarry's room SEIZES on the existing keyed roll;
       * a guard two rooms off WALKS (no teleport: his room is unchanged the
         pulse he is sent, a goto and a short order are armed) and seizes when
         he is within reach.
  E  THE ESCORT   a COMMONER seized inside the live bubble is walked to the
     gaol on his own feet - no LOCATED_IN re-parent, no jump in the live map
     (a goto is armed). Off-screen (no live map) the County Gaol re-parent
     stays: the kept placement.
  P  PLEDGES   a NOBLE - the player included - is RELEASED ON HIS PLEDGES
     (mainprise): the case is bound over, he is never put in a cell, never
     given a pre-trial term, never re-parented. main.py's narration says so.
  S  SANCTUARY   the hue halts at the church door and starts a forty-day
     clock on the soul; an NPC still wanted when it runs out ABJURES the
     realm (case settled 'abjured', banished to another county, NOT
     outlawed); the player is told and the cry rises again - and when it
     takes him he is bound over on his pledges.
  N  NO NULL STRINGS   nothing here may leave a STRING column NULL.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe arm_of_law_probe
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import crime_actions as ca          # noqa: E402
from db import door_locks as dl             # noqa: E402
from db import drama_engine as de           # noqa: E402
from db import idle_engine as ie            # noqa: E402
from db import justice_engine as je         # noqa: E402
from db import justice_model as jm          # noqa: E402
from db import noble_travel                 # noqa: E402
from db import order_engine as oe           # noqa: E402
from db import sneak_state                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
NOW = de.now_abs(conn)
D0 = NOW // 1440

# ===========================================================================
# static: the wiring
# ===========================================================================
check("W1 idle_engine._pump calls the arm of the law",
      "on_pump" in inspect.getsource(ie._pump)
      and "crime_actions" in inspect.getsource(ie._pump))
_main_src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
                 encoding="utf-8").read()
check("W2 the player's seizure narration says he is bound over on his "
      "pledges (not 'held')",
      "on your pledges" in _main_src
      and "held to answer before the shire" not in _main_src)
check("W3 SANCTUARY_DAYS is forty", ca.SANCTUARY_DAYS == 40)
check("W4 the daily sanctuary pass is wired into the day passes",
      "sanctuary_pass" in open(os.path.join(
          os.path.dirname(__file__), "..", "tick_engine.py"),
          encoding="utf-8").read())

# ===========================================================================
# the stage
# ===========================================================================
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
STAGE = ie.stage_structure(conn, main.character_locations)
check("stage: the player stands in a building", bool(STAGE), str(STAGE))

keep_rooms = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": STAGE})]
THR = set(ie.threshold_rooms(conn, STAGE))
CELLS = ca._cell_rooms(conn, fort_id)
print(f"stage: fort {fort_id}, structure {STAGE}, {len(keep_rooms)} rooms, "
      f"{len(THR)} thresholds, cells {CELLS}")

# HARNESS: a keep may have NO lock-up of its own (a round hall-and-tower keep
# is built without a gaol: arch_hall_tower waives it). Its prisoners then go
# to the county's County Gaol, a building elsewhere in the county, and E2/E4/
# E4b/H3b below are exactly that walk. A world whose county has no such
# building gets one minted on the copy (a building of the county renamed, as
# E6b does); it is renamed back before E6, which asks about a county WITHOUT.
import datetime as _dt  # noqa: E402
from db import generate_on_demand as _god  # noqa: E402
from db import placeholder_generator as _pg  # noqa: E402

oe.ensure_schema(conn)

_county_structs = rows(
    "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
    "(county)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(g:LocationNode) "
    "WHERE g.type = 'Structure' AND s.id <> $fid "
    "RETURN g.id ORDER BY g.id LIMIT 1", {"fid": fort_id})
if not _county_structs:
    _town_rows = rows(
        "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
        "(county)-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1", {"fid": fort_id})
    if _town_rows:
        _god.ensure_settlement_layout(conn, _town_rows[0][0])

COUNTY_GAOL = None
if not CELLS:
    _cg = rows(
        "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
        "(county)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(g:LocationNode) "
        "WHERE g.type = 'Structure' AND s.id <> $fid "
        "RETURN g.id, g.name ORDER BY g.id", {"fid": fort_id})
    if _cg:
        COUNTY_GAOL = (_cg[0][0], _cg[0][1] or "")
        conn.execute("MATCH (g:LocationNode {id: $g}) "
                     "SET g.name = 'County Gaol'", {"g": COUNTY_GAOL[0]})

# -- cast: commoners (no blood, no title) and the watch ----------------------
def _load_commoner_cast():
    _crows = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_noble, false) = false AND c.name IS NOT NULL "
        "RETURN c.id, c.name ORDER BY c.id LIMIT 200")
    _titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id")}
    return [(r[0], r[1]) for r in _crows if r[0] not in _titled]


cast = _load_commoner_cast()
if len(cast) < 12:
    # An unplayed world leaves commoners as placeholders until hailed; mint the
    # probe's own non-placeholder commoners on this world copy (Kuzu law 10).
    for _idx in range(12 - len(cast)):
        _cid = f"ch_arm_probe_{_idx:02d}"
        _nm = f"Wat Commoner {_idx + 1}"
        _gn = "Male" if _idx % 2 == 0 else "Female"
        if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _cid}):
            _pg.insert_placeholder_char(
                conn, _cid, _nm, _dt.date(1036, 4, 10), _gn,
                is_noble=False, roles=["Resident"],
            )
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.is_placeholder = false, c.home_id = $h, c.justice_of = ''",
            {"id": _cid, "h": STAGE},
        )
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": _cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": _cid, "l": STAGE},
        )
    cast = _load_commoner_cast()

assert len(cast) >= 12, "the world needs a dozen commoners"
(Q1, _n), (Q2, _n), (Q3, _n), (Q4, _n), (G1, _n), (G2, _n), (G3, _n), \
    (G4, _n), (RAISER, _n), (QN, _n) = cast[:10]
COMMONERS = (Q1, Q2, Q3, Q4)
GUARDS = (G1, G2, G3, G4)
for c in COMMONERS + GUARDS + (RAISER, QN):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0, "
                 "c.sanctuary_since_day = 0, c.outlawed = false", {"id": c})
for g in GUARDS:
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = "
                 "['Resident', 'Household', 'Guard']", {"id": g})
check("stage: the guards read as the watch (role_key)",
      all(m["role_key"] in ca.HUE_GUARD_KEYS for m in
          sneak_state.roster_for_rooms(conn, {g: "x" for g in GUARDS},
                                       {"x"})))

# -- the patches (npc_crime_probe's) -------------------------------------------
ie._is_asleep = lambda m, hour, day_key: False
ie._parley_members = lambda: set()
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}


def member(cid, role_key=None):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})[0]
    return {"cid": cid, "name": r[0], "role_key": role_key, "rank": "low",
            "gender": "", "traits": set(), "is_placeholder": False,
            "age": 30, "roles": []}


def anchor_of(cid):
    r = rows("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
             "RETURN l.id ORDER BY l.id", {"id": cid})
    return [x[0] for x in r]


def gaoled(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.gaoled_until_day, 0)", {"id": cid})[0][0])


def seat(cid, node):
    """Anchor a soul (the roster anchor the graph keeps)."""
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node})


def roll_ok(q, t):
    return ca.h01(f"hue|{q}|{t // 15}") < 0.7


def good_bucket(q, after):
    """The first 15-minute bucket start at or after `after` whose keyed
    seizure roll for this quarry passes (the player's roll, the NPC's)."""
    t = (after // 15) * 15 + 15
    while not roll_ok(q, t):
        t += 15
    return t


def mint(ev, accused, fort=fort_id, minute=0):
    return je.mint_case(conn, ev, "theft", court="hall", accused_id=accused,
                        fort_id=fort or "", minted_minute=minute,
                        state="accused")


def step_world(locs, roster, t):
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort_id, locs, roster, pid, [], t)


# -- a door-clean triple: R0 -- R1 -- R2 (R2 two rooms off, no shortcut) --------
def doors_open(guard, rooms, t):
    return all(ie._door_allows(conn, guard, r, t, {}) for r in rooms)


triple = None
for r0 in keep_rooms:
    if r0 in THR or r0 in {c[0] for c in CELLS}:
        continue
    d = ie._room_dists(conn, r0)
    n1 = [r for r, k in d.items() if k == 1 and r in keep_rooms]
    n2 = [r for r, k in d.items() if k == 2 and r in keep_rooms]
    for r1 in n1:
        for r2 in n2:
            if r2 in sneak_state._adjacent_rooms(conn, r1) \
                    and r2 not in sneak_state._adjacent_rooms(conn, r0) \
                    and doors_open(G2, (r1, r0), NOW):
                triple = (r0, r1, r2)
                break
        if triple:
            break
    if triple:
        break
check("stage: a three-room corridor with open doors", triple is not None)
R0, R1, R2 = triple if triple else (keep_rooms[0],) * 3
ROSTER = [member(g, "guard") for g in GUARDS] + \
    [member(c) for c in COMMONERS + (RAISER,)]
NAME = {m["cid"]: m["name"] for m in ROSTER}

# ===========================================================================
# H1 - a guard in the room seizes; E - the commoner is ESCORTED
# ===========================================================================
for c in (Q1, G1):
    seat(c, STAGE)
anchor_q1 = anchor_of(Q1)
T1 = good_bucket(Q1, NOW)
mint("ev_arm_1", Q1, minute=T1)
ca.raise_hue(conn, Q1, fort_id, "ev_arm_1", RAISER, T1)
check("H0 the hue is raised against an NPC (actor-agnostic)",
      ca.hue_on(Q1, T1 + 1) is not None)
L = {pid: R0, Q1: R0, G1: R0}
EVS = []
ca.on_pump(conn, fort_id, L, ROSTER, pid, EVS, T1)
c1 = je.case_of(conn, "case_ev_arm_1")
check("H1 a guard in the room seizes the NPC quarry: the cry ends",
      ca.hue_on(Q1, T1 + 1) is None and c1["state"] == "accused"
      and c1["court"] == "hall", str(c1))
check("H1b ...the player in the room is shown a line of it",
      any(NAME[G1].split()[0] in ln or "cells" in ln for ln in EVS), str(EVS))
check("E1 a commoner is held for the moot: the durable pre-trial term",
      gaoled(Q1) == T1 // 1440 + jm.GAOL_PRETRIAL_MAX_D, str(gaoled(Q1)))
goto = (ie._notes.get(Q1) or {}).get("goto")
check("E2 INSIDE the bubble he is ESCORTED: a walk order exists, he is "
      "still where he stood, the graph anchor is not re-parented",
      bool(goto) and L.get(Q1) == R0 and anchor_of(Q1) == anchor_q1,
      f"{goto} {L.get(Q1)} {anchor_of(Q1)}")
walk_path = [L.get(Q1)]
for i in range(1, 40):
    step_world(L, ROSTER, T1 + i)
    walk_path.append(L.get(Q1))
    if not ie._notes.get(Q1, {}).get("goto"):
        break
hops_ok = all(
    b is None or a is None or a == b
    or b in sneak_state._adjacent_rooms(conn, a)
    for a, b in zip(walk_path, walk_path[1:]))
check("E3 the walk is room by room - no jump in the live map", hops_ok,
      str(walk_path))
ended = (L.get(Q1) in {c[0] for c in CELLS}) if CELLS else (Q1 not in L)
check("E4 ...and it ends at the cell (or, for a gaol in another building, "
      "at the threshold, off the live map)", ended, str(walk_path[-3:]))
if not CELLS:
    check("E4b ...and he is anchored in the County Gaol on arrival",
          any("Gaol" in (r[0] or "") for r in rows(
              "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
              "(l:LocationNode) RETURN l.name", {"id": Q1})))
cell_hold = oe.active_order(conn, Q1, T1 + 5)
check("E5 an order holds him in the cell (the castle pass will not march "
      "him back to his rota)",
      (not CELLS) or (cell_hold and cell_hold.get("room") ==
                      CELLS[0][0]), str(cell_hold))
oe.clear(conn, Q1)
ie._notes.pop(Q1, None)

# ===========================================================================
# H2 - a guard two rooms off WALKS, then seizes
# ===========================================================================
for c in (Q2, G2):
    seat(c, STAGE)
anchor_g2 = anchor_of(G2)
T2 = good_bucket(Q2, T1 + 200)
mint("ev_arm_2", Q2, minute=T2)
ca.raise_hue(conn, Q2, fort_id, "ev_arm_2", RAISER, T2)
L2 = {pid: R0, Q2: R0, G2: R2}
EV2 = []
ca.on_pump(conn, fort_id, L2, ROSTER, pid, EV2, T2)
g2goto = (ie._notes.get(G2) or {}).get("goto")
check("H2 a guard two rooms off is SENT: a goto toward the quarry's room "
      "is armed, a short order holds him there, and he has NOT been "
      "teleported",
      bool(g2goto) and g2goto.get("dest") == R0 and L2[G2] == R2
      and ca.hue_on(Q2, T2 + 1) is not None
      and (oe.active_order(conn, G2, T2 + 1) or {}).get("room") == R0,
      f"{g2goto} {L2}")
check("H2b ...the cry is still running (no seizure yet)",
      je.case_of(conn, "case_ev_arm_2")["state"] == "accused"
      and gaoled(Q2) == 0)
moved = False
for i in range(1, 8):
    step_world(L2, ROSTER, T2 + i)
    ca.on_pump(conn, fort_id, L2, ROSTER, pid, EV2, T2 + i)
    if L2[G2] != R2:
        moved = True
    if ca.hue_on(Q2, T2 + i + 1) is None:
        break
check("H3 the guard WALKED a room to the quarry's side, and then seized "
      "(he is within reach next door)",
      moved and ca.hue_on(Q2, T2 + 9) is None and gaoled(Q2) > 0
      and L2[G2] in (R1, R0), f"{L2} {gaoled(Q2)}")
check("H3b ...and the escort began (a walk order for the prisoner)",
      bool((ie._notes.get(Q2) or {}).get("goto")) or Q2 not in L2,
      str(ie._notes.get(Q2)))
oe.clear(conn, Q2)
oe.clear(conn, G2)
ie._notes.pop(Q2, None)
ie._notes.pop(G2, None)
ca._chasers.clear()

# ===========================================================================
# E - off-screen: the re-parent stays (kept placement)
# ===========================================================================
if COUNTY_GAOL:        # the county WITHOUT one, as E6 asks (see the stage)
    conn.execute("MATCH (g:LocationNode {id: $g}) SET g.name = $n",
                 {"g": COUNTY_GAOL[0], "n": COUNTY_GAOL[1]})
seat(Q3, STAGE)
T3 = good_bucket(Q3, T2 + 200)
mint("ev_arm_3", Q3, minute=T3)
ca.raise_hue(conn, Q3, fort_id, "ev_arm_3", RAISER, T3)
res3 = ca.seize(conn, Q3, fort_id, "ev_arm_3", T3, [])
check("E6 no County Gaol in the county and no live map: nothing to walk "
      "and nothing to re-parent to - the term alone holds him",
      anchor_of(Q3) == [STAGE] and res3["escorted"] is False
      and res3["county_gaol"] is False, f"{anchor_of(Q3)} {res3}")
check("E7 ...and the term is the same durable one",
      gaoled(Q3) == T3 // 1440 + jm.GAOL_PRETRIAL_MAX_D)
# A county that DID build a County Gaol (a building of the county's named for
# it): the OFF-SCREEN seizure re-parents him there - the kept placement, with
# no live map to walk him on.
pick = rows(
    "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
    "(county)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(g:LocationNode) "
    "WHERE g.type = 'Structure' AND s.id <> $fid RETURN g.id "
    "ORDER BY g.id LIMIT 1", {"fid": fort_id})
check("stage: a building in the county to stand in for its County Gaol",
      bool(pick))
if pick:
    g_g = pick[0][0]
    conn.execute("MATCH (g:LocationNode {id: $g}) SET g.name = 'County Gaol'",
                 {"g": g_g})
    seat(QN, STAGE)
    mint("ev_arm_3b", QN, minute=T3)
    res3b = ca.seize(conn, QN, fort_id, "ev_arm_3b", T3, [])
    check("E6b a county WITH a County Gaol: the off-screen seizure "
          "re-parents him there (kept placement - nobody is watching)",
          anchor_of(QN) == [g_g] and res3b["county_gaol"]
          and res3b["escorted"] is False, f"{anchor_of(QN)} {res3b}")
    seat(QN, STAGE)

# -- a gaol in ANOTHER building (no castle cell): walk to the threshold, leave
# -- the live map there, be anchored in the gaol on arrival ------------------
other_struct = next((r[0] for r in rows(
    "MATCH (s:LocationNode) WHERE s.type = 'Structure' AND s.id <> $s "
    "RETURN s.id ORDER BY s.id LIMIT 1", {"s": STAGE})), None)
check("stage: another building to stand in for a County Gaol",
      other_struct is not None)
if other_struct:
    real_cells = ca._cell_rooms
    ca._cell_rooms = lambda conn_, fort_: []
    try:
        seat(Q1, STAGE)
        conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = "
                     "0", {"id": Q1})
        L8 = {pid: R0, Q1: R0, G1: R0}
        out8 = ca._escort_to_gaol(conn, fort_id, Q1, G1, L8, T3 + 400,
                                  other_struct)
        g8 = (ie._notes.get(Q1) or {}).get("goto") or {}
        check("E8 a gaol in another building: he WALKS to the threshold "
              "(leave_building), the anchor is not moved yet",
              out8["how"] == "walk" and g8.get("purpose") == "leave_building"
              and g8.get("reparent_to") == other_struct and L8[Q1] == R0
              and anchor_of(Q1) == [STAGE], f"{out8} {g8}")
        for i in range(1, 40):
            step_world(L8, ROSTER, T3 + 400 + i)
            if Q1 not in L8:
                break
        check("E9 ...at the threshold he leaves the live map and is "
              "anchored in the gaol (the cross-structure kept placement)",
              Q1 not in L8 and anchor_of(Q1) == [other_struct],
              f"{L8} {anchor_of(Q1)}")
    finally:
        ca._cell_rooms = real_cells
    oe.clear(conn, Q1)
    ie._notes.pop(Q1, None)
    ie._notes.pop(G1, None)
    seat(Q1, STAGE)

# ===========================================================================
# P - the player is bound over on his pledges, never in a cell
# ===========================================================================
anchor_p = anchor_of(pid)
TP = good_bucket(pid, T3 + 200)
je.mint_case(conn, "ev_arm_p", "theft", court="hall", accused_id=pid,
             fort_id=fort_id, minted_minute=TP, state="accused")
ca.raise_hue(conn, pid, fort_id, "ev_arm_p", RAISER, TP)
EVP = []
resp = ca.seize(conn, pid, fort_id, "ev_arm_p", TP, EVP,
                locations={pid: R0, G1: R0})
kp = je.case_of(conn, "case_ev_arm_p")
check("P1 the player run down is BOUND OVER to the shire, on pledges",
      resp.get("pledged") is True and resp.get("court") == "shire"
      and kp["state"] == "bound_over" and kp["court"] == "shire"
      and any("pledges" in ln for ln in EVP), f"{resp} {kp} {EVP}")
check("P2 ...no cell: no pre-trial term, no walk, no re-parent",
      gaoled(pid) == 0 and anchor_of(pid) == anchor_p
      and not (ie._notes.get(pid) or {}).get("goto"), str(anchor_of(pid)))
check("P3 ...and the cry is ended", ca.hue_on(pid, TP + 1) is None)
# a noble NPC the same: pledged, free
seat(QN, STAGE)
conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true, "
             "c.gaoled_until_day = 0", {"id": QN})
TN = good_bucket(QN, TP + 200)
je.mint_case(conn, "ev_arm_n", "theft", court="hall", accused_id=QN,
             fort_id=fort_id, minted_minute=TN, state="accused")
ca.raise_hue(conn, QN, fort_id, "ev_arm_n", RAISER, TN)
resn = ca.seize(conn, QN, fort_id, "ev_arm_n", TN, [],
                locations={QN: R0, G1: R0})
check("P4 a noble NPC is released on his pledges too: bound over, free",
      resn.get("pledged") is True and gaoled(QN) == 0
      and anchor_of(QN) == [STAGE]
      and je.case_of(conn, "case_ev_arm_n")["state"] == "bound_over")
conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = false",
             {"id": QN})

# ===========================================================================
# S - sanctuary
# ===========================================================================
# Non-Christian keeps rename castle chapels (d2f971ae: Castle Masjid, Hof Shrine,
# etc.) while keeping room_role='chapel', and some keeps have no chapel room at all.
# Query by crime_actions.is_sacred; stage a chapel room under STAGE on worlds with none.
sacred = [
    r for r in rows(
        "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")
    if ca.is_sacred(conn, r[0])
]
if not sacred:
    from db import probe_fixtures as _pf_arm
    _ch_id = "loc_arm_probe_chapel"
    if not rows("MATCH (r:LocationNode {id: $id}) RETURN r.id", {"id": _ch_id}):
        _pf_arm.create_full(conn, "LocationNode", {
            "id": _ch_id, "name": "Castle Chapel", "type": "Room",
            "x": 0.0, "y": 0.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0,
            "width": 8.0, "height": 8.0, "z_level": 0,
            "blob": '{"room_role": "chapel"}',
        })
        conn.execute(
            "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
            "CREATE (s)-[:CONTAINS]->(r)", {"s": STAGE, "r": _ch_id})
    sacred = [[_ch_id]]
check("stage: the world has a church room", bool(sacred))
if sacred:
    CH = sacred[0][0]
    check("S0 is_sacred reads the room", ca.is_sacred(conn, CH))
    seat(Q4, STAGE)
    home_county = ca._county_up(conn, STAGE)
    TS = good_bucket(Q4, TN + 200)
    DS = TS // 1440
    # The Word W7b (21d10691): an abjuration is reported only once word of the
    # case has reached the lord - the lord stands in the hall with Q4, so he
    # is told of it here.
    je.mark_lord_told(conn, mint("ev_arm_s", Q4, minute=TS), TS)
    ca.raise_hue(conn, Q4, fort_id, "ev_arm_s", RAISER, TS)
    LS = {pid: CH, Q4: CH, G3: CH}
    EVS2 = []
    ca.on_pump(conn, fort_id, LS, ROSTER, pid, EVS2, TS)
    check("S1 the hue halts at the church door: no seizure, the cry runs on",
          ca.hue_on(Q4, TS + 1) is not None and gaoled(Q4) == 0
          and je.case_of(conn, "case_ev_arm_s")["state"] == "accused")
    check("S2 ...the forty-day clock started on the soul",
          ca.sanctuary_since(conn, Q4) == DS, str(ca.sanctuary_since(conn, Q4)))
    check("S3 ...and no guard WALKS to a man in sanctuary",
          not ca._chasers and not (ie._notes.get(G3) or {}).get("goto"))
    ca.hue_on(Q4, TS + jm.HUE_MINUTES + 5, conn=conn)   # the cry runs out
    k4 = je.case_of(conn, "case_ev_arm_s")
    check("S4 a quarry in sanctuary does not ABSCOND when the cry runs out "
          "(no writ, case stays)",
          not (k4["detail_obj"] or {}).get("absconded")
          and k4["state"] == "accused", str(k4))
    ev_d = []
    ca.sanctuary_pass(conn, DS + ca.SANCTUARY_DAYS - 1, ev_d)
    check("S5 thirty-nine days on: still sheltered",
          ca.sanctuary_since(conn, Q4) == DS and not ev_d)
    before_anchor = anchor_of(Q4)
    ca.sanctuary_pass(conn, DS + ca.SANCTUARY_DAYS, ev_d)
    k4 = je.case_of(conn, "case_ev_arm_s")
    doom = (k4["detail_obj"] or {}).get("doom") or {}
    after_anchor = anchor_of(Q4)
    after_county = ca._county_up(conn, after_anchor[0]) if after_anchor else ""
    check("S6 FORTY DAYS ON the NPC ABJURES: the case is settled 'abjured'",
          k4["state"] == "settled" and doom.get("kind") == "abjured",
          str(k4))
    check("S7 ...banished out of the county (parked in another), home and "
          "bed severed, NOT outlawed",
          len(after_anchor) == 1 and after_county not in ("", home_county)
          and not je.is_outlawed(conn, Q4)
          and not rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                       "(r:LocationNode) RETURN r.id", {"id": Q4})
          and ca.sanctuary_since(conn, Q4) == 0,
          f"{before_anchor} -> {after_anchor} ({home_county} -> "
          f"{after_county})")
    # 2c8764b8 (no omniscient toasts): the abjuration is NOT a banner any more -
    # the court's word (je._court_word) carries it, a bearer's, never an event
    # line. The pass still DOES it (S6/S7); it must raise no notice.
    check("S8 ...and the pass raises no banner (the court's word carries it)",
          not any("abjured" in e for e in ev_d), str(ev_d))
    again = []
    ca.sanctuary_pass(conn, DS + ca.SANCTUARY_DAYS + 1, again)
    check("S9 the pass is idempotent (a finished clock stays finished)",
          not again)

    # the PLAYER in sanctuary: told when the forty days run out, hue resumes
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": pid})
    seat(pid, CH)
    TPS = good_bucket(pid, TS + 300)
    DPS = TPS // 1440
    je.mint_case(conn, "ev_arm_ps", "theft", court="hall", accused_id=pid,
                 fort_id=fort_id, minted_minute=TPS, state="accused")
    ca.raise_hue(conn, pid, fort_id, "ev_arm_ps", RAISER, TPS)
    ev_c = []
    hit = ca.hue_pursuit_check(conn, pid, CH, {pid: CH, G3: CH}, TPS, ev_c)
    check("S10 the player in the church: the cry halts, the clock starts",
          hit is None and ca.sanctuary_since(conn, pid) == DPS
          and any("Sanctuary" in ln for ln in ev_c), str(ev_c))
    ev_p = []
    ca.sanctuary_pass(conn, DPS + ca.SANCTUARY_DAYS, ev_p)
    check("S11 forty days on he is TOLD (narration) and the clock reads run",
          any("forty days" in ln for ln in ev_p)
          and ca.sanctuary_since(conn, pid) == -1, str(ev_p))
    tnow = max((DPS + ca.SANCTUARY_DAYS) * 1440, int(de.now_abs(conn)))
    check("S12 ...the hue is raised again for him",
          ca.hue_on(pid, tnow + 1) is not None)
    seized = None
    for k in range(1, 6):
        t = tnow + k * 15
        if roll_ok(pid, t):
            seized = ca.hue_pursuit_check(conn, pid, CH, {pid: CH, G3: CH},
                                          t, [])
            break
    check("S13 ...and the church no longer halts it: the guard seizes him",
          seized is not None and seized["seized_by"]["cid"] == G3,
          str(seized))
    if seized:
        resps = ca.seize(conn, pid, fort_id, "ev_arm_ps", t, [])
        check("S14 ...and he is bound over on his pledges, as ever",
              resps.get("pledged") is True and gaoled(pid) == 0
              and ca.sanctuary_since(conn, pid) == 0, str(resps))
    seat(pid, STAGE)

# ===========================================================================
# N - no NULL strings
# ===========================================================================
case_cols = ("id", "state", "crime", "accused_id", "accuser_id", "victim_id",
             "fort_id", "county_id", "court", "event_id", "detail")
bad = []
for cid_ in ("case_ev_arm_1", "case_ev_arm_2", "case_ev_arm_3",
             "case_ev_arm_p", "case_ev_arm_n", "case_ev_arm_s",
             "case_ev_arm_ps"):
    r = rows("MATCH (k:CaseNode {id: $id}) RETURN " +
             ", ".join(f"k.{c}" for c in case_cols), {"id": cid_})
    if r and any(v is None for v in r[0]):
        bad.append(cid_)
check("N1 no case this probe touched has a NULL string column", not bad,
      str(bad))
nulls = rows(
    "MATCH (c:Character) WHERE c.id IN $ids AND (c.name IS NULL OR "
    "c.home_id IS NULL OR c.justice_of IS NULL) RETURN c.id",
    {"ids": list(COMMONERS + GUARDS + (RAISER, QN, pid))})
check("N2 no soul it seized, walked or banished has a NULL string column",
      not nulls, str(nulls))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
