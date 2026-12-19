"""Travel include_room + building /stamp probe (Loading Point 5e, Ideas 2 & 5)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402
import move_engine  # noqa: E402
import world_api  # noqa: E402
from db import door_state as ds, drama_engine as de, noble_travel  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


client = TestClient(main.app)
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
npc_row = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"
)
helper_npc = npc_row[0][0] if npc_row else None
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' "
    "RETURN s.id, s.name ORDER BY s.id", {"f": fort_id},
) if fort_id else []
if not keep_rows:
    keep_rows = rows(
        "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE f.type = 'Fortification' "
        "AND s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id LIMIT 10"
    )
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0])
stamp = lambda: client.get(f"/api/world/building/{keep_id}/stamp").json()
bldg = lambda: client.get(f"/api/world/building/{keep_id}").json()

b_resp = client.get(f"/api/world/building/{keep_id}")
b_data = b_resp.json()
geo_sig0 = b_data.get("geo_sig")
check("building payload 200 with geo_sig", b_resp.status_code == 200 and bool(geo_sig0))

adj = {}
for d in b_data.get("doors") or []:
    adj.setdefault(d["from"], set()).add(d["to"])
    adj.setdefault(d["to"], set()).add(d["from"])

# Default include_room=False omits "room"
r_enter = client.post("/api/room/travel", json={"room_id": keep_id})
check("default travel (include_room=False) succeeds and omits room",
      r_enter.status_code == 200 and "room" not in r_enter.json())
start_room = r_enter.json()["room_id"]
r1 = sorted(adj.get(start_room, ()))[0]
r2 = next((n for n in sorted(adj.get(r1, ())) if n != start_room and n not in adj.get(start_room, ())), None)

# (a) include_room=True matches GET /api/room
r_inc = client.post("/api/room/travel", json={"room_id": r1, "include_room": True})
inc_room = r_inc.json().get("room") or {}
check("travel include_room=True returns 200 with room dict",
      r_inc.status_code == 200 and isinstance(r_inc.json().get("room"), dict))
fresh = client.get("/api/room").json()
check("include_room player_room matches GET /api/room", inc_room.get("player_room") == fresh.get("player_room") == r1)
check("include_room NPC ids match GET /api/room",
      {n["id"] for n in (inc_room.get("npcs") or [])} == {n["id"] for n in (fresh.get("npcs") or [])})
check("include_room floor_doors match GET /api/room",
      (inc_room.get("floor_doors") or []) == (fresh.get("floor_doors") or []))
check("include_room adjacent_presence rooms match GET /api/room",
      {a["room_id"] for a in (inc_room.get("adjacent_presence") or [])}
      == {a["room_id"] for a in (fresh.get("adjacent_presence") or [])})

# (b) Invalid (404), barred (423), and multi-hop blocked moves omit "room"
r_bad = client.post("/api/room/travel", json={"room_id": "nonexistent_room_probe_xyz", "include_room": True})
check("invalid room returns 404 without room",
      r_bad.status_code == 404 and "room" not in (r_bad.json() if isinstance(r_bad.json(), dict) else {}))

now_min = de.now_abs(main.conn)
if helper_npc:
    move_engine._write_both(helper_npc, start_room)
    ds.set_state(main.conn, r1, start_room, "bolted", helper_npc, start_room, now_min, until=now_min + 120)
    r_423 = client.post("/api/room/travel", json={"room_id": start_room, "include_room": True})
    check("bolted single-hop door returns 423 without room",
          r_423.status_code == 423 and "room" not in (r_423.json() if isinstance(r_423.json(), dict) else {}))
    ds.clear(main.conn, r1, start_room)

if helper_npc and r2:
    client.post("/api/room/travel", json={"room_id": start_room})
    move_engine._write_both(helper_npc, r2)
    ds.set_state(main.conn, r1, r2, "bolted", helper_npc, r2, now_min, until=now_min + 120)
    r_blk = client.post("/api/room/travel", json={"room_id": r2, "include_room": True})
    blk_j = r_blk.json()
    check("multi-hop blocked move returns 200 with blocked and omits room",
          r_blk.status_code == 200 and bool(blk_j.get("blocked")) and "room" not in blk_j)
    ds.clear(main.conn, r1, r2)

# (c) /stamp parity, stability, outdoor present=False, lit non-invalidation, and mutation invalidation
st1_resp = client.get(f"/api/world/building/{keep_id}/stamp")
st1, st2 = st1_resp.json(), stamp()
check("stamp 200 and matches building geo_sig",
      st1_resp.status_code == 200 and st1.get("geo_sig") == geo_sig0
      and st1.get("building_id") == keep_id and st1.get("present") is True and bool(st1.get("date")))
check("stamp geo_sig stable across repeated reads", st1 == st2)

out_id = (b_data.get("parent") or {}).get("id") or fort_id
if out_id:
    r_out = client.post("/api/room/travel", json={"room_id": out_id, "include_room": True})
    if r_out.status_code == 200:
        check("outdoor travel omits room even with include_room=True", "room" not in r_out.json())
        check("stamp present=False when outside keep", stamp().get("present") is False)

assets = b_data.get("asset_points") or []
if assets:
    aid = assets[0]["id"]
    orig_ab = rows("MATCH (a:LocationNode {id: $id}) RETURN a.blob", {"id": aid})[0][0] or "{}"
    parsed = json.loads(orig_ab) if orig_ab else {}
    parsed["lit"] = not bool(parsed.get("lit"))
    main.conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b", {"id": aid, "b": json.dumps(parsed)})
    check("toggling AssetPoint blob.lit keeps geo_sig unchanged", stamp().get("geo_sig") == geo_sig0)
    main.conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b", {"id": aid, "b": orig_ab})

    pre_a, orig_ax = stamp().get("geo_sig"), float(assets[0].get("local_x") or 0.0)
    main.conn.execute("MATCH (a:LocationNode {id: $id}) SET a.local_x = $x", {"id": aid, "x": orig_ax + 1.5})
    mut_a, b_a, post_a = stamp(), bldg(), stamp()
    check("asset mutation changes geo_sig and matches /building",
          mut_a.get("geo_sig") != pre_a and b_a.get("geo_sig") == post_a.get("geo_sig") and b_a.get("geo_sig") != pre_a,
          f"pre={pre_a} mut={mut_a} b={b_a.get('geo_sig')} post={post_a}")
    main.conn.execute("MATCH (a:LocationNode {id: $id}) SET a.local_x = $x", {"id": aid, "x": orig_ax})

pre_r, rm0 = stamp().get("geo_sig"), (b_data.get("rooms") or [])[0]
main.conn.execute("MATCH (r:LocationNode {id: $id}) SET r.name = $n",
                  {"id": rm0["id"], "n": f"{rm0['name']} Annex"})
mut_r, b_r, post_r = stamp(), bldg(), stamp()
check("room mutation changes geo_sig and matches /building",
      mut_r.get("geo_sig") != pre_r and b_r.get("geo_sig") == post_r.get("geo_sig") and b_r.get("geo_sig") != pre_r,
      f"pre={pre_r} mut={mut_r} b={b_r.get('geo_sig')} post={post_r}")
main.conn.execute("MATCH (r:LocationNode {id: $id}) SET r.name = $n", {"id": rm0["id"], "n": rm0["name"]})

pre_b = stamp()
_orig_bes = world_api._fort_besieged
try:
    world_api._fort_besieged = lambda fid: not _orig_bes(fid)
    mut_b, b_b, post_b = stamp(), bldg(), stamp()
    check("besieged mutation flips stamp.besieged and geo_sig matching /building",
          mut_b.get("besieged") != pre_b.get("besieged") and mut_b.get("geo_sig") != pre_b.get("geo_sig")
          and b_b.get("geo_sig") == post_b.get("geo_sig") and b_b.get("geo_sig") != pre_b.get("geo_sig"),
          f"pre={pre_b} mut={mut_b} b={b_b.get('geo_sig')} post={post_b}")
finally:
    world_api._fort_besieged = _orig_bes

# (d) Regression: POST /api/travel/plan/preview & RouteEngine from Keep Room/Structure climb CONTAINS (never 404)
client.post("/api/room/travel", json={"room_id": start_room})
other_dests = rows(
    "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Fortification'] AND l.id <> $f "
    "RETURN l.id, l.x, l.y ORDER BY l.id", {"f": fort_id or ""})
fort_xy = rows("MATCH (l:LocationNode {id: $f}) RETURN l.x, l.y", {"f": fort_id or ""}) if fort_id else []
fx, fy = (float(fort_xy[0][0] or 0.0), float(fort_xy[0][1] or 0.0)) if fort_xy else (0.0, 0.0)
far_dest = max(other_dests, key=lambda r: ((float(r[1] or 0.0) - fx) ** 2 + (float(r[2] or 0.0) - fy) ** 2, r[0]))[0] if other_dests else None
if far_dest:
    r_prev = client.post("/api/travel/plan/preview", json={"target_id": far_dest, "mode": "foot"})
    prev_j = r_prev.json() if r_prev.status_code == 200 else {}
    check("plan/preview from Keep room returns 200 (not 404) with route legs",
          r_prev.status_code == 200 and not prev_j.get("trivial") and bool(prev_j.get("legs")),
          f"status={r_prev.status_code} body={str(r_prev.text)[:200]}")
    rt_room = main.route_engine.get_route_between(start_room, far_dest, mode="foot")
    rt_keep = main.route_engine.get_route_between(keep_id, far_dest, mode="foot")
    check("RouteEngine routes from Keep room and Keep structure via CONTAINS",
          rt_room.get("success") and rt_keep.get("success") and rt_room.get("total_time_minutes", 0) > 0,
          f"room={rt_room.get('error')} keep={rt_keep.get('error')}")
    lazy_rm = "probe_lazy_keep_room_xyz"
    main.conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": lazy_rm})
    main.conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'Lazy Solar', type: 'Room', x: 0.0, y: 0.0, "
        "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 5.0, height: 5.0, z_level: 1, "
        "polygon: '', footprint: '', blob: '{}', visual_buildings: '', visual_roads: '', title: ''})",
        {"id": lazy_rm})
    main.conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)",
                      {"s": keep_id, "r": lazy_rm})
    rt_lazy = main.route_engine.get_route_between(lazy_rm, far_dest, mode="foot")
    rt_missing = main.route_engine.get_route_between("nonexistent_keep_node_xyz", far_dest, mode="foot")
    main.conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": lazy_rm})
    check("RouteEngine climbs CONTAINS for post-reload Keep room and still rejects missing id",
          rt_lazy.get("success") and not rt_missing.get("success"),
          f"lazy={rt_lazy.get('error')} missing={rt_missing}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
