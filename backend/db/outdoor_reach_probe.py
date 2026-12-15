"""
Outdoor reach probe (epic on-foot P1.2a) - the keep's reach works out of doors.

The lord on his castle grounds was out of reach of half the keep: a soul who walked up to him
there never opened a talk (the walk-up was consumed by GET /api/room only, indoors), his page and
his errands answered "you are not in a keep", and a soul sent from a keep room out to him was
placed outside in one jump. One consume_entry_event, one location-chain resolver, one threshold
step now. Pinned:

  E1  a walk-up staged for the lord on his castle grounds is NOT delivered while a walk holds the
      travel lock, and never by an internal /life read (consume=False)
  E2  the street's HTTP read (consume=True) delivers it once - kind approach, the seeker's id - and
      a second read delivers nothing; a second walk-up queued at once is kept, not lost
  R1  the one resolver: a keep room and the grounds both answer the fort; strict answers the
      grounds None (the crime / sneak / dressing reading)
  C1  the page's context and an errand's resolve with the lord on the grounds (no no_fort)
  C2  the lord in a town with his page left in the keep: page_away (never called across the map);
      his page beside him there: the context is the town's
  S1  a soul sent from a keep room to the grounds walks out room by room through the gate (a
      leave_building walk, every step to a joined room), never placed outside at once
  P1  a prisoner in a cell stays in: send_to to the grounds is held, the threshold step gives
      nothing, and stepping the lanes leaves him in his cell
  O1  (bug inbox 20261202-220031, "two positions at the same time") the street's read lifts
      nobody under the keep's roof onto the grounds, nor draws them there
  O2  a knight of his last trip who is not with him is not drawn in his company; a tail is
  T1  (a town that draws its castle) send_to from a keep room to the street walks out room by
      room through the keep's door, never placed
  O3  ... and a soul in the castle's yard (a keep room InteriorTier walks) is not drawn in the town

Headless (NO_LLM), on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe outdoor_reach_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi import HTTPException  # noqa: E402

import main            # noqa: E402
import move_engine     # noqa: E402
import world_api       # noqa: E402
from db import drama_engine as de      # noqa: E402
from db import idle_engine as ie       # noqa: E402
from db import location_chain as lc    # noqa: E402
from db import noble_travel            # noqa: E402
from db import sneak_state             # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


conn = main.conn
L = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def struct_of(room):
    r = rows("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
             "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"r": room})
    return r[0][0] if r else None


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
fort = noble_travel._fort_of(pid)
keep_rows = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
from db.household_generator import page_of  # noqa: E402
page = page_of(conn, pid)

main.travel_to_room(main.TravelRequest(room_id=keep_id))
keep_room = L.get(pid)
print(f"[probe] fort {fort} keep {keep_id} lord in {keep_room} page {page}")

# ---- R1: the one resolver -----------------------------------------------------------------------
check("R1 a keep room answers its fort", lc.fort_of_location(conn, keep_room) == fort,
      lc.fort_of_location(conn, keep_room))
check("R1 the grounds answer their own fort", lc.fort_of_location(conn, fort) == fort)
check("R1 strict: the grounds are no room of the fort",
      lc.fort_of_location(conn, fort, strict=True) is None)
check("R1 the keep room's place is the fort", lc.place_of_location(conn, keep_room) == fort)
check("R1 drama_forts of the grounds files under the fort",
      (lc.drama_forts(conn, fort) or [None])[0] == fort, lc.drama_forts(conn, fort))

# R1 (B1): estate Hamlet sits under County with fort_id in blob — resolves to fort
_cty_r = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {id: $f}) "
              "RETURN c.id ORDER BY c.id LIMIT 1", {"f": fort})
_cty_id = _cty_r[0][0] if _cty_r else None
if _cty_id:
    _ham_id = "loc_probe_or_estate_hamlet"
    if not rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": _ham_id}):
        conn.execute(
            "CREATE (:LocationNode {id: $id, name: 'Probe Hamlet', type: 'Hamlet', "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 10.0, "
            "height: 10.0, z_level: 0, polygon: '', footprint: '', blob: $b, "
            "visual_buildings: '', visual_roads: ''})",
            {"id": _ham_id, "b": json.dumps({"fort_id": fort})})
        conn.execute(
            "MATCH (c:LocationNode {id: $c}), (h:LocationNode {id: $h}) "
            "CREATE (c)-[:CONTAINS]->(h)", {"c": _cty_id, "h": _ham_id})
    check("R1 estate Hamlet place_of_location / fort_of_location / grounds_of all resolve to fort",
          lc.place_of_location(conn, _ham_id) == fort
          and lc.fort_of_location(conn, _ham_id) == fort
          and lc.fort_of_location(conn, _ham_id, strict=True) is None
          and lc.with_each_other(conn, fort, _ham_id)
          and fort in lc.drama_forts(conn, _ham_id)
          and move_engine.grounds_of(_ham_id) == fort,
          f"place={lc.place_of_location(conn, _ham_id)} fort={lc.fort_of_location(conn, _ham_id)} "
          f"grounds={move_engine.grounds_of(_ham_id)}")

# ---- out onto the grounds -----------------------------------------------------------------------
main.travel_to_room(main.TravelRequest(room_id=fort))
check("the lord stands on his grounds", L.get(pid) == fort, L.get(pid))

roster = de._load_roster(conn, fort)
cands = [m for m in roster
         if m["cid"] not in (pid, page)
         and not ie._is_infant_cid(conn, m["cid"], de.now_abs(conn), roster)
         and m["cid"] not in main.active_parley_members]
cands.sort(key=lambda m: m["cid"])
SK, SK2 = cands[0], cands[1]
main.active_parley_members.clear()
ie._live_approaches.clear()
ie._notes.clear()


def stage(m):
    evs = []
    L[m["cid"]] = fort
    res = ie._stage_arrival(conn, {"cid": m["cid"], "name": m["name"], "fort_id": fort},
                            {"opening": "", "urgent": True}, L, pid, evs, fort,
                            cordial=True, now_min=de.now_abs(conn))
    return res


r1 = stage(SK)
r2 = stage(SK2)
live = {r["cid"] for r in ie._live_approaches.values()}
check("E0 two walk-ups staged on the grounds", SK["cid"] in live and SK2["cid"] in live,
      f"{r1} {r2} live={live}")

# E1: the travel lock held, then an internal read
with main._TRAVEL_LOCK:
    got = world_api.world_settlement_life_route(fort).get("entry_event")
check("E1 nothing delivered while a walk holds the travel lock", got is None, got)
got = world_api.world_settlement_life(fort).get("entry_event")
check("E1 an internal /life read (consume=False) delivers nothing", got is None, got)
live = {r["cid"] for r in ie._live_approaches.values()}
check("E1 both walk-ups still wait", SK["cid"] in live and SK2["cid"] in live, live)

# E2: the HTTP read delivers one, once
life = world_api.world_settlement_life_route(fort)
ee = life.get("entry_event")
check("E2 the street's HTTP read delivers the walk-up",
      bool(ee) and ee.get("kind") in ("approach", "valet")
      and ee.get("npc_id") in (SK["cid"], SK2["cid"]), ee)
first = (ee or {}).get("npc_id")
other = SK2["cid"] if first == SK["cid"] else SK["cid"]
check("E2 the talk opened on the seeker", first in main.active_parley_members,
      main.active_parley_members)
check("E2 the seeker stands in the street's ring",
      any(p.get("id") == first for p in life.get("people") or []))
again = world_api.world_settlement_life_route(fort).get("entry_event")
check("E2 a second read delivers nothing", again is None, again)
live = {r["cid"] for r in ie._live_approaches.values()}
check("E2 the second walk-up is kept, not lost", other in live, live)
# E2b (C1): leave_welcome=True clears a live town_welcome beat cleanly without AttributeError
import contextlib as _cl_c1  # noqa: E402
import io as _io_c1          # noqa: E402
# Drain E0/E2's leftover scheduled beats BEFORE clearing _live_approaches so the
# town_welcome beat below is the sole scheduled beat on `fort`.
ie.consume_pending_approach(conn, SK["cid"])
ie.consume_pending_approach(conn, SK2["cid"])
conn.execute(
    "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.room_id = $f "
    "AND e.state = 'scheduled' SET e.state = 'stale'", {"f": fort})
main.active_parley_members.clear()
ie._live_approaches.clear()
L[SK["cid"]] = fort
_wflags = {
    "welcome": True,
    "town_welcome": {
        "settlement_id": fort, "offer": "town_hall",
        "offer_label": "Accept the hall's hospitality",
        "spot": None, "facts": {},
    },
}
_wres = ie._stage_arrival(
    conn, {"cid": SK["cid"], "name": SK["name"], "fort_id": fort},
    {"opening": None, "why": "probe welcome", "flags": _wflags, "urgent": True},
    L, pid, [], fort, cordial=True, now_min=de.now_abs(conn))
_wscene = de.scene_in_room(conn, fort, fort, de.now_abs(conn), viewer_cid=pid)
check("E2b substrate: staged beat is recognized by _welcome_beat",
      _wres == "seek_player" and bool(_wscene) and main._welcome_beat(conn, _wscene),
      f"res={_wres} scene={_wscene}")
_wbuf = _io_c1.StringIO()
with _cl_c1.redirect_stdout(_wbuf):
    _wgot = main.consume_entry_event(
        {"id": pid, "name": "the lord"}, fort,
        [{"id": SK["cid"], "name": SK["name"]}],
        [{"id": SK["cid"], "name": SK["name"]}],
        forts=[fort], leave_welcome=True)
check("E2b leave_welcome=True skips town_welcome cleanly (no AttributeError)",
      _wgot is None and "[drama] walk-in scene skipped" not in _wbuf.getvalue(),
      f"got={_wgot} log={_wbuf.getvalue().strip()[:160]}")
ie.consume_pending_approach(conn, SK["cid"])
ie._live_approaches.clear()
main.active_parley_members.clear()

# ---- C1: page and errand context on the grounds -------------------------------------------------
from db import valet_engine as ve      # noqa: E402
from db import errand_engine as ee_    # noqa: E402


def reason(fn):
    try:
        return fn()
    except HTTPException as exc:
        return (exc.detail or {}).get("reason") if isinstance(exc.detail, dict) else exc.detail


if page:
    L[page] = keep_room
    cc = reason(lambda: ve._page_context(allow_asleep=True))
    check("C1 the page's context resolves on the grounds",
          isinstance(cc, dict) and cc["fort"] == fort, cc)
    cc = reason(lambda: ee_._command_context(ignore_parley=True))
    check("C1 an errand resolves on the grounds (no no_fort)",
          isinstance(cc, dict) and cc["fort"] == fort
          or cc in ("page_asleep", "page_busy"), cc if not isinstance(cc, dict) else cc["fort"])
    town = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
                "RETURN l.id ORDER BY l.id LIMIT 1")
    if town:
        town = town[0][0]
        L[pid] = town
        L[page] = keep_room
        cc = reason(lambda: ve._page_context(allow_asleep=True))
        check("C2 a page left in the keep is away while the lord is in town", cc == "page_away", cc)
        check("C2 ... and nothing moved him", L.get(page) == keep_room, L.get(page))
        L[page] = town
        cc = reason(lambda: ve._page_context(allow_asleep=True))
        check("C2 his page beside him in town: the town's context",
              isinstance(cc, dict) and cc["fort"] == town, cc)
        cc = reason(lambda: ee_._command_context(ignore_parley=True))
        check("C2 an errand in town resolves (no no_fort, no page_away)",
              (isinstance(cc, dict) and cc["fort"] == town)
              or cc in ("page_asleep", "page_busy"), cc if not isinstance(cc, dict) else cc["fort"])
    else:
        print("[probe] no town in this world: C2 skipped")
    # C2b (w1gate C2): visiting another lord's castle with his page beside him
    other_fort_row = rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f "
        "RETURN l.id ORDER BY l.id LIMIT 1", {"f": fort})
    if other_fort_row:
        other_fort = other_fort_row[0][0]
        L[pid] = other_fort
        L[page] = keep_room
        cc = reason(lambda: ee_._command_context(ignore_parley=True))
        check("C2b another castle with page left home -> page_away", cc == "page_away", cc)
        L[page] = other_fort
        cc = reason(lambda: ee_._command_context(ignore_parley=True))
        check("C2b another castle with page beside him resolves (no page_away)",
              (isinstance(cc, dict) and cc["fort"] == other_fort and page in cc["rmap"])
              or cc in ("page_asleep", "page_busy"),
              cc if not isinstance(cc, dict) else (cc["fort"], page in cc["rmap"]))
    else:
        print("[probe] no second Fortification in this world: C2b skipped")
    L[pid] = fort
    L[page] = keep_room

# ---- S1: keep room -> grounds walks through the gate --------------------------------------------
now0 = de.now_abs(conn)
walker = cands[2]
W = walker["cid"]
ie._notes.clear()
# the room deepest from the gate: the lord's keep room is inside, not a threshold
thr = ie.threshold_rooms(conn, keep_id)
start = keep_room if keep_room not in thr else next(
    (r for r in sneak_state._adjacent_rooms(conn, keep_room) if r not in thr), keep_room)
L[W] = start
got = ie.send_to(conn, fort, W, walker["name"], fort, "the bailey", L, now0, why="probe")
G = (ie._notes.get(W) or {}).get("goto") or {}
check("S1 send_to keep->grounds walks (not a placement)", got == "walk" and L.get(W) == start,
      f"{got} at {L.get(W)}")
check("S1 ... a leave_building walk bound for the grounds",
      G.get("purpose") == "leave_building" and G.get("final") == fort, G)
path, ok_steps = [start], True
for i in range(1, 60):
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort, L, roster, pid, [], now0 + i)
    here = L.get(W)
    if here != path[-1]:
        prev = path[-1]
        joined = (here in (sneak_state._adjacent_rooms(conn, prev) or [])
                  or (prev in thr and here == fort))
        ok_steps = ok_steps and joined
        path.append(here)
    if here == fort:
        break
check("S1 she reaches the grounds", L.get(W) == fort, path)
check("S1 every step crossed a door (room by room, out by a threshold)", ok_steps, path)
check("S1 her last room was a threshold of the keep", len(path) >= 2 and path[-2] in thr, path)

# ---- P1: a prisoner stays in --------------------------------------------------------------------
from db import dungeon  # noqa: E402
from db import death_engine as _death  # noqa: E402
top = sorted(rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id, t.tier", {"p": pid}),
             key=lambda r: (-_death.TIER_ORDER.get(r[1] or "", 0), r[0]))
prisoner = cands[3]
PR = prisoner["cid"]
took = bool(top) and dungeon.capture(conn, PR, top[0][0], de.date_of_abs(now0).toordinal(), "probe")
dungeon._refresh_cache(conn)
cell = L.get(PR)
check("P0 the prisoner is taken to a cell", took and dungeon.confined(PR, conn) and bool(cell),
      f"took={took} cell={cell}")
if took:
    ie._notes.pop(PR, None)
    got = ie.send_to(conn, fort, PR, prisoner["name"], fort, "the bailey", L, now0 + 100,
                     why="probe")
    check("P1 send_to to the grounds is held", got == "held" and L.get(PR) == cell, got)
    stp = ie.threshold_step(conn, PR, cell, fort, L, now0 + 100)
    check("P1 the threshold step gives nothing", stp is None, stp)
    ie._notes.setdefault(PR, {})["goto"] = None
    for i in range(1, 20):
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, L, roster, pid, [], now0 + 100 + i)
    check("P1 the lanes leave him in his cell", L.get(PR) == cell, L.get(PR))

# ---- O1-O3: ONE TRUTH OF WHERE A SOUL STANDS (bug inbox 20261202-220031) ------------------------
import json as _json  # noqa: E402
import move_engine    # noqa: E402



def fort_rooms_of(f):
    return rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
                "(r:LocationNode) WHERE s.type = 'Structure' AND r.type = 'Room' "
                "RETURN s.id, r.id ORDER BY s.id, r.id", {"f": f})


L[pid] = fort
_under_roof = {r for _s, r in fort_rooms_of(fort) if move_engine.grounds_of(r) is None}
indoor = {c: r for c, r in list(L.items()) if c != pid and r in _under_roof}
KN, TL = cands[4]["cid"], cands[5]["cid"]
L[KN], L[TL] = fort, fort
indoor.pop(KN, None), indoor.pop(TL, None)
conn.execute("MATCH (g:GameState) SET g.last_trip = $t",
             {"t": _json.dumps({"to": fort, "companions": [], "knights": [KN], "guards": []})})
ie._notes.pop(KN, None)
ie._begin_follow(conn, fort, TL, cands[5]["name"], {"cid": pid, "name": "the lord", "is_player": True},
                 L, None, pid, None, de.now_abs(conn), reason="probe")
life = world_api.world_settlement_life_route(fort)
byid = {p.get("id"): p for p in life.get("people") or []}
lifted = sorted(c for c, r in indoor.items() if L.get(c) != r)
check("O1 nobody under the keep's roof is lifted onto the grounds by a look at them",
      not lifted, f"{len(lifted)} of {len(indoor)} moved: {lifted[:4]}")
check("O1 ... nor drawn out of doors", not (set(indoor) & set(byid)), sorted(set(indoor) & set(byid))[:4])
# a household soul whose day answers "the fort" WITHOUT `outdoor` (a kitchen's labours, a child about the
# streets), standing under the roof: the grounds' seeding leaves her there (it lifted her before)
from db.schedule_model import resolve_schedule  # noqa: E402
_pool = sorted({r[0] for q in ("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $f}) RETURN c.id",
                               "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(l:LocationNode)"
                               "<-[:LOCATED_IN]-(c:Character) RETURN c.id")
                for r in rows(q, {"f": fort})})[:60]
IN1 = None
for c in _pool:
    if c in (pid, page, KN, TL, PR) or c in main.active_parley_members:
        continue
    _sc = resolve_schedule(conn, c, roles=rows("MATCH (x:Character {id: $c}) RETURN x.roles", {"c": c})[0][0])
    if _sc and (_sc.get("node") or {}).get("id") == fort and not _sc.get("outdoor"):
        IN1 = c
        break
if IN1:
    L[IN1] = keep_room
    ie._notes.pop(IN1, None)
    move_engine.seed_street(fort, cap=10000)
    check("O1 a soul whose day is indoors at the fort stays under the roof when the grounds are seeded",
          L.get(IN1) == keep_room, L.get(IN1))
else:
    print("[probe] no indoor-day soul of the fort in the seeding pool: O1b skipped")
check("O2 a knight of his last trip, not with him, is not drawn in his company",
      (byid.get(KN) or {}).get("activity") != "in your company", byid.get(KN))
check("O2 a soul on his heels is", (byid.get(TL) or {}).get("activity")
      in ("in your company", "walking with you"), byid.get(TL))
ie._notes.pop(TL, None)

# the town that draws a castle: the keep's door opens on its street (T1), its yard stays the keep's (O3).
# The probe world's own fort draws no town (its layouts are not generated), so - when no link reads -
# the probe DECLARES the player's fort drawn by the first town (move_engine.castle_link, which
# _ground_stage, location_chain.one_ground and drama_forts all read): the graph is the real keep's.
_real_link = move_engine.castle_link
lk0 = _real_link(fort)
if lk0 and lk0.get("town_id") and lk0.get("fort_id") == fort:
    TT, TF, LINK = lk0["town_id"], fort, lk0
else:
    TT, TF = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1")[0][0], fort
    LINK = {"town_id": TT, "fort_id": TF, "feat": {}}
    move_engine.castle_link = lambda n: LINK if n in (TT, TF) else _real_link(n)
    ie._PLACE_OF.clear()
    print(f"[probe] declared {TT} the town that draws {TF}")
try:
    tf_rooms = fort_rooms_of(TF)
    yard = next((r for _s, r in tf_rooms if move_engine.grounds_of(r) == TF), None)
    deep = next(((s_, r) for s_, r in tf_rooms if move_engine.grounds_of(r) is None
                 and r not in ie.threshold_rooms(conn, s_)
                 and ie._nearest_threshold(conn, s_, r)
                 and not dungeon.confined(cands[6]["cid"], conn)), None)
    L[pid] = TT
    ie._GROUND_STAGE.clear()
    check("T0 a keep room deep inside the castle to start from", bool(deep), tf_rooms[:3])
    if deep:
        T_S, T_R = deep
        WT = cands[6]
        L[WT["cid"]] = T_R
        ie._notes.pop(WT["cid"], None)
        got = ie.send_to(conn, TT, WT["cid"], WT["name"], TT, "the street", L, now0 + 300, why="probe")
        check("T1 send_to keep room -> the town's street walks (never placed)",
              got == "walk" and L.get(WT["cid"]) == T_R, f"{got} at {L.get(WT['cid'])}")
        thr2, path, ok2 = ie.threshold_rooms(conn, T_S), [T_R], True
        for i in range(1, 60):
            ie._pulse_tick["n"] += 1
            ie._advance_gotos(conn, TT, L, [], pid, [], now0 + 300 + i)
            here = L.get(WT["cid"])
            if here != path[-1]:
                ok2 = ok2 and (here in (sneak_state._adjacent_rooms(conn, path[-1]) or [])
                               or (path[-1] in thr2 and here == TT))
                path.append(here)
            if here == TT:
                break
        check("T1 ... out room by room through the keep's door onto the street",
              L.get(WT["cid"]) == TT and ok2 and len(path) >= 2 and path[-2] in thr2, path)
    check("O3 the castle has a yard room", bool(yard))
    if yard:
        YD, OG = cands[7]["cid"], cands[8]["cid"]
        L[YD], L[OG] = yard, TF
        ie._notes.pop(YD, None)
        drawn = {p.get("id") for p in world_api._bailey_life(
            TT, LINK, L, set(), set(), None, pid, 12, 0, main, 0, None, {}, {})}
        check("O3 a soul in the castle's yard (the keep's own room) is not drawn in the town",
              YD not in drawn, yard)
        check("O3 ... a soul on the castle's open ground is", OG in drawn, sorted(drawn)[:4])
    # O4 (w1gate C3): standing on the joined castle's grounds while polling the town's /life
    # still forms the lord's company ring via _here_ws
    _ring_p = cands[7]["cid"]
    L[pid] = TF
    L[_ring_p] = TF
    main.active_parley_members = {pid, _ring_p}
    try:
        _life_j = world_api.world_settlement_life(TT)
        _byid_j = {p.get("id"): p for p in _life_j.get("people") or []}
        check("O4 joined-castle grounds: parley member is ring-placed in /life(town)",
              (_byid_j.get(_ring_p) or {}).get("activity") == "in your company",
              _byid_j.get(_ring_p))
    finally:
        main.active_parley_members.clear()
    # W1-W4 (w1 gate, option a): the castle the town draws is the TOWN's ground - a lead or a walk to its fort arrives
    # by his pose (ref the town, its metres) in the ward or at its gate, never by travel; LOCATED_IN stays the town.
    # (A declared ward: a 40 m square, its gate 10 m off its south side.)
    import player_api  # noqa: E402
    from db import pose_store  # noqa: E402
    WLINK = {"town_id": TT, "fort_id": TF,
             "feat": {"poly": [[100, 100], [140, 100], [140, 140], [100, 140]], "gate": [120, 90]}}
    move_engine.castle_link = lambda n: WLINK if n in (TT, TF) else _real_link(n)
    move_engine._drawn_pairs.clear()
    GD, WP = cands[min(9, len(cands) - 2)]["cid"], cands[min(10, len(cands) - 1)]["cid"]
    _whp = ie.walking_hold_partners
    try:
        move_engine._write_both(pid, TT)
        L[GD], L[WP] = TT, TT
        main.active_parley_members = {pid, GD, WP}
        pose_at = lambda x, z: player_api.set_player_pose(player_api.PoseBody(x=x, z=z, ref=TT))  # noqa: E731
        check("W1 the ward and its gate are the castle; the market is not",
              move_engine.on_drawn_ground(TT, TF, 120, 120) and move_engine.on_drawn_ground(TT, TF, 121, 93)
              and not move_engine.on_drawn_ground(TT, TF, 0, 0) and not move_engine.on_drawn_ground(TT, TT, 120, 120))
        ie._notes.pop(GD, None)
        ie._note(GD)["lead"] = {"dest": TF, "dest_name": "the castle", "t_cid": pid, "seeker_name": "Guide",
                                "waits": 0, "started_min": now0, "last_step_min": now0,
                                "last_step_tick": ie._pulse_tick["n"], "started_tick": ie._pulse_tick["n"]}
        pose_at(0.0, 0.0)
        ie._advance_leads(conn, TT, L, [], pid, [], now0 + 400)
        check("W2 a lead to the castle is not arrived while he stands in the market",
              bool(ie._note(GD).get("lead")) and not ie.at_lead_dest(conn, TT, TF), ie._note(GD))
        pose_at(120.0, 125.0)
        ws = ie.walk_state_of(GD) or {}
        check("W2 ... it arrives the moment his pose is pinned in the ward (no travel)",
              not ie._note(GD).get("lead") and ws.get("lane") == "lead_arrived" and ws.get("dest") == TF,
              f"{ie._note(GD)} {ws}")
        lrow = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"p": pid})
        check("W3 he stays LOCATED_IN the town, his pose ref the town",
              L.get(pid) == TT and [r[0] for r in lrow] == [TT]
              and (pose_store.get_pose(conn, pid) or {}).get("ref") == TT, lrow)
        ie.clear_arrived()
        ie.walking_hold_partners = lambda c: [WP] if c == pid else ([pid] if c == WP else [])
        ie.set_player_walk(pid, TF, WP)
        pose_at(0.0, 0.0)
        check("W4 a walk-together to the castle stands while he is in the market",
              (ie.player_walk() or {}).get("place_id") == TF, ie.player_walk())
        pose_at(119.0, 91.0)
        ws = ie.walk_state_of(WP) or {}
        check("W4 ... and settles at its gate, remembered for the talk",
              ie.player_walk() is None and ws.get("lane") == "lead_arrived" and ws.get("dest") == TF,
              f"{ie.player_walk()} {ws}")
    finally:
        ie.walking_hold_partners = _whp
        ie.clear_player_walk()
        ie.clear_arrived()
        ie._notes.pop(GD, None)
        main.active_parley_members.clear()
        move_engine._write_both(pid, fort)
finally:
    move_engine.castle_link = _real_link
    ie._PLACE_OF.clear()
    ie._GROUND_STAGE.clear()
    L[pid] = fort

# ---- S2: A1 — _castle_pass never pins a resident onto a bare Structure ------
import random as _rand  # noqa: E402
import tick_engine      # noqa: E402
from db import order_engine as _oe_s2  # noqa: E402
from db import outings as _out_s2      # noqa: E402

_away_s2 = _out_s2.away_now_cids(conn, fort)
_w2 = next(
    (m["cid"] for m in cands
     if m["cid"] not in (pid, page, PR) and m["cid"] not in _away_s2
     and not dungeon.confined(m["cid"], conn)),
    None,
)
_fort_room_set = {r for _s, r in fort_rooms_of(fort)}
if _w2 and keep_id:
    _now_s2 = de.now_abs(conn)
    _day_s2 = de.date_of_abs(_now_s2).isoformat()
    ie._notes.pop(_w2, None)
    L[_w2] = fort
    _oe_s2.give_order(conn, _w2, "goto", keep_id, "Keep", 60, _now_s2,
                      by_cid=_w2, origin="spoke")
    tick_engine._castle_pass(fort, 12, _day_s2, L, set(), [], _rand.Random(0), walk=False)
    check("S2a _castle_pass normalises a self-order on keep Structure to a keep Room (never bare Structure)",
          L.get(_w2) != keep_id and L.get(_w2) in _fort_room_set,
          f"loc={L.get(_w2)} keep={keep_id}")

    _st_h = "loc_probe_or_hollow_struct"
    if not rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": _st_h}):
        conn.execute(
            "CREATE (:LocationNode {id: $id, name: 'Hollow Shed', type: 'Structure', "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
            "width: 6.0, height: 6.0, z_level: 0, polygon: '', footprint: '', "
            "blob: '', visual_buildings: '', visual_roads: ''})",
            {"id": _st_h},
        )
        conn.execute(
            "MATCH (f:LocationNode {id: $f}), (s:LocationNode {id: $s}) "
            "CREATE (f)-[:CONTAINS]->(s)",
            {"f": fort, "s": _st_h},
        )
    ie._notes.pop(_w2, None)
    L[_w2] = fort
    _oe_s2.give_order(conn, _w2, "goto", _st_h, "Hollow Shed", 60, _now_s2,
                      by_cid=_w2, origin="spoke")
    tick_engine._castle_pass(fort, 12, _day_s2, L, set(), [], _rand.Random(0), walk=False)
    check("S2b _castle_pass drops a self-order on a hollow Structure (never pins resident onto bare Structure)",
          L.get(_w2) != _st_h, f"loc={L.get(_w2)}")
    _oe_s2.clear_self(conn, _w2)
    ie._notes.pop(_w2, None)

# ---- D1 (w1gate C7): drama fort resolution works outdoors on grounds and town streets -----------
check("D1 _drama_fort_of resolves keep room and castle grounds to fort",
      main._drama_fort_of(conn, keep_room) == fort
      and main._drama_fort_of(conn, fort) == fort,
      f"room={main._drama_fort_of(conn, keep_room)} grounds={main._drama_fort_of(conn, fort)}")
_t_d1 = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1")
if _t_d1:
    check("D1 _drama_fort_of resolves a town street (not None)",
          main._drama_fort_of(conn, _t_d1[0][0]) == _t_d1[0][0],
          main._drama_fort_of(conn, _t_d1[0][0]))
_d1_npc = next((m for m in cands if not m.get("is_placeholder")), SK)
L[pid] = fort
L[_d1_npc["cid"]] = fort
# Pick a written (non-placeholder) soul and put her in active_parley_members so
# _street_cast() finds her even on an estate fort in earshot street mode.
main.active_parley_members = {pid, _d1_npc["cid"]}
_orig_ai_d1 = main.ai_client
main.ai_client = None
try:
    _da_err = None
    try:
        _da_out = main.drama_act(main.DramaActRequest(
            npc_id=_d1_npc["cid"], verb="confront", event_id="ev_probe_c7_none"))
    except HTTPException as _exc_d1:
        _da_out, _da_err = None, (_exc_d1.status_code, _exc_d1.detail)
    check("D1 /api/drama/act on castle grounds reaches resolve_verb (no 400 'No drama outside a fort')",
          isinstance(_da_out, dict) and _da_err is None, f"out={_da_out} err={_da_err}")
    if _t_d1:
        move_engine._write_both(pid, _t_d1[0][0])
        L[_d1_npc["cid"]] = _t_d1[0][0]
        _da_t_err = None
        try:
            _da_t_out = main.drama_act(main.DramaActRequest(
                npc_id=_d1_npc["cid"], verb="confront", event_id="ev_probe_c7_none"))
        except HTTPException as _exc_d1t:
            _da_t_out, _da_t_err = None, (_exc_d1t.status_code, _exc_d1t.detail)
        check("D1 /api/drama/act on a town street reaches resolve_verb (no 400 'No drama outside a fort')",
              isinstance(_da_t_out, dict) and _da_t_err is None, f"out={_da_t_out} err={_da_t_err}")
finally:
    main.ai_client = _orig_ai_d1
    main.active_parley_members.clear()
    move_engine._write_both(pid, fort)
    L[_d1_npc["cid"]] = fort

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)
