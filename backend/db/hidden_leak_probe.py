"""HIDDEN LEAK probe (Package P3 "Nothing hidden leaks", 2026-11-15).

Modelled on town_fortune_probe.py's world-copy fixture (never opens the active world).
The testbed world predates forge-hidden sites (`hidden_at_forge`), so existing probes pass
trivially with `sites.hidden_ids(conn) == frozenset()`. On its private world copy this probe:

  U0   Unminted guard: stamping `hidden_at_forge: True` (`worked_at_birth: False`, no `found`)
       on one `Mine` and one wilderness landmark `Structure` before lazy interior/terrain
       generation causes `world_poi`, `world_building`, `world_terrain_wild`, and `wild_map.facts`
       to refuse without minting child structures, rooms, or heightmap files on disk, while
       `open_country._nearest_landmark` / `landmark_host_of_point` / `scene_landmark_of_point`
       return `None` and `open_country.place_of_point` enters bare open country (`{point}_scene`)
       without minting rooms on the hidden landmark.
  S0   Pre-stamp baseline (`sites.hidden_ids(conn) == frozenset()`): warms lazy structures once
       and captures baseline responses across all four reader groups.
  S1   Hidden stamped (`hidden_at_forge: True`, no `found`, `worked_at_birth: False`) on one
       county's `Mine` node and one wilderness landmark `Structure` (while its parent wilderness
       point stays visible open country and keeps its roads, per `c576c011`):
         G1  world_api: `world_overworld`, `world_county`, `world_poi`, `world_building`,
             `world_terrain_wild` omit all hidden site ids (including `setting.roads` and biome
             `structures`/`holds`), answer direct hidden-id requests identically to a non-existent
             id (404), and serve bare `{point}_scene` when entering the parent wilderness point.
         G2  open_country & wild_map: `_nearest_landmark`, `landmark_host_of_point`, and
             `scene_landmark_of_point` return `None`; `place_of_point` returns `{point}_scene`
             (never the hidden landmark) and raises `LookupError` on hidden ids as for a
             non-existent id; `wild_map.facts` raises `LookupError` on hidden ids and omits hidden
             siblings from `{point}_scene` facts; `wild_map.world_roads` and `road_bearings_near`
             drop hidden mine spurs live while preserving open-country point roads.
         G3  Routing, travel & movement: `RouteEngine.resolve_location` and `get_route_between`
             (refreshing via `_sync_hidden` without manual `reload()`), `travel_api._build_plan`
             and `plan_preview` (as target and `via`), `player_api.simple_trip`, `player_walk`,
             `player_travel`, `player_hud`, `player_whereabouts`, and `move_engine.resolve_target`,
             `place_player`, and `move_player` all omit hidden ids and refuse direct hidden targets
             as non-existent, while keeping the parent wilderness point routable and entering bare
             `{point}_scene`.
         G4  Towns & character: `town_character.of`, `facts`, and `facts_for_char` (including
             healing of a stored character whose trade depends solely on a hidden site, and a
             resident homed at a hidden site) plus `towns_book.view` and `place_view` (and
             `towns_api.get_towns_book` / `get_towns_place` when the county is the player's seat)
             omit hidden ids and bar works whose only site in the county is hidden.
  S2   Discovered (`found: True` via `sites.FOUND_KEY` stamped on both blobs, without calling
       `route_engine.reload()` or `wild_map.reset_caches()`): `sites.hidden_ids(conn)` becomes
       empty, `RouteEngine` and `wild_map` refresh automatically, and every Group 1-4 path shows
       both sites again, matching the S0 baseline.
  S3   Old-world control (no hidden flag anywhere in the world): stripping `hidden_at_forge`,
       `found`, and `worked_at_birth` from all blobs produces the exact same answers across all
       four groups as before stamping (S0).

Note on HTTP vs in-process calls: every FastAPI endpoint handler changed in P3
(`world_api.world_overworld`, `world_county`, `world_poi`, `world_building`, `world_terrain_wild`,
`travel_api.plan_preview`, `player_api.player_walk`, `player_travel`, `player_hud`,
`player_whereabouts`, `towns_api.get_towns_book`, `get_towns_place`) is a plain synchronous Python
function wired onto `main.conn` and `main.route_engine` by `import main`, so both the endpoint
handlers and the `db.*` / engine functions beneath them are called directly without a live server.

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe hidden_leak_probe
"""
import copy
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def leak_paths(obj, tokens, path="$"):
    """Where in a payload a hidden token appears (for a failing check's detail)."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += leak_paths(v, tokens, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out += leak_paths(v, tokens, f"{path}[{i}]")
    else:
        sv = str(obj)
        if any(t in sv for t in tokens):
            out.append(path)
    return out


def note(msg):
    print("NOTE " + msg)


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from fastapi import HTTPException  # noqa: E402
import move_engine  # noqa: E402
import player_api  # noqa: E402
import towns_api  # noqa: E402
import travel_api  # noqa: E402
import world_api  # noqa: E402
from db import econ_catalog as ec  # noqa: E402
from db import finance_works as fw  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import open_country  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import render_ride  # noqa: E402
from db import schedule_model  # noqa: E402
from db import sites  # noqa: E402
from db import town_character  # noqa: E402
from db import towns_book  # noqa: E402
from db import wild_map  # noqa: E402

conn = main.conn
route_engine = main.route_engine

NONEXISTENT_ID = "loc_00000000_nonexistent_probe"
HIDDEN_STAMP = {"hidden_at_forge": True, "worked_at_birth": False}
VISIBILITY_BLOB_KEYS = ("hidden_at_forge", sites.FOUND_KEY, "worked_at_birth")


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(lid):
    r = rows("MATCH (n:LocationNode {id: $id}) RETURN n.blob ORDER BY n.id LIMIT 1", {"id": lid})
    if not r or not r[0][0]:
        return {}
    try:
        val = json.loads(r[0][0])
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def set_blob(lid, blob_dict):
    conn.execute(
        "MATCH (n:LocationNode {id: $id}) SET n.blob = $b",
        {"id": lid, "b": json.dumps(blob_dict) if blob_dict else ""},
    )


def strip_visibility_keys(d):
    if not isinstance(d, dict):
        return {}
    out = copy.deepcopy(d)
    for k in VISIBILITY_BLOB_KEYS:
        out.pop(k, None)
    return out


def call_http_status(fn, *args, **kwargs):
    """Invoke a FastAPI handler; return `(200, val)` or `(exc.status_code, exc.detail)`."""
    try:
        return 200, fn(*args, **kwargs)
    except HTTPException as exc:
        return int(exc.status_code), exc.detail


def call_exc_type(fn, *args, **kwargs):
    """Invoke `fn`; return `(None, val)` or `(type(exc).__name__, str(exc))`."""
    try:
        return None, fn(*args, **kwargs)
    except Exception as exc:
        return type(exc).__name__, str(exc)


def leaked_tokens(obj, tokens):
    """Return sorted subset of non-empty string `tokens` appearing anywhere in `obj`."""
    tok_list = sorted(t for t in tokens if isinstance(t, str) and t)
    if not tok_list:
        return []
    hits = set()

    def walk(v):
        if v is None or isinstance(v, (bool, int, float)):
            return
        if isinstance(v, str):
            for t in tok_list:
                if t in v:
                    hits.add(t)
            return
        if isinstance(v, dict):
            for k in sorted(v.keys(), key=lambda x: str(x)):
                walk(str(k))
                walk(v[k])
            return
        if isinstance(v, (list, tuple)):
            for item in v:
                walk(item)
            return
        if isinstance(v, (set, frozenset)):
            for item in sorted(v, key=lambda x: str(x)):
                walk(item)
            return

    walk(obj)
    return sorted(hits)


# ==============================================================================
# 0. Fixture discovery & normalization on the world COPY
# ==============================================================================

# Strip any pre-existing hidden_at_forge flags if run against a post-P1 world copy
# (no-op on the testbed world, which carries zero hidden_at_forge flags).
for _nid, _raw_b in rows(
    "MATCH (n:LocationNode) WHERE n.type IN ['Mine', 'Structure'] "
    "AND n.blob CONTAINS 'hidden_at_forge' RETURN n.id, n.blob ORDER BY n.id"
):
    set_blob(_nid, strip_visibility_keys(sites._parse_blob(_raw_b)))
conn.__dict__.pop("_sov_forged_sites_world", None)

check(
    "F0_nonexistent_id_absent",
    not rows("MATCH (n:LocationNode {id: $id}) RETURN n.id ORDER BY n.id LIMIT 1",
             {"id": NONEXISTENT_ID}),
    f"{NONEXISTENT_ID} unexpectedly exists",
)

_p_rows = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
assert _p_rows, "world copy has no Player character"
PID = str(_p_rows[0][0])

# Ensure the copy has no active player journey blocking player_walk / _build_plan.
if schedule_model._journey_of(conn, PID) is not None:
    _j_rows = rows("MATCH (g:GameState) RETURN g.id, g.journeys ORDER BY g.id LIMIT 1")
    if _j_rows and _j_rows[0][1]:
        try:
            _j_list = json.loads(_j_rows[0][1])
        except Exception:
            _j_list = []
        _kept = [
            j for j in _j_list
            if j.get("char_id") != PID
            and PID not in ((j.get("party") or {}).get("companions") or [])
            and PID not in ((j.get("party") or {}).get("guards") or [])
        ]
        conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(_kept)})

# Road connected components from Kuzu HAS_ROAD edges (deterministic BFS).
_adj = {}
for _a, _b in rows(
    "MATCH (a:LocationNode)-[:HAS_ROAD]->(b:LocationNode) RETURN a.id, b.id ORDER BY a.id, b.id"
):
    _adj.setdefault(str(_a), set()).add(str(_b))
    _adj.setdefault(str(_b), set()).add(str(_a))


def _road_component(start_id):
    if not start_id or start_id not in _adj:
        return frozenset()
    seen = {start_id}
    queue = [start_id]
    while queue:
        cur = queue.pop(0)
        for nxt in sorted(_adj.get(cur, ())):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return frozenset(seen)


_init_chain, _ = player_api._player_chain(PID)
_player_road_src = None
for _lnk in _init_chain:
    if _lnk["id"] in _adj:
        _player_road_src = str(_lnk["id"])
        break
_player_comp = _road_component(_player_road_src)
_player_seat_county = render_ride.seat_county(conn, PID)

# Map county -> living lord whose render_ride.seat_county == county (preferring PID).
_seat_lord_by_county = {}
if _player_seat_county:
    _seat_lord_by_county[_player_seat_county] = PID
for _lcid, _ in rows(
    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND t.tier IN ['Count', 'Duke', 'King', 'Emperor'] "
    "RETURN DISTINCT c.id, c.name ORDER BY c.id"
):
    _sc = render_ride.seat_county(conn, str(_lcid))
    if _sc and _sc not in _seat_lord_by_county:
        _seat_lord_by_county[_sc] = str(_lcid)

_biome_names = sorted(open_country.BIOMES.keys())
_econ_kind_set = frozenset(sites.ECON_KINDS)


def _inspect_county(cid, cblob_raw):
    cblob = sites._parse_blob(cblob_raw)
    works_state = fw.works_of(cblob)
    built_works = works_state.get("built") or {}
    active_work = works_state.get("active")
    mines = rows(
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(m:LocationNode {type: 'Mine'}) "
        "RETURN m.id, m.name, m.x, m.y, m.blob ORDER BY m.id",
        {"cid": cid},
    )
    road_mines = [m for m in mines if str(m[0]) in _adj]
    chosen_mine = (road_mines or mines)[0] if (road_mines or mines) else None

    pts = rows(
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(p:LocationNode) "
        "WHERE p.type IN $biomes "
        "RETURN p.id, p.name, p.type, p.x, p.y, p.blob ORDER BY p.id",
        {"cid": cid, "biomes": _biome_names},
    )
    cand_points = []
    iron_bog_count = 0
    for pid_p, pname_p, ptype_p, px_p, py_p, _pblob_p in pts:
        kids = rows(
            "MATCH (p:LocationNode {id: $pid})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
            "RETURN s.id, s.name, s.x, s.y, s.blob ORDER BY s.id",
            {"pid": pid_p},
        )
        non_scene = []
        has_scene_kid = False
        for sid_s, sname_s, sx_s, sy_s, sblob_raw in kids:
            sb = sites._parse_blob(sblob_raw)
            if sb.get("point_scene"):
                has_scene_kid = True
                continue
            non_scene.append((str(sid_s), str(sname_s or ""), sx_s, sy_s, sb))
            if sites._resolve_landmark_kind(sname_s, sb) == "Iron Bog":
                iron_bog_count += 1
        if len(non_scene) != 1:
            continue
        sid_s, sname_s, sx_s, sy_s, sb = non_scene[0]
        kind = open_country.kind_of(sb, sname_s)
        if kind not in open_country.KINDS:
            continue
        on_road = str(pid_p) in _adj
        in_econ = kind in _econ_kind_set
        is_host = open_country.is_host_kind(kind)
        cand_points.append((
            (
                0 if not has_scene_kid else 1,
                0 if on_road else 1,
                0 if (in_econ and is_host) else 1,
                0 if is_host else 1,
                0 if in_econ else 1,
                str(pid_p),
                sid_s,
            ),
            (str(pid_p), str(pname_p or ""), str(ptype_p), px_p, py_p, sid_s, sname_s, sx_s, sy_s, sb, kind),
        ))
    cand_points.sort(key=lambda item: item[0])
    chosen_pt = cand_points[0][1] if cand_points else None

    towns = rows(
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village', 'Fortification'] "
        "RETURN s.id, s.name, s.type ORDER BY s.id",
        {"cid": cid},
    )
    settlements = [str(r[0]) for r in towns if r[2] == "Settlement"]
    villages = [str(r[0]) for r in towns if r[2] == "Village"]
    forts = [str(r[0]) for r in towns if r[2] == "Fortification"]
    road_anchors = [x for x in (forts + settlements + villages) if x in _adj]
    in_comp = bool(_player_comp and any(x in _player_comp for x in road_anchors))
    lord_cid = _seat_lord_by_county.get(cid, "")

    return {
        "county_id": cid,
        "lord_cid": lord_cid,
        "mines": mines,
        "chosen_mine": chosen_mine,
        "chosen_pt": chosen_pt,
        "iron_bog_count": iron_bog_count,
        "mine_works_built": bool(built_works.get("mine_works") or built_works.get("ind:mine")),
        "has_active_work": bool(active_work),
        "settlements": settlements,
        "villages": villages,
        "forts": forts,
        "road_anchors": road_anchors,
        "in_player_comp": in_comp,
    }


_all_counties = rows(
    "MATCH (c:LocationNode {type: 'County'}) RETURN c.id, c.name, c.x, c.y, c.elevation, c.blob ORDER BY c.id"
)
assert _all_counties, "world copy has no County nodes"

_scored_counties = []
for _cid, _cname, _cx, _cy, _celev, _cblob in _all_counties:
    _info = _inspect_county(str(_cid), _cblob)
    _has_both = bool(_info["chosen_mine"] is not None and _info["chosen_pt"] is not None)
    _mine_on_road = bool(_info["chosen_mine"] and str(_info["chosen_mine"][0]) in _adj)
    _pt_on_road = bool(_info["chosen_pt"] and str(_info["chosen_pt"][0]) in _adj)
    _sole_mine = (
        len(_info["mines"]) == 1
        and _info["iron_bog_count"] == 0
        and not _info["mine_works_built"]
        and not _info["has_active_work"]
    )
    _full_towns = bool(_info["lord_cid"] and _info["settlements"] and _info["villages"])
    _score = (
        0 if _has_both else 1,
        0 if (_mine_on_road and _pt_on_road) else 1,
        0 if _info["in_player_comp"] else 1,
        0 if (_full_towns and _sole_mine) else 1,
        0 if (_cid == _player_seat_county and _has_both) else 1,
        0 if _info["lord_cid"] else 1,
        0 if (_info["settlements"] and _info["villages"]) else 1,
        0 if _sole_mine else 1,
        str(_cid),
    )
    _scored_counties.append((_score, _cid, _cname, _cx, _cy, _celev, _cblob, _info))

_scored_counties.sort(key=lambda x: x[0])
_, COUNTY_ID, COUNTY_NAME, _cx0, _cy0, _celev0, _cblob0, _picked = _scored_counties[0]
COUNTY_ID = str(COUNTY_ID)

# Fallback fixture minting on the copy ONLY if an exotic synthetic world lacked a Mine or landmark.
_anchor_for_mint = (
    _picked["road_anchors"][0]
    if _picked["road_anchors"]
    else (_picked["settlements"] + _picked["villages"] + _picked["forts"] + [COUNTY_ID])[0]
)
_anchor_xy_row = rows(
    "MATCH (n:LocationNode {id: $id}) RETURN n.x, n.y, n.elevation ORDER BY n.id LIMIT 1",
    {"id": _anchor_for_mint},
)
_ax = float((_anchor_xy_row[0][0] if _anchor_xy_row else _cx0) or 100.0)
_ay = float((_anchor_xy_row[0][1] if _anchor_xy_row else _cy0) or 100.0)
_aelev = float((_anchor_xy_row[0][2] if _anchor_xy_row else _celev0) or 1.0)

if _picked["chosen_mine"] is None:
    _mint_mid = f"loc_{COUNTY_ID}_probe_mine"
    _mx, _my = _ax + 4.0, _ay + 3.0
    god._insert_nodes_edges(
        conn,
        [{
            "id": _mint_mid,
            "name": f"{COUNTY_NAME or COUNTY_ID} Iron Mine",
            "type": "Mine",
            "x": _mx,
            "y": _my,
            "elevation": _aelev,
            "local_x": 50.0,
            "local_y": 50.0,
            "width": 20.0,
            "height": 20.0,
            "z_level": 0,
            "polygon": "[]",
            "blob": {"kind": "Mine", "ore": "Iron", "richness": 1.0},
        }],
        [{"type": "CONTAINS", "from": COUNTY_ID, "to": _mint_mid}],
    )
    _rpath = json.dumps([[round(_ax, 3), round(_ay, 3)], [round(_mx, 3), round(_my, 3)]])
    _rpath_rev = json.dumps([[round(_mx, 3), round(_my, 3)], [round(_ax, 3), round(_ay, 3)]])
    conn.execute(
        "MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
        "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: $p}]->(b)",
        {"a": _anchor_for_mint, "b": _mint_mid, "p": _rpath},
    )
    conn.execute(
        "MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
        "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: $p}]->(b)",
        {"a": _mint_mid, "b": _anchor_for_mint, "p": _rpath_rev},
    )
    _adj.setdefault(_anchor_for_mint, set()).add(_mint_mid)
    _adj.setdefault(_mint_mid, set()).add(_anchor_for_mint)
    _picked = _inspect_county(COUNTY_ID, _cblob0)

if _picked["chosen_pt"] is None:
    _mint_pid = f"loc_{COUNTY_ID}_probe_hills"
    _mint_sid = f"loc_{COUNTY_ID}_probe_shepherd"
    _px, _py = _ax - 4.0, _ay + 3.0
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": _mint_pid,
                "name": f"{COUNTY_NAME or COUNTY_ID} Hills",
                "type": "Hills",
                "x": _px,
                "y": _py,
                "elevation": _aelev,
                "local_x": 50.0,
                "local_y": 50.0,
                "width": 20.0,
                "height": 20.0,
                "z_level": 0,
                "polygon": "[]",
                "blob": {},
            },
            {
                "id": _mint_sid,
                "name": f"{COUNTY_NAME or COUNTY_ID} Shepherd's Hut",
                "type": "Structure",
                "x": _px,
                "y": _py,
                "elevation": _aelev,
                "local_x": 50.0,
                "local_y": 50.0,
                "width": 12.0,
                "height": 12.0,
                "z_level": 0,
                "polygon": "[]",
                "blob": {"kind": "Shepherd's Hut"},
            },
        ],
        [
            {"type": "CONTAINS", "from": COUNTY_ID, "to": _mint_pid},
            {"type": "CONTAINS", "from": _mint_pid, "to": _mint_sid},
        ],
    )
    _rpath = json.dumps([[round(_ax, 3), round(_ay, 3)], [round(_px, 3), round(_py, 3)]])
    _rpath_rev = json.dumps([[round(_px, 3), round(_py, 3)], [round(_ax, 3), round(_ay, 3)]])
    conn.execute(
        "MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
        "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: $p}]->(b)",
        {"a": _anchor_for_mint, "b": _mint_pid, "p": _rpath},
    )
    conn.execute(
        "MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
        "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: $p}]->(b)",
        {"a": _mint_pid, "b": _anchor_for_mint, "p": _rpath_rev},
    )
    _adj.setdefault(_anchor_for_mint, set()).add(_mint_pid)
    _adj.setdefault(_mint_pid, set()).add(_anchor_for_mint)
    _picked = _inspect_county(COUNTY_ID, _cblob0)

MINE_ID = str(_picked["chosen_mine"][0])
MINE_NAME = str(_picked["chosen_mine"][1] or "")
MINE_X = float(_picked["chosen_mine"][2] or 0.0)
MINE_Y = float(_picked["chosen_mine"][3] or 0.0)

(
    POINT_ID,
    POINT_NAME,
    POINT_BIOME,
    _pt_x,
    _pt_y,
    STRUCT_ID,
    STRUCT_NAME,
    _st_x,
    _st_y,
    _st_blob_init,
    STRUCT_KIND,
) = _picked["chosen_pt"]
POINT_X = float(_pt_x or 0.0)
POINT_Y = float(_pt_y or 0.0)
POINT_SCENE_ID = open_country.point_scene_id(POINT_ID)
STRUCT_IS_HOST = bool(open_country.is_host_kind(STRUCT_KIND))
STRUCT_IS_SCENE = bool(open_country.mode_of(STRUCT_KIND) == "scene")

# Pre-County-Atlas worlds stood some landmarks at county centre (> HOST_NEAR from their point),
# which would make place_of_point fall back to `{point}_scene` even when visible. Snap STRUCT_ID
# to its parent point on the copy before Stage U0 so `place_of_point(POINT_ID)` resolves to `STRUCT_ID`.
if (
    _st_x is None
    or _st_y is None
    or math.hypot(float(_st_x) - POINT_X, float(_st_y) - POINT_Y) > open_country.HOST_NEAR
):
    conn.execute(
        "MATCH (s:LocationNode {id: $id}) SET s.x = $x, s.y = $y",
        {"id": STRUCT_ID, "x": POINT_X, "y": POINT_Y},
    )

SETTLEMENT_IDS = list(_picked["settlements"])
VILLAGE_IDS = list(_picked["villages"])
FORT_IDS = list(_picked["forts"])
PLACE_IDS = sorted(SETTLEMENT_IDS + VILLAGE_IDS)
PRIMARY_SETTLEMENT_ID = SETTLEMENT_IDS[0] if SETTLEMENT_IDS else ""
PRIMARY_VILLAGE_ID = VILLAGE_IDS[0] if VILLAGE_IDS else ""
LORD_CID = _picked["lord_cid"] or PID
SOLE_MINE_COUNTY = (
    bool(_picked["lord_cid"])
    and len(_picked["mines"]) == 1
    and _picked["iron_bog_count"] == 0
    and not _picked["mine_works_built"]
    and not _picked["has_active_work"]
)
MINE_ORE = (
    ec.mine_ore_of({"id": MINE_ID, "name": MINE_NAME, "blob": blob_of(MINE_ID)}) or "iron"
)

# Ensure player stands on the same road component as COUNTY_ID before Stage U0.
ANCHOR_ID = (
    _picked["road_anchors"][0]
    if _picked["road_anchors"]
    else (FORT_IDS + SETTLEMENT_IDS + VILLAGE_IDS)[0]
)
_target_comp = _road_component(ANCHOR_ID)
if _player_road_src not in _target_comp:
    move_engine.place_player(ANCHOR_ID, clear_pose=True, reason="hidden_leak_probe_fixture")
SAVED_PLAYER_NODE = move_engine.player_node()

_cur_chain, _ = player_api._player_chain(PID)
_cur_chain_ids = {str(lnk["id"]) for lnk in _cur_chain}
PLAYER_SOURCE_ID = ANCHOR_ID
for _lnk in _cur_chain:
    if _lnk["type"] in ("Structure", "Settlement", "Village", "County", "Fortification"):
        PLAYER_SOURCE_ID = str(_lnk["id"])
        break

# Choose a visible far destination on the same road component (outside COUNTY_ID and player chain)
# for `via` and public-route leak checks.
_far_cands = []
for _fid, _fparent in rows(
    "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type IN ['Fortification', 'Settlement', 'Village'] "
    "RETURN s.id, c.id ORDER BY c.id, s.id"
):
    _fid_s, _fc_s = str(_fid), str(_fparent)
    if _fid_s in (_cur_chain_ids | {PLAYER_SOURCE_ID, ANCHOR_ID, MINE_ID, POINT_ID, STRUCT_ID}):
        continue
    if _fid_s not in _target_comp:
        continue
    _far_cands.append((0 if _fc_s != COUNTY_ID else 1, _fc_s, _fid_s))
_far_cands.sort()
FAR_TARGET_ID = _far_cands[0][2] if _far_cands else ANCHOR_ID

note(
    f"fixture county={COUNTY_ID} lord={LORD_CID} mine={MINE_ID} ({MINE_ORE}, sole={SOLE_MINE_COUNTY}) "
    f"point={POINT_ID} ({POINT_BIOME}) struct={STRUCT_ID} ({STRUCT_KIND}) "
    f"anchor={ANCHOR_ID} far={FAR_TARGET_ID}"
)


# ==============================================================================
# U0. Pre-warm unminted guard: hidden stamp refuses without lazy generation
# ==============================================================================
_pre_mine_blob = blob_of(MINE_ID)
_pre_struct_blob = blob_of(STRUCT_ID)
_pre_mine_kids = [
    r[0] for r in rows(
        "MATCH (m:LocationNode {id: $id})-[:CONTAINS]->(c:LocationNode) RETURN c.id ORDER BY c.id",
        {"id": MINE_ID},
    )
]
_pre_struct_rooms = [
    r[0] for r in rows(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
        "RETURN r.id ORDER BY r.id",
        {"id": STRUCT_ID},
    )
]
_hm_file = wild_map.heightmap_path(STRUCT_ID)
_pre_hm_exists = os.path.exists(_hm_file)

set_blob(MINE_ID, {**strip_visibility_keys(_pre_mine_blob), **HIDDEN_STAMP})
set_blob(STRUCT_ID, {**strip_visibility_keys(_pre_struct_blob), **HIDDEN_STAMP})
check(
    "U0_hidden_ids_unminted",
    sites.hidden_ids(conn) == frozenset({MINE_ID, STRUCT_ID})
    and POINT_ID not in sites.hidden_ids(conn),
    f"got {sorted(sites.hidden_ids(conn))}",
)
_u0_poi_st, _ = call_http_status(world_api.world_poi, MINE_ID)
_u0_bld_st, _ = call_http_status(world_api.world_building, STRUCT_ID)
_u0_ter_st, _ = call_http_status(world_api.world_terrain_wild, STRUCT_ID)
_u0_fac_ex, _ = call_exc_type(wild_map.facts, conn, STRUCT_ID)
_u0_near = open_country._nearest_landmark(conn, POINT_ID, lambda k: bool(k))
_u0_host = open_country.landmark_host_of_point(conn, POINT_ID)
_u0_scene = open_country.scene_landmark_of_point(conn, POINT_ID)
check(
    "U0_refuses_all_lazy_doors",
    (_u0_poi_st, _u0_bld_st, _u0_ter_st, _u0_fac_ex, _u0_near, _u0_host, _u0_scene)
    == (404, 404, 404, "LookupError", None, None, None),
    f"got {(_u0_poi_st, _u0_bld_st, _u0_ter_st, _u0_fac_ex, _u0_near, _u0_host, _u0_scene)}",
)
_post_mine_kids = [
    r[0] for r in rows(
        "MATCH (m:LocationNode {id: $id})-[:CONTAINS]->(c:LocationNode) RETURN c.id ORDER BY c.id",
        {"id": MINE_ID},
    )
]
_post_struct_rooms = [
    r[0] for r in rows(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
        "RETURN r.id ORDER BY r.id",
        {"id": STRUCT_ID},
    )
]
check(
    "U0_no_lazy_nodes_or_heightmap_minted",
    _post_mine_kids == _pre_mine_kids
    and _post_struct_rooms == _pre_struct_rooms
    and os.path.exists(_hm_file) == _pre_hm_exists,
    f"mine_kids={_post_mine_kids} rooms={_post_struct_rooms} hm={os.path.exists(_hm_file)}",
)

# Entering the visible wilderness point while its landmark is unminted + hidden enters bare
# `{point}_scene` without minting any rooms on `STRUCT_ID`.
_u0_pop = open_country.place_of_point(conn, POINT_ID)
_post_pop_struct_rooms = [
    r[0] for r in rows(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
        "RETURN r.id ORDER BY r.id",
        {"id": STRUCT_ID},
    )
]
check(
    "U0_place_of_point_enters_bare_scene_without_minting_landmark",
    _u0_pop == POINT_SCENE_ID and _post_pop_struct_rooms == _pre_struct_rooms,
    f"place_of_point={_u0_pop} struct_rooms={_post_pop_struct_rooms}",
)

# Restore pre-stamp blobs and warm idempotent lazy structures once so Stages S0, S2, S3
# compare settled, byte-identical payloads.
set_blob(MINE_ID, strip_visibility_keys(_pre_mine_blob))
set_blob(STRUCT_ID, strip_visibility_keys(_pre_struct_blob))
conn.__dict__.pop("_sov_forged_sites_world", None)

# P5c (7fa0fbbb) leaves unworked forged Mines bare in ensure_poi_structures; bypass that
# gate only during fixture warming so MINE_CHILD_STRUCTS exists for child-hiding checks
# while COUNTY_ID stays unworked for S0/S1/S2 mine_works offer checks.
_real_forged_sites = sites.world_has_forged_sites
sites.world_has_forged_sites = lambda _c: False
try:
    _warm_poi = world_api.world_poi(MINE_ID)
finally:
    sites.world_has_forged_sites = _real_forged_sites
_warm_place = open_country.place_of_point(conn, POINT_ID)
_warm_bld = world_api.world_building(STRUCT_ID)
_warm_ter = world_api.world_terrain_wild(STRUCT_ID)
open_country.ensure_point_scene(conn, POINT_ID)
world_api.world_building(POINT_SCENE_ID)

ORIG_MINE_BLOB = strip_visibility_keys(blob_of(MINE_ID))
ORIG_STRUCT_BLOB = strip_visibility_keys(blob_of(STRUCT_ID))
set_blob(MINE_ID, ORIG_MINE_BLOB)
set_blob(STRUCT_ID, ORIG_STRUCT_BLOB)
conn.__dict__.pop("_sov_forged_sites_world", None)

ORIG_PLACE_BLOBS_NO_CHAR = {
    _psid: {k: v for k, v in blob_of(_psid).items() if k != "character"}
    for _psid in PLACE_IDS
}


def reset_place_characters():
    for _psid in PLACE_IDS:
        set_blob(_psid, copy.deepcopy(ORIG_PLACE_BLOBS_NO_CHAR[_psid]))


MINE_CHILD_STRUCTS = sorted(
    str(r[0]) for r in rows(
        "MATCH (m:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN s.id ORDER BY s.id",
        {"id": MINE_ID},
    )
)
MINE_CHILD_ROOMS = sorted(
    str(r[0]) for r in rows(
        "MATCH (m:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode {type: 'Room'}) RETURN rm.id ORDER BY rm.id",
        {"id": MINE_ID},
    )
)
STRUCT_CHILD_ROOMS = sorted(
    str(r[0]) for r in rows(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(rm:LocationNode {type: 'Room'}) "
        "RETURN rm.id ORDER BY rm.id",
        {"id": STRUCT_ID},
    )
)
check(
    "U0_warm_settled_structures",
    open_country.place_of_point(conn, POINT_ID) == STRUCT_ID
    and bool(MINE_CHILD_STRUCTS)
    and bool(STRUCT_CHILD_ROOMS),
    f"place={open_country.place_of_point(conn, POINT_ID)} mine_structs={MINE_CHILD_STRUCTS} "
    f"struct_rooms={STRUCT_CHILD_ROOMS}",
)

ALL_HIDDEN_TOKENS = frozenset(
    {MINE_ID, STRUCT_ID}
    | set(MINE_CHILD_STRUCTS)
    | set(MINE_CHILD_ROOMS)
    | set(STRUCT_CHILD_ROOMS)
)

# Find a resident soul of COUNTY_ID (or any non-player soul whose home_id we can restore) for
# `town_character.facts_for_char` checks.
_res_rows = []
if PLACE_IDS:
    _res_rows = rows(
        "MATCH (c:Character) WHERE c.home_id IN $pids AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, c.home_id ORDER BY c.id LIMIT 1",
        {"pids": PLACE_IDS},
    )
if not _res_rows:
    _res_rows = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, coalesce(c.home_id, '') ORDER BY c.id LIMIT 1"
    )
PROBE_CHAR_ID = str(_res_rows[0][0]) if _res_rows else ""
PROBE_CHAR_ORIG_HOME = str(_res_rows[0][1] or "") if _res_rows else ""

# Settle RouteEngine and wild_map caches once before Stage S0; NEVER call `route_engine.reload()`
# or `wild_map.reset_caches()` between S0 -> S1 -> S2 so automatic cache refresh is proven.
reset_place_characters()
route_engine.reload()
wild_map.reset_caches()


def capture_visible_snapshot():
    """Call all four reader groups when sites are visible and return a canonical deterministic dict."""
    # Group 1: world_api
    ow = world_api.world_overworld()
    ow_loc_ids = sorted(str(loc["id"]) for loc in ow["locations"])
    ow_roads = sorted((str(r["from"]), str(r["to"]), int(r["cost"] or 0)) for r in ow["roads"])
    ow_contains = sorted((str(pair[0]), str(pair[1])) for pair in ow["contains"])
    _lm = ow.get("landmass_of") or {}
    ow_landmass = sorted((str(k), str(v)) for k, v in (_lm.items() if isinstance(_lm, dict) else enumerate(_lm)))

    co = world_api.world_county(COUNTY_ID)
    co_member_ids = sorted(str(m["id"]) for m in co["members"])
    co_pt = next((m for m in co["members"] if m["id"] == POINT_ID), None)
    co_pt_structs = sorted(str(s["id"]) for s in (co_pt["structures"] if co_pt else []))
    co_pt_holds = sorted(
        (str(h["id"]), bool(h.get("hosts"))) for h in ((co_pt or {}).get("holds") or [])
    )
    co_roads = sorted((str(r["from"]), str(r["to"]), int(r["cost"] or 0)) for r in co["roads"])
    co_mine_direct_st, _ = call_http_status(world_api.world_county, MINE_ID)
    co_struct_direct_st, _ = call_http_status(world_api.world_county, STRUCT_ID)

    poi_mine = world_api.world_poi(MINE_ID)
    poi_struct_ids = sorted(str(s["id"]) for s in poi_mine["structures"])

    bld_struct = world_api.world_building(STRUCT_ID)
    bld_point = world_api.world_building(POINT_ID)
    bld_mine = world_api.world_building(MINE_CHILD_STRUCTS[0])
    ter_resp = world_api.world_terrain_wild(STRUCT_ID)

    # Group 2: open_country & wild_map
    oc_near = open_country._nearest_landmark(conn, POINT_ID, lambda k: bool(k))
    oc_host = open_country.landmark_host_of_point(conn, POINT_ID)
    oc_scene = open_country.scene_landmark_of_point(conn, POINT_ID)
    oc_place = open_country.place_of_point(conn, POINT_ID)
    wm_facts = wild_map.facts(conn, STRUCT_ID)
    wm_roads = sorted((a, b, cost) for a, b, cost, _pts in wild_map.world_roads(conn))
    wm_bearings_mine = [round(b, 4) for b in wild_map.road_bearings_near(conn, MINE_X, MINE_Y, reach=2.0)]
    wm_bearings_pt = [round(b, 4) for b in wild_map.road_bearings_near(conn, POINT_X, POINT_Y, reach=2.0)]

    # Group 3: RouteEngine, travel_api, player_api, move_engine
    re_res = {}
    for q in (MINE_ID, STRUCT_ID, POINT_ID, MINE_CHILD_STRUCTS[0]):
        got = route_engine.resolve_location(q)
        re_res[q] = (got["id"], got["type"]) if got else None
    re_routes = {}
    for q in (MINE_ID, STRUCT_ID, POINT_ID):
        rt = route_engine.get_route_between(ANCHOR_ID, q, mode="foot")
        re_routes[q] = (bool(rt.get("success")), round(float(rt.get("total_time_minutes") or 0.0), 4))

    tr_plans = {}
    tr_previews = {}
    for q in (MINE_ID, STRUCT_ID, POINT_ID):
        st_b, val_b = call_http_status(
            travel_api._build_plan, travel_api.PlanBody(target_id=q, mode="horse")
        )
        tr_plans[q] = (st_b, bool(val_b.get("trivial")) if st_b == 200 else val_b)
        st_p, val_p = call_http_status(
            travel_api.plan_preview, travel_api.PlanBody(target_id=q, mode="horse")
        )
        tr_previews[q] = (st_p, bool(val_p.get("trivial")) if st_p == 200 else val_p)

    chain_now, _ = player_api._player_chain(PID)
    pa_trips = {}
    pa_walks = {}
    for q in (MINE_ID, STRUCT_ID, POINT_ID):
        st_t, val_t = call_http_status(player_api.simple_trip, chain_now, q, mode="foot")
        pa_trips[q] = (st_t, int(val_t["minutes"]) if st_t == 200 else val_t)
        pa_walks[q] = player_api.player_walk(q, mode="foot")

    me_resolved = {}
    me_placed = {}
    for q in (MINE_ID, STRUCT_ID, POINT_ID, MINE_CHILD_STRUCTS[0]):
        me_resolved[q] = move_engine.resolve_target(q)
    for q in (MINE_ID, STRUCT_ID, POINT_ID):
        me_placed[q] = move_engine.place_player(q, reason="hidden_leak_probe_vis")
        move_engine.place_player(SAVED_PLAYER_NODE, reason="hidden_leak_probe_restore")

    # Group 4: town_character & towns_book (and towns_api when COUNTY_ID is player's seat)
    tc_of = {sid: town_character.of(conn, sid) for sid in PLACE_IDS}
    tc_facts = {sid: town_character.facts(conn, sid) for sid in PLACE_IDS}
    tc_char_facts = town_character.facts_for_char(conn, PROBE_CHAR_ID) if PROBE_CHAR_ID else []
    tb_view = towns_book.view(conn, LORD_CID)
    tb_places = {sid: towns_book.place_view(conn, LORD_CID, sid) for sid in PLACE_IDS}
    ta_book = towns_api.get_towns_book() if COUNTY_ID == _player_seat_county else None
    ta_places = (
        {sid: towns_api.get_towns_place(sid) for sid in PLACE_IDS}
        if COUNTY_ID == _player_seat_county
        else None
    )

    return {
        "g1": {
            "ow_loc_ids": ow_loc_ids,
            "ow_roads": ow_roads,
            "ow_contains": ow_contains,
            "ow_landmass": ow_landmass,
            "co_member_ids": co_member_ids,
            "co_pt_structs": co_pt_structs,
            "co_pt_holds": co_pt_holds,
            "co_roads": co_roads,
            "co_mine_direct_st": co_mine_direct_st,
            "co_struct_direct_st": co_struct_direct_st,
            "poi_mine_id": poi_mine["poi_id"],
            "poi_struct_ids": poi_struct_ids,
            "bld_struct_id": bld_struct["building"]["id"],
            "bld_struct_rooms": sorted(str(r["id"]) for r in bld_struct["rooms"]),
            "bld_struct_parent": (bld_struct.get("parent") or {}).get("id"),
            "bld_point_id": bld_point["building"]["id"],
            "bld_mine_id": bld_mine["building"]["id"],
            "ter_path": os.path.abspath(str(ter_resp.path)),
            "ter_exists": os.path.exists(str(ter_resp.path)),
        },
        "g2": {
            "oc_near": oc_near,
            "oc_host": oc_host,
            "oc_scene": oc_scene,
            "oc_place": oc_place,
            "wm_host": wm_facts["host"],
            "wm_point": wm_facts["point"],
            "wm_kind": wm_facts["kind"],
            "wm_form": wm_facts["form"],
            "wm_roads": wm_roads,
            "wm_bearings_mine": wm_bearings_mine,
            "wm_bearings_pt": wm_bearings_pt,
        },
        "g3": {
            "re_res": re_res,
            "re_routes": re_routes,
            "tr_plans": tr_plans,
            "tr_previews": tr_previews,
            "pa_trips": pa_trips,
            "pa_walks": pa_walks,
            "me_resolved": me_resolved,
            "me_placed": me_placed,
        },
        "g4": {
            "tc_of": tc_of,
            "tc_facts": tc_facts,
            "tc_char_facts": tc_char_facts,
            "tb_view": tb_view,
            "tb_places": tb_places,
            "ta_book": ta_book,
            "ta_places": ta_places,
        },
    }


# ==============================================================================
# S0. Pre-stamp baseline (no hidden flag anywhere)
# ==============================================================================
check("S0_hidden_ids_empty", sites.hidden_ids(conn) == frozenset())
# The baseline is taken under a FORGED world's rules, as every later snapshot is (stamping one hidden site
# makes the copy a forged world, and P5's work_sites answers an old world's works by the old rules): so
# S0 and S2 compare like with like (11-15: woodcutter/fishery rows with no site differed across the two).
snap_legacy = capture_visible_snapshot()   # the old world, for S3 (stamps removed again)
conn.__dict__["_sov_forged_sites_world"] = True
snap_before = capture_visible_snapshot()

check(
    "S0_g1_visible_in_overworld_and_county",
    MINE_ID in snap_before["g1"]["ow_loc_ids"]
    and POINT_ID in snap_before["g1"]["ow_loc_ids"]
    and any(MINE_ID in (a, b) for a, b, _c in snap_before["g1"]["ow_roads"])
    and any(POINT_ID in (a, b) for a, b, _c in snap_before["g1"]["ow_roads"])
    and MINE_ID in snap_before["g1"]["co_member_ids"]
    and POINT_ID in snap_before["g1"]["co_member_ids"]
    and snap_before["g1"]["co_pt_structs"] == [STRUCT_ID]
    and snap_before["g1"]["co_mine_direct_st"] == 400
    and snap_before["g1"]["co_struct_direct_st"] == 400
    and snap_before["g1"]["poi_struct_ids"] == MINE_CHILD_STRUCTS
    and snap_before["g1"]["bld_struct_id"] == STRUCT_ID
    and snap_before["g1"]["bld_point_id"] == STRUCT_ID
    and snap_before["g1"]["bld_struct_parent"] == POINT_ID
    and snap_before["g1"]["ter_exists"],
)
check(
    "S0_g2_visible_in_open_country_and_wild_map",
    snap_before["g2"]["oc_near"] == STRUCT_ID
    and (snap_before["g2"]["oc_host"] == STRUCT_ID if STRUCT_IS_HOST else True)
    and (snap_before["g2"]["oc_scene"] == STRUCT_ID if STRUCT_IS_SCENE else True)
    and snap_before["g2"]["oc_place"] == STRUCT_ID
    and snap_before["g2"]["wm_host"] == STRUCT_ID
    and snap_before["g2"]["wm_point"] == POINT_ID
    and any(MINE_ID in (a, b) for a, b, _c in snap_before["g2"]["wm_roads"])
    and any(POINT_ID in (a, b) for a, b, _c in snap_before["g2"]["wm_roads"]),
)
check(
    "S0_g3_visible_in_routing_travel_move",
    all(snap_before["g3"]["re_res"][q] is not None for q in snap_before["g3"]["re_res"])
    and all(snap_before["g3"]["re_routes"][q][0] for q in snap_before["g3"]["re_routes"])
    and all(snap_before["g3"]["tr_plans"][q][0] == 200 for q in snap_before["g3"]["tr_plans"])
    and all(snap_before["g3"]["tr_previews"][q][0] == 200 for q in snap_before["g3"]["tr_previews"])
    and all(snap_before["g3"]["pa_trips"][q][0] == 200 for q in snap_before["g3"]["pa_trips"])
    and all(snap_before["g3"]["pa_walks"][q]["reason"] != "no_road" for q in snap_before["g3"]["pa_walks"]),
)
if SOLE_MINE_COUNTY and PRIMARY_VILLAGE_ID:
    _s0_vil_offers = {
        o["key"] for o in snap_before["g4"]["tb_places"][PRIMARY_VILLAGE_ID]["works"]["offers"]
    }
    check(
        "S0_g4_village_offers_mine_works_when_visible",
        "mine_works" in _s0_vil_offers,
        f"offers={sorted(_s0_vil_offers)}",
    )


# ==============================================================================
# S1. Stamp hidden_at_forge: True (no `found`, worked_at_birth: False) on both
# ==============================================================================
set_blob(MINE_ID, {**ORIG_MINE_BLOB, **HIDDEN_STAMP})
set_blob(STRUCT_ID, {**ORIG_STRUCT_BLOB, **HIDDEN_STAMP})

_s1_hidden = sites.hidden_ids(conn)
check(
    "S1_hidden_ids_exact",
    _s1_hidden == frozenset({MINE_ID, STRUCT_ID}) and POINT_ID not in _s1_hidden,
    f"expected {[MINE_ID, STRUCT_ID]}, got {sorted(_s1_hidden)}",
)

# ---- Group (1): world_api overworld / county / poi / building / terrain ------
_s1_ow = world_api.world_overworld()
_s1_ow_ids = {str(loc["id"]) for loc in _s1_ow["locations"]}
check(
    "S1_g1_overworld_no_hidden_leak_and_keeps_open_country",
    leaked_tokens(_s1_ow, ALL_HIDDEN_TOKENS) == []
    and POINT_ID in _s1_ow_ids,
    f"leaked={leaked_tokens(_s1_ow, ALL_HIDDEN_TOKENS)} point_in_ow={POINT_ID in _s1_ow_ids}",
)

_s1_co = world_api.world_county(COUNTY_ID)
_s1_co_pt = next((m for m in _s1_co["members"] if m["id"] == POINT_ID), None)
check(
    "S1_g1_county_no_hidden_leak_and_point_empty_of_landmark",
    leaked_tokens(_s1_co, ALL_HIDDEN_TOKENS) == []
    and _s1_co_pt is not None
    and _s1_co_pt.get("structures") == []
    and _s1_co_pt.get("holds") == [],
    f"leaked={leaked_tokens(_s1_co, ALL_HIDDEN_TOKENS)} pt={_s1_co_pt!r}",
)

# Verify world_county strips hidden road destinations inside a town's `blob.setting.roads` (`to_id`).
if PRIMARY_VILLAGE_ID:
    _vil_orig_blob = blob_of(PRIMARY_VILLAGE_ID)
    _vil_test_blob = copy.deepcopy(_vil_orig_blob)
    _vil_setting = dict(_vil_test_blob.get("setting") or {})
    _vil_roads = list(_vil_setting.get("roads") or [])
    _vil_roads.append({"to_id": MINE_ID, "bearing_deg": 90.0, "kings": False})
    _vil_roads.append({"to_id": STRUCT_ID, "bearing_deg": 180.0, "kings": False})
    _vil_setting["roads"] = _vil_roads
    _vil_test_blob["setting"] = _vil_setting
    set_blob(PRIMARY_VILLAGE_ID, _vil_test_blob)
    try:
        _co_setting_chk = world_api.world_county(COUNTY_ID)
        check(
            "S1_g1_county_setting_roads_filtered",
            leaked_tokens(_co_setting_chk, ALL_HIDDEN_TOKENS) == [],
            f"leaked={leaked_tokens(_co_setting_chk, ALL_HIDDEN_TOKENS)}",
        )
    finally:
        set_blob(PRIMARY_VILLAGE_ID, _vil_orig_blob)

_ctrl_co_st, _ctrl_co_det = call_http_status(world_api.world_county, NONEXISTENT_ID)
for _hid in (MINE_ID, STRUCT_ID):
    _st, _det = call_http_status(world_api.world_county, _hid)
    check(
        f"S1_g1_county_direct_404_as_nonexistent[{_hid}]",
        _st == _ctrl_co_st == 404 and _det == f"County {_hid} not found",
        f"got ({_st}, {_det!r}) vs ctrl ({_ctrl_co_st}, {_ctrl_co_det!r})",
    )

_ctrl_poi_st, _ctrl_poi_det = call_http_status(world_api.world_poi, NONEXISTENT_ID)
for _hid in (MINE_ID, STRUCT_ID):
    _st, _det = call_http_status(world_api.world_poi, _hid)
    check(
        f"S1_g1_poi_direct_404_as_nonexistent[{_hid}]",
        _st == _ctrl_poi_st == 404 and _det == f"POI {_hid} not found",
        f"got ({_st}, {_det!r}) vs ctrl ({_ctrl_poi_st}, {_ctrl_poi_det!r})",
    )

_ctrl_bld_st, _ctrl_bld_det = call_http_status(world_api.world_building, NONEXISTENT_ID)
for _hid in (STRUCT_ID, MINE_ID):
    _st, _det = call_http_status(world_api.world_building, _hid)
    check(
        f"S1_g1_building_direct_404_as_nonexistent[{_hid}]",
        _st == _ctrl_bld_st == 404 and _det == f"Building {_hid} not found",
        f"got ({_st}, {_det!r}) vs ctrl ({_ctrl_bld_st}, {_ctrl_bld_det!r})",
    )

_s1_bld_pt_st, _s1_bld_pt = call_http_status(world_api.world_building, POINT_ID)
check(
    "S1_g1_building_point_serves_bare_scene_no_hidden_leak",
    _s1_bld_pt_st == 200
    and _s1_bld_pt["building"]["id"] == POINT_SCENE_ID
    and leaked_tokens(_s1_bld_pt, ALL_HIDDEN_TOKENS) == [],
    f"st={_s1_bld_pt_st} id={(_s1_bld_pt or {}).get('building', {}).get('id') if _s1_bld_pt_st == 200 else _s1_bld_pt}",
)

_ctrl_ter_st, _ctrl_ter_det = call_http_status(world_api.world_terrain_wild, NONEXISTENT_ID)
for _hid in (STRUCT_ID, MINE_ID):
    _st, _det = call_http_status(world_api.world_terrain_wild, _hid)
    check(
        f"S1_g1_terrain_wild_404_as_nonexistent[{_hid}]",
        _st == _ctrl_ter_st == 404 and _det == f"No wild host {_hid}: {_hid} is not a Structure",
        f"got ({_st}, {_det!r}) vs ctrl ({_ctrl_ter_st}, {_ctrl_ter_det!r})",
    )

# ---- Group (2): open_country & wild_map --------------------------------------
_ctrl_oc_near = open_country._nearest_landmark(conn, NONEXISTENT_ID, lambda k: bool(k))
_ctrl_oc_host = open_country.landmark_host_of_point(conn, NONEXISTENT_ID)
_ctrl_oc_scene = open_country.scene_landmark_of_point(conn, NONEXISTENT_ID)
check(
    "S1_g2_open_country_nearest_landmark_none",
    open_country._nearest_landmark(conn, POINT_ID, lambda k: bool(k)) == _ctrl_oc_near is None
    and open_country.landmark_host_of_point(conn, POINT_ID) == _ctrl_oc_host is None
    and open_country.scene_landmark_of_point(conn, POINT_ID) == _ctrl_oc_scene is None,
)

_ctrl_pop_ex, _ctrl_pop_msg = call_exc_type(open_country.place_of_point, conn, NONEXISTENT_ID)
_s1_pop_pt = open_country.place_of_point(conn, POINT_ID)
check(
    "S1_g2_place_of_point_returns_bare_scene_not_hidden_landmark",
    _s1_pop_pt == POINT_SCENE_ID and _s1_pop_pt not in ALL_HIDDEN_TOKENS,
    f"got {_s1_pop_pt!r}",
)
for _hid in (STRUCT_ID, MINE_ID):
    _ex, _msg = call_exc_type(open_country.place_of_point, conn, _hid)
    check(
        f"S1_g2_place_of_point_hidden_lookuperror_as_nonexistent[{_hid}]",
        _ex == _ctrl_pop_ex == "LookupError"
        and _msg == f"{_hid} is not a wilderness point",
        f"got ({_ex}, {_msg!r}) vs ctrl ({_ctrl_pop_ex}, {_ctrl_pop_msg!r})",
    )

_ctrl_wm_ex, _ctrl_wm_msg = call_exc_type(wild_map.facts, conn, NONEXISTENT_ID)
for _hid in (STRUCT_ID, MINE_ID):
    _ex, _msg = call_exc_type(wild_map.facts, conn, _hid)
    check(
        f"S1_g2_wild_map_facts_lookuperror_as_nonexistent[{_hid}]",
        _ex == _ctrl_wm_ex == "LookupError" and _msg == f"{_hid} is not a Structure",
        f"got ({_ex}, {_msg!r}) vs ctrl ({_ctrl_wm_ex}, {_ctrl_wm_msg!r})",
    )

_s1_wm_pt_scene = wild_map.facts(conn, POINT_SCENE_ID)
# `_hidden` is wild_map's PRIVATE threading key (the hidden set handed to its own road helpers); the facts dict never
# leaves wild_map.py (only build() reads it) - every other key is still checked for a leak (orchestrator, 11-15)
_s1_wm_pt_scene = {k: v for k, v in _s1_wm_pt_scene.items() if k != "_hidden"}
check(
    "S1_g2_wild_map_point_scene_facts_no_hidden_sibling_leak",
    _s1_wm_pt_scene["host"] == POINT_SCENE_ID
    and leaked_tokens(_s1_wm_pt_scene, ALL_HIDDEN_TOKENS) == []
    and (_s1_wm_pt_scene.get("landmarks") or []) == [],
    f"host={_s1_wm_pt_scene.get('host')!r} want={POINT_SCENE_ID!r} paths={leak_paths(_s1_wm_pt_scene, ALL_HIDDEN_TOKENS)[:12]!r} landmarks={_s1_wm_pt_scene.get('landmarks')!r}",
)

# Notice: NO `wild_map.reset_caches()` call — proves `world_roads` drops hidden edges live
# while preserving the visible wilderness point's open-country roads.
_s1_wm_roads = wild_map.world_roads(conn)
check(
    "S1_g2_wild_map_world_roads_no_hidden_leak",
    leaked_tokens(_s1_wm_roads, ALL_HIDDEN_TOKENS) == []
    and any(POINT_ID in (a, b) for a, b, _c, _pts in _s1_wm_roads)
    and len(_s1_wm_roads) < len(snap_before["g2"]["wm_roads"]),
    f"leaked={leaked_tokens(_s1_wm_roads, ALL_HIDDEN_TOKENS)}",
)
_s1_bearings_mine = wild_map.road_bearings_near(conn, MINE_X, MINE_Y, reach=2.0)
check(
    "S1_g2_road_bearings_near_drops_hidden_mine_spur",
    len(_s1_bearings_mine) <= len(snap_before["g2"]["wm_bearings_mine"]),
)

# ---- Group (3): RouteEngine, travel_api, player_api, move_engine -------------
# Notice: NO `route_engine.reload()` call — proves `RouteEngine._sync_hidden()` refreshes live.
_ctrl_re_loc = route_engine.resolve_location(NONEXISTENT_ID)
for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0], STRUCT_CHILD_ROOMS[0]):
    _got = route_engine.resolve_location(_hid)
    check(
        f"S1_g3_route_engine_resolve_id_none[{_hid}]",
        _got == _ctrl_re_loc is None,
        f"got {_got!r}",
    )

_s1_re_pt = route_engine.resolve_location(POINT_ID)
check(
    "S1_g3_route_engine_keeps_parent_point_routable",
    _s1_re_pt is not None and _s1_re_pt.get("id") == POINT_ID,
    f"got {_s1_re_pt!r}",
)

for _qname in (MINE_NAME, STRUCT_NAME):
    if _qname:
        _got_n = route_engine.resolve_location(_qname)
        check(
            f"S1_g3_route_engine_resolve_name_no_leak[{_qname}]",
            _got_n is None or _got_n.get("id") not in ALL_HIDDEN_TOKENS,
            f"got {_got_n!r}",
        )

check(
    "S1_g3_route_engine_graph_excludes_hidden",
    (set(route_engine.locations.keys()) & ALL_HIDDEN_TOKENS) == set()
    and (set(route_engine.G.nodes) & ALL_HIDDEN_TOKENS) == set()
    and leaked_tokens(route_engine.inns, ALL_HIDDEN_TOKENS) == []
    and leaked_tokens(route_engine.tollgates, ALL_HIDDEN_TOKENS) == []
    and leaked_tokens(route_engine.toll_edges, ALL_HIDDEN_TOKENS) == [],
)

_ctrl_rt_tgt = route_engine.get_route_between(ANCHOR_ID, NONEXISTENT_ID, mode="foot")
_ctrl_rt_src = route_engine.get_route_between(NONEXISTENT_ID, ANCHOR_ID, mode="foot")
for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0]):
    _rt_t = route_engine.get_route_between(ANCHOR_ID, _hid, mode="foot")
    _rt_s = route_engine.get_route_between(_hid, ANCHOR_ID, mode="foot")
    check(
        f"S1_g3_get_route_between_refused_as_nonexistent[{_hid}]",
        _rt_t == {"success": False, "error": f"Target location '{_hid}' not found."}
        and _ctrl_rt_tgt == {"success": False, "error": f"Target location '{NONEXISTENT_ID}' not found."}
        and _rt_s == {"success": False, "error": f"Source location '{_hid}' not found."}
        and _ctrl_rt_src == {"success": False, "error": f"Source location '{NONEXISTENT_ID}' not found."},
        f"tgt={_rt_t!r} src={_rt_s!r}",
    )

_pub_rt = route_engine.get_route_between(ANCHOR_ID, FAR_TARGET_ID, mode="mounted")
check(
    "S1_g3_public_route_no_hidden_leak",
    leaked_tokens(_pub_rt, ALL_HIDDEN_TOKENS) == [],
    f"leaked={leaked_tokens(_pub_rt, ALL_HIDDEN_TOKENS)}",
)

_ctrl_bp_st, _ctrl_bp_det = call_http_status(
    travel_api._build_plan, travel_api.PlanBody(target_id=NONEXISTENT_ID, mode="horse")
)
_ctrl_pp_st, _ctrl_pp_det = call_http_status(
    travel_api.plan_preview, travel_api.PlanBody(target_id=NONEXISTENT_ID, mode="horse")
)
for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0]):
    _bp_st, _bp_det = call_http_status(
        travel_api._build_plan, travel_api.PlanBody(target_id=_hid, mode="horse")
    )
    _pp_st, _pp_det = call_http_status(
        travel_api.plan_preview, travel_api.PlanBody(target_id=_hid, mode="horse")
    )
    check(
        f"S1_g3_travel_plan_target_404_as_nonexistent[{_hid}]",
        _bp_st == _ctrl_bp_st == 404
        and _bp_det == _ctrl_bp_det == {"reason": "no_target", "message": "That destination is not known."}
        and _pp_st == _ctrl_pp_st == 404
        and _pp_det == _ctrl_pp_det,
        f"plan=({_bp_st}, {_bp_det!r}) prev=({_pp_st}, {_pp_det!r})",
    )

if FAR_TARGET_ID != PLAYER_SOURCE_ID:
    _ctrl_via_st, _ctrl_via_det = call_http_status(
        travel_api._build_plan,
        travel_api.PlanBody(target_id=FAR_TARGET_ID, mode="horse", via=NONEXISTENT_ID),
    )
    for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0]):
        _via_st, _via_det = call_http_status(
            travel_api._build_plan,
            travel_api.PlanBody(target_id=FAR_TARGET_ID, mode="horse", via=_hid),
        )
        check(
            f"S1_g3_travel_plan_via_404_as_nonexistent[{_hid}]",
            _via_st == _ctrl_via_st == 404
            and _via_det == _ctrl_via_det == {"reason": "no_route_via", "message": "No road bends that way."},
            f"got ({_via_st}, {_via_det!r}) vs ctrl ({_ctrl_via_st}, {_ctrl_via_det!r})",
        )
    _far_prev_st, _far_prev = call_http_status(
        travel_api.plan_preview, travel_api.PlanBody(target_id=FAR_TARGET_ID, mode="horse")
    )
    check(
        "S1_g3_far_plan_preview_no_hidden_leak",
        _far_prev_st == 200 and leaked_tokens(_far_prev, ALL_HIDDEN_TOKENS) == [],
        f"st={_far_prev_st} leaked={leaked_tokens(_far_prev, ALL_HIDDEN_TOKENS)}",
    )

_s1_chain, _ = player_api._player_chain(PID)
_ctrl_st_code, _ctrl_st_det = call_http_status(
    player_api.simple_trip, _s1_chain, NONEXISTENT_ID, mode="foot"
)
_ctrl_walk = player_api.player_walk(NONEXISTENT_ID, mode="foot")
_ctrl_ptrav_code, _ctrl_ptrav_det = call_http_status(
    player_api.player_travel, player_api.PlayerTravelBody(target_id=NONEXISTENT_ID, mode="foot")
)
for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0], STRUCT_CHILD_ROOMS[0]):
    _st_code, _st_det = call_http_status(player_api.simple_trip, _s1_chain, _hid, mode="foot")
    _wk = player_api.player_walk(_hid, mode="foot")
    _pt_code, _pt_det = call_http_status(
        player_api.player_travel, player_api.PlayerTravelBody(target_id=_hid, mode="foot")
    )
    check(
        f"S1_g3_player_trip_walk_travel_refused_as_nonexistent[{_hid}]",
        _st_code == _ctrl_st_code == 404
        and _st_det == f"Destination {_hid} not found"
        and _ctrl_st_det == f"Destination {NONEXISTENT_ID} not found"
        and _wk == _ctrl_walk == {"walk": False, "minutes": None, "same_place": False, "reason": "no_road"}
        and _pt_code == _ctrl_ptrav_code == 404
        and _pt_det == f"Destination {_hid} not found",
        f"trip=({_st_code},{_st_det!r}) walk={_wk!r} travel=({_pt_code},{_pt_det!r})",
    )

_s1_hud = player_api.player_hud(map=0)
_s1_where = player_api.player_whereabouts(PID)
check(
    "S1_g3_player_hud_and_whereabouts_no_hidden_leak",
    leaked_tokens(_s1_hud, ALL_HIDDEN_TOKENS) == []
    and leaked_tokens(_s1_where, ALL_HIDDEN_TOKENS) == [],
)

_ctrl_res_ex, _ctrl_res_msg = call_exc_type(move_engine.resolve_target, NONEXISTENT_ID)
_ctrl_plc_ex, _ctrl_plc_msg = call_exc_type(
    move_engine.place_player, NONEXISTENT_ID, reason="hidden_leak_probe"
)
_ctrl_mov_ex, _ctrl_mov_msg = call_exc_type(
    move_engine.move_player, NONEXISTENT_ID, charge_minutes=False, run_schedule=False
)
_move_targets = [MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0], STRUCT_CHILD_ROOMS[0]]
if MINE_CHILD_ROOMS:
    _move_targets.append(MINE_CHILD_ROOMS[0])
for _hid in _move_targets:
    _r_ex, _r_msg = call_exc_type(move_engine.resolve_target, _hid)
    _p_ex, _p_msg = call_exc_type(move_engine.place_player, _hid, reason="hidden_leak_probe")
    _m_ex, _m_msg = call_exc_type(
        move_engine.move_player, _hid, charge_minutes=False, run_schedule=False
    )
    check(
        f"S1_g3_move_engine_refused_as_nonexistent[{_hid}]",
        _r_ex == _ctrl_res_ex == "MoveTargetMissing"
        and _r_msg == f"no such place: {_hid}"
        and _ctrl_res_msg == f"no such place: {NONEXISTENT_ID}"
        and _p_ex == _ctrl_plc_ex == "MoveTargetMissing"
        and _p_msg == f"no such place: {_hid}"
        and _m_ex == _ctrl_mov_ex == "MoveTargetMissing"
        and _m_msg == f"no such place: {_hid}"
        and move_engine.player_node() == SAVED_PLAYER_NODE,
        f"resolve=({_r_ex},{_r_msg!r}) place=({_p_ex},{_p_msg!r}) move=({_m_ex},{_m_msg!r})",
    )

_s1_pt_room, _s1_pt_rtype, _s1_pt_from = move_engine.resolve_target(POINT_ID)
check(
    "S1_g3_move_engine_point_enters_bare_scene_not_hidden_landmark",
    _s1_pt_rtype == "Room"
    and _s1_pt_from == POINT_ID
    and _s1_pt_room == open_country.scene_room_id(POINT_SCENE_ID)
    and _s1_pt_room not in ALL_HIDDEN_TOKENS,
    f"got {(_s1_pt_room, _s1_pt_rtype, _s1_pt_from)!r}",
)

# ---- Group (4): town_character & towns_book ----------------------------------
for _hid in (MINE_ID, STRUCT_ID):
    check(
        f"S1_g4_direct_town_character_and_book_refused[{_hid}]",
        town_character.of(conn, _hid) == town_character.of(conn, NONEXISTENT_ID) is None
        and town_character.facts(conn, _hid) == town_character.facts(conn, NONEXISTENT_ID) == []
        and towns_book.place_view(conn, LORD_CID, _hid)
        == towns_book.place_view(conn, LORD_CID, NONEXISTENT_ID)
        is None,
    )
if COUNTY_ID == _player_seat_county:
    _ctrl_tp_st, _ = call_http_status(towns_api.get_towns_place, NONEXISTENT_ID)
    for _hid in (MINE_ID, STRUCT_ID):
        _tp_st, _ = call_http_status(towns_api.get_towns_place, _hid)
        check(
            f"S1_g4_towns_api_place_404_as_nonexistent[{_hid}]",
            _tp_st == _ctrl_tp_st == 404,
            f"got {_tp_st} vs {_ctrl_tp_st}",
        )

_s1_tb_view = towns_book.view(conn, LORD_CID)
_s1_tb_places = {sid: towns_book.place_view(conn, LORD_CID, sid) for sid in PLACE_IDS}
check(
    "S1_g4_towns_book_view_and_place_view_no_hidden_leak",
    leaked_tokens(_s1_tb_view, ALL_HIDDEN_TOKENS) == []
    and leaked_tokens(_s1_tb_places, ALL_HIDDEN_TOKENS) == [],
    f"view_leaks={leaked_tokens(_s1_tb_view, ALL_HIDDEN_TOKENS)} "
    f"place_leaks={leaked_tokens(_s1_tb_places, ALL_HIDDEN_TOKENS)}",
)

if SOLE_MINE_COUNTY and PRIMARY_VILLAGE_ID:
    from db import work_sites as _ws
    _s1_vil_works = _s1_tb_places[PRIMARY_VILLAGE_ID]["works"]
    _s1_vil_offers = {o["key"] for o in _s1_vil_works["offers"]}
    _s0_vil_barred = int(snap_before["g4"]["tb_places"][PRIMARY_VILLAGE_ID]["works"]["barred"])
    # S1 hides BOTH MINE_ID and STRUCT_ID: when STRUCT_ID is the county's sole site for an
    # extractive work (e.g. Hunter's Cabin -> ind:hunting_lodge), R3-evenly (74964473) leaves
    # that work out of offers too, with no barred-count oracle.
    _expected_dropped = {"mine_works", "ind:mine"}
    _struct_ind = _ws._site_ind_kind({"kind": STRUCT_KIND})
    if _struct_ind:
        _other_vis = any(
            _ws._site_ind_kind(s) == _struct_ind and s["id"] not in _s1_hidden
            for s in sites.county_sites(conn, COUNTY_ID)
        )
        if not _other_vis:
            _expected_dropped |= {
                k for k, ind_k in _ws.EXTRACTIVE_KEYS.items() if ind_k == _struct_ind
            }
    check(
        "S1_g4_village_mine_works_barred_while_mine_hidden",
        "mine_works" not in _s1_vil_offers
        and "ind:mine" not in _s1_vil_offers
        and not (_expected_dropped & _s1_vil_offers)
        # R3 EVENLY (P5 fix H2): the hidden sites' works are LEFT OUT and never counted - the page is
        # exactly the one it was, less those works (no one-bit oracle in the barred count)
        and int(_s1_vil_works["barred"]) == _s0_vil_barred
        and _s1_vil_offers == _s0_vil_offers - _expected_dropped,
        f"offers={sorted(_s1_vil_offers)} (was {sorted(_s0_vil_offers)}) dropped={sorted(_expected_dropped)} "
        f"barred={_s1_vil_works['barred']} (was {_s0_vil_barred})",
    )

# Test `town_character` healing of a stored character that names a hidden-only mine trade,
# and `facts_for_char` returning `[]` when a soul's `home_id` points at a hidden site.
if SOLE_MINE_COUNTY and PRIMARY_VILLAGE_ID:
    _vil_char_orig_blob = blob_of(PRIMARY_VILLAGE_ID)
    try:
        _base_ch = copy.deepcopy(town_character.of(conn, PRIMARY_VILLAGE_ID))
        _planted_ch = copy.deepcopy(_base_ch)
        _planted_ch["trade"] = {
            "kind": "mine",
            "name": town_character._trade_display_name("mine", MINE_ORE),
        }
        _patched_blob = copy.deepcopy(_vil_char_orig_blob)
        _patched_blob["character"] = _planted_ch
        set_blob(PRIMARY_VILLAGE_ID, _patched_blob)

        _healed_ch = town_character.of(conn, PRIMARY_VILLAGE_ID)
        _healed_facts = town_character.facts(conn, PRIMARY_VILLAGE_ID)
        check(
            "S1_g4_town_character_heals_hidden_mine_trade",
            isinstance(_healed_ch, dict)
            and _healed_ch.get("trade", {}).get("kind") != "mine"
            and "mining" not in " ".join(_healed_facts).lower()
            and leaked_tokens(_healed_facts, ALL_HIDDEN_TOKENS) == [],
            f"healed={_healed_ch!r} facts={_healed_facts!r}",
        )
    finally:
        set_blob(PRIMARY_VILLAGE_ID, _vil_char_orig_blob)

if PROBE_CHAR_ID:
    try:
        for _hid in (MINE_ID, STRUCT_ID, MINE_CHILD_STRUCTS[0]):
            conn.execute(
                "MATCH (c:Character {id: $cid}) SET c.home_id = $h",
                {"cid": PROBE_CHAR_ID, "h": _hid},
            )
            _ffc_hid = town_character.facts_for_char(conn, PROBE_CHAR_ID)
            check(
                f"S1_g4_facts_for_char_hidden_home_empty[{_hid}]",
                _ffc_hid == [],
                f"got {_ffc_hid!r}",
            )
    finally:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.home_id = $h",
            {"cid": PROBE_CHAR_ID, "h": PROBE_CHAR_ORIG_HOME},
        )


# ==============================================================================
# S2. Stamp `found: True` (`sites.FOUND_KEY`) on BOTH; verify every path returns
# ==============================================================================
set_blob(MINE_ID, {**ORIG_MINE_BLOB, **HIDDEN_STAMP, sites.FOUND_KEY: True})
set_blob(STRUCT_ID, {**ORIG_STRUCT_BLOB, **HIDDEN_STAMP, sites.FOUND_KEY: True})
reset_place_characters()

# Do NOT call `route_engine.reload()` or `wild_map.reset_caches()` here: `capture_visible_snapshot`
# exercises `RouteEngine.resolve_location` / `get_route_between` and `wild_map.world_roads` directly
# to prove they refresh automatically once `sites.FOUND_KEY` is stamped.
check("S2_hidden_ids_empty_after_found", sites.hidden_ids(conn) == frozenset())
snap_found = capture_visible_snapshot()

check("S2_g1_world_api_restored", snap_found["g1"] == snap_before["g1"])
check("S2_g2_open_country_and_wild_map_restored", snap_found["g2"] == snap_before["g2"])
check("S2_g3_route_engine_refreshes_and_travel_move_restored", snap_found["g3"] == snap_before["g3"])
def _first_diff(a, b, path=""):
    """Where two snapshots first part (for the failure line)."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if a.get(k) != b.get(k):
                return _first_diff(a.get(k), b.get(k), f"{path}.{k}")
        return ""
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return _first_diff(x, y, f"{path}[{i}]")
        return ""
    return f"{path}: {str(a)[:300]} != {str(b)[:300]}" if a != b else ""


check("S2_g4_town_character_and_towns_book_restored", snap_found["g4"] == snap_before["g4"],
      _first_diff(snap_found["g4"], snap_before["g4"]))

# Also verify that once `MINE_ID` is found, a stored `"mine"` character on `PRIMARY_VILLAGE_ID`
# is no longer treated as leaking a hidden site.
if SOLE_MINE_COUNTY and PRIMARY_VILLAGE_ID:
    _vil_found_orig_blob = blob_of(PRIMARY_VILLAGE_ID)
    try:
        _base_ch2 = copy.deepcopy(town_character.of(conn, PRIMARY_VILLAGE_ID))
        _planted_ch2 = copy.deepcopy(_base_ch2)
        _planted_ch2["trade"] = {
            "kind": "mine",
            "name": town_character._trade_display_name("mine", MINE_ORE),
        }
        _patched_blob2 = copy.deepcopy(_vil_found_orig_blob)
        _patched_blob2["character"] = _planted_ch2
        set_blob(PRIMARY_VILLAGE_ID, _patched_blob2)

        _kept_ch = town_character.of(conn, PRIMARY_VILLAGE_ID)
        _kept_facts = town_character.facts(conn, PRIMARY_VILLAGE_ID)
        check(
            "S2_g4_found_mine_trade_kept_in_town_character",
            isinstance(_kept_ch, dict)
            and _kept_ch.get("trade", {}).get("kind") == "mine"
            and "mining" in " ".join(_kept_facts).lower(),
            f"kept={_kept_ch!r} facts={_kept_facts!r}",
        )
    finally:
        set_blob(PRIMARY_VILLAGE_ID, _vil_found_orig_blob)


# ==============================================================================
# S3. Old-world control (no hidden flag anywhere in the world) == before stamping
# ==============================================================================
set_blob(MINE_ID, ORIG_MINE_BLOB)
set_blob(STRUCT_ID, ORIG_STRUCT_BLOB)
reset_place_characters()
conn.__dict__.pop("_sov_forged_sites_world", None)
route_engine.reload()
wild_map.reset_caches()

_remaining_flagged = rows(
    "MATCH (n:LocationNode) WHERE n.blob CONTAINS 'hidden_at_forge' RETURN n.id ORDER BY n.id"
)
check(
    "S3_no_hidden_flag_anywhere",
    _remaining_flagged == [] and sites.hidden_ids(conn) == frozenset(),
    f"flagged={_remaining_flagged}",
)

snap_old = capture_visible_snapshot()
check("S3_old_world_g1_matches_before_stamping", snap_old["g1"] == snap_legacy["g1"])
check("S3_old_world_g2_matches_before_stamping", snap_old["g2"] == snap_legacy["g2"])
check("S3_old_world_g3_matches_before_stamping", snap_old["g3"] == snap_legacy["g3"])
check("S3_old_world_g4_matches_before_stamping", snap_old["g4"] == snap_legacy["g4"])
check(
    "S3_old_world_raw_blobs_clean",
    world_api.world_building(STRUCT_ID)["building"]["blob"] == ORIG_STRUCT_BLOB
    and (route_engine.resolve_location(MINE_ID) or {}).get("blob") == ORIG_MINE_BLOB
    and (route_engine.resolve_location(STRUCT_ID) or {}).get("blob") == ORIG_STRUCT_BLOB,
)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
