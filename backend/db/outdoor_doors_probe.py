"""Outdoor door crossings probe (on-foot P3.2, S4.7).

Checks:
  D1  A steward stepped by `idle_engine.threshold_step` from a keep's indoor
      hall onto the castle grounds has `came_from == keep` on the next `/life`.
  D2  A townswoman sent home through `idle_engine._town_hop` disappears from
      `/life`'s `people` and appears in `departures` with her house Structure.
  D3  TTL lapses: once more than `thresholds.TTL_MIN` game minutes pass,
      neither `came_from` nor `departures` carries the stale crossing.
  D4  A muster soul keeps the standing muster's stamp ahead of any later
      threshold crossing (`travel_api.muster_came_from`), while non-muster
      crossings union in.
  D5  `/life` is read-only for thresholds (R1): calling `world_settlement_life`
      twice writes nothing to `thresholds` and returns the same `departures`.
  D6  `move_engine.place_npc` and `move_engine._party_cross` record crossings
      through the one `_room_changed` -> `_room_change_effects` dispatcher.
  D7  Out -> in -> out within TTL pops the opposite direction and leaves only
      `came_from` (never both `came_from` and `went_into` for one soul).
  D8  A fresh `move_engine.seed_street` (including its stale-street sweep and
      daytime plaza wake) records nothing in `thresholds`.
  D9  A booked chair is still released on a move (`pose_book.on_room_change`
      step in `_room_change_effects` unchanged).
  D10 The dispatcher reads the game clock at most once per REAL change only
      (0 on no-op, 0 on indoor-to-indoor, 1 on outdoor crossing without
      `now_min`, 0 when `now_min` is supplied; `arrival=False` still records).
  D11 Live `tick_engine._street_home_sweep` records departures (`went_into`),
      and world switch (`move_engine._forget_street_memos`) clears crossings.

Runs offline on a COPY of any world (no server, no LLM):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe outdoor_doors_probe
"""
import copy
import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine as me  # noqa: E402
import tick_engine as te  # noqa: E402
import travel_api as ta  # noqa: E402
import world_api as wa  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import pose_book as pb  # noqa: E402
from db import probe_fixtures as pf  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import thresholds  # noqa: E402

te.run_day_passes = lambda *_a, **_k: None

conn = main.conn
L = main.character_locations
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock_abs(abs_min):
    d = datetime.date.fromordinal(max(1, int(abs_min) // 1440))
    t = int(abs_min) % 1440
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": d, "t": t})


def snap_thresholds():
    with thresholds._LOCK:
        return (copy.deepcopy(thresholds._CAME_FROM),
                copy.deepcopy(thresholds._WENT_INTO))


# ---- Locate fixtures on ANY world copy -------------------------------------
PID = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 6, 1)
BASE_ABS = de.abs_of(TODAY, 10 * 60)
set_clock_abs(BASE_ABS)

# Pick adult living non-Player NPCs (not shadows/contacts, not confined, not infants).
_adult_cutoff = datetime.date(max(1, TODAY.year - 20), 1, 1)
try:
    from db import dungeon as _dng
    _confined = lambda c: _dng.confined(c, conn)
except Exception:
    _confined = lambda _c: False
NPCS = [
    cid for cid, roles, dob in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.roles, c.dob ORDER BY c.id")
    if not ({"Shadow", "Contact"} & set(roles or []))
    and (dob is None or dob <= _adult_cutoff)
    and not _confined(cid)
][:6]
check("substrate: enough adult NPCs found", len(NPCS) >= 4, f"found={len(NPCS)}")
_probe_walker = NPCS[0] if NPCS else PID

# Find a Fortification with a materialised Keep (Structure) having an indoor
# Room that threshold_step can walk out onto the fort grounds.
FORT = KEEP = HALL = OTHER_ROOM = None
_hidden = wa._hidden_ids()
for (fid,) in rows(
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
        "RETURN f.id ORDER BY f.id"):
    if wa._is_hidden_node(fid, _hidden):
        continue
    for (sid,) in rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
            {"f": fid}):
        thrs = ie.threshold_rooms(conn, sid)
        if not thrs:
            continue
        if not any(fid in ie._threshold_outs(conn, t) for t in thrs):
            continue
        indoor = [
            r for (r,) in rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                {"s": sid})
            if me.grounds_of(r) is None
        ]
        # Prefer a room from which threshold_step actually moves toward fid
        walkable = [r for r in indoor if ie.threshold_step(conn, _probe_walker, r, fid, L, now_min=BASE_ABS)]
        if walkable:
            FORT, KEEP, HALL = fid, sid, walkable[0]
            OTHER_ROOM = next((r for r in indoor if r != HALL), None)
            break
    if FORT:
        break

check("substrate: fort, keep, and walkable indoor hall found",
      bool(FORT and KEEP and HALL), f"fort={FORT} keep={KEEP} hall={HALL}")

# Find a Settlement with at least one non-Market indoor Structure.
TOWN = HOUSE = None
for (tid,) in rows(
        "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
        "RETURN s.id ORDER BY s.id"):
    if wa._is_hidden_node(tid, _hidden):
        continue
    structs = rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id, b.name ORDER BY b.id",
        {"s": tid})
    for bid, bname in structs:
        if "market" in str(bname or "").lower():
            continue
        # Ensure it isn't an open-air plaza structure
        ent = me.entrance_room_of(bid)
        if ent and me.grounds_of(ent) is not None:
            continue
        TOWN, HOUSE = tid, bid
        break
    if TOWN:
        break

check("substrate: settlement and indoor house found",
      bool(TOWN and HOUSE), f"town={TOWN} house={HOUSE}")

if not (FORT and KEEP and HALL and TOWN and HOUSE and len(NPCS) >= 4):
    print("FAIL: missing world substrate")
    sys.exit(1)

STEWARD, TOWN_WOMAN, NPC_A, NPC_B = NPCS[0], NPCS[1], NPCS[2], NPCS[3]

# Keep our probe cast out of parley / sneaking
main.active_parley_members.clear()
try:
    from db import sneak_state as _ss
    for _c in (STEWARD, TOWN_WOMAN, NPC_A, NPC_B):
        if _ss.is_sneaking(conn, _c):
            _ss.set_sneaking(conn, _c, False)
except Exception:
    pass


# ---- D1: Steward stepped by threshold_step from keep hall -> fort grounds --
thresholds.clear()
# Clear stray non-player souls off FORT grounds so STEWARD cannot be cut by cap
for _c in [c for c, loc in list(L.items()) if c != PID and me.on_grounds(loc, FORT)]:
    L.pop(_c, None)

L[STEWARD] = HALL
trail = [HALL]
for _ in range(10):
    cur = L.get(STEWARD)
    if me.on_grounds(cur, FORT):
        break
    nxt = ie.threshold_step(conn, STEWARD, cur, FORT, L, now_min=BASE_ABS)
    if not nxt or nxt == cur:
        break
    ie._set_room(conn, L, STEWARD, nxt, now_min=BASE_ABS)
    trail.append(nxt)

check("D1a steward reached castle grounds via threshold_step",
      me.on_grounds(L.get(STEWARD), FORT), f"trail={trail}")
life_fort = wa.world_settlement_life(FORT, consume=False)
stew_row = next((p for p in life_fort["people"] if p["id"] == STEWARD), None)
check("D1b /life(fort) gives steward came_from == keep",
      stew_row is not None and stew_row.get("came_from") == KEEP,
      f"row={stew_row and stew_row.get('came_from')} keep={KEEP} cf={thresholds.came_from(FORT, BASE_ABS)}")


# ---- D2: Townswoman sent home through _town_hop -> departures --------------
thresholds.clear()
L[TOWN_WOMAN] = TOWN
hop = ie._town_hop(conn, TOWN, TOWN_WOMAN, TOWN, HOUSE, L)
check("D2a _town_hop returns step into house", bool(hop) and hop != TOWN, f"hop={hop}")
if hop:
    ie._set_room(conn, L, TOWN_WOMAN, hop, now_min=BASE_ABS)
life_town = wa.world_settlement_life(TOWN, consume=False)
drawn_ids = {p["id"] for p in life_town["people"]}
check("D2b townswoman is no longer drawn in /life(town) people",
      TOWN_WOMAN not in drawn_ids)
check("D2c /life(town) departures names her house",
      life_town.get("departures", {}).get(TOWN_WOMAN) == HOUSE,
      f"departures={life_town.get('departures')}")


# ---- D5: /life twice writes nothing (R1 read-only) -------------------------
# Re-seed a came_from on FORT and keep TOWN_WOMAN's went_into on TOWN
thresholds.note_crossing(STEWARD, HALL, FORT, BASE_ABS)
before_snap = snap_thresholds()
life_t1 = wa.world_settlement_life(TOWN, consume=False)
after_t1 = snap_thresholds()
life_t2 = wa.world_settlement_life(TOWN, consume=False)
after_t2 = snap_thresholds()
life_f1 = wa.world_settlement_life(FORT, consume=False)
after_f1 = snap_thresholds()
check("D5a /life twice writes nothing to thresholds (town & fort)",
      before_snap == after_t1 == after_t2 == after_f1,
      f"before={before_snap} after_t2={after_t2} after_f1={after_f1}")
check("D5b /life twice returns identical departures",
      life_t1.get("departures") == life_t2.get("departures")
      and life_t1.get("departures", {}).get(TOWN_WOMAN) == HOUSE)


# ---- D3: TTL lapses --------------------------------------------------------
LATE_ABS = BASE_ABS + thresholds.TTL_MIN + 2
set_clock_abs(LATE_ABS)
check("D3a thresholds.came_from lapses after TTL",
      STEWARD not in thresholds.came_from(FORT, LATE_ABS))
check("D3b thresholds.went_into lapses after TTL",
      TOWN_WOMAN not in thresholds.went_into(TOWN, LATE_ABS))
life_town_late = wa.world_settlement_life(TOWN, consume=False)
life_fort_late = wa.world_settlement_life(FORT, consume=False)
stew_late = next((p for p in life_fort_late["people"] if p["id"] == STEWARD), None)
check("D3c /life drops lapsed departures and came_from",
      TOWN_WOMAN not in life_town_late.get("departures", {})
      and (stew_late is None or stew_late.get("came_from") is None),
      f"dep={life_town_late.get('departures')} stew_cf={stew_late and stew_late.get('came_from')}")

set_clock_abs(BASE_ABS)


# ---- D4: Muster soul keeps the muster stamp --------------------------------
thresholds.clear()
# Find or mint a second Structure under FORT so we can prove muster wins over thresholds
_fort_structs = [
    r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
        {"f": FORT})
    if r[0] != KEEP
]
ALT_STRUCT = _fort_structs[0] if _fort_structs else "probe_p32_alt_struct"
if not _fort_structs:
    pf.create_full(conn, "LocationNode", {
        "id": ALT_STRUCT, "name": "Probe Barracks", "type": "Structure", "blob": "{}"})
    conn.execute(
        "MATCH (f:LocationNode {id: $f}), (s:LocationNode {id: $s}) "
        "CREATE (f)-[:CONTAINS]->(s)", {"f": FORT, "s": ALT_STRUCT})

# Record crossings: NPC_A from ALT_STRUCT, NPC_B from KEEP
thresholds.note_crossing(NPC_A, ALT_STRUCT, FORT, BASE_ABS)
thresholds.note_crossing(NPC_B, KEEP, FORT, BASE_ABS)
# Standing muster stamps NPC_A as coming from KEEP (earlier than the crossing)
ta._muster_mem_trip["id"] = "probe_p32_muster"
ta._muster_came_from.clear()
ta._muster_came_from[NPC_A] = KEEP
ta._save_pending({
    "trip_id": "probe_p32_muster",
    "muster": {"node": FORT, "name": "the grounds", "kind": "grounds"},
    "row": {"char_id": PID, "to": TOWN, "party": {"companions": [NPC_A], "guards": []}},
    "depart_at": BASE_ABS, "created_at": BASE_ABS,
    "reminded": True, "gold_cost": 0, "eta_days": 1, "secret": False,
})
try:
    mcf = ta.muster_came_from(FORT, now_min=BASE_ABS)
    check("D4a muster soul keeps muster stamp over later crossing",
          mcf.get(NPC_A) == KEEP, f"got={mcf.get(NPC_A)} want={KEEP}")
    check("D4b non-muster crossing unions into muster_came_from(place)",
          mcf.get(NPC_B) == KEEP, f"got={mcf.get(NPC_B)} want={KEEP}")
finally:
    ta._save_pending(None)
    ta._muster_came_from.clear()
    ta._muster_mem_trip["id"] = None


# ---- D6: place_npc and _party_cross recorded through _room_changed ---------
thresholds.clear()
L[NPC_A] = HALL
me.place_npc(NPC_A, FORT)
check("D6a move_engine.place_npc records outdoor crossing via _room_changed",
      thresholds.came_from(FORT, BASE_ABS).get(NPC_A) == KEEP,
      f"cf={thresholds.came_from(FORT, BASE_ABS)}")

thresholds.clear()
L[PID] = HALL
L[NPC_B] = HALL
_orig_resolver = me._party_resolve
try:
    me._party_resolve = lambda *_a, **_k: {"carried": [NPC_B]}
    me._party_cross(PID, HALL, FORT)
finally:
    me._party_resolve = _orig_resolver
_cf_pc = thresholds.came_from(FORT, BASE_ABS)
check("D6b move_engine._party_cross records carried NPC crossing",
      _cf_pc.get(NPC_B) == KEEP, f"cf={_cf_pc}")
check("D6c move_engine._party_cross records player crossing",
      _cf_pc.get(PID) == KEEP, f"cf={_cf_pc}")


# ---- D7: out -> in -> out within TTL leaves came_from only -----------------
thresholds.clear()
thresholds.note_crossing(NPC_A, HOUSE, TOWN, BASE_ABS)
check("D7a out records came_from only",
      thresholds.came_from(TOWN, BASE_ABS).get(NPC_A) == HOUSE
      and NPC_A not in thresholds.went_into(TOWN, BASE_ABS))
thresholds.note_crossing(NPC_A, TOWN, HOUSE, BASE_ABS + 1)
check("D7b in pops came_from and records went_into",
      NPC_A not in thresholds.came_from(TOWN, BASE_ABS + 1)
      and thresholds.went_into(TOWN, BASE_ABS + 1).get(NPC_A) == HOUSE)
thresholds.note_crossing(NPC_A, HOUSE, TOWN, BASE_ABS + 2)
check("D7c out -> in -> out leaves came_from only (never both)",
      thresholds.came_from(TOWN, BASE_ABS + 2).get(NPC_A) == HOUSE
      and NPC_A not in thresholds.went_into(TOWN, BASE_ABS + 2))


# ---- D8: a fresh seed_street records nothing -------------------------------
thresholds.clear()
sc.SEED_MEMO.clear()
# Put TOWN_WOMAN on TOWN anchored at HOUSE at night so seed_street's internal
# stale-street sweep also executes, and confirm nothing is recorded.
conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
             {"c": TOWN_WOMAN})
conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
             "CREATE (c)-[:LOCATED_IN]->(s)", {"c": TOWN_WOMAN, "s": HOUSE})
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false",
             {"c": TOWN_WOMAN, "r": ["Craftsman"]})
L[TOWN_WOMAN] = TOWN
set_clock_abs(de.abs_of(TODAY, 23 * 60))
me.seed_street(TOWN)
check("D8a fresh seed_street at night (with stale sweep) records nothing",
      thresholds.came_from(TOWN) == {} and thresholds.went_into(TOWN) == {},
      f"cf={thresholds.came_from(TOWN)} wi={thresholds.went_into(TOWN)}")
# And daytime seed_street (including daytime Market plaza wake) records nothing
thresholds.clear()
sc.SEED_MEMO.clear()
set_clock_abs(BASE_ABS)
me.seed_street(TOWN)
check("D8b fresh seed_street by day records nothing",
      thresholds.came_from(TOWN, BASE_ABS) == {}
      and thresholds.went_into(TOWN, BASE_ABS) == {},
      f"cf={thresholds.came_from(TOWN, BASE_ABS)} wi={thresholds.went_into(TOWN, BASE_ABS)}")


# ---- D9: booked chair is still released on a move (pose_book unchanged) ----
thresholds.clear()
L[NPC_A] = HALL
res_claim = pb.claim(conn, NPC_A, HALL, {"id": "probe_chair_p32", "name": "Chair"},
                     "sit", BASE_ABS)
check("D9a chair booked in hall",
      bool(res_claim.get("ok")) and (pb._load(conn).get(NPC_A) or {}).get("room") == HALL,
      f"claim={res_claim}")
ie._set_room(conn, L, NPC_A, FORT, now_min=BASE_ABS)
check("D9b moving out releases booked chair AND records crossing",
      pb._load(conn).get(NPC_A) is None
      and thresholds.came_from(FORT, BASE_ABS).get(NPC_A) == KEEP,
      f"book={pb._load(conn).get(NPC_A)} cf={thresholds.came_from(FORT, BASE_ABS)}")


# ---- D10: dispatcher reads clock at most once per REAL change only ---------
thresholds.clear()
# Warm node cache so classification itself is pure dict
thresholds.is_crossing(HALL, FORT)
if OTHER_ROOM:
    thresholds.is_crossing(HALL, OTHER_ROOM)
clock_calls = [0]
_orig_now_abs = de.now_abs


def _counted_now_abs(c):
    clock_calls[0] += 1
    return _orig_now_abs(c)


de.now_abs = _counted_now_abs
try:
    # No-op (same room): 0 clock reads
    L[NPC_A] = HALL
    clock_calls[0] = 0
    ie._set_room(conn, L, NPC_A, HALL)
    check("D10a no-op move reads clock 0 times", clock_calls[0] == 0,
          f"calls={clock_calls[0]}")

    # Indoor-to-indoor move (no crossing, no hold/bare): 0 clock reads
    if OTHER_ROOM:
        clock_calls[0] = 0
        ie._set_room(conn, L, NPC_A, OTHER_ROOM, arrival=False)
        check("D10b indoor-to-indoor move reads clock 0 times", clock_calls[0] == 0,
              f"calls={clock_calls[0]}")
        L[NPC_A] = HALL

    # Real outdoor crossing without now_min: exactly 1 clock read
    clock_calls[0] = 0
    ie._set_room(conn, L, NPC_A, FORT, arrival=True)
    check("D10c real outdoor crossing without now_min reads clock once",
          clock_calls[0] == 1 and thresholds.came_from(FORT, BASE_ABS).get(NPC_A) == KEEP,
          f"calls={clock_calls[0]} cf={thresholds.came_from(FORT, BASE_ABS)}")

    # Real outdoor crossing WITH now_min: 0 clock reads, and arrival=False still records
    clock_calls[0] = 0
    ie._set_room(conn, L, NPC_A, HALL, arrival=False, now_min=BASE_ABS)
    check("D10d crossing with now_min reads clock 0 times and arrival=False records",
          clock_calls[0] == 0 and thresholds.went_into(FORT, BASE_ABS).get(NPC_A) == KEEP,
          f"calls={clock_calls[0]} wi={thresholds.went_into(FORT, BASE_ABS)}")
finally:
    de.now_abs = _orig_now_abs


# ---- D11: live _street_home_sweep records departures; world switch clears --
thresholds.clear()
NIGHT_ABS = de.abs_of(TODAY, 23 * 60)
set_clock_abs(NIGHT_ABS)
L[TOWN_WOMAN] = TOWN
te._street_home_sweep(TOWN, L, set(), NIGHT_ABS, force=True)
check("D11a live _street_home_sweep moves townswoman home and records went_into",
      L.get(TOWN_WOMAN) == HOUSE
      and thresholds.went_into(TOWN, NIGHT_ABS).get(TOWN_WOMAN) == HOUSE,
      f"loc={L.get(TOWN_WOMAN)} wi={thresholds.went_into(TOWN, NIGHT_ABS)}")

me._forget_street_memos()
check("D11b world switch (_forget_street_memos) clears thresholds",
      thresholds.came_from(FORT, NIGHT_ABS) == {}
      and thresholds.went_into(TOWN, NIGHT_ABS) == {})

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(0 if not FAILED else 1)
