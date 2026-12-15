"""
Lord company probe (on-foot P3.3 — THE ONE COMPANY: G#15, G#31-3, G#26-4, G#41).

Verifies on a copied world (never the live file):
  1. A knight who rode in gets a tail from `_arrival_company` and follows the lord into an inn.
  2. A released companion (`follow_release`) leaves `/life`'s moving ring and is not re-ringed;
     placeholder guards stay ringed; `world_api._lord_company_here` is gone; `street_spots` mirrors.
  3. A jailed company member or guard is excluded from `lord_company_at` and the moving ring.
  4. An embedded-castle arrival rings in the town (`one_ground` / `castle_link`).
  5. With NO `last_trip`, an on-site walking partner (`hold_hands` / arm) is returned by
     `travel_api._return_escort`, boards via `passage.party_of`, lodges via `lodging.company_here`
     (ordered before knights and guards), and joins `town_services.company_of` alongside the page.
  6. Contract C2-1 (R-W3 #15): `travel_api._tree_ids(town)` skips AssetPoints and makes no N+1.
  7. `follow_request` and `follow_release` refuse honestly when `pump_gate` is held, and succeed
     once free; `_follow_place_noun` maps keep / town / village / grounds / here.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe lord_company_probe
"""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                    # noqa: E402
import move_engine                             # noqa: E402
import tick_engine                             # noqa: E402
import travel_api                              # noqa: E402
import world_api                               # noqa: E402
from db import (                               # noqa: E402
    drama_engine as de,
    earshot,
    idle_engine as ie,
    journey_runtime as jr,
    lodging,
    npc_scene,
    passage,
    probe_fixtures,
    town_services,
)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def hold_pump_lock():
    """Acquire idle_engine._PUMP_LOCK on a worker thread (RLock needs another thread)."""
    held, release = threading.Event(), threading.Event()

    def _worker():
        with ie.pump_gate():
            held.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    held.wait(timeout=5.0)
    return t, release


# ---------------------------------------------------------------------------
# World-agnostic fixtures
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
conn.execute("MATCH (g:GameState) SET g.current_time = 720, g.fight_state = '', g.journeys = '[]'")
main.active_parley_members = set()

towns = [r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")]
check("world has at least one Settlement", bool(towns))
if not towns:
    sys.exit(1)

# Prefer a town with an embedded castle if one exists.
emb_pair = None
for t_id in towns:
    lk = move_engine.castle_link(t_id)
    if lk and lk.get("town_id") == t_id and lk.get("fort_id") and lk["fort_id"] != t_id:
        emb_pair = (t_id, lk["fort_id"])
        break
town = emb_pair[0] if emb_pair else towns[0]
other_town = next((t for t in towns if t != town), None)
if not other_town:
    _v = one("MATCH (l:LocationNode) WHERE l.type = 'Village' RETURN l.id ORDER BY l.id LIMIT 1")
    other_town = _v[0] if _v else "lcp_other_town"
    if other_town == "lcp_other_town":
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": other_town, "name": "Far Hamlet", "type": "Settlement",
        })

# Mint a clean public inn structure + common room under `town` (avoids any private-house lock).
inn_struct, inn_room = "lcp_inn", "lcp_inn_hall"
probe_fixtures.create_full(conn, "LocationNode", {
    "id": inn_struct, "name": "Probe Inn", "type": "Structure",
    "blob": json.dumps({"charter_subcategory": "Inn"}),
})
probe_fixtures.create_full(conn, "LocationNode", {
    "id": inn_room, "name": "Common Room", "type": "Room",
    "blob": json.dumps({"room_role": "common_room"}),
})
conn.execute("MATCH (t:LocationNode {id: $t}), (s:LocationNode {id: $s}) "
             "CREATE (t)-[:CONTAINS]->(s)", {"t": town, "s": inn_struct})
conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
             "CREATE (s)-[:CONTAINS]->(r)", {"s": inn_struct, "r": inn_room})

# Pick 4 distinct living written non-player souls + 1 placeholder guard.
written = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 6")]
check("world has written souls for company checks", len(written) >= 4, f"found {len(written)}")
comp, knight, partner, page = written[0], written[1], written[2], written[3]
conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $p", {"c": page, "p": pid})

_gd = one(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = true AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 1")
if _gd:
    guard = _gd[0]
else:
    guard = insert_placeholder_char(conn, "Probe Guard", ["Guard"], town)

# Clear prior notes/holds on our cast.
for _c in (pid, comp, knight, partner, guard, page):
    ie._notes.pop(_c, None)
    ie._held_poses.pop(_c, None)

# ---------------------------------------------------------------------------
# 1. Knight who rode in gets a tail and follows the lord into an inn
# ---------------------------------------------------------------------------
move_engine.place_player(town)
for _c in (comp, knight, guard):
    main.character_locations[_c] = town
conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
    "trip_id": "lcp_trip_1", "from": other_town, "to": town, "mode": "horse",
    "companions": [comp], "knights": [knight], "guards": [guard],
})})
tick_engine._arrival_company({
    "v": 2, "to": town,
    "party": {"leader": pid, "companions": [comp], "knights": [knight], "guards": [guard]},
}, pid, town)

check("1a knight who rode in gets a follow tail with COMPANY_AWAY_FOLLOW_MIN",
      knight in ie.player_tails()
      and (ie._note(knight).get("follow") or {}).get("max_min") == jr.COMPANY_AWAY_FOLLOW_MIN,
      str(ie._note(knight).get("follow")))
check("1b companion who rode in gets a tail; placeholder guard does not",
      comp in ie.player_tails() and guard not in ie.player_tails(),
      f"tails={ie.player_tails()}")

# Walk into the inn via move_player (the real crossing path; bare place_player has carry=None).
move_engine.move_player(inn_room)
check("1c knight and companion who rode in follow the lord into the inn; guard waits outside",
      main.character_locations.get(knight) == inn_room
      and main.character_locations.get(comp) == inn_room
      and main.character_locations.get(guard) == town,
      f"knight={main.character_locations.get(knight)} comp={main.character_locations.get(comp)} "
      f"guard={main.character_locations.get(guard)} inn_room={inn_room}")

# ---------------------------------------------------------------------------
# 2. Released companion leaves the moving ring on /life and is not re-ringed
# ---------------------------------------------------------------------------
move_engine.move_player(town)
main.character_locations[guard] = town
main.character_locations[comp] = town
check("2a world_api._lord_company_here is deleted (moved to journey_runtime.lord_company_at)",
      not hasattr(world_api, "_lord_company_here"))

world_api.world_settlement_life(town, consume=False)
ring_before = set(earshot._RING.get(town, ()))
check("2b before release: tailed companion and placeholder guard stand in the moving ring",
      comp in ring_before and guard in ring_before, f"ring={ring_before}")

rel = main.follow_release(comp)
check("2c follow_release releases the companion cleanly",
      rel.get("released") is True and comp not in ie.player_tails(parked=True), str(rel))

world_api.world_settlement_life(town, consume=False)
ring_after = set(earshot._RING.get(town, ()))
check("2d released companion left the moving ring and is not re-ringed; guard stays",
      comp not in ring_after and guard in ring_after, f"ring={ring_after}")

# Mirror check on npc_scene.street_spots fallback (cold spot map).
earshot._SPOTS.clear()
lord_xz, sp_map = npc_scene.street_spots(conn, town, [comp, guard], pid, main.character_locations)
check("2e street_spots fallback places guard beside lord without _lord_company_here",
      lord_xz is not None and sp_map.get(guard) is not None, f"lord={lord_xz} sp={sp_map}")

# ---------------------------------------------------------------------------
# 3. Jailed companion / guard is excluded from lord_company_at and the ring
# ---------------------------------------------------------------------------
try:
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.gaoled_until_day = 999999",
                 {"ids": [comp, guard]})
    lca_jailed = jr.lord_company_at(conn, town, locations=main.character_locations)
    world_api.world_settlement_life(town, consume=False)
    ring_jailed = set(earshot._RING.get(town, ()))
    check("3 jailed companion and guard are excluded from lord_company_at and the moving ring",
          comp not in lca_jailed and guard not in lca_jailed and guard not in ring_jailed,
          f"lca={lca_jailed} ring={ring_jailed}")
finally:
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.gaoled_until_day = 0",
                 {"ids": [comp, guard]})

# ---------------------------------------------------------------------------
# 4. Embedded-castle arrival rings in the town
# ---------------------------------------------------------------------------
fort_row = one("MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id LIMIT 1")
if emb_pair:
    e_town, e_fort = emb_pair
    _orig_link = None
else:
    e_town = town
    e_fort = fort_row[0] if fort_row else None
    _orig_link = move_engine.castle_link

if e_fort:
    try:
        if _orig_link is not None:
            move_engine.castle_link = lambda n: (
                {"town_id": e_town, "fort_id": e_fort, "feat": {}}
                if n in (e_town, e_fort) else _orig_link(n))
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
            "trip_id": "lcp_emb", "from": other_town, "to": e_fort, "mode": "horse",
            "companions": [comp], "knights": [], "guards": [guard],
        })})
        move_engine.place_player(e_town)
        main.character_locations[guard] = e_fort
        emb_guards = jr.lord_company_at(
            conn, e_town, locations=main.character_locations, guards_only=True)
        world_api.world_settlement_life(e_town, consume=False)
        emb_ring = set(earshot._RING.get(e_town, ()))
        check("4 embedded-castle arrival's guard rings in the town",
              guard in emb_guards and guard in emb_ring,
              f"emb_guards={emb_guards} emb_ring={emb_ring}")
    finally:
        if _orig_link is not None:
            move_engine.castle_link = _orig_link

# ---------------------------------------------------------------------------
# 5. Arm/hand partner with NO last_trip: _return_escort, passage, lodging, company_of
# ---------------------------------------------------------------------------
for _c in (comp, knight, partner, guard):
    ie._notes.pop(_c, None)
    ie._held_poses.pop(_c, None)
ie._held_poses.pop(pid, None)
conn.execute("MATCH (g:GameState) SET g.last_trip = ''")

move_engine.place_player(town)
main.character_locations[partner] = town
main.character_locations[knight] = town
main.character_locations[guard] = town
ie.begin_pose(conn, "hold_hands", [pid, partner], de.now_abs(conn), main.character_locations)
try:
    check("5a walking-hold partner is in player_company_cids without a follow note",
          partner in ie.player_company_cids(pid) and partner not in ie.player_tails())

    esc = travel_api._return_escort(pid, town)
    esc_c = (esc or {}).get("companions") or []
    check("5b with no last_trip, _return_escort returns on-site walking company in 4-tuple shape",
          any(r[0] == partner and len(r) == 4 for r in esc_c), str(esc))

    p_party = passage.party_of(conn, pid, town)
    check("5c walking partner who never rode with him boards via passage.party_of",
          partner in (p_party.get("companions") or []), str(p_party))

    l_here = lodging.company_here(conn, pid, inn_struct)
    check("5d walking partner with no last_trip lodges via lodging.company_here",
          partner in l_here, str(l_here))

    # Ordering check: walking partner joins companions BEFORE last-trip knights & guards.
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
        "trip_id": "lcp_order", "from": other_town, "to": town, "mode": "horse",
        "companions": [], "knights": [knight], "guards": [guard],
    })})
    l_ord = lodging.company_here(conn, pid, inn_struct)
    check("5e lodging.company_here orders walking companion before knights and guards",
          partner in l_ord and knight in l_ord and guard in l_ord
          and l_ord.index(partner) < l_ord.index(knight) < l_ord.index(guard),
          str(l_ord))
    conn.execute("MATCH (g:GameState) SET g.last_trip = ''")

    c_of = town_services.company_of(conn, pid)
    check("5f with no last_trip, town_services.company_of includes walking partner and page",
          partner in c_of and page in c_of, f"partner={partner in c_of} page={page in c_of}")

    main.character_locations[partner] = other_town
    esc_far = travel_api._return_escort(pid, town)
    far_ids = [r[0] for r in (esc_far or {}).get("companions", ())]
    check("5g off-site walking partner is excluded from _return_escort",
          partner not in far_ids, str(esc_far))
finally:
    ie._held_poses.pop(pid, None)
    ie._held_poses.pop(partner, None)

# ---------------------------------------------------------------------------
# 6. Contract C2-1 (R-W3 #15): travel_api._tree_ids skips AssetPoints, no N+1
# ---------------------------------------------------------------------------
move_engine.place_player(town)
bench_pieces = [
    {"key": f"lcp_{i}", "kind": "bench", "x": 10.0 + i * 3.0, "z": 14.0, "yaw": 0.0}
    for i in range(4)
]
world_api.world_settlement_furniture(town, {"pieces": bench_pieces})
bench_ids = {f"asset_street_{town}_lcp_{i}" for i in range(4)}


class _CountingConn:
    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    def execute(self, *a, **kw):
        self.calls += 1
        return self._inner.execute(*a, **kw)


_orig_ta_conn = travel_api._conn
_cc = _CountingConn(_orig_ta_conn)
try:
    travel_api._conn = _cc
    tree = travel_api._tree_ids(town)
finally:
    travel_api._conn = _orig_ta_conn

check("6a C2-1 travel_api._tree_ids(town) holds no AssetPoint id",
      not (bench_ids & set(tree)), f"leaked={bench_ids & set(tree)}")
check("6b C2-1 travel_api._tree_ids(town) makes no N+1 (<= 2 queries)",
      _cc.calls <= 2, f"queries={_cc.calls}")

# ---------------------------------------------------------------------------
# 7. G#41: follow_request & follow_release pump_gate contention + place_noun
# ---------------------------------------------------------------------------
move_engine.place_player(inn_room)
move_engine._write_both(comp, inn_room)
ie._notes.pop(comp, None)
conn.execute(
    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
    "MERGE (a)-[r:OPINION_OF]->(b) SET r.score = 95",
    {"a": comp, "b": pid})
conn.execute(
    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
    "MERGE (a)-[r:TRUST_OF]->(b) SET r.score = 95",
    {"a": comp, "b": pid})

t_lock, rel_ev = hold_pump_lock()
try:
    r_busy = main.follow_request(comp)
finally:
    rel_ev.set()
    t_lock.join(timeout=5.0)
check("7a follow_request during held pump_gate refuses honestly without arming a tail",
      r_busy.get("accepted") is False and r_busy.get("note") == "Another time, perhaps."
      and comp not in ie.player_tails(), str(r_busy))

r_ok = main.follow_request(comp)
check("7b follow_request succeeds once pump_gate is free",
      r_ok.get("accepted") is True and comp in ie.player_tails(), str(r_ok))

t_lock2, rel_ev2 = hold_pump_lock()
try:
    r_rel_busy = main.follow_release(comp)
finally:
    rel_ev2.set()
    t_lock2.join(timeout=5.0)
check("7c follow_release during held pump_gate returns busy and keeps the tail",
      r_rel_busy == {"released": False, "busy": True} and comp in ie.player_tails(parked=True),
      str(r_rel_busy))

r_rel_ok = main.follow_release(comp)
check("7d follow_release succeeds once pump_gate is free",
      r_rel_ok == {"released": True} and comp not in ie.player_tails(parked=True), str(r_rel_ok))

# Place noun derivation (G#41).
keep_room = one(
    "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE f.type = 'Fortification' AND s.type = 'Structure' AND r.type = 'Room' "
    "RETURN r.id ORDER BY r.id LIMIT 1")
village_row = one("MATCH (l:LocationNode) WHERE l.type = 'Village' RETURN l.id ORDER BY l.id LIMIT 1")
pn_checks = [
    main._follow_place_noun(conn, town) == "town",
    main._follow_place_noun(conn, inn_room) == "town",
    main._follow_place_noun(conn, "nonexistent_node_id") == "here",
]
if fort_row:
    pn_checks.append(main._follow_place_noun(conn, fort_row[0]) == "grounds")
if keep_room:
    pn_checks.append(main._follow_place_noun(conn, keep_room[0]) == "keep")
if village_row:
    pn_checks.append(main._follow_place_noun(conn, village_row[0]) == "village")
check("7e _follow_place_noun derives keep / town / village / grounds / here",
      all(pn_checks), str(pn_checks))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
