"""
World-data HTTP API for the Babylon client (Milestone 1 §2).

Read endpoints over the KuzuDB world graph plus on-demand tier-3
materialization. This replaces the old Godot OS.execute batch-file bridge:
the client fetches JSON, and generation happens in-process on the shared
connection instead of via a second kuzu process.

Wire-up (main.py):
    import world_api
    world_api.configure(conn)
    app.include_router(world_api.router)
"""
import hashlib
import json
import sys
import math
import os
import re
import threading

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

router = APIRouter()

_conn = None
_generation_lock = threading.Lock()  # one on-demand generation at a time
# Keep prestaff, the inn catchment and on-demand tier-3 builds all HOLD this lock
# across their multi-statement writes, so a quit/restart takes it (bounded) before
# it closes the database; a named save already does (worlds_api.create_save).
import world_manager as _wm_gate
_wm_gate.register_writer_lock("generation", _generation_lock)
from db import estate as _estate_store
_estate_store.BACKGROUND = True        # (E5c) a request path is answered busy while an estate is planned, never made to wait
_wm_gate.register_build_cancel(_estate_store.cancel_all)

from db import world_paths
from db import physique as physique_mod
from db import body_bake
from db import outfit_store as _outfit_store
from db import open_country

# World-generated assets (terrain rasters, tier3 caches) live in the active
# world's dir; static art that ships with the repo stays in repo-root assets/.
ASSETS_DIR = world_paths.assets_dir()
STATIC_ASSETS_DIR = world_paths.static_assets_dir()


def _asset_path(*parts):
    """Resolve an asset in the world's dir first, repo static assets second."""
    p = os.path.join(ASSETS_DIR, *parts)
    if os.path.exists(p):
        return p
    return os.path.join(STATIC_ASSETS_DIR, *parts)

# The terrain URLs are world-agnostic while the FILES behind them change on
# every world switch. Without this header, browsers heuristically cache the
# old world's rasters for days (Last-Modified-based freshness) — the client
# then draws stale terrain under fresh borders. no-cache = revalidate every
# load: a 304 while the world is unchanged, new bytes after a switch.
_NO_HEURISTIC_CACHE = {"Cache-Control": "no-cache"}

# LocationNode types that belong to tiers 3/4, excluded from map payloads.
INTERIOR_TYPES = ["Structure", "Room", "Window", "AssetPoint"]
# ... and an estate's hamlet (estate.HAMLET_TYPE): drawn by its estate's scene, never a map place of its own. Only the
# map lists take it: a cottage's street door still hangs off it (the entrances read keeps INTERIOR_TYPES).
OFF_MAP_TYPES = INTERIOR_TYPES + ["Hamlet"]

# Terrain files the client may fetch, by logical name.
TERRAIN_FILES = {
    "heightmap": "heightmap.bin",
    "colormap": "colormap.png",
    "local_heightmap": "local_heightmap.bin",
    "local_colormap": "local_colormap.png",
    "local_meta": "local_meta.json",
    "water_diffuse": "water_diffuse.png",
}


_BLDG_GEO_CACHE = {}  # (id(conn), building_id, loc_blob_gen) -> static geometry snapshot


def configure(conn):
    """Called once from main.py with the shared KuzuDB connection."""
    global _conn
    _conn = conn
    _NOT_ESTATE.clear()
    _BLDG_GEO_CACHE.clear()
    from db.sleep_assign import ensure_schema
    from db import estate_yields, keeper_franchises, known_places, maritime_pois, monastery_life, outlaw_sites, pilgrimage_vows, poi_reports, wild_verbs

    ensure_schema(conn)
    known_places.ensure_schema(conn)
    poi_reports.configure(conn)
    keeper_franchises.configure(conn)
    pilgrimage_vows.configure(conn)
    monastery_life.configure(conn)
    outlaw_sites.configure(conn)
    maritime_pois.configure(conn)
    wild_verbs.configure(conn)
    estate_yields.configure(conn)


def _rows(query, params=None):
    res = _conn.execute(query, params or {})
    while res.has_next():
        yield res.get_next()


# ---------------------------------------------------------------------------
# STAFF A KEEP BEFORE THE LORD ARRIVES (2026-09-28).
#
# A cold keep's first visit staffs its household, solves its plan and lays
# out its grounds (ensure_poi_grounds_layout). The travel planner and the
# intro chronicle both know, well ahead, which keeps the lord is about to see,
# so they queue them here and a daemon thread does the same work in the
# background, one keep at a time.
#
# The rules:
#   * The work is EXACTLY a normal first visit's, under the same
#     _generation_lock, so it serialises with on-demand generation: whichever
#     arrives first does the work and the other finds it done (every step is
#     an idempotent top-up). Two separate holds — the household, then the
#     plan and grounds — so no request waits on more than one of them.
#   * No explicit transaction (the connection is shared by every thread; see
#     household_generator.ensure_castle_household). The structure build that
#     ensure_poi_structures does inside BEGIN/COMMIT is deliberately NOT done
#     here: it stays with the visit.
#   * Best-effort: any failure is logged and the keep dropped; a visit then
#     simply does the work itself. No request thread ever waits on the queue.
#   * _conn is re-read under the lock each time: a save closes and rebinds it
#     while holding the lock (worlds_api), and the maintenance flag is honoured.
# ---------------------------------------------------------------------------
_prestaff_cv = threading.Condition()
_prestaff_queue = []          # [(kind, id, reason)], kind "keep" | "place" | "soul"
_prestaff_seen = set()        # keeps done or queued this process (by fort id)
_prestaff_thread = None


def _prestaff_one(query, params):
    res = _conn.execute(query, params)
    return res.get_next() if res.has_next() else None


def keeps_toward(node_id):
    """The Fortification(s) a journey to `node_id` will want staffed: the node
    itself when it is a keep; for a town or village, the keep(s) of its county
    (the castle the lord will be received at). Nothing for any other place —
    a mine or an inn does not send him up to the castle. Ordered."""
    if not node_id or _conn is None:
        return []
    row = _prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": node_id})
    if not row:
        return []
    if row[0] == "Fortification":
        return [node_id]
    if row[0] not in ("Settlement", "Village"):
        return []
    res = _conn.execute(
        "MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}), "
        "(c)-[:CONTAINS]->(f:LocationNode) "
        "WHERE c.type = 'County' AND f.type = 'Fortification' "
        "RETURN DISTINCT f.id ORDER BY f.id", {"id": node_id})
    out = []
    while res.has_next():
        out.append(res.get_next()[0])
    return out


def keep_of_soul(cid):
    """The keep a soul lives in — main._spotlight_home_fort's rule (the keep
    the intro spotlight will open): anchored on a Fortification, or on
    something one or two CONTAINS below one. None for a townsman's house."""
    if not cid or _conn is None:
        return None
    loc = _prestaff_one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                        "RETURN l.id, l.type ORDER BY l.id", {"id": cid})
    if not loc:
        return None
    if loc[1] == "Fortification":
        return loc[0]
    f = _prestaff_one("MATCH (f:LocationNode)-[:CONTAINS*1..2]->(x:LocationNode {id: $id}) "
                      "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                      {"id": loc[0]})
    return f[0] if f else None


def keep_is_staffed(fort_id):
    """True when a first visit would find nothing to do: the grounds laid out
    (which staffs the house first) and the household's station and bonds
    passes flagged done on the fort."""
    from db.generate_on_demand import load_cached_layout
    if load_cached_layout(fort_id) is None:
        return False
    row = _prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": fort_id})
    try:
        blob = json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        blob = {}
    return bool(blob.get("station_rel_v1") and blob.get("staff_bonds_v1"))


def prestaff_keep(fort_id, reason=""):
    """Staff one keep now, on the calling thread, exactly as a first visit
    would — under _generation_lock, no transaction. Returns "staffed",
    "already", or "skipped" (maintenance, no connection, not a keep). The
    background drain calls this; so can a probe."""
    import time as _time
    import world_manager
    if _conn is None or world_manager.maintenance.is_set():
        return "skipped"
    row = _prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": fort_id})
    if not row or row[0] != "Fortification":
        return "skipped"
    if keep_is_staffed(fort_id):
        return "already"
    from db.generate_on_demand import ensure_poi_grounds_layout
    from db.household_generator import ensure_castle_household
    t0 = _time.perf_counter()
    if _estate_ready(fort_id, 600.0, hamlet=False) == "building":
        return "skipped"                                 # served today's grounds meanwhile - the visit does the rest)
    with _generation_lock:
        if world_manager.maintenance.is_set() or _conn is None:
            return "skipped"
        ensure_castle_household(_conn, fort_id)
    t1 = _time.perf_counter()
    with _generation_lock:
        if world_manager.maintenance.is_set() or _conn is None:
            return "skipped"
        try:
            ensure_poi_grounds_layout(_conn, fort_id, hamlet=False)
        except _estate_store.Busy:
            return "skipped"
    t2 = _time.perf_counter()
    print(f"[prestaff] {fort_id} staffed ahead of the lord ({reason}): "
          f"household {t1 - t0:.2f}s, plan+grounds {t2 - t1:.2f}s")
    return "staffed"


def _prestaff_drain():
    global _prestaff_thread
    while True:
        with _prestaff_cv:
            if not _prestaff_queue:
                _prestaff_cv.wait(timeout=30.0)
                if not _prestaff_queue:
                    _prestaff_thread = None
                    return
            kind, ident, reason = _prestaff_queue.pop(0)
        try:
            if kind == "keep":
                forts = [ident]
            elif kind == "place":
                forts = keeps_toward(ident)
            else:
                k = keep_of_soul(ident)
                forts = [k] if k else []
            for fid in forts:
                with _prestaff_cv:
                    if fid in _prestaff_seen:
                        continue
                try:
                    if prestaff_keep(fid, reason) != "skipped":
                        with _prestaff_cv:
                            _prestaff_seen.add(fid)
                except Exception as exc:
                    print(f"[prestaff] {fid} skipped ({reason}): {exc}")
        except Exception as exc:
            print(f"[prestaff] {kind} {ident} unresolved ({reason}): {exc}")


def prestaff(kind, ids, reason=""):
    """Queue keeps to be staffed in the background and return at once.
    kind: "keep" (fort ids), "place" (journey destinations: keeps_toward) or
    "soul" (character ids: keep_of_soul). Order is kept, duplicates dropped;
    a keep already done this process is not queued again. Never raises."""
    global _prestaff_thread
    try:
        with _prestaff_cv:
            queued = {(k, i) for k, i, _r in _prestaff_queue}
            for ident in ids or ():
                if not ident or (kind, ident) in queued:
                    continue
                if kind == "keep" and ident in _prestaff_seen:
                    continue
                _prestaff_queue.append((kind, ident, reason))
                queued.add((kind, ident))
            if _prestaff_queue and _prestaff_thread is None:
                _prestaff_thread = threading.Thread(
                    target=_prestaff_drain, name="keep-prestaff", daemon=True)
                _prestaff_thread.start()
            _prestaff_cv.notify()
    except Exception as exc:
        print(f"[prestaff] queue failed ({reason}): {exc}")


def inn_regulars(poi_ids, reason=""):
    """A county inn gets its regulars (Living Inn, db/inn_catchment): queue the
    villages within an evening's walk of these Traveler's Inns to be built, the
    way a first visit builds them, on a background thread that takes
    _generation_lock for ONE village at a time. Returns at once; the only
    database work on the calling thread is one cheap type read per id (anything
    that is not a county inn — a castle, a mine — is dropped by it); never
    raises. Called from plan confirm / amend and POI entry — NEVER from a
    status poll."""
    try:
        import world_manager
        from db import inn_catchment, venue_life
        inns = []
        for poi in poi_ids or ():
            row = _prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": poi})
            if row and row[0] == venue_life.INN_POI_TYPE:
                inns.append(poi)
        if inns:
            inn_catchment.queue(
                inns, reason,
                get_conn=lambda: _conn, lock=_generation_lock,
                should_stop=lambda: _conn is None or world_manager.maintenance.is_set())
    except Exception as exc:
        print(f"[inn_catchment] not queued ({reason}): {exc}")


def _met_set():
    """Ids of everyone the player has met (HAS_MET, either direction)."""
    pid = None
    for r in _rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id"):
        pid = r[0]
        break
    if not pid:
        return set()
    return {
        r[0]
        for r in _rows(
            "MATCH (p:Character {id: $pid})-[:HAS_MET]-(m:Character) RETURN DISTINCT m.id",
            {"pid": pid},
        )
    }


def _player_id():
    for r in _rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id"):
        return r[0]
    return None


def _sneak_hidden(observer_id, cid, fort_id=None, sneaks=None):
    """Sneak visibility at this payload boundary. Fail-open: a broken sneak
    system must degrade to the pre-feature game, never to invisible people."""
    try:
        from db import sneak_state
        return sneak_state.hidden_from(_conn, observer_id, cid, fort_id, sneaks=sneaks)
    except Exception:
        return False


# The stranger descriptor lives with the rest of the knowledge gate in
# name_knowledge; the alias keeps this module's many importers working.
from db.name_knowledge import descriptor as _descriptor  # noqa: E402


def _parse_json(text):
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


@router.get("/api/health")
def health():
    # world_damaged is the boot-time damage scan's verdict (main.py): a world
    # whose Kuzu file crashes a full read will kill this backend on the first
    # join that touches the bad rows, and one whose columns are SCRAMBLED draws
    # the wrong places without any crash. Carried here so the start screen can
    # say so before the player finds out mid-play. world_damage is the detail:
    # null, or {kind: "crash" | "scrambled", columns: {column: bad rows}, note}.
    main_mod = sys.modules.get("main")
    damaged = bool(getattr(main_mod, "WORLD_DAMAGED", False))
    return {"status": "ok", "service": "sovereign-backend", "world_damaged": damaged,
            "world_damage": getattr(main_mod, "WORLD_DAMAGE", None) if damaged else None}


def _hidden_ids():
    """sites.hidden_ids(_conn) plus any Toll House whose blob toll edge touches a
    hidden id, and its Crossing parent when every Structure under that Crossing is
    hidden/dropped. Computed once per request; empty on old worlds with no extra reads."""
    if _conn is None:
        return frozenset()
    from db import sites

    base = sites.hidden_ids(_conn)
    if not base:
        return base
    out = set(base)
    toll_houses = set()
    try:
        for sid, raw in _rows(
            "MATCH (s:LocationNode) WHERE s.type = 'Structure' AND s.blob CONTAINS $needle "
            "RETURN s.id, s.blob ORDER BY s.id",
            {"needle": '"toll"'},
        ):
            blob = _parse_json(raw)
            toll = blob.get("toll") if isinstance(blob, dict) else None
            edge = toll.get("edge") if isinstance(toll, dict) else None
            if (
                isinstance(edge, list)
                and len(edge) == 2
                and (str(edge[0]) in base or str(edge[1]) in base)
            ):
                toll_houses.add(str(sid))
    except Exception as exc:
        print(f"[world] hidden tolls unread: {exc}")
    if toll_houses:
        out.update(toll_houses)
        try:
            kids = {}
            for xid, sid in _rows(
                "MATCH (x:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                "WHERE x.type = 'Crossing' AND s.type = 'Structure' "
                "RETURN x.id, s.id ORDER BY x.id, s.id"
            ):
                kids.setdefault(str(xid), []).append(str(sid))
            for xid, sids in sorted(kids.items()):
                if sids and all(s in out for s in sids):
                    out.add(xid)
        except Exception as exc:
            print(f"[world] hidden crossings unread: {exc}")
    return frozenset(out)


def _is_hidden_node(node_id, hidden):
    """True when `node_id` is in `hidden`, is a synthetic `_scene`/`_wild` id of a
    hidden node, or stands inside a hidden node up to 4 CONTAINS hops up."""
    if not node_id or not hidden or _conn is None:
        return False
    s = str(node_id)
    if s in hidden:
        return True
    if (s.endswith("_scene") and s[:-6] in hidden) or (
        s.endswith("_wild") and s[:-5] in hidden
    ):
        return True
    cur, seen = s, set()
    for _hop in range(4):
        if not cur or cur in seen:
            return False
        seen.add(cur)
        up = next(
            iter(
                _rows(
                    "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                    "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
                    {"id": cur},
                )
            ),
            None,
        )
        if not up:
            return False
        pid, ptype = str(up[0]), up[1]
        if pid in hidden:
            return True
        if ptype in ("County", "Duchy", "Kingdom", "Settlement", "Village", "Fortification"):
            return False
        cur = pid
    return False


def _filter_setting_roads(setting, hidden):
    """Copy `setting` with any `roads` entry whose `to_id` is in `hidden` stripped."""
    if not hidden or not isinstance(setting, dict):
        return setting
    rds = setting.get("roads")
    if not isinstance(rds, list):
        return setting
    if not any(isinstance(rd, dict) and rd.get("to_id") in hidden for rd in rds):
        return setting
    return {
        **setting,
        "roads": [
            rd for rd in rds
            if not (isinstance(rd, dict) and rd.get("to_id") in hidden)
        ],
    }


def _filter_layout_entries(layout, hidden):
    """Copy `layout` stripping hidden destinations (and their bearings) from `entries`."""
    if not hidden or not isinstance(layout, dict):
        return layout
    entries = layout.get("entries")
    if not isinstance(entries, list):
        entries = []
    changed = False
    filtered = []
    for ent in entries:
        if not isinstance(ent, dict):
            filtered.append(ent)
            continue
        to_ids = ent.get("to_ids")
        if not isinstance(to_ids, list) or not any(t in hidden for t in to_ids):
            filtered.append(ent)
            continue
        changed = True
        keep_idx = [k for k, t in enumerate(to_ids) if t not in hidden]
        if not keep_idx:
            continue
        bearings = ent.get("bearings")
        new_to_ids = [to_ids[k] for k in keep_idx]
        new_ent = {**ent, "to_ids": new_to_ids}
        if isinstance(bearings, list):
            new_bearings = [bearings[k] for k in keep_idx if k < len(bearings)]
            new_ent["bearings"] = new_bearings
            if new_bearings and new_ent.get("bearing_deg") not in new_bearings:
                new_ent["bearing_deg"] = new_bearings[0]
        filtered.append(new_ent)
    out = {**layout, "entries": filtered} if changed else layout
    feats = out.get("features")
    if isinstance(feats, list) and any(isinstance(f, dict) and f.get("kind") == "quarry" and _is_hidden_node(f.get("place_id"), hidden) for f in feats):
        out = {**out, "features": [f for f in feats if not (isinstance(f, dict) and f.get("kind") == "quarry" and _is_hidden_node(f.get("place_id"), hidden))]}
    return out


def _secret_hidden():
    """Per-viewer undiscovered Bandit Hideout / Smuggler's Cove ids (map fog only; never 404s world_building)."""
    if _conn is None: return frozenset()
    from db import sites
    return sites.hidden_secret_pois(_conn, viewer_cid=_player_id())


@router.get("/api/world/overworld")
def world_overworld():
    """One fetch for tiers 1/2: locations, polygons, titles, roads, rivers."""
    hidden = _hidden_ids() | _secret_hidden()
    landmasses = [
        {"id": r[0], "name": r[1], "type": r[2], "x": r[3], "y": r[4]}
        for r in _rows("MATCH (l:LandmassNode) RETURN l.id, l.name, l.type, l.x, l.y")
    ]

    locations = [
        {
            "id": r[0],
            "name": r[1],
            "type": r[2],
            "x": r[3],
            "y": r[4],
            "elevation": r[5],
            "polygon": _parse_json(r[6]),
        }
        for r in _rows(
            """
            MATCH (n:LocationNode)
            WHERE NOT n.type IN $interior
            RETURN n.id, n.name, n.type, n.x, n.y, n.elevation, n.polygon
            """,
            {"interior": OFF_MAP_TYPES},
        )
        if r[0] not in hidden
    ]

    titles = [
        {"id": r[0], "name": r[1], "tier": r[2], "polygon": _parse_json(r[3])}
        for r in _rows("MATCH (t:TitleNode) RETURN t.id, t.name, t.tier, t.polygon")
    ]

    de_jure = [
        [r[0], r[1]]
        for r in _rows("MATCH (v:TitleNode)-[:DE_JURE_VASSAL_OF]->(l:TitleNode) RETURN v.id, l.id")
    ]
    de_facto = [
        [r[0], r[1]]
        for r in _rows("MATCH (v:TitleNode)-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN v.id, l.id")
    ]
    capitals = [
        [r[0], r[1]]
        for r in _rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN t.id, l.id")
        if r[1] not in hidden
    ]

    roads = [
        {"from": r[0], "to": r[1], "cost": r[2], "path": _parse_json(r[3])}
        for r in _rows(
            "MATCH (a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode) RETURN a.id, b.id, e.travel_cost, e.path"
        )
        if r[0] not in hidden and r[1] not in hidden
    ]
    rivers = [
        {"from": r[0], "to": r[1], "path": _parse_json(r[2])}
        for r in _rows(
            "MATCH (a:LocationNode)-[e:HAS_RIVER]->(b:LocationNode) RETURN a.id, b.id, e.path"
        )
        if r[0] not in hidden and r[1] not in hidden
    ]
    borders = [
        [r[0], r[1]]
        for r in _rows("MATCH (a:LocationNode)-[:BORDERS]->(b:LocationNode) RETURN a.id, b.id")
        if r[0] not in hidden and r[1] not in hidden
    ]
    # Filter in Python rather than in Cypher: during the 2026-07 storage
    # corruption, WHERE clauses on this scan silently returned zero rows and
    # blanked realm grouping on the map. The plain scan + Python filter is
    # immune to that failure mode and a few thousand rows cost nothing.
    contains = [
        [r[0], r[1]]
        for r in _rows(
            "MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode) RETURN a.id, b.id, a.type, b.type"
        )
        if r[2] not in OFF_MAP_TYPES and r[3] not in OFF_MAP_TYPES
        and r[0] not in hidden and r[1] not in hidden
    ]
    landmass_of = [
        [r[0], r[1]]
        for r in _rows(
            "MATCH (a:LocationNode)-[:PART_OF_LANDMASS]->(l:LandmassNode) RETURN a.id, l.id"
        )
        if r[0] not in hidden
    ]

    # Harbour towns (the Atlas moors a harbour there): a Settlement or a
    # Village on the sea, from its own blob. Filtered in Python.
    coastal = {}
    kinds = {}
    for r in _rows(
        "MATCH (n:LocationNode) WHERE n.type IN $types RETURN n.id, n.type, n.blob",
        {"types": ["Settlement", "Village", "Fortification", "Traveler's Inn", "Mine"]},
    ):
        if r[0] in hidden:
            continue
        b = _parse_json(r[2])
        if r[1] in ("Settlement", "Village"):
            coastal[r[0]] = bool(isinstance(b, dict) and b.get("has_sea"))
        # What the place IS (a new world stores it; an old world's places have
        # no kind and get no key at all -- the client falls back to the name).
        k = _place_kind(r[1], b)
        if k:
            kinds[r[0]] = k
    # (E7b) an estate mill's Riverbank point: the atlas paints no marsh blob for it (a riverless county stays dry)
    estate_pts = {r[0] for r in _rows("MATCH (n:LocationNode) WHERE n.type = 'Riverbank' AND n.blob CONTAINS 'estate_of' "
                                      "RETURN n.id")}
    for loc in locations:
        if loc["id"] in estate_pts:
            loc["estate_of"] = True
        if loc["id"] in coastal:
            loc["coastal"] = coastal[loc["id"]]
        if loc["id"] in kinds:
            loc["kind"] = kinds[loc["id"]]

    out = {
        "landmasses": landmasses,
        "locations": locations,
        "titles": titles,
        "title_edges": {"de_jure": de_jure, "de_facto": de_facto, "capitals": capitals},
        "roads": roads,
        "rivers": rivers,
        "borders": borders,
        "contains": contains,
        "landmass_of": landmass_of,
        "tolls": _overworld_tolls(hidden=hidden),
    }
    # (PLAN_RIVERS_I) the world's river course rule: the client undoes the old trench
    # (valleys.ts uncarve) only for a rule-1 world. 1 for an older world / on any error.
    from db.settlement_setting import world_river_course_rule
    out["river_course_rule"] = world_river_course_rule(_conn)
    try:
        out["realm_seats"] = _overworld_realm_seats()
    except Exception as exc:
        print(f"[overworld] realm seats skipped: {exc}")
    try:
        from db import weather
        _wm = weather.weather_map(_conn)
        if _wm is not None:
            out["weather_map"] = _wm
    except Exception as exc:
        print(f"[weather] overworld skipped: {exc}")
    return out


def _overworld_realm_seats():
    """The LIVE seat holding of every held Count, Duke, King and Emperor title,
    for the political map's capital marks (bug inbox 10-23: "kingdom view >
    kingdom capitals, duchy view > duchy capitals"). The client picks which to
    show per mode from title_edges.de_facto, as politicalPaint paints realms.

    The seat is the one the rest of the game reads (finance_engine._seat_fort,
    the council, the death engine): a Count's is his county's fortification;
    a realm title's is the fortification of manpower.realm_seat_counties' seat
    county -- a county its holder holds himself, else the one he lives in --
    so a conquest, a usurpation or a new holder moves the mark. A county with
    no fortification is seated at its first settlement (titles._fort_of_county
    / generate_rulers._seat_for), so a realm seated in a city still gets one.
    `title_edges.capitals` is untouched: the realm paint keys on it.

    Returns [{title, tier, holding, county}], holding a LocationNode id."""
    from db import manpower as _mp

    held = {}
    for tid, tier in _rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND t.tier IN ['Count', 'Duke', 'King', 'Emperor'] "
        "RETURN DISTINCT t.id, t.tier"
    ):
        held[tid] = tier
    if not held:
        return []
    county_of = {}
    for tid, lid, ltype in _rows(
        "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
        "WHERE t.id IN $ids RETURN t.id, l.id, l.type ORDER BY t.id, l.id",
        {"ids": list(held)},
    ):
        if ltype == "County" and tid not in county_of:
            county_of[tid] = lid
    realms = [t for t in held if t not in county_of]
    if realms:
        for tid, cid in _mp.realm_seat_counties(_conn, realms).items():
            if cid:
                county_of[tid] = cid
    counties = sorted(set(county_of.values()))
    if not counties:
        return []
    # One read each for the counties' forts and settlements, first by id
    # (the ORDER BY titles._fort_of_county uses).
    fort = {}
    for cid, fid in _rows(
        "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) "
        "WHERE c.id IN $ids AND f.type = 'Fortification' "
        "RETURN c.id, f.id ORDER BY c.id, f.id",
        {"ids": counties},
    ):
        fort.setdefault(cid, fid)
    town = {}
    for cid, sid in _rows(
        "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE c.id IN $ids AND s.type IN ['Settlement', 'Village'] "
        "RETURN c.id, s.id ORDER BY c.id, s.id",
        {"ids": counties},
    ):
        town.setdefault(cid, sid)
    out = []
    for tid in sorted(county_of):
        cid = county_of[tid]
        holding = fort.get(cid) or town.get(cid)
        if not holding:
            continue
        out.append({"title": tid, "tier": held[tid], "holding": holding, "county": cid})
    return out


def _overworld_tolls(hidden=None):
    """Every toll bar on the map: the pass gates of any world and the bridge
    and march toll houses of new ones (db/tolls.py). The main locations scan
    skips Structures — a world holds thousands — so the names are read alone
    and filtered in Python, then only the hits are fetched with their county
    (County -> Highland Pass / Crossing -> the house)."""
    from db import tolls as _tolls

    if hidden is None:
        hidden = _hidden_ids()
    hits = {}
    for r in _rows("MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name"):
        if r[0] in hidden:
            continue
        kind = _tolls.toll_kind(r[1])
        if kind:
            hits[r[0]] = (r[1], kind)
    # A new world's toll stores its kind (blob.toll.kind), read before the
    # name: a toll whose name does not end in a kind's words is still found.
    for r in _rows(
        "MATCH (s:LocationNode) WHERE s.type = 'Structure' AND s.blob CONTAINS $needle "
        "RETURN s.id, s.name, s.blob",
        {"needle": '"toll"'},
    ):
        if r[0] in hidden:
            continue
        kind = _tolls.toll_kind(r[1], r[2])
        if kind:
            hits[r[0]] = (r[1], kind)
    if not hits:
        return []
    out = []
    for r in _rows(
        """
        MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(s:LocationNode)
        WHERE s.id IN $ids AND a.type = 'County'
        RETURN s.id, s.x, s.y, s.blob, a.id, b.id
        """,
        {"ids": sorted(hits)},
    ):
        if r[0] in hidden or r[5] in hidden:
            continue
        if any(t["id"] == r[0] for t in out):
            continue
        name, kind = hits[r[0]]
        blob = _parse_json(r[3])
        toll = blob.get("toll") if isinstance(blob, dict) else None
        if not isinstance(toll, dict):
            toll = {}
        edge = toll.get("edge")
        if (
            hidden
            and isinstance(edge, list)
            and len(edge) == 2
            and (str(edge[0]) in hidden or str(edge[1]) in hidden)
        ):
            continue
        out.append({
            "id": r[0], "name": name, "x": r[1], "y": r[2], "kind": kind,
            "per_head": _tolls.per_head({**toll, "kind": kind}),
            "county": r[4],
        })
    out.sort(key=lambda t: t["id"])
    return out


@router.get("/api/dev/plan_audit/{fort_id}")
def dev_plan_audit(fort_id: str):
    """Dev/probe endpoint: the fort's CastlePlan summary + validation
    issues. Staffs the household and builds the plan if missing."""
    from db.castle_plan import ensure_castle_plan, validate_plan
    from db.household_generator import ensure_castle_household

    with _generation_lock:
        try:
            ensure_castle_household(_conn, fort_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"household: {exc}")
        plan = ensure_castle_plan(_conn, fort_id)
    return {
        "fort_id": fort_id,
        "tier": plan["tier"],
        "arch_tier": plan["arch_tier"],
        "width": plan["width"],
        "length": plan["length"],
        "rooms": len(plan["rooms"]),
        "levels": sorted({r["z"] for r in plan["rooms"]}),
        "beds": sum(n for r in plan["rooms"] for _, n in r["beds"]),
        "sleepers": sum(len(r["owner_cids"]) for r in plan["rooms"]),
        "issues": validate_plan(plan),
    }


@router.get("/api/world/county/{county_id}")
def world_county(county_id: str):
    """Tier-2 payload: one county, its members, roads and neighbors."""
    hidden = _hidden_ids()
    if _is_hidden_node(county_id, hidden):
        raise HTTPException(status_code=404, detail=f"County {county_id} not found")
    hidden = hidden | _secret_hidden()
    res = _conn.execute(
        "MATCH (n:LocationNode {id: $id}) RETURN n.name, n.type, n.x, n.y, n.elevation, n.polygon",
        {"id": county_id},
    )
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"County {county_id} not found")
    name, ntype, x, y, elevation, polygon = res.get_next()
    if ntype != "County":
        raise HTTPException(status_code=400, detail=f"{county_id} is a {ntype}, not a County")

    members = [
        {
            "id": r[0],
            "name": r[1],
            "type": r[2],
            "x": r[3],
            "y": r[4],
            "elevation": r[5],
            "polygon": _parse_json(r[6]),
            "visual_buildings": _parse_json(r[7]),
            "visual_roads": _parse_json(r[8]),
            "structures": [],
            # A town's or village's own outline and setting (its blob, from
            # world-gen): the county map draws its wall or ditch on the
            # boundary rings, and a harbour only where it is on the sea.
            **_town_blob_fields(r[2], r[9]),
            **_kind_field(r[2], r[9]),
            **({"estate_of": True, "estate_fort": str((_parse_json(r[9]) or {}).get("estate_of"))}
               if r[2] == "Riverbank" and (_parse_json(r[9]) or {}).get("estate_of") else {}),
        }
        for r in _rows(
            """
            MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(m:LocationNode)
            WHERE NOT m.type IN $interior
            RETURN m.id, m.name, m.type, m.x, m.y, m.elevation, m.polygon,
                   m.visual_buildings, m.visual_roads, m.blob
            """,
            {"id": county_id, "interior": OFF_MAP_TYPES},
        )
        if r[0] not in hidden
    ]
    if hidden:
        for m in members:
            st = m.get("setting")
            if isinstance(st, dict):
                m["setting"] = _filter_setting_roads(st, hidden)

    # Wilderness structures (tollgates, farmsteads, hermitages…) hide under
    # biome members — surface them so the county view can render and enter them.
    by_member = {m["id"]: m for m in members}
    # P7a: a site the player found (and how) is marked on the map: {how, day}.
    _found_meta = {}
    try:
        from db import sites as _sites_d
        _fs = _sites_d._load_finance_state(_conn)
        _found_meta = _sites_d.known_meta(_fs, _player_id() or _sites_d.player_id(_conn))
    except Exception as exc:
        print(f"[world] found-site marks unread: {exc}")
    _report_badges = {}
    try:
        from db import poi_reports as _pr_c
        _report_badges = _pr_c.badges_for_county(_conn, _player_id(), county_id)
    except Exception as exc:
        print(f"[world] poi_reports badges unread: {exc}")
    for _m in members:
        if _m["id"] in _found_meta:
            _m["discovered"] = _found_meta[_m["id"]]
        if _m["id"] in _report_badges:
            _m["report"] = _report_badges[_m["id"]]
    for r in _rows(
        """
        MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(m:LocationNode)-[:CONTAINS]->(s:LocationNode)
        WHERE NOT m.type IN $interior AND s.type = 'Structure'
              AND NOT m.type IN ['Settlement', 'Village']
        RETURN m.id, s.id, s.name, s.x, s.y, s.blob
        """,
        {"id": county_id, "interior": INTERIOR_TYPES},
    ):
        if r[0] in hidden or r[1] in hidden:
            continue
        member = by_member.get(r[0])
        # A wilderness point's own scene (open_country.ensure_point_scene) is how the
        # point is entered, not a landmark beside it: it is never listed as one.
        if (_parse_json(r[5]) or {}).get("point_scene"):
            continue
        if member is not None:
            st = {"id": r[1], "name": r[2], "x": r[3], "y": r[4]}
            # What the structure IS (a new world's landmark stores its
            # BIOME_LOCATIONS kind, a toll house 'Toll House'): the readers
            # take it before the name. An old world's have no blob, no key.
            sk = (_parse_json(r[5]) or {}).get("kind") if r[5] else None
            if isinstance(sk, str) and sk:
                st["kind"] = sk
            if r[5] and (_parse_json(r[5]) or {}).get("estate_of"):     # (E7b) an estate's own mill: its own card
                st["estate_of"] = True
                st["estate_fort"] = str((_parse_json(r[5]) or {}).get("estate_of"))   # (estates-flip) its estate's fort
            if r[1] in _found_meta:     # P7a: a site he found marks how and when
                st["discovered"] = _found_meta[r[1]]
            if r[1] in _report_badges:
                st["report"] = _report_badges[r[1]]
            member["structures"].append(st)

    # Which of those structures has a PURPOSE-BUILT inside. Every Structure
    # is enterable — ensure_structure_interior builds rooms on first entry —
    # but only the dedicated branches of poi_generator.generate_house_interior
    # (the if/elif cascade on the subcategory, ~574-1198) make a real one;
    # everything else (Salt Pans, a Shipwreck, a Burial Mound…) gets the
    # generic two-room "Workshop" fallback. The county map enters a "built"
    # place directly and gives a "generic" one a placeholder card (user,
    # 2026-10-04: those have no tier 3 yet; a future epic). Wilderness
    # structures carry no charter subcategory, so the cascade keys on the name.
    for m in members:
        held = []
        for s in m["structures"]:
            s["interior"] = "built" if _purpose_built(s.get("name"), s.get("kind")) else "generic"
            # An outdoor set-piece (a scene-mode kind: the Shipwreck, the Ruins) is
            # PART OF its point, not a place beside it: the county map folds it into
            # the point's token (user, 2026-10-17).
            k = open_country.kind_of({"kind": s["kind"]} if s.get("kind") else None, s.get("name"))
            s["scene"] = open_country.mode_of(k) == "scene"
            held.append({"id": s["id"], "name": s["name"] or "", "kind": k or s.get("kind") or s["name"] or "",
                         **({"discovered": s["discovered"]} if s.get("discovered") else {})})
        # WHAT AN OPEN-COUNTRY POINT HOLDS (bug inbox 10-21 eve): the point's card offers
        # "Enter the plains" and "Go straight into <child>", so every open-country point
        # lists the landmarks it holds -- {id, name, kind, hosts} -- `hosts` true for the
        # one that IS the point's place (open_country.landmark_host_of_point: entering the
        # point lands on the open ground before that landmark's door). READ-ONLY: the host
        # is made on first entry, never by opening a county. `structures` is unchanged.
        if m["type"] in open_country.BIOMES:
            host = open_country.landmark_host_of_point(_conn, m["id"], hidden=hidden) if held else None
            if host in hidden:
                host = None
            for h in held:
                h["hosts"] = h["id"] == host
            m["holds"] = held

    # ORPHANED INNS. poi_generator minted every Traveler's Inn with no
    # CONTAINS edge from its county (a bare `pass`, fixed for new worlds), so
    # the world map drew them and no county map ever did. They are found here
    # by their name first — every one was minted "{county} Inn" — and only an
    # inn named for no county by where it stands, inside this county's
    # polygon (inns snap to road vertices, and a border crossing is one: by
    # position alone an inn on the line went to the wrong county, or to both).
    rings = _polygon_rings(_parse_json(polygon))
    if rings:
        inn_names = {
            f"{cn} Inn"
            for (cn,) in _rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.name")
            if cn
        }
        contained = {
            r[0]
            for r in _rows(
                """
                MATCH (p:LocationNode)-[:CONTAINS]->(i:LocationNode)
                WHERE i.type = $inn
                RETURN DISTINCT i.id
                """,
                {"inn": "Traveler's Inn"},
            )
        }
        for r in _rows(
            """
            MATCH (i:LocationNode)
            WHERE i.type = $inn
            RETURN i.id, i.name, i.x, i.y, i.elevation, i.blob
            """,
            {"inn": "Traveler's Inn"},
        ):
            if r[0] in contained or r[0] in by_member or r[2] is None or r[3] is None:
                continue
            # "{county} Inn" names an old world's orphan; a new world's inn
            # stores its kind and is named for its NEAREST place (not
            # necessarily a county), so it is placed by where it stands.
            named_for_county = r[1] in inn_names and _place_kind("Traveler's Inn", _parse_json(r[5])) is None
            mine = (r[1] == f"{name} Inn") if named_for_county else _point_in_rings(float(r[2]), float(r[3]), rings)
            if mine:
                inn = {"id": r[0], "name": r[1], "type": "Traveler's Inn", "x": r[2], "y": r[3],
                       "elevation": r[4], "polygon": None, "visual_buildings": None,
                       "visual_roads": None, "structures": []}
                members.append(inn)
                by_member[r[0]] = inn

    # WHAT AN INN TELLS YOU BEFORE YOU GO IN. Each Traveler's Inn carries its
    # `venue` (sign, grade, the common prices, whether a musician plays tonight)
    # for the county map's inn card. A READ-ONLY pass — opening a county writes
    # nothing (db/county_inn_card.py): the sign of an inn nobody has entered is
    # not minted yet, so it reports none until the building stands.
    from db import county_inn_card
    county_inn_card.attach_inn_venues(_conn, members)

    # THE CASTLE. Its look (db/castle_style.py) for every fort — derived from
    # the site, no plan needed — and `miniature: true` only when BOTH the
    # plan and the grounds layout are already cached, i.e. the castle has
    # been visited: the county map then fetches /api/world/settlement/{fort}
    # (served from cache, nothing generated) and builds the true tier-3
    # castle in miniature. Opening a county never generates a castle (user,
    # 2026-10-04: "miniature only if visited").
    for m in members:
        if m["type"] != "Fortification":
            continue
        castle = {"miniature": False, "style": None}
        try:
            from db.castle_plan import load_cached_plan
            from db.castle_style import castle_style
            from db.generate_on_demand import layout_path

            plan = load_cached_plan(m["id"])
            castle["miniature"] = plan is not None and os.path.exists(layout_path(m["id"]))
            castle["style"] = castle_style(_conn, m["id"], plan)
        except Exception as exc:
            print(f"[county] no castle style for {m['id']}: {exc}")
        m["castle"] = castle

    # What runs through the county, for the county map's dressing. The county
    # node's blob never kept these; its towns' blobs did (poi_generator).
    terrain = {"has_sea": False, "has_river": False, "has_mountain": False}
    for (sblob,) in _rows(
        """
        MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)
        WHERE s.type IN ['Settlement', 'Village']
        RETURN s.blob
        """,
        {"id": county_id},
    ):
        b = _parse_json(sblob)
        if isinstance(b, dict):
            for k in terrain:
                terrain[k] = terrain[k] or bool(b.get(k))

    roads = [
        {"from": r[0], "to": r[1], "cost": r[2], "path": _parse_json(r[3])}
        for r in _rows(
            """
            MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode)
            RETURN a.id, b.id, e.travel_cost, e.path
            """,
            {"id": county_id},
        )
        if r[0] not in hidden and r[1] not in hidden
    ]

    neighbors = [
        {"id": r[0], "name": r[1]}
        for r in _rows(
            """
            MATCH (c:LocationNode {id: $id})-[:BORDERS]->(n:LocationNode)
            WHERE n.type = 'County'
            RETURN n.id, n.name
            """,
            {"id": county_id},
        )
        if r[0] not in hidden
    ]

    out = {
        "county": {
            "id": county_id,
            "name": name,
            "x": x,
            "y": y,
            "elevation": elevation,
            "polygon": _parse_json(polygon),
            **terrain,
        },
        "members": members,
        "roads": roads,
        "neighbors": neighbors,
    }
    try:
        from db import weather
        _w = weather.weather_at(_conn, county_id=county_id)
        if _w is not None:
            out["weather"] = _w
    except Exception as exc:
        print(f"[weather] county skipped: {exc}")
    return out


# The kinds a new world's places store in blob.kind, per node type
# (poi_generator; see db/place_names.py). Anything else in a blob's `kind`
# (an old world's fort blob is a bag of flags) is not a place's kind.
_PLACE_KINDS = {
    "Fortification": ("Castle", "Keep"), "Settlement": ("City", "Town"), "Village": ("Village",),
    "Traveler's Inn": ("Inn",), "Mine": ("Mine",),
}


def _place_kind(mtype, blob):
    """blob.kind of a fort, town, village, inn or mine when it is one of that
    type's kinds, else None."""
    k = blob.get("kind") if isinstance(blob, dict) else None
    return k if k in _PLACE_KINDS.get(mtype, ()) else None


def _kind_field(mtype, blob):
    """{"kind": ...} for a fort, town, village, inn or mine that stores its kind
    (a new world's), else {} -- old worlds' members carry no `kind` key."""
    if mtype not in _PLACE_KINDS or not blob:
        return {}
    k = _place_kind(mtype, _parse_json(blob))
    return {"kind": k} if k else {}


def _town_blob_fields(mtype, blob):
    """{boundary, coastal, river} for a Settlement or Village, else {} -- plus
    `setting` (db/settlement_setting.py: coast, river, roads, King's Road,
    relief, woods, mountains) when the place has one. Old worlds' places have
    none and get no key at all."""
    if mtype not in ("Settlement", "Village"):
        return {}
    b = _parse_json(blob)
    if not isinstance(b, dict):
        return {}
    out = {"boundary": b.get("boundary_rings"), "coastal": bool(b.get("has_sea")),
           "river": bool(b.get("has_river"))}
    if isinstance(b.get("setting"), dict):
        out["setting"] = b["setting"]
    return out


# The keywords of poi_generator.generate_house_interior's DEDICATED layout branches
# (DEDICATED_INTERIOR_BRANCHES) are read by open_country.is_purpose_built, which asks its
# own table of wilderness kinds first (the ONE source for "built").


def _purpose_built(name, kind=None):
    """Does a structure have a PURPOSE-BUILT inside? One source:
    open_country.is_purpose_built (its table of the wilderness kinds first, then
    the cascade's keep / dedicated-branch / venue tests)."""
    return open_country.is_purpose_built(name, kind)


def _polygon_rings(poly):
    """A stored polygon as a flat list of [[x, y], ...] rings: a ring list,
    or a list of polygons each a ring list (islands)."""
    out = []

    def walk(p):
        if not isinstance(p, list) or not p:
            return
        if isinstance(p[0], (list, tuple)) and len(p[0]) >= 2 and all(isinstance(v, (int, float)) for v in p[0][:2]):
            out.append(p)
        else:
            for q in p:
                walk(q)

    walk(poly)
    return out


def _point_in_rings(px, py, rings):
    """Even-odd over every ring: holes and islands both come out right."""
    inside = False
    for ring in rings:
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i][0], ring[i][1]
            x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / ((y2 - y1) or 1e-12) + x1:
                inside = not inside
    return inside


def _record_visit_if_present(loc_id: str) -> None:
    try:
        if _player_present_in(loc_id):
            from db import poi_reports as _pr
            _pr.record_self_visit(_conn, _player_id(), loc_id)
    except Exception as exc:
        print(f"[poi_reports] visit skipped for {loc_id}: {exc}")

def _county_works_for(loc_id: str):
    try:
        from db import finance_works as fw
        r = next(iter(_rows("MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) WHERE c.type = 'County' RETURN c.id, c.name, c.blob ORDER BY c.id LIMIT 1", {"id": loc_id})), None)
        if r: return str(r[0]), str(r[1] or ""), fw.works_of(_parse_json(r[2]))
    except Exception as exc:
        print(f"[world] county works read skipped for {loc_id}: {exc}")
    return "", "", {"active": None, "built": {}}

def _work_stage(rec) -> int:
    from db import finance_works as fw
    for k in ("build_stage", "stage"):
        if rec.get(k) is not None: return max(0, min(3, int(rec[k])))
    return fw.build_stage_of(rec)

def _work_pids(rec) -> set:
    return {str(x) for x in (rec.get("place_id"), *(rec.get("place_ids") or ())) if x} if isinstance(rec, dict) else set()

def _slot_work_overlay(idx: int, slot: dict, settlement_id: str, works: dict) -> dict:
    wk, act, built = str(slot.get("work_key") or ""), (works or {}).get("active"), (works or {}).get("built") or {}
    for rec in ([act] if isinstance(act, dict) else []) + list(reversed((works or {}).get("abandoned") or ())):
        if isinstance(rec, dict) and str(rec.get("place_id") or "") == settlement_id and rec.get("slot_index") is not None and int(rec["slot_index"]) == idx:
            return {"build_stage": _work_stage(rec), "work_key": str(rec.get("key") or wk)}
    if wk and str(slot.get("plot_state") or "built") == "built":
        ent = built.get(wk) or (built.get("mill") if wk == "ind:mill" else None)
        if isinstance(ent, dict) and ent.get("condition") is not None and (not (pids := _work_pids(ent)) or settlement_id in pids):
            return {"work_condition": max(0, min(100, int(ent["condition"]))), "work_key": wk}
    return {}

def _town_walls_overlay(settlement_id: str, works: dict) -> dict:
    out, act, built = {}, (works or {}).get("active"), (works or {}).get("built") or {}
    for rec in ([act] if isinstance(act, dict) else []) + list(reversed((works or {}).get("abandoned") or ())):
        if isinstance(rec, dict) and rec.get("key") == "town_walls" and str(rec.get("place_id") or "") == settlement_id:
            out["build_stage"] = _work_stage(rec); break
    btw = built.get("town_walls")
    if isinstance(btw, dict) and btw.get("condition") is not None and (not (pids := _work_pids(btw)) or settlement_id in pids):
        out["work_condition"] = max(0, min(100, int(btw["condition"])))
    return out

def _castle_walls_overlay(fort_id: str, works: dict, base_curtain_level=None) -> dict:
    from db import castle_envelope as _ce
    out, built = {}, (works or {}).get("built") or {}
    wlvl, cur = _ce.walls_level(built), int(base_curtain_level or 0)
    if max(wlvl, cur) > 0: out["curtain_level"] = max(wlvl, cur)
    w_ent = built.get("walls")
    if isinstance(w_ent, dict) and w_ent.get("condition") is not None:
        out["walls_condition"] = max(0, min(100, int(w_ent["condition"])))
    act = (works or {}).get("active")
    for rec in ([act] if isinstance(act, dict) else []) + list(reversed((works or {}).get("abandoned") or ())):
        if isinstance(rec, dict) and rec.get("key") == "walls":
            tgt = str(rec.get("place_id") or rec.get("site_id") or "")
            if not tgt or tgt == str(fort_id): out["walls_build_stage"] = _work_stage(rec); break
    return out

def _wild_work_state(building_id: str, blob_raw=None, name: str = ""):
    try:
        from db import finance_works as fw, location_chain as lc
        chain = lc._chain(_conn, building_id)
        cid = next((str(nid) for nid, nt in chain if nt == "County"), "")
        r = next(iter(_rows("MATCH (c:LocationNode {id: $id}) RETURN c.blob", {"id": cid})), None) if cid else None
        works, bblob = (fw.works_of(_parse_json(r[0])) if r else {}), (_parse_json(blob_raw) if blob_raw else {})
        is_pt = bool(isinstance(bblob, dict) and bblob.get("point_scene"))
        in_sett = any(nt in ("Settlement", "Village") for _nid, nt in chain)
        cand = {str(building_id)} if in_sett else {str(nid) for nid, nt in chain if nt != "County"}
        if isinstance(bblob, dict): cand.update(str(bblob[k]) for k in ("site_id", "crossing_token", "toll_token") if bblob.get(k))
        def _hits(rec):
            if not isinstance(rec, dict): return False
            if in_sett and (rec.get("slot_index") is not None or rec.get("key") in ("town_walls", "walls")): return False
            sids = {str(x) for x in (rec.get("site_id"), *(rec.get("site_ids") or ())) if x}
            if not is_pt and sids: return bool(sids & cand)
            return bool((sids | {str(x) for x in (rec.get("place_id"), *(rec.get("place_ids") or ())) if x}) & cand)
        ws, act = {}, works.get("active")
        if _hits(act): ws = {"build_stage": _work_stage(act), "abandoned": False, "key": str(act.get("key") or "")}
        else:
            for ab in reversed(works.get("abandoned") or ()):
                if _hits(ab): ws = {"build_stage": _work_stage(ab), "abandoned": True, "key": str(ab.get("key") or "")}; break
        built = works.get("built") or {}
        b_match = [(int(e["condition"]) if e.get("condition") is not None else 100, k) for k, e in sorted(built.items()) if _hits(e)]
        if not b_match:
            lbl = " ".join(str(x).lower() for x in (name, (bblob or {}).get("kind") if isinstance(bblob, dict) else ""))
            for fk in (("mill", "ind:mill") if "mill" in lbl else ("ind:kiln",) if "kiln" in lbl else ()):
                e = built.get(fk)
                if isinstance(e, dict) and e.get("condition") is not None and not e.get("site_id") and not e.get("site_ids"):
                    b_match.append((int(e["condition"]), fk))
        if b_match:
            cond, k = min(b_match)
            ws["condition"] = max(0, min(100, cond)); ws.setdefault("key", k)
        if open_country.kind_of(bblob if isinstance(bblob, dict) else {}, name) == "Lighthouse":
            from db import maritime_pois as _mp_ws
            ws["beacon_lit"] = _mp_ws.is_lighthouse_lit(_conn, building_id)
        return ws or None
    except Exception as exc:
        print(f"[world] wild work_state skipped for {building_id}: {exc}"); return None


def _port_cogs_overlay(settlement_id: str, works: dict, s_blob, layout) -> dict | None:
    if not isinstance(layout, dict) or not (bool((s_blob or {}).get("has_sea")) or bool(layout.get("has_coast")) or bool((layout.get("water") or {}).get("coast"))):
        return None
    building, act = None, (works or {}).get("active")
    if isinstance(act, dict) and act.get("key") == "cog" and (not act.get("place_id") or str(act.get("place_id")) == str(settlement_id)):
        building = {"build_stage": _work_stage(act), "abandoned": False}
    else:
        for ab in reversed((works or {}).get("abandoned") or ()):
            if isinstance(ab, dict) and ab.get("key") == "cog" and (not ab.get("place_id") or str(ab.get("place_id")) == str(settlement_id)):
                building = {"build_stage": _work_stage(ab), "abandoned": True}; break
    moored = []
    try:
        from db import econ as _ec_pc
        est = _ec_pc.live_get(_conn, "econ")
        if est is None and "econ_state" in {r[1] for r in _rows("CALL table_info('GameState') RETURN *")}:
            row = next(iter(_rows("MATCH (g:GameState) RETURN coalesce(g.econ_state, '')")), None)
            est = _parse_json(row[0]) if row and row[0] else {}
        for cog_id, rec in sorted(((est or {}).get("cogs") or {}).items()):
            if isinstance(rec, dict) and str(rec.get("port") or "") == str(settlement_id) and not str(rec.get("trip") or "").strip():
                nm = str(rec.get("name") or (f"Cog {str(cog_id).rsplit('_', 1)[-1]}" if "_" in str(cog_id) else cog_id))
                moored.append({"id": str(cog_id), "name": nm})
    except Exception as exc:
        print(f"[world] port_cogs skipped for {settlement_id}: {exc}")
    return {"building": building, "moored": moored}


def _overlay_hf(settlement_id: str, payload: dict, hf=None):
    if hf is not None: return hf
    terr = (payload or {}).get("terrain")
    if isinstance(terr, dict) and terr.get("side"):
        try:
            import numpy as _np
            side, stype = int(terr["side"]), ((payload.get("settlement") or {}).get("type") or "")
            hp = (_estate_ground(settlement_id) if stype == "Fortification" else None) or _asset_path("tier3", f"{settlement_id}_heightmap.bin")
            if hp and os.path.exists(hp) and os.path.getsize(hp) == side * side * 4:
                return _np.fromfile(hp, dtype=_np.float32).reshape(side, side)
        except Exception: pass
    return None

def _hf_dry_flat(hf, x: float, z: float, wfloor: float, max_slope: float = 0.25) -> bool:
    if hf is None: return True
    n, ix, iz = hf.shape[0], int(round(x)), int(round(z))
    if ix < 2 or iz < 2 or ix >= n - 2 or iz >= n - 2: return False
    h = float(hf[iz, ix])
    if not math.isfinite(h) or h <= wfloor: return False
    if math.hypot(0.5 * (float(hf[iz, ix + 1]) - float(hf[iz, ix - 1])),
                  0.5 * (float(hf[iz + 1, ix]) - float(hf[iz - 1, ix]))) > max_slope: return False
    return all(float(hf[iz + dz, ix + dx]) > wfloor and abs(float(hf[iz + dz, ix + dx]) - h) <= max_slope * 2.4
               for dx, dz in ((-2, 0), (2, 0), (0, -2), (0, 2)))

def _safe_poly(ring, holes=None, buf: float = 0.0):
    from shapely.geometry import Polygon
    if not isinstance(ring, (list, tuple)) or len(ring) < 3: return None
    try:
        pts = [(float(p[0]), float(p[1])) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) < 3: return None
        hs = [[(float(p[0]), float(p[1])) for p in h if isinstance(p, (list, tuple)) and len(p) >= 2]
              for h in (holes or ()) if isinstance(h, (list, tuple))]
        g = Polygon(pts, [h for h in hs if len(h) >= 3]).buffer(0)
        if g.is_empty: return None
        return g.buffer(buf, quad_segs=6) if buf else g
    except Exception:
        return None

def _safe_line(pts, buf: float):
    from shapely.geometry import LineString
    if not isinstance(pts, (list, tuple)) or len(pts) < 2: return None
    try:
        xy = [(float(p[0]), float(p[1])) for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(xy) < 2: return None
        g = LineString(xy).buffer(float(buf), quad_segs=6)
        return None if g.is_empty else g
    except Exception:
        return None

def _safe_rings(raw, buf: float = 0.0):
    """Unwrap nested polygon rings ([ext, *holes] or list thereof) into valid Shapely polygons."""
    out = []
    if not isinstance(raw, (list, tuple)) or not raw: return out
    is_pt = lambda q: isinstance(q, (list, tuple)) and len(q) >= 2 and isinstance(q[0], (int, float))
    if is_pt(raw[0]):
        g = _safe_poly(raw, buf=buf)
        return [g] if g is not None else out
    if isinstance(raw[0], (list, tuple)) and raw[0] and is_pt(raw[0][0]):
        g = _safe_poly(raw[0], raw[1:], buf=buf)
        return [g] if g is not None else out
    for item in raw: out.extend(_safe_rings(item, buf=buf))
    return out

def _poly_from_runs(runs):
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union
    if not isinstance(runs, (list, tuple)) or not runs: return None
    if isinstance(runs[0], (list, tuple)) and len(runs[0]) >= 2 and isinstance(runs[0][0], (int, float)):
        return _safe_poly(runs)
    closed, open_pts = [], []
    for r in runs:
        pts = r.get("pts") if isinstance(r, dict) else (r if isinstance(r, (list, tuple)) else None)
        if not pts: continue
        if isinstance(r, dict) and r.get("closed", True):
            pg = _safe_poly(pts)
            if pg is not None: closed.append(pg)
        else:
            for p in pts:
                if isinstance(p, (list, tuple)) and len(p) >= 2 and isinstance(p[0], (int, float)):
                    open_pts.append((float(p[0]), float(p[1])))
    if closed: return unary_union(closed)
    if len(open_pts) >= 3:
        p = _safe_poly(open_pts)
        if p is not None: return p
        try: return MultiPoint(open_pts).convex_hull
        except Exception: return None
    return None

def _castle_ward_poly(layout: dict, cf=None):
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from db import palisade as _pal
    if cf:
        rings = _safe_rings(cf.get("ward"))
        if rings: return unary_union(rings)
        for k in ("poly", "palisade"):
            pg = _poly_from_runs(cf.get(k))
            if pg is not None and not pg.is_empty: return pg
        return _pal._rect(cf["keep"]).buffer(14.0) if isinstance(cf.get("keep"), dict) and "w" in cf["keep"] else None
    pg = _poly_from_runs(layout.get("palisade"))
    if pg is not None and not pg.is_empty: return pg
    blds = layout.get("buildings") or []
    box = lambda b: _pal._rect(b) if all(k in b for k in ("x", "z", "w", "l")) else Point(float(b["x"]), float(b["z"])).buffer(2.0)
    walls = [b for b in blds if isinstance(b, dict) and b.get("shape") in ("wall", "tower", "gate") and "x" in b and "z" in b]
    if len(walls) >= 3: return unary_union([box(b) for b in walls]).convex_hull
    keep = next((b for b in blds if isinstance(b, dict) and b.get("name") == "Keep" and "x" in b), None)
    rc = (layout.get("reserved_curtain") or {}).get("outlines") or []
    if keep and rc and len(rc[0]) >= 3:
        ang = -math.radians(float(keep.get("angle") or 0.0))
        c, s = math.cos(ang), math.sin(ang)
        return _safe_poly([(float(keep["x"]) + lx * c + lz * s, float(keep["z"]) - lx * s + lz * c) for lx, lz in rc[0]])
    if keep and "w" in keep: return _pal._rect(keep).buffer(16.0)
    pts = [box(b) for b in blds if isinstance(b, dict) and "x" in b and "z" in b]
    return unary_union(pts).convex_hull.buffer(6.0) if len(pts) >= 3 else None

def _overlay_excl(layout: dict, payload: dict, cf):
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from db import palisade as _pal
    try: geoms = list(_pal.town_avoid(layout))
    except Exception: geoms = []
    def _add(g):
        if g is not None and not g.is_empty: geoms.append(g)
    for b in list(layout.get("buildings") or []) + (list(cf.get("lots") or []) if isinstance(cf, dict) else []):
        if not isinstance(b, dict): continue
        shp = b.get("shape")
        try:
            if b.get("name") == "Keep":
                for p in _pal._keep(b): _add(p.buffer(1.6))
            elif shp == "moat":
                _add(_safe_poly(b.get("footprint"), buf=1.5) or (_pal._rect(b).buffer(1.5) if all(k in b for k in ("x", "z", "w", "l")) else None))
            elif shp in ("wall", "gate", "tower"):
                _add(_safe_poly(b.get("footprint"), buf=1.2) or (_pal._rect(b).buffer(1.2) if all(k in b for k in ("x", "z", "w", "l"))
                     else (Point(float(b["x"]), float(b["z"])).buffer(2.5) if "x" in b and "z" in b else None)))
            elif b.get("footprint"):
                _add(_safe_poly(b["footprint"], buf=1.5))
            elif all(k in b for k in ("x", "z", "w", "l")):
                _add(_pal._rect(b).buffer(1.5))
        except Exception: pass
    if isinstance(cf, dict) and isinstance(cf.get("keep"), dict):
        try:
            for p in _pal._keep(cf["keep"]): _add(p.buffer(1.6))
        except Exception: pass
    for m in (layout.get("moat"), (cf or {}).get("moat") if isinstance(cf, dict) else None, (cf or {}).get("moat_band") if isinstance(cf, dict) else None):
        if isinstance(m, dict) and len(m.get("line") or ()) >= 2 and m.get("width"):
            ln = [(float(p[0]), float(p[1])) for p in m["line"] if isinstance(p, (list, tuple)) and len(p) >= 2]
            if m.get("closed", True) and len(ln) >= 3 and ln[0] != ln[-1]: ln.append(ln[0])
            _add(_safe_line(ln, float(m["width"]) / 2.0 + 2.0))
        elif isinstance(m, (list, tuple)):
            for g in _safe_rings(m, buf=1.5): _add(g)
    if isinstance(cf, dict):
        for tk in ("towers", "gate_towers"):
            for t in cf.get(tk) or ():
                if isinstance(t, (list, tuple)) and len(t) >= 2:
                    try: _add(Point(float(t[0]), float(t[1])).buffer((float(t[2]) / 2.0 if len(t) >= 3 else 3.0) + 1.2))
                    except Exception: pass
    walls = layout.get("walls") if isinstance(layout.get("walls"), dict) else None
    for t in (walls.get("towers") or () if walls else ()):
        try:
            if isinstance(t, dict) and "x" in t and "z" in t: _add(Point(float(t["x"]), float(t["z"])).buffer(float(t.get("diam") or 6.6) / 2.0 + 1.2))
            elif isinstance(t, (list, tuple)) and len(t) >= 2: _add(Point(float(t[0]), float(t[1])).buffer((float(t[2]) / 2.0 if len(t) >= 3 else 3.3) + 1.2))
        except Exception: pass
    drv = (payload.get("dress") or {}).get("river")
    if isinstance(drv, dict) and len(drv.get("line") or ()) >= 2:
        _add(_safe_line(drv["line"], float(drv.get("width") or 8.0) / 2.0 + 2.5))
    rw = {"kings_road": 4.7, "arterial": 4.2, "street": 3.6, "lane": 3.0, "path": 2.6}
    for rd in layout.get("roads") or []:
        if isinstance(rd, dict) and all(k in rd for k in ("x1", "z1", "x2", "z2")):
            _add(_safe_line([(rd["x1"], rd["z1"]), (rd["x2"], rd["z2"])], rw.get(str(rd.get("type") or ""), 3.4)))
        elif isinstance(rd, (list, tuple)) and len(rd) >= 2:
            _add(_safe_line(rd, 2.5))
    if isinstance(cf, dict):
        for w in cf.get("ways") or []:
            if isinstance(w, dict): _add(_safe_line(w.get("pts"), 2.0))
        _add(_safe_line(cf.get("gate_way"), 2.2))
    return unary_union(geoms) if geoms else None

def _siege_camp_overlay(conn, settlement_id: str, payload: dict, hf=None):
    """Pure serve-time 3D besieging camp overlay (dry, flat, road/water/moat-free, exterior)."""
    layout = payload.get("layout") if (conn is not None and isinstance(payload, dict)) else None
    if not isinstance(layout, dict): return None
    from db import castle_style as _cs, war_engine as _we, war_leaguer as _wl
    cf = next((f for f in layout.get("features") or [] if isinstance(f, dict) and f.get("kind") == "castle"), None)
    cf_fort, hit = str((cf or {}).get("fort_id") or ""), None
    for w in _we.active_wars(conn):
        if w.get("status") != "raging": continue
        det = _we._det(w.get("detail"))
        sg = det.get("siege") or {}
        if not sg.get("invest_day") or sg.get("fallen_day"): continue
        fort = _wl.siege_fort(conn, sg, w)
        if str(settlement_id) in {str(x) for x in (fort, sg.get("target_loc"), sg.get("town_loc")) if x} or (cf_fort and fort and cf_fort == str(fort)):
            hit = (w, det, sg, _wl.siege_stage(sg)); break
    if hit is None: return None
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from shapely.prepared import prep
    w, det, sg, stage = hit
    war_id = str(w["id"])
    row = _we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else int(sg["invest_day"])
    atk_banners = int(((_we._hosts_of(conn, war_id) or {}).get("attacker") or {}).get("banners") or 200)
    works_prog = float(min(100, max(0, _we.siege_progress_at(
        war_id, int(sg["invest_day"]), today, int(sg.get("garrison") or 0), int(sg.get("setback") or 0),
        pace=float(sg.get("pace") or 1.0), can_sortie=bool(sg.get("can_sortie", True)),
        wall_level=int(sg.get("wall_level") or 0), atk_banners=atk_banners))))
    ws = _we._load_state(conn)
    fs, lg = ws.get("field") or {}, ws.get("leaguer") or {}
    battle_ongoing = bool(
        int((det.get("assault_pending") or {}).get("day") or 0) == today or int((det.get("battle_pending") or {}).get("day") or 0) == today
        or (fs.get("war_id") == war_id and int(fs.get("day") or 0) == today and not fs.get("done") and fs.get("phase") in ("oration", "station", "clash1", "clash2", "clash3"))
        or (lg.get("war_id") == war_id and int(lg.get("day") or 0) == today and not lg.get("done") and lg.get("phase") in ("esc_station", "esc_final", "esc_fight", "escalade_dawn", "storm", "walls", "ladders", "breach", "sally", "assault")))
    size, hf_arr = float(layout.get("size") or 120.0), _overlay_hf(settlement_id, payload, hf)
    bmax = min(size, float(hf_arr.shape[0] - 1)) if hf_arr is not None else size
    clvl = ((layout.get("water") or {}).get("coast") or {}).get("level")
    wfloor = (float(clvl) + 0.35) if clvl is not None else (0.35 if (layout.get("has_coast") or ((payload.get("settlement") or {}).get("blob") or {}).get("has_sea")) else 0.25)
    ward, walls = _castle_ward_poly(layout, cf), (layout.get("walls") if isinstance(layout.get("walls"), dict) else None)
    wpoly = (_safe_poly(walls.get("poly")) or _poly_from_runs(walls.get("line") or walls.get("lines"))) if (walls and walls.get("built", True)) else None
    defense = (unary_union([g for g in (wpoly, ward) if g is not None and not g.is_empty]) if (stage == "town" and wpoly is not None)
               else (ward if ward is not None and not ward.is_empty else (wpoly if wpoly is not None else Point(size / 2.0, size / 2.0).buffer(min(22.0, size * 0.2)))))
    cx, cz = float(defense.centroid.x), float(defense.centroid.y)
    excl = unary_union([g for g in (_overlay_excl(layout, payload, cf), defense.buffer(2.5)) if g is not None and not g.is_empty])
    pexcl = prep(excl)
    def spot_ok(x: float, z: float, pad: float = 0.0) -> bool:
        if x < 4.0 or z < 4.0 or x > bmax - 4.0 or z > bmax - 4.0 or not _hf_dry_flat(hf_arr, x, z, wfloor): return False
        pt = Point(x, z)
        return not pexcl.contains(pt) and (pad <= 0.0 or excl.distance(pt) >= pad)
    gs = [g for g in (walls.get("gates") or []) if g.get("kind") == "gate" and not g.get("sally")] if (stage == "town" and walls) else []
    g0 = next((g for g in gs if g.get("road_type") == "kings_road"), gs[0] if gs else None)
    gb = next((b for b in layout.get("buildings") or [] if isinstance(b, dict) and b.get("shape") == "gate" and "x" in b), None)
    gate_pt = next(((float(c[0]), float(c[1])) for c in (
        (g0["x"], g0["z"]) if g0 else None, (cf or {}).get("street_end") if isinstance(cf, dict) else None,
        (cf or {}).get("gate_mouth") if isinstance(cf, dict) else None, (cf or {}).get("gate") if isinstance(cf, dict) else None,
        (layout.get("moat") or {}).get("landing"), (gb["x"], gb["z"]) if gb else None)
        if isinstance(c, (list, tuple)) and len(c) >= 2), None)
    base_ang = math.atan2(gate_pt[1] - cz, gate_pt[0] - cx) if gate_pt else (_we.h01(f"sc_ang|{war_id}|{settlement_id}") * math.tau)
    def _ix_coords(g):
        if g.is_empty: return []
        if hasattr(g, "geoms"): return [c for sub in g.geoms for c in _ix_coords(sub)]
        return list(g.coords) if hasattr(g, "coords") else []
    best = None
    for idx_deg, deg in enumerate((0, 18, -18, 36, -36, 54, -54, 72, -72, 90, -90, 108, -108, 126, -126, 144, -144, 162, -162, 180)):
        ang = base_ang + math.radians(deg)
        ux, uz = math.cos(ang), math.sin(ang)
        pts = _ix_coords(LineString([(cx, cz), (cx + ux * bmax * 1.5, cz + uz * bmax * 1.5)]).intersection(defense.boundary))
        rw = max((math.hypot(px - cx, pz - cz) for px, pz in pts), default=max(12.0, math.sqrt(max(1.0, defense.area) / math.pi)))
        for off in (10.0, 14.0, 18.0, 24.0, 32.0, 44.0, 56.0):
            px, pz = cx + ux * (rw + off), cz + uz * (rw + off)
            if not spot_ok(px, pz, 2.0): continue
            sc = sum(1 for dx, dz in ((-6, 0), (6, 0), (0, -6), (0, 6), (-10, 4), (10, 4), (-5, -5), (5, -5)) if spot_ok(px + dx, pz + dz, 1.0))
            key = (sc, -abs(deg) * 0.05, -off * 0.01, -idx_deg)
            if best is None or key > best[0]: best = (key, px, pz)
            if sc >= 7 and abs(deg) <= 36: break
        if best is not None and best[0][0] >= 7 and abs(deg) <= 36: break
    if best is None: return None
    camp_x, camp_z = round(best[1], 2), round(best[2], 2)
    dist_c = math.hypot(cx - camp_x, cz - camp_z) or 1.0
    fx, fz = (cx - camp_x) / dist_c, (cz - camp_z) / dist_c
    rx, rz, d_clear, placed, sk = -fz, fx, max(0.0, float(excl.distance(Point(camp_x, camp_z)))), [], f"scamp|{war_id}|{settlement_id}|{stage}"
    def mk(lat: float, fwd: float, sep: float, pad: float, tag: str, kind=None, pair=False):
        cands = [(camp_x + rx * lat + fx * fwd, camp_z + rz * lat + fz * fwd)]
        if abs(lat) > 0.5: cands.append((camp_x - rx * lat + fx * fwd, camp_z - rz * lat + fz * fwd))
        base_a = _we.h01(f"{sk}|{tag}|a") * math.tau
        for tx, tz in cands:
            for rad in (0.0, 2.8, 5.5, 8.5, 12.0, 16.0):
                steps = 1 if rad == 0.0 else 8
                for k in range(steps):
                    a = base_a + k * (math.tau / steps)
                    qx, qz = tx + math.cos(a) * rad, tz + math.sin(a) * rad
                    if spot_ok(qx, qz, pad) and all(math.hypot(qx - ox, qz - oz) >= (orad + sep) for ox, oz, orad in placed):
                        placed.append((qx, qz, sep))
                        p = (round(qx, 2), round(qz, 2))
                        return [p[0], p[1]] if pair else {"x": p[0], "z": p[1], "yaw": round(math.atan2(cx - p[0], cz - p[1]), 3), **({"kind": kind} if kind else {})}
        return None
    pav = mk(0.0, -2.5, 3.0, 2.2, "pav", "pavilion") or mk(0.0, 0.0, 2.4, 1.6, "pav2", "pavilion")
    ekinds = [k for thr, k in ((10, "mantlet"), (30, "ram"), (55, "tower"), (75, "trebuchet")) if works_prog >= thr]
    fwd_e, fwd_p = min(6.0, max(0.0, d_clear - 2.2)), min(8.5, max(0.0, d_clear - 1.2))
    engines = [p for p in (mk((i - (len(ekinds) - 1) / 2.0) * 6.0, fwd_e, 2.4, 1.6, f"eng{i}", ek) for i, ek in enumerate(ekinds)) if p]
    tents = [t for t in [pav] + [
        mk(((i % 5) - 2.0) * 5.2 + (_we.h01(f"{sk}|st|{i}") - 0.5) * 1.6, -4.5 - (i // 5) * 5.2, 2.5, 1.6, f"st{i}", "soldier")
        for i in range(max(4, min(10, 4 + atk_banners // 120)))] if t]
    n_f = max(2, min(4, 2 + len(tents) // 4))
    watchfires = [p for p in (mk((i - (n_f - 1) / 2.0) * 6.5, -1.5, 2.0, 1.0, f"wf{i}", pair=True) for i in range(n_f)) if p]
    n_p, n_b, n_c = max(6, min(12, 6 + atk_banners // 150)), max(3, min(5, 3 + atk_banners // 250)), max(3, min(6, 3 + atk_banners // 220))
    pickets = [p for p in (mk((i - (n_p - 1) / 2.0) * 4.0, fwd_p, 1.6, 0.8, f"pk{i}") for i in range(n_p)) if p]
    banners = [p for p in (mk((i - (n_b - 1) / 2.0) * 7.5, 2.0, 1.5, 0.8, f"bn{i}") for i in range(n_b)) if p]
    cavalry_posts = [p for p in (mk((-1.0 if i % 2 == 0 else 1.0) * (13.0 + (i // 2) * 3.8), -2.0, 2.2, 1.2, f"cv{i}") for i in range(n_c)) if p]
    if not (tents or engines or pickets or banners): return None
    bcol = "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(round(c * 255)))) for c in _cs.realm_colour(str(w.get("attacker_title") or war_id))))
    _atk_arms = _cs.arms_for_title(conn, str(w.get("attacker_title") or ""), prefer_holder=True)
    return {"active": True, "war_id": war_id, "attacker_name": _we._strip(det.get("atk_name") or w.get("attacker_title") or "Besiegers"),
            "banner_color": bcol, **({"attacker_arms": _atk_arms} if _atk_arms else {}),
            "stage": stage, "works_prog": round(works_prog, 1), "battle_ongoing": battle_ongoing,
            "camp_center": [camp_x, camp_z], "facing_deg": round(math.degrees(math.atan2(fx, fz)) % 360.0, 1),
            "tents": tents, "watchfires": watchfires, "engines": engines, "pickets": pickets,
            "banners": banners, "cavalry_posts": cavalry_posts, "resting_share": 0.15 if battle_ongoing else 0.72}

def _bailey_works_overlay(conn, settlement_id: str, payload: dict, works=None, hf=None):
    """Pure serve-time castle bailey military works anchors strictly inside the castle ward."""
    layout = payload.get("layout") if (conn is not None and isinstance(payload, dict)) else None
    if not isinstance(layout, dict): return None
    cf = next((f for f in layout.get("features") or [] if isinstance(f, dict) and f.get("kind") == "castle"), None)
    fort_id = str(settlement_id) if ((payload.get("settlement") or {}).get("type") == "Fortification") else str((cf or {}).get("fort_id") or "")
    if not fort_id: return None
    if works is None:
        from db import finance_works as _fw, war_engine as _we
        r = _we._one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) WHERE c.type = 'County' RETURN c.blob ORDER BY c.id LIMIT 1", {"id": fort_id})
        works = _fw.works_of(_parse_json(r[0])) if r else {"active": None, "built": {}}
    built, act, wanted = (works or {}).get("built") or {}, (works or {}).get("active"), {}
    targets = {fort_id, str(settlement_id)}
    ok_t = lambda v: not isinstance(v, dict) or not (pids := _work_pids(v)) or bool(pids & targets)
    for k in ("barracks", "armoury", "stables"):
        if built.get(k) and ok_t(built[k]): wanted[k] = (True, 3)
        elif isinstance(act, dict) and act.get("key") == k and ok_t(act):
            st = max(1 if int(act.get("weeks_done") or 0) > 0 else 0, _work_stage(act))
            if st >= 1: wanted[k] = (False, st)
    if not wanted: return None
    ward = _castle_ward_poly(layout, cf)
    if ward is None or ward.is_empty: return None
    import zlib as _zl
    from shapely.geometry import Point
    from shapely.prepared import prep
    hf_arr, excl = _overlay_hf(settlement_id, payload, hf), _overlay_excl(layout, payload, cf)
    clvl = ((layout.get("water") or {}).get("coast") or {}).get("level")
    wfloor = (float(clvl) + 0.35) if clvl is not None else (0.35 if layout.get("has_coast") else 0.25)
    pexcl = prep(excl) if excl is not None else None
    ward_in = ward.buffer(-2.0)
    if ward_in.is_empty or ward_in.area < 12.0: ward_in = ward.buffer(-0.6) if not ward.buffer(-0.6).is_empty else ward
    pward, wcx, wcz = prep(ward_in), float(ward.centroid.x), float(ward.centroid.y)
    max_r, placed, out = max(6.0, math.hypot(ward.bounds[2] - ward.bounds[0], ward.bounds[3] - ward.bounds[1]) * 0.55), [], {}
    for k, (is_built, st) in wanted.items():
        base, hit = (_zl.crc32(f"bailey|{fort_id}|{k}".encode()) % 360) * math.pi / 180.0, None
        for pad, sep in ((1.4, 4.2), (0.5, 2.5)):
            for rad in (1.0 + i * 2.0 for i in range(int(max_r / 2.0) + 1)):
                for j in range(16):
                    a = base + j * (math.tau / 16.0)
                    px, pz = wcx + math.cos(a) * rad, wcz + math.sin(a) * rad
                    pt = Point(px, pz)
                    if not pward.contains(pt) or not _hf_dry_flat(hf_arr, px, pz, wfloor): continue
                    if pexcl is not None and (pexcl.contains(pt) or excl.distance(pt) < pad): continue
                    if any(math.hypot(px - ox, pz - oz) < sep for ox, oz in placed): continue
                    hit = (round(px, 2), round(pz, 2)); break
                if hit: break
            if hit: break
        if hit:
            placed.append(hit)
            out[k] = {"built": is_built, "stage": int(st), "x": hit[0], "z": hit[1], "yaw": round(math.atan2(wcx - hit[0], wcz - hit[1]), 3)}
    return out or None


def _on_present_wild_entry(building_id: str, bdict: dict, name: str, parent, req_id=None) -> None:
    """Physical-entry hook for secret outlaw POIs & coastal Shipwrecks (NEVER runs on spyglass)."""
    in_b = _player_present_in(building_id)
    if not (in_b or (req_id and _player_present_in(req_id))):
        return
    from db import sites as _sites_e
    pid = _player_id()
    if _sites_e._secret_poi_kind(name, bdict):
        from db import finance_engine as _fe_e, location_chain as _lc_e, outlaw_sites as _os_e
        d_ord, cid = _os_e._today_ord(_conn), _lc_e.county_of_location(_conn, building_id) or ""
        with _generation_lock:
            if pid:
                fst = _fe_e._load_state(_conn)
                if _sites_e.learn(fst, pid, building_id, how="visited", day=d_ord):
                    _fe_e._save_state(_conn, fst)
            _os_e.seed_living_outlaws_if_unseeded(_conn, cid, building_id, d_ord)
            _os_e.materialize_pending_stash(_conn, building_id)
        return
    wkind = open_country.kind_of(bdict, name)
    if wkind == "Shipwreck" or (bdict.get("point_scene") and isinstance(parent, dict) and parent.get("type") in ("Beach", "Coastline")):
        from db import econ as _ec_e, location_chain as _lc_e, maritime_pois as _mp_e
        cid, est, mst, bound = _lc_e.county_of_location(_conn, building_id) or "", _ec_e.load(_conn), _mp_e._load(_conn), False
        for wid, w in sorted((est.get("wrecks") or {}).items()):
            if isinstance(w, dict) and w.get("status", "open") == "open" and str(w.get("county") or "") == cid and wid not in mst["wrecks"]:
                with _generation_lock:
                    if _mp_e.bind_wreck_to_poi(_conn, est, wid, cid).get("ok"):
                        bound = True
        if bound:
            with _generation_lock:
                _ec_e.save(_conn, est)
        if pid:
            try: import tick_engine as _te_e; locs = _te_e._get_locations()
            except Exception: locs = None
            locs_eff = locs if in_b else {**(locs if isinstance(locs, dict) else {}), pid: building_id}
            with _generation_lock:
                _mp_e.shipwreck_state(_conn, pid, building_id, locations=locs_eff, materialize=True)


@router.get("/api/world/settlement/{settlement_id}")
def world_settlement(settlement_id: str, full: bool = False):
    """
    Tier-3 payload: the settlement's street/building layout plus whatever
    structures are already materialized. LAZY by default — only the layout
    geometry is generated here (~0.5s for a fresh city); buildings get their
    interiors/occupants one at a time via the /lot/ endpoint when clicked.
    Pass ?full=1 to force the old whole-settlement materialization.
    """
    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    res = _conn.execute(
        "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.x, s.y, s.elevation, s.blob",
        {"id": settlement_id},
    )
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    name, stype, x, y, elevation, blob = res.get_next()
    if stype not in ("Settlement", "Village", "Fortification"):
        raise HTTPException(
            status_code=400, detail=f"{settlement_id} is a {stype}, not a Settlement/Village/Fortification"
        )

    from db.generate_on_demand import (
        NON_ENTERABLE_SHAPES,
        ensure_layout_geometry,
        ensure_poi_grounds_layout,
        ensure_settlement_layout,
        existing_structures,
    )

    _c_id, _c_name, _c_works = _county_works_for(settlement_id)
    if stype == "Fortification" and _estate_ready(settlement_id, ESTATE_WAIT_S) == "building":
        raise _ESTATE_BUSY      # (E5a review B4: waited for OUTSIDE the lock; E5d: still planned or cancelled - busy now)
    try:
        with _generation_lock:
            if stype == "Fortification":
                # Castle grounds: same layout contract, walkable bailey.
                layout, generated = ensure_poi_grounds_layout(_conn, settlement_id)
                try:
                    from db import castle_envelope as _ce_lw, generate_on_demand as _god_lw
                    _wlvl = _ce_lw.walls_level((_c_works or {}).get("built") or {})
                    if _wlvl and (int(layout.get("curtain_level") or 0) < _wlvl or layout.get("reserved_curtain")):
                        if _god_lw.raise_lone_castle_walls(_conn, settlement_id, _wlvl):
                            layout, _ = ensure_poi_grounds_layout(_conn, settlement_id)
                except Exception as _lw_exc:
                    print(f"[settlement] lone castle walls check skipped: {_lw_exc}")
            elif full:
                layout, generated = ensure_settlement_layout(_conn, settlement_id)
            else:
                layout, generated = ensure_layout_geometry(_conn, settlement_id, fit=True)
    except _estate_store.Busy:
        raise _ESTATE_BUSY
    except (LookupError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Generation failed: {e}")
    if stype == "Fortification" and os.path.exists(_estate_store.layout_path(settlement_id)) and any(
            not q.get("structure_id") for q in ((_estate_store.load_layout(settlement_id) or {}).get("hamlet") or {}).get("lots") or []):
        _with_estate_locks("estate-hamlet", lambda: _estate_store.heal_hamlet(_conn, settlement_id))
    if stype == "Fortification":      # (E5d review B4: a visit begun while its estate was planned: filled in now)
        from db import arrivals as _arr_fill
        _arr_fill.fill_pending_visit(_conn, settlement_id)

    structures = existing_structures(_conn, settlement_id)
    # (PLAN_ESTATES E5a review B2) the ONE decision: an estate fort is served from its stored estate; the grounds-frame
    # keep, doors and serve below would be discarded for it, so they are not done (E5c review nit)
    _est_hm = _estate_ground(settlement_id) if stype == "Fortification" else None

    # THE KEEP AS ITS PLAN DRAWS IT (db/keep_dims.serve_keep): the shell
    # massing — heights, derived blocks, and each block's real outline grown
    # to the storey views' outward wall faces — and the plan's windows, ONE
    # pass, served with the Keep lot below. Computed before the doors, because
    # the keep's door is walked out through the same grown shell. Only for a
    # Keep lot built from the cached plan (its authored blocks, footprint for
    # footprint): anything else keeps its cached massing and its old door.
    keep_plan = None
    keep_served = {}   # lot index -> serve_keep()
    kstyle = None      # (FW7) the castle's style, computed once per request
    if stype == "Fortification" and not _est_hm:
        try:
            from db.castle_plan import load_cached_plan
            from db.keep_dims import same_footprints, serve_keep

            keep_plan = load_cached_plan(settlement_id)
            for i, slot in enumerate(layout.get("buildings", [])):
                if slot.get("name") == "Keep":
                    if keep_plan and slot.get("massing") and same_footprints(slot["massing"], keep_plan.get("massing")):
                        # (Phase W, RW1) the window list is the castle style's: computed first
                        try:
                            from db.castle_style import castle_style
                            kstyle = castle_style(_conn, settlement_id, keep_plan)
                        except Exception:
                            kstyle = None
                        sv = serve_keep(keep_plan, None, kstyle)
                        if sv is not None:
                            keep_served[i] = sv
                    break
        except Exception as exc:
            print(f"[keep_dims] no shell for {settlement_id}: {exc}")
            keep_served = {}

    # Front-door coordinates per lot (layout-local space). Pure geometry —
    # the same front-face formula generate_house_interior uses for the
    # entrance edge — so doors exist for unmaterialized lots too. Keyed by
    # structure_id when linked, else "lot:{index}". Walls/towers/gardens
    # have no doors.
    doors = {}
    from db.town_layout import has_door as _has_door
    for idx, slot in enumerate([] if _est_hm else layout.get("buildings", [])):
        if slot.get("shape") in NON_ENTERABLE_SHAPES:
            continue
        if not _has_door(slot):
            # a v2 town's spare plot, or a fallen or burnt house (db/town_plots): no door
            continue
        _slot_name_l = str(slot.get("name") or "").strip().lower()
        if "market" in _slot_name_l and "fish" not in _slot_name_l:
            # Open-air Market Square has no building door (Fish Market stays enterable).
            continue
        theta = math.radians(slot.get("angle", 0.0))
        ent = slot.get("entrance")
        if isinstance(slot.get("door_x"), (int, float)) and isinstance(slot.get("door_z"), (int, float)):
            # A v2 town's lot knows its street door (db/town_plan: on the facade, facing the
            # street it was laid along).
            fx, fy = float(slot["door_x"]), float(slot["door_z"])
        elif isinstance(ent, (list, tuple)) and len(ent) == 2:
            # A lot that knows its own front door (castle_grounds hands the
            # Keep its plan's `entrance`, in the lot-local plan frame): turned
            # by the lot's angle exactly as the client turns the keep's
            # massing, then carried to x, z. For the generic door (0, -l/2)
            # this is the formula below to the millimetre.
            ex, ey = float(ent[0]), float(ent[1])
            # The EXTERIOR door: the entrance is where the entrance room
            # meets the outside of the rooms, and a porch or forebuilding in
            # front of it is massing, not a room — the door stood inside that
            # stone box (look bench, 2026-09-23). Walked out through the
            # keep's massing, it lands on the porch's outer face, where
            # castle_grounds also ends the road. Through the SERVED shell when
            # the lot has one: the door stands on the grown facade the
            # storey views and the settlement tier both draw (the cached road
            # still ends where it did, at most the wall's growth short).
            if slot.get("massing"):
                from db.castle_grounds import keep_exterior_door
                walk = keep_served[idx]["massing"] if idx in keep_served else slot.get("massing")
                out = keep_exterior_door((ex, ey), walk)
                if out is not None:
                    ex, ey = out
            fx = slot["x"] + ex * math.cos(theta) - ey * math.sin(theta)
            fy = slot["z"] + ex * math.sin(theta) + ey * math.cos(theta)
        else:
            half_l = slot["l"] / 2.0
            fx = slot["x"] + half_l * math.sin(theta)
            fy = slot["z"] - half_l * math.cos(theta)
        doors[slot.get("structure_id") or f"lot:{idx}"] = [fx, fy]

    # THE CASTLE'S LOOK — stone, masonry, roofs, weathering, banner
    # (db/castle_style.py) — rides the Keep lot as `style`, attached HERE at
    # serve time and never saved: the cached layout stays byte-identical
    # (castle_grounds' small-keep identity law) and worlds built before the
    # style existed get it with no doctor. `layout` is a fresh json.load, so
    # the lot is replaced by a copy, not mutated in any cache. A client that
    # finds no `style` draws the castle as it always did.
    #
    # THE KEEP'S HEIGHTS ride the same way (db/keep_dims.py): the lot's
    # massing is replaced by a copy whose `h` is what BOTH tiers draw — the
    # plan's own, or taller where the keep's rooms need more than the exterior
    # showed (grow-only; `h_plan` keeps the plan's figure beside it) — with
    # the DERIVED blocks after it (`derived: true`: the roofed rooms no
    # authored block held, so every room has an outside). Only when the
    # lot's blocks are the plan's AUTHORED blocks, footprint for footprint.
    #
    # THE PLAN IS THE CASTLE: the same served massing carries every block's
    # real outline (keep_dims.shell_massing: polygon towers, turned ranges,
    # faces grown to the storey views' outward wall faces), and the lot
    # carries the plan's `windows` (plan frame, db/castle_windows.py — the
    # list the storey views cut), so the settlement tier draws the castle
    # the rooms make. The door above was walked out through this shell.
    # Each window carries its room's light class (`light_cls`: the
    # settlement tier lights it by the room's schedule), and the lot its
    # `outdoor_lights` (keep_dims.served_outdoor_lights).
    if stype == "Fortification" and not _est_hm:
        try:
            from db.castle_plan import load_cached_plan
            from db.castle_style import castle_style

            plan = keep_plan if keep_plan is not None else load_cached_plan(settlement_id)
            blds = layout.get("buildings", [])
            for i, slot in enumerate(blds):
                if slot.get("name") == "Keep":
                    style = kstyle if kstyle is not None and plan is keep_plan else castle_style(_conn, settlement_id, plan)
                    lot = {**slot, "style": style}
                    if i in keep_served:
                        from db.castle_windows import served_glazing
                        lot["massing"] = keep_served[i]["massing"]
                        # each window's glazing by the castle's wealth
                        # (castle_windows.resolve_glazing): glass was rare
                        # THE ONE WINDOW LIST (Phase W, db/window_list.py): the
                        # plan's windows the outside shows and the facade fill
                        # (`fill`, `blind`), culled, spaced and grouped once;
                        # the storey views pair theirs by `id`. `facade_windows`
                        # is retired (empty: an older client rolls nothing).
                        lot["windows"] = served_glazing(keep_served[i]["windows"], style)
                        lot["facade_windows"] = []
                        lot["window_list"] = 1
                        # ...and the keep's OUTDOOR LIGHTS (room-lighting
                        # epic; keep_dims.served_outdoor_lights): its courts'
                        # braziers, its walks' and roofs' fires, its gate
                        # passages' torches — plan frame, as the windows —
                        # from the plan, so the fire seen from the bailey is
                        # the one the furnisher stands in the court.
                        lot["outdoor_lights"] = [dict(o) for o in keep_served[i].get("outdoor_lights") or []]
                        # ...and its COURTS (PLAN_WILD W6; keep_dims.served_courts): each grade court's
                        # outline and the furniture the interior stands in it, so the bailey shows the court
                        # the keep's rooms show (its stone floor, its well, benches, barrels).
                        lot["courts"] = [dict(c) for c in keep_served[i].get("courts") or []]
                    blds[i] = lot
                    break
        except Exception as exc:
            print(f"[castle_style] no style for {settlement_id}: {exc}")

    # THE GROUNDS AS SERVED (db/castle_grounds.serve_grounds_layout): the
    # template ring's runs meeting their drums (a bailey cached before the
    # formula was mended had every corner open), and a moated castle's water
    # out beyond its curtain with the king's road bridged over it
    # (db/castle_moat.py). Serve time only, like the style and the shell: the
    # cache is never rewritten, and every world gets it with no reroll.
    if stype == "Fortification" and not _est_hm:
        keep_idx = next((i for i, b in enumerate(layout.get("buildings", [])) if b.get("name") == "Keep"), None)
        layout = _serve_castle_grounds(
            settlement_id, layout, keep_plan,
            keep_served[keep_idx]["massing"] if keep_idx in keep_served else None,
            doors.get((layout["buildings"][keep_idx].get("structure_id") or f"lot:{keep_idx}"))
            if keep_idx is not None else None)
        _cw_ov = _castle_walls_overlay(settlement_id, _c_works, layout.get("curtain_level"))
        if _cw_ov:
            layout = {**layout, **_cw_ov}

    try:
        from db import generate_on_demand as _god

        _blds = layout.get("buildings") if isinstance(layout, dict) else None
        if (
            stype in ("Settlement", "Village")
            and isinstance(layout, dict)
            and layout.get("kind") != "castle_grounds"
            and any(s.get("structure_id") for s in (_blds or []))
        ):
            # budget 40: a town's two or three dozen working buildings are
            # peopled on the FIRST showing (about a tenth of a second each,
            # once), so its directory names every shop at once; later
            # showings find nothing to do. (The ride there will do this ahead
            # of him when the journey build lands.)
            # Its own try (review 2026-11-10): a failure peopling one shop
            # must not cost the directory the names and kinds already stored.
            try:
                with _generation_lock:
                    _god.ensure_keepers_and_titles(_conn, settlement_id, budget=40)
            except Exception as exc:
                print(f"[settlement] keepers and titles pass failed: {exc}")
            try:
                from db import reeves as _reeves_notables
                with _generation_lock:
                    _pid_notables = _player_id()
                    if (
                        _pid_notables
                        and _reeves_notables.seat_settlement(_conn, _pid_notables) == settlement_id
                    ):
                        _reeves_notables.queue_town_notables(
                            _conn, _pid_notables, settlement_id
                        )
            except Exception as exc:
                print(f"[settlement] seat notables pass skipped: {exc}")

        # THE TOWN HAS A HEAD BEFORE ITS LORD WALKS IN (review 2026-11-10). A
        # new world stamps every reeve at birth; an older world, or a town
        # whose reeve has died, had one only in the lord's own seat. One
        # indexed read when he is there already.
        if stype in ("Settlement", "Village"):
            try:
                from db import reeves as _reeves
                with _generation_lock:
                    _reeves.reeve_of(_conn, settlement_id, create=True)
                    # ...and a house, once the town has one to give him.
                    _reeves.seat_stamped(_conn, settlement_id)
            except Exception as exc:
                print(f"[settlement] reeve check skipped: {exc}")

        if isinstance(_blds, list) and not _est_hm:
            _struct_meta = {}
            for _r in _rows(
                """
                MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)
                WHERE b.type = 'Structure'
                RETURN b.id, b.blob, coalesce(b.title, '')
                """,
                {"id": settlement_id},
            ):
                _b_blob = _parse_json(_r[1])
                _sub = (
                    str(_b_blob.get("charter_subcategory") or "").strip()
                    if isinstance(_b_blob, dict)
                    else ""
                )
                _struct_meta[_r[0]] = (_sub, str(_r[2] or ""))

            layout = {
                **layout,
                "buildings": [
                    {
                        **slot,
                        "kind": (
                            _struct_meta[slot["structure_id"]][0]
                            if slot.get("structure_id") in _struct_meta and _struct_meta[slot["structure_id"]][0]
                            else str(slot.get("name") or "")
                        ),
                        "title": (
                            _struct_meta[slot["structure_id"]][1]
                            if slot.get("structure_id") in _struct_meta
                            else ""
                        ),
                        **_slot_work_overlay(_idx, slot, settlement_id, _c_works),
                    }
                    for _idx, slot in enumerate(_blds)
                ],
            }
            if stype in ("Settlement", "Village") and isinstance(layout.get("walls"), dict):
                _tw_ov = _town_walls_overlay(settlement_id, _c_works)
                if _tw_ov:
                    layout = {**layout, "walls": {**layout["walls"], **_tw_ov}}
    except Exception as exc:
        print(f"[settlement] keepers and titles skipped: {exc}")

    if hidden:
        layout = _filter_layout_entries(layout, hidden)

    county = {"id": _c_id, "name": _c_name} if _c_id else None

    terrain = None
    hm_path = os.path.join(ASSETS_DIR, "tier3", f"{settlement_id}_heightmap.bin")
    # (PLAN_ESTATES E5a) an ESTATE fort is served under its own id from its stored estate (castle_link answers
    # `estate`): the estate's ground, its layout through the town castle view below. Every other fort is as it was.
    _est_link = bool(_est_hm)
    if _est_link:
        from db import estate as _estate
        hm_path, doors = _est_hm, {}      # (review: the grounds-frame doors dropped; withTownCastle gives the castle's)
    if os.path.exists(hm_path):
        floats = os.path.getsize(hm_path) // 4
        side = int(floats**0.5)
        if side * side == floats:
            terrain = {
                "side": side,
                "heightmap_url": f"/api/world/terrain/tier3/{settlement_id}/heightmap",
            }

    s_blob = _parse_json(blob)
    if hidden and isinstance(s_blob, dict) and isinstance(s_blob.get("setting"), dict):
        _fst = _filter_setting_roads(s_blob["setting"], hidden)
        if _fst is not s_blob["setting"]:
            s_blob = {**s_blob, "setting": _fst}
    settlement = {
        "id": settlement_id,
        "name": name,
        "type": stype,
        "x": x,
        "y": y,
        "elevation": elevation,
        "blob": s_blob,
    }
    # The place's setting (db/settlement_setting.py) at the top level, when it
    # has one: the tier-3 map's sea, river, roads and ground. Old worlds: no key.
    if isinstance(settlement["blob"], dict) and isinstance(settlement["blob"].get("setting"), dict):
        settlement["setting"] = settlement["blob"]["setting"]
    try:
        from db import known_places as _kp_pay
        _known = _kp_pay.known_for(_conn, _player_id(), settlement_id, layout=layout)
    except Exception as exc:
        print(f"[known_places] settlement skipped: {exc}")
        _known = {
            "all": stype == "Fortification" or (
                isinstance(layout, dict) and layout.get("kind") == "castle_grounds"
            ),
            "lots": [],
        }
    if stype in ("Settlement", "Village"):
        layout = _town_castle_view(settlement_id, layout, works=_c_works)     # (PLAN_CT2 T4b: a no-op but for a T2 town castle)
        # (PLAN_CT2 T7b) a besieged town's gates are SHUT (war_engine: the host sat down before its built wall, the
        # siege's town stage): the town wall draws its leaves closed. Only then is the key added.
        if isinstance(layout, dict) and isinstance(layout.get("walls"), dict) and _town_gates_shut(settlement_id):
            layout = {**layout, "walls": {**layout["walls"], "shut": True}}
    elif _est_link:
        # (PLAN_ESTATES E5a) the estate layout as the fort's scene: the same castle feature a town's carries (keep, lots tagged
        # fort_lot + fort_lot_index into the derived grounds view, structures), served under the fort's id
        _elay = _estate.load_layout(settlement_id)
        if isinstance(_elay, dict):
            layout = _town_castle_view(settlement_id, _filter_layout_entries(_elay, hidden) if hidden else _elay, works=_c_works)
            # (estates-int5) the mill the scene draws is the county Watermill it enters: its id (an estate laid before
            # the layout carried it: the fort's own record) and its name, served only for a standing, unhidden mill
            _ml = layout.get("mill") if isinstance(layout, dict) else None
            if isinstance(_ml, dict):
                _mid = _ml.get("mill_id") or (((s_blob or {}).get("setting") or {}).get("estate_mill") or {}).get("mill_id")
                _mn = next(iter(_rows("MATCH (b:LocationNode {id: $id}) WHERE b.type = 'Structure' RETURN b.name",
                                      {"id": _mid})), None) if _mid and _mid not in (hidden or ()) else None
                layout = {**layout, "mill": {**{k: v for k, v in _ml.items() if k != "mill_id"},
                                             **({"mill_id": _mid, "name": _mn[0]} if _mn else {})}}
    # (PLAN_SALLY S2a) a lone castle's river, read once: the postern's way keeps off it, the dress draws it (an estate's
    # river is its own layout's: never the grounds plan's)
    _rv_pre = (_castle_river(settlement_id, s_blob, hm_path)
               if stype == "Fortification" and not _est_link and os.path.exists(hm_path) else None)
    layout = _with_palisade(layout, stype, s_blob, _rv_pre)
    # (PLAN_CT2 W1) a castle under siege hangs its HOARDINGS (the timber galleries over its curtain and towers): a lone
    # fort's own, or a town's castle (its feature's fort). Only then is the key added.
    if isinstance(layout, dict):
        _bfort = settlement_id if stype == "Fortification" else next(
            (f.get("fort_id") for f in layout.get("features") or [] if isinstance(f, dict) and f.get("kind") == "castle"
             and f.get("fort_id")), None)
        _bstage = _fort_siege_stage(str(_bfort)) if _bfort else None
        if _bstage:
            layout = {**layout, "besieged": True}
        # (PLAN_SALLY D10) `castle_shut`: the castle stage (its palisade gate, its castle_gate on the town wall); the town
        # stage is `walls.shut`. Either way the postern and the wall's sally door say where a foot walk out leads
        if _bstage == "castle":
            layout = {**layout, "castle_shut": True}
        if _bstage or (layout.get("walls") or {}).get("shut"):
            layout = _postern_out(layout, _bfort, settlement_id, "castle" if layout.get("castle_shut") else "town")
        if stype in ("Settlement", "Village"):
            _pc = _port_cogs_overlay(settlement_id, _c_works, s_blob, layout)
            if _pc is not None:
                layout = {**layout, "port_cogs": _pc}
    out = {
        "settlement": settlement,
        "county": county,
        "layout": layout,
        "structures": structures,
        "doors": doors,
        "terrain": terrain,
        "generated": generated,
        "known": _known,
    }
    try:
        from db import castle_style as _cs_ws
        if stype in ("Settlement", "Village") and _c_id:
            _t_arms = _cs_ws.arms_for_county(_conn, _c_id, prefer_holder=False)
            if _t_arms:
                out["town_arms"] = _t_arms
            if isinstance(layout, dict) and isinstance(layout.get("town_castle"), dict):
                _tc_fid = layout["town_castle"].get("fort_id")
                _tc_arms = _cs_ws.fort_arms(_conn, _tc_fid) if _tc_fid else None
                if _tc_arms:
                    out["keep_arms"] = _tc_arms
        elif stype == "Fortification":
            _k_arms = ((kstyle or {}).get("banner") or {}).get("arms")
            if not _k_arms and isinstance(layout, dict):
                _k_arms = next(
                    ((((f.get("keep") or {}).get("style") or {}).get("banner") or {}).get("arms")
                     for f in layout.get("features") or []
                     if isinstance(f, dict) and f.get("kind") == "castle"),
                    None,
                )
            if not _k_arms:
                _k_arms = _cs_ws.fort_arms(_conn, settlement_id)
            if _k_arms:
                out["keep_arms"] = _k_arms
    except Exception as exc:
        print(f"[heraldry] settlement arms skipped for {settlement_id}: {exc}")
    # THE DRESS (W2s, db/settlement_dress.py): biome, cover, silhouettes, far plane and, for a castle's
    # grounds, the surround's frame. Additive and read-only; absent on failure (the client defaults).
    _hf_dr = None
    try:
        import numpy as _np_dr
        from db import settlement_dress as _sd_pay
        if terrain:
            _s_dr = terrain["side"]
            _hf_dr = _np_dr.fromfile(hm_path, dtype=_np_dr.float32).reshape(_s_dr, _s_dr)
        out["dress"] = _sd_pay.dress(_conn, settlement_id, x, y, settlement.get("setting"), _hf_dr)
        if terrain and stype == "Fortification" and not _est_link:      # (an estate's surround and stands: E3/E6)
            _ox_dr, _n_dr = _sd_pay.surround_frame(terrain["side"])
            out["dress"]["surround"] = {
                "side": _n_dr, "cell": _sd_pay.SURROUND_CELL, "origin": [_ox_dr, _ox_dr],
                "url": f"/api/world/terrain/tier3/{settlement_id}/surround"}
            # (PLAN_CT2 R1) a lone castle's river, run on to the surround's rim (the surround carves its channel)
            _rv_dr = _rv_pre
            if _rv_dr:
                out["dress"]["river"] = _rv_dr
            # (PLAN_CT2 R4) the king's road beyond the square ROUTED over the surround (a lone castle's; a town
            # castle's land is its town's)
            _jt_dr = _drawn_joint(settlement_id, _sd_pay.fort_source(s_blob)[1])
            _kr_dr = []
            if not (isinstance(_jt_dr, dict) and _jt_dr.get("centre")):
                _t3_dr = os.path.join(ASSETS_DIR, "tier3", settlement_id)
                _kr_dr = _sd_pay.kings_cached(settlement_id, (layout or {}).get("roads"), hm_path,
                                              _sd_pay.surround_cached(hm_path, _t3_dr + "_surround.bin", _rv_dr),
                                              _rv_dr, _t3_dr + "_kings.json") or []
            out["dress"]["kings_run"] = _kr_dr
            # (PLAN_CT2 R2) the woods beyond the square (a town castle's: none, its land is its town's); R4 its hedges
            _hg_dr = []
            out["dress"]["stands"] = _sd_pay.castle_stands(
                settlement_id, settlement.get("setting"), (layout or {}).get("size") or terrain["side"] - 1,
                (layout or {}).get("roads"), _rv_dr, out["dress"]["biome"], _jt_dr, _kr_dr, _hg_dr)
            out["dress"]["hedges"] = _hg_dr
        elif terrain and _est_link and isinstance(layout, dict):
            # (PLAN_ESTATES E5b) an estate's own stands and hedges (laid into its layout by E3) are served as they are;
            # a layout without them gets the town's reading of its open ground - never the lone castle's surround too
            if isinstance(layout.get("stands"), list):
                out["dress"]["stands"], out["dress"]["hedges"] = layout["stands"], layout.get("hedges") or []
            else:
                _hg_dr = []
                out["dress"]["stands"] = _sd_pay.town_stands(
                    settlement_id, settlement.get("setting"), layout, out["dress"]["biome"], _hf_dr, _hg_dr)
                out["dress"]["hedges"] = _hg_dr
        elif terrain and stype in ("Settlement", "Village") and isinstance(layout, dict):
            # (PLAN_CT2 T5b) a town's or a village's lordship outside its built area: fields, hedges, copses, woods
            _hg_dr = []
            out["dress"]["stands"] = _sd_pay.town_stands(
                settlement_id, settlement.get("setting"), layout, out["dress"]["biome"], _hf_dr, _hg_dr)
            out["dress"]["hedges"] = _hg_dr
    except Exception as exc:
        print(f"[settlement] dress skipped: {exc}")
    # THE CAMP (town-layout B6, db/town_growth): the households a v2 town has no roof for stand on
    # its green until housed. {count, cids, green: the layout's greens[] polygon or None}.
    if stype in ("Settlement", "Village") and isinstance(layout, dict) and layout.get("version") == 2:
        try:
            from db import town_growth as _tg_pay
            out["camp"] = _tg_pay.camp(_conn, settlement_id, layout=layout)
        except Exception as exc:
            print(f"[settlement] camp skipped: {exc}")
    # WHERE A PARTY STANDS ON ARRIVAL (W5): the gate where the road in meets the
    # town, its facing (unit [fx, fz], into the town) and the nearest Stables
    # lot's centre (for the tied horses). Towns and villages only; the same
    # point tick_engine._town_gate_pose writes as the lord's pose.
    if stype in ("Settlement", "Village") and isinstance(layout, dict) \
            and layout.get("kind") != "castle_grounds":
        try:
            from db import town_arrival as _ta_pay
            # (arrival_for: a v1 layout exactly as arrival_point(layout, approach); a v2 one
            # on the real road the trip came by)
            _arr = _ta_pay.arrival_for(_conn, settlement_id, layout)
            if _arr:
                out["arrival"] = {"x": _arr["x"], "z": _arr["z"],
                                  "facing": _arr["facing"],
                                  "stables": _arr["stables"],
                                  "at": _arr.get("at"),
                                  "mounted": False}
                # HIS HORSE (towns-missing B5 + Epic 2.5): stands at the arrival point when he rode
                # in (or at his seat) AND holds an un-stabled mount; enriches mount + party_mounts.
                try:
                    import move_engine as _me_mt
                    from db import reeves as _rv_mt
                    _pid_mt = _me_mt.player_id()
                    _attach_arrival_mounts(
                        out["arrival"], settlement_id,
                        seat_id=_rv_mt.seat_settlement(_conn, _pid_mt) if _pid_mt else None,
                        pid=_pid_mt)
                except Exception as exc_mt:
                    print(f"[settlement] arrival mounted flag skipped: {exc_mt}")
                # THE POSE CATCHES UP (live smoke 11-12): a town's street plan is
                # drawn the first time it is OPENED, often after he rode in, so
                # tick_engine._town_gate_pose found no layout and wrote no pose.
                # He stands on this town's node with no pose here: he stands at
                # its arrival point, and the hud, the street and his company's
                # ring now all read the same spot.
                _pose_catch_up(settlement_id, _arr["x"], _arr["z"])
        except Exception as exc:
            print(f"[settlement] arrival point skipped: {exc}")
    if _est_link and isinstance(layout, dict):
        # (PLAN_ESTATES E5b) the estate's arrival: at the gate, in war at the edge on the road (the entry's own reading);
        # (E5c review B4) and his pose catches up as a town's does (a journey's end on the fort writes none)
        try:
            from db import generate_on_demand as _god_ea
            out["arrival"] = _estate_arrival(settlement_id, _god_ea.castle_link(_conn, settlement_id)["feat"],
                                             _fort_besieged(settlement_id), check_inside=_conn)
            if not out["arrival"].pop("_inside", False):
                from db import knights as _kn_mt
                _attach_arrival_mounts(
                    out["arrival"], settlement_id,
                    seat_id=settlement_id if _kn_mt.is_player_fort(_conn, settlement_id) else None)
            _pose_catch_up(settlement_id, out["arrival"]["x"], out["arrival"]["z"])
        except Exception as exc:
            print(f"[settlement] estate arrival skipped: {exc}")
    elif stype == "Fortification":
        try:
            import move_engine as _me_rc
            from db import stables as _st_rc
            _pid_rc = _me_rc.player_id()
            if _pid_rc:
                _st_rc.reclaim_home_horses(_conn, _pid_rc, settlement_id)
        except Exception as exc:
            print(f"[settlement] fort horse reclaim skipped: {exc}")
    try:
        from db import weather
        _w = weather.weather_at(_conn, node_id=settlement_id)
        if _w is not None:
            out["weather"] = _w
    except Exception as exc:
        print(f"[weather] settlement skipped: {exc}")
    for _ov_k, _ov_fn in (("siege_camp", lambda: _siege_camp_overlay(_conn, settlement_id, out, hf=_hf_dr)),
                          ("bailey_works", lambda: _bailey_works_overlay(_conn, settlement_id, out, works=_c_works, hf=_hf_dr))):
        try:
            _ov_v = _ov_fn()
            if _ov_v is not None: out[_ov_k] = _ov_v
        except Exception as exc:
            print(f"[settlement] {_ov_k} skipped: {exc}")
    _record_visit_if_present(settlement_id)
    return out


from collections import OrderedDict  # noqa: E402
_SERVED_GROUNDS = OrderedDict()     # (fix round S7) _serve_castle_grounds' memo for the polled street life


def _town_keep_door(feat, flay, shift, slot, plan):
    """(FW8) The town castle's CHOSEN keep door (town_castle.lay_grounds may
    take a court door of `door_alts` when the plan's own is unreachable) in
    the keep's plan frame — castle_to_town and the keep lot's turn undone —
    when it stands over a metre from the plan entrance's own door; else None
    (serve_keep's ordinary list, shared with every other view)."""
    try:
        sill = (feat.get("keep_door") or {}).get("sill")
        if not sill:
            return None
        S, sh = float(flay.get("size") or 0), shift or [0.0, 0.0]
        a = math.radians(float(feat.get("turn_deg") or 0.0) % 360.0)
        dx, dz = float(sill[0]) - float(feat["x"]), float(sill[1]) - float(feat["z"])
        lx = math.cos(a) * dx + math.sin(a) * dz + S / 2.0 + float(sh[0]) - float(slot["x"])
        lz = -math.sin(a) * dx + math.cos(a) * dz + S / 2.0 + float(sh[1]) - float(slot["z"])
        b = math.radians(float(slot.get("angle") or 0.0))
        door = (math.cos(b) * lx + math.sin(b) * lz, -math.sin(b) * lx + math.cos(b) * lz)
        from db.window_list import door_of
        own = door_of(plan, plan.get("massing") or [])
        return door if own is None or math.dist(own, door) > 1.0 else None
    except Exception as exc:
        print(f"[keep_dims] town keep door unread: {type(exc).__name__}: {exc}")
        return None


def _serve_castle_grounds(settlement_id, layout, plan=None, keep_massing=None, keep_door=None, memo=False):
    """castle_grounds.serve_grounds_layout for a fort's grounds, the pieces
    world_settlement already holds handed in and the rest found here (the
    cached plan, the keep's served shell and its door, by world_settlement's
    own formula) — so the street life walks the very roads the settlement
    tier draws. The layout unchanged on any failure (logged).
    `memo` (fix round S7: world_settlement_life polls every few seconds in a bailey, and build_moat's fit
    search ran on every poll): the served layout kept per castle by the CONTENT of its cached layout and
    plan (a new plan version, a curtain built, a lot moved all change it) - pure in them; read only."""
    if not isinstance(layout, dict) or layout.get("kind") != "castle_grounds":
        return layout
    try:
        from db.castle_grounds import keep_exterior_door, serve_grounds_layout
        from db.castle_plan import load_cached_plan

        if plan is None:
            plan = load_cached_plan(settlement_id)
        key = None
        if memo and keep_massing is None and keep_door is None:
            import zlib
            key = (settlement_id, zlib.crc32(json.dumps(layout, sort_keys=True, default=str).encode("utf-8")),
                   zlib.crc32(json.dumps(plan, sort_keys=True, default=str).encode("utf-8")))
            if key in _SERVED_GROUNDS:
                _SERVED_GROUNDS.move_to_end(key)
                return dict(_SERVED_GROUNDS[key])
        if key is not None:
            got = _serve_castle_grounds(settlement_id, layout, plan)
            _SERVED_GROUNDS[key] = got
            while len(_SERVED_GROUNDS) > 8:
                _SERVED_GROUNDS.popitem(last=False)
            return dict(got)
        blds = layout.get("buildings") or []
        keep_idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
        slot = blds[keep_idx] if keep_idx is not None else None
        if slot is not None and plan and keep_massing is None and slot.get("massing"):
            from db.keep_dims import same_footprints, serve_keep

            if same_footprints(slot["massing"], plan.get("massing")):
                # (FW7) with the castle's style: the very _SERVED entry the
                # settlement and building payloads made, never a second pass
                try:
                    from db.castle_style import castle_style
                    gstyle = castle_style(_conn, settlement_id, plan)
                except Exception:
                    gstyle = None
                sv = serve_keep(plan, None, gstyle)
                if sv is not None:
                    keep_massing = sv["massing"]
        if slot is not None and keep_door is None:
            ent = slot.get("entrance")
            if isinstance(ent, (list, tuple)) and len(ent) == 2:
                out = keep_exterior_door((float(ent[0]), float(ent[1])), keep_massing or slot.get("massing"))
                if out is not None:
                    theta = math.radians(slot.get("angle", 0.0))
                    keep_door = [slot["x"] + out[0] * math.cos(theta) - out[1] * math.sin(theta),
                                 slot["z"] + out[0] * math.sin(theta) + out[1] * math.cos(theta)]
        return serve_grounds_layout(layout, plan, keep_massing, keep_door, settlement_id)
    except Exception as exc:
        print(f"[castle_grounds] grounds served as cached for {settlement_id}: {type(exc).__name__}: {exc}")
        return layout


def _lord_spot(settlement_id, layout, size, pid, conn=None):
    """Where the settlement tier stands the lord on these grounds: his pose
    when it is pinned to this node (he walked the street), else the gate's
    landing — the same order SettlementTier.addPresence reads (pose, then
    the moat's landing, then (size/2, size*0.22)). `conn` defaults to the
    router's own; npc_scene's street earshot (Towns B4) passes the pump's."""
    _c = conn if conn is not None else _conn
    try:
        from db.pose_store import get_pose
        pose = get_pose(_c, pid) if pid else None
    except Exception:
        pose = None
    if (isinstance(pose, dict) and pose.get("ref") == settlement_id
            and isinstance(pose.get("x"), (int, float))
            and isinstance(pose.get("z"), (int, float))):
        return float(pose["x"]), float(pose["z"])
    est = _estate_landing(settlement_id, layout, _c)      # (E5c review B4: an estate fort's spot is in the estate's metres,
    if est is not None:                                   # as his pose there is - never the derived grounds' landing)
        return est
    landing = (layout.get("moat") or {}).get("landing")
    if isinstance(landing, (list, tuple)) and len(landing) == 2:
        return float(landing[0]), float(landing[1])
    # A town or village has no moat: the gate where the road he came by enters
    # it (db/town_arrival; W5), not the middle of nowhere. A castle's grounds
    # keep the old fallback.
    try:
        if isinstance(layout, dict) and layout.get("kind") != "castle_grounds":
            from db import town_arrival as _ta_spot
            spot = _ta_spot.arrival_for(_c, settlement_id, layout)
            if spot:
                return float(spot["x"]), float(spot["z"])
    except Exception as exc:
        print(f"[life] the town's gate skipped: {exc}")
    return size / 2, size * 0.22


def _estate_landing(settlement_id, layout, conn=None):
    """An ESTATE fort's arrival spot (x, z) in the estate's metres when `layout` is its derived grounds view, else None."""
    d = (layout or {}).get("derived_from")
    if not (isinstance(d, dict) and d.get("estate") is not None):
        return None
    try:
        from db import generate_on_demand as _god_el
        a = _estate_arrival(settlement_id, _god_el.castle_link(conn if conn is not None else _conn, settlement_id)["feat"],
                            _fort_besieged(settlement_id), check_inside=conn if conn is not None else _conn)
        return float(a["x"]), float(a["z"])
    except Exception as exc:
        print(f"[life] the estate's landing skipped: {exc}")
        return None


def _welcome_head_here(settlement_id, locations):
    """The town's head who came out to meet the lord today (db/town_welcome,
    inn-arrival W7), while he still stands out in the street where he met him
    (set_npc_live put him on the town node; the town's own feet take him back
    when the talk is done). Drawn in the lord's ring, so the man who greets him
    stands beside him rather than wherever his schedule had him."""
    try:
        from db import drama_engine as _de_wh, town_welcome as _tw_wh
        rec = _tw_wh.welcome_today(_conn, settlement_id, int(_de_wh.now_abs(_conn) or 0))
        head = (rec or {}).get("head")
        if head and (locations or {}).get(head) == settlement_id:
            return {head}
    except Exception as exc:
        print(f"[life] the welcoming head skipped: {exc}")
    return set()


def _beside_lord(spot, idx):
    """A pace or two from the lord: a small ring, alternating near and a
    little further out, so his company stands WITH him (bug inbox
    2026-11-09: a companion drawn by the hour hash down a far road)."""
    ang = 0.9 + idx * 2.399963  # the golden angle: no two land together
    rad = 1.6 + (idx % 2) * 0.9
    return spot[0] + rad * math.cos(ang), spot[1] + rad * math.sin(ang)


def _life_row(cid, name, roles, noble, gender, age, ptraits, phys, mood_src, *, met, named, written, tier, titles,
              x, z, activity, came_from, main, mood_now):
    """ONE street figure (on-foot P1.1, S6.5): the street, the drawn bailey and the walking lane each
    built their own dict, and the walking lane's copy lost the lord's noble wife her rank and cloak.
    The presence keys (company, service, sneaking, bearing...) are db/presence_payload's, after the
    crowd is assembled. `mood_src`: the mood_for fields (visible/hidden traits, stress, outlook,
    temp traits)."""
    from db import presence_payload as _pp_lr
    from db.name_knowledge import stranger_descriptor as _sdesc
    # Names are knowledge, faces are acquaintance. The real name
    # attaches to a person only when met AND named; a notable stranger
    # still reads by station ("A noble lady", "A count") — regalia is
    # visible from across the square, identity is not.
    metf = cid in met
    namedf = (cid in named) if named is not None else (metf or bool(noble))
    mood = None
    if main is not None:
        try:
            # calm-tide: outlook feeds the resting point, so heat (and the mood it
            # leans) matches what the parley prompt sees for this soul.
            mood = main.mood_for({"id": cid, **mood_src}, mood_now)
        except Exception:
            mood = None
    return {
        "id": cid, "met": metf, "named": namedf,
        # a written soul (not a placeholder): always a near figure on the
        # client (Towns M1), and the enrichment queue's test (B8)
        "written": written,
        # The client's plate rule is met OR noble; without this a noble
        # stranger had a station-name (so no hover) and no plate either.
        "is_noble": bool(noble),
        "name": (name if (metf and namedf)
                 else (_sdesc(roles, gender, age, is_noble=True, titles=titles) if noble else None)),
        "descriptor": _descriptor(roles, tier),
        # Resolved station — the ghost figure's cloak is dyed by it, and
        # a station reads off someone's clothes at a distance whether or
        # not you have ever met them.
        "station": _outfit_store.station_kind(bool(noble), roles, tier),
        "x": x, "z": z, "activity": activity, "came_from": came_from, "mood": mood,
        **_pp_lr.look_fields(_conn, cid, None, 2, metf,
                             phys=phys, gender=gender, age=age, ptraits=ptraits),
    }


def _npc_partner(cid, pid):
    """(on-foot P1.1, S1.6) The NPC `cid` walks with off the lord's hand: the one she follows (a
    tail, arm in arm), else her hand-in-hand partner; None for the lord's own company."""
    from db import idle_engine as _ie
    t = _ie.following_target(cid) or next(
        (c for c, v in sorted(_ie.walking_holds_of(cid).items()) if v == "hold_hands"), None)
    return t if t and t != pid else None


def _mood_src(vis, hid, stress, outlook, tt):
    return {"visible_traits": vis, "hidden_traits": hid, "stress": stress, "outlook": outlook, "temp_traits": tt}


# --- (PLAN_CT2 T4b) a town that draws its castle: the fort's people and the fort's keep, in the town's metres -----------
def _bailey_life(town_id, link, locs, shown, met, named, pid, hour, minute, main, mood_now, today, titles, came_from):
    """The castle's own people (a soul standing on the FORT's grounds, move_engine.on_grounds(loc, fort)) for the TOWN's
    street life, as a town that draws its castle must show them: positioned on the castle's ways and lot doors in the
    town's metres, a pure function of (soul, hour, minute) as every street figure is. The fort's budget (castle
    grounds: 20) on top of the town's own. Same figure fields as the street loop."""
    import zlib

    import move_engine as _me
    from db import street_crowd as _sc

    fort_id, feat = link["fort_id"], link["feat"]
    # ONE TRUTH OF WHERE A SOUL STANDS (bug inbox 20261202-220031, user: "like they have two positions
    # in the world at the same time"): only who stands on the castle's OPEN GROUND (the fort node) is
    # drawn on its ways in the town. A bailey ROOM (the courtyard at drill, the gate passage) is the keep's
    # own - InteriorTier walks it behind the keep door - and drawing its people here put the yard he had
    # just left at his elbow the moment he stepped out (keep_door.stand sits on ways[0]). His own company
    # on the yard is still drawn with him by the walking lane (_here_ws).
    ids = sorted(c for c, loc in list(locs.items()) if c != pid and c not in shown and loc == fort_id)
    if not ids:
        return []
    segs = [(a, b) for w in feat.get("ways") or [] for a, b in zip(w.get("pts") or [], (w.get("pts") or [])[1:])]
    stand = (feat.get("keep_door") or {}).get("stand") or [feat.get("x", 0.0), feat.get("z", 0.0)]
    try:
        from db import lieges as _lg
        tiers = _lg.top_tiers_of(_conn, ids)
    except Exception:
        tiers = {}

    def age(dob):
        return 30 if not dob or not today else today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

    from db.ages import is_infant as _is_inf_bl
    out = []
    for cid, name, roles, noble, vis, hid, stress, dob, gender, ptraits, phys, outlook, tt, ph in _rows(
            "MATCH (c:Character) WHERE c.id IN $ids AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles, coalesce(c.is_noble, false), c.visible_traits, c.hidden_traits, c.stress, "
            "c.dob, c.gender, c.physical_traits, coalesce(c.physique, ''), coalesce(c.outlook, 50), "
            "coalesce(c.temp_traits, '[]'), coalesce(c.is_placeholder, false) "
            "ORDER BY c.id LIMIT 80", {"ids": ids}):
        if _is_inf_bl(age(dob)) or _sneak_hidden(pid, cid):
            continue
        h = zlib.crc32(f"{cid}|e{_sc._soul_epoch(cid, hour * 60 + minute, 90)}".encode())
        if segs:
            a, b = segs[h % len(segs)]
            t = min(1.0, max(0.0, ((h >> 8) % 100) / 100.0 + (1.0 if (h >> 16) & 1 else -1.0) * (minute / 60.0) * 0.6))
            x, z = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        else:
            x, z = stand[0] + (h % 10) - 5, stand[1] + ((h >> 5) % 10) - 5
        sched = None
        try:
            from db.schedule_model import resolve_schedule
            sched = resolve_schedule(_conn, cid, roles=roles)
        except Exception:
            sched = None
        _bl_row = {**_life_row(
            cid, name, roles, noble, gender, age(dob), ptraits, phys, _mood_src(vis, hid, stress, outlook, tt),
            met=met, named=named, written=not ph, tier=tiers.get(cid), titles=titles.get(cid), x=x, z=z,
            activity=sched["activity"] if sched else "about their business", came_from=came_from.get(cid),
            main=main, mood_now=mood_now), "bailey": True}
        if (sched or {}).get("patrol"):
            _bl_row["patrol"] = True
            if (sched or {}).get("lantern"):
                _bl_row["carries_light"] = "lantern"
        out.append(_bl_row)
        if len(out) >= _sc.CASTLE_BUDGET:
            break
    return out


HAMLET_OUT_CAP = 12      # (estates-scene2 review B3) an estate hamlet's folk out of doors at once, the fort's 20 apart
ESTATE_WAIT_S = 45.0     # a request waits this long (no lock held) for an estate's background build: under the client's 60 s


_ESTATE_BUSY = HTTPException(status_code=503, detail="the castle's lands are still being laid out",
                             headers={"Retry-After": "2"})


_NOT_ESTATE = set()
def _is_estate_fort(node_id):
    if not node_id or _conn is None: return False
    if _estate_store.built(node_id) or _estate_store.running(node_id): return True
    k = (world_paths.tier3_dir(), str(node_id))
    if k in _NOT_ESTATE or _wm_gate.maintenance.is_set(): return False
    try:
        if _estate_store.marked(*_estate_store._fort(_conn, node_id)[1:]): return True
        _NOT_ESTATE.add(k)
    except Exception: pass
    return False

def _with_estate_locks(label, fn):
    import time, tick_engine
    if _wm_gate.maintenance.is_set() or _conn is None: return "building"
    with tick_engine.kuzu_guard(), _wm_gate.writing(label) as ok:
        if not ok or _wm_gate.maintenance.is_set(): return "building"
        end = time.monotonic() + 20.0
        while not _generation_lock.acquire(timeout=0.25):
            if _wm_gate.maintenance.is_set() or time.monotonic() >= end: return "building"
        try: return "building" if (_wm_gate.maintenance.is_set() or _conn is None) else fn()
        finally: _generation_lock.release()

def _estate_ready(fort_id, timeout, look=False, hamlet=True):
    """(PLAN_ESTATES E5c/E5d) A marked lone fort's estate, stepped (estate.step) under _generation_lock - its facts
    gathered and its job queued for the planner worker (`look`: a map look's, behind every waited one), or a finished
    planning COMMITTED here, on this request thread - and the planning waited for between the steps holding NO lock, up
    to `timeout` s. Call it holding no lock. -> "built" (stands: built or cached) | "building" (still planned, the lock
    busy, a save / quit under way, or the job cancelled by one - answered at once: the caller answers busy, so the
    save's drain never waits on it) | "held" (marked, keeps today's grounds) | None."""
    import time
    import world_manager
    if not _is_estate_fort(fort_id): return None
    if _estate_store.built(fort_id): return "built"
    end = time.monotonic() + max(0.0, timeout)
    try:
        while True:
            st = _with_estate_locks("estate", lambda: _estate_store.step(_conn, fort_id, look=look, hamlet=hamlet))
            if st != "building" or time.monotonic() >= end:
                return "built" if st in ("built", "cached") else st
            if (_estate_store.wait(fort_id, end - time.monotonic()) == "cancelled"
                    or world_manager.maintenance.is_set()):
                return "building"
    except Exception as exc:
        print(f"[estate] {fort_id}: the estate's step failed: {exc}")
        return None


def _estate_ground(fort_id):
    """(review B2) The ONE decision whether a fort is served as its estate: castle_link answers `estate` (the estate file,
    its castle feature) AND its heightmap stands. -> that heightmap's path, else None (the fort's own grounds and ground)."""
    from db import estate as _est, generate_on_demand as god
    hm = _est.heightmap_path(fort_id)
    return hm if os.path.exists(hm) and isinstance((link := god.castle_link(_conn, fort_id)), dict) and link.get("estate") else None


def _town_castle_view(settlement_id, layout, works=None):
    """(PLAN_CT2 T4b) The town's layout with its castle feature carrying what the town scene draws of the FORT, in the
    town's metres: `keep` (the Keep lot as the fort payload serves it - style, massing, windows, facade_windows,
    outdoor_lights, courts - moved to the town's frame: x, z, angle), `lots` each tagged `fort_lot` + `fort_id` with the
    slot index in the FORT's layout (`fort_lot_index`: /api/world/settlement/{fort_id}/lot/{i}, or ?fort_id= on the
    town's) and its structure id, `keep_lot_index`, `keep_structure_id` and `structures` (the fort's). Only for a town
    whose castle feature is a T2 layout (generate_on_demand.castle_link): every other layout comes back as it was."""
    from db import generate_on_demand as god
    link = god.castle_link(_conn, settlement_id)
    if link is None or not isinstance(layout, dict):
        return layout
    try:
        from db.castle_plan import load_cached_plan
        from db.castle_style import castle_style
        from db.castle_windows import served_glazing
        from db.keep_dims import same_footprints, serve_keep

        fort_id, feat = link["fort_id"], link["feat"]
        _fc_works = works if works is not None else _county_works_for(fort_id)[2]
        from db import castle_envelope as _ce_tc
        _fc_wlvl = _ce_tc.walls_level((_fc_works or {}).get("built") or {})
        with _generation_lock:
            flay, _gen = god.ensure_poi_grounds_layout(_conn, fort_id)    # (the town's lots, read: castle_grounds)
            if ((flay.get("reserved_curtain") and not flay.get("curtain_level"))
                    or (_fc_wlvl > int(flay.get("curtain_level") or 0))) and god.raise_built_walls(_conn, fort_id):
                flay, _gen = god.ensure_poi_grounds_layout(_conn, fort_id)    # (walls finished while unvisited)
        lot_map = god.castle_lot_map(flay, feat)
        plan = load_cached_plan(fort_id)
        shift = ((plan or {}).get("site") or {}).get("shift")
        to_town = lambda x, z: god.castle_to_town(feat, flay, shift, x, z)   # noqa: E731
        turn = float(feat.get("turn_deg") or 0.0)
        keep_idx = next((i for i, b in enumerate(flay.get("buildings") or []) if b.get("name") == "Keep"), None)
        keep = None
        if keep_idx is not None:
            slot = flay["buildings"][keep_idx]
            keep = {**slot, "style": castle_style(_conn, fort_id, plan)}
            if plan and slot.get("massing") and same_footprints(slot["massing"], plan.get("massing")):
                sv = serve_keep(plan, None, keep["style"], _town_keep_door(feat, flay, shift, slot, plan))
                if sv is not None:
                    keep["massing"] = sv["massing"]
                    keep["windows"] = served_glazing(sv["windows"], keep["style"])    # (Phase W: the one list)
                    keep["facade_windows"] = []
                    keep["window_list"] = 1
                    keep["outdoor_lights"] = [dict(o) for o in sv.get("outdoor_lights") or []]
                    keep["courts"] = [dict(c) for c in sv.get("courts") or []]
            keep["x"], keep["z"] = to_town(slot["x"], slot["z"])
            keep["angle"] = round((float(slot.get("angle") or 0.0) + turn) % 360.0, 2)
            keep["fort_lot"], keep["fort_id"], keep["fort_lot_index"] = True, fort_id, keep_idx
            keep["door"] = feat.get("keep_door")
        slots = flay.get("buildings") or []
        lots = []
        for lot, i in lot_map:
            lots.append({**lot, "fort_lot": True, "fort_id": fort_id, "fort_lot_index": i,
                         "structure_id": (slots[i].get("structure_id") or "") if i is not None else ""})
        walled = {}
        if flay.get("curtain_level"):
            # (T4b) the walls work is done (god.raise_castle_walls): the curtain's lots stand on the reserved line, in
            # the town's metres; the stretch on the town wall's shared arc was left out there (the town's wall)
            tw = layout.get("walls") if isinstance(layout.get("walls"), dict) else {}
            tw_built = bool(tw.get("built", True) and (tw.get("line") or tw.get("lines")))
            for i, b in enumerate(slots):
                if b.get("town_ring") and not (tw_built and b.get("on_arc")):    # (a BUILT town wall owns the arc stretch)
                    bx, bz = to_town(b["x"], b["z"])
                    lots.append({**b, "x": bx, "z": bz, "angle": round((float(b.get("angle") or 0.0) + turn) % 360.0, 2),
                                 "fort_lot": True, "fort_id": fort_id, "fort_lot_index": i})
            walled = {"walled": True, "curtain_level": int(flay["curtain_level"])}
            if tw_built and any(b.get("on_arc") for b in slots):
                walled["arc_to_town"] = True      # (palisade.for_town draws the shared arc as the town's wall)
        _fc_ov = _castle_walls_overlay(fort_id, _fc_works, flay.get("curtain_level"))
        cf = {**feat, **walled, **_fc_ov, "keep": keep, "lots": lots, "keep_lot_index": keep_idx,
              "keep_structure_id": (slots[keep_idx].get("structure_id") or "") if keep_idx is not None else "",
              "structures": god.existing_structures(_conn, fort_id)}
        if walled: cf.pop("palisade", None); cf.pop("postern", None)
        return {**layout, "features": [cf if f is feat or (f.get("kind") == "castle" and f.get("fort_id") == fort_id) else f
                                       for f in layout.get("features") or []]}
    except Exception as exc:
        print(f"[settlement] the town's castle view skipped for {settlement_id}: {exc}")
        return layout


def _town_gates_shut(town_id):
    """(PLAN_CT2 T7b) Are this town's gates shut by war? A raging war's siege invested and unfallen at its TOWN stage
    (war_engine.siege_stage_plan: a joined/citadel seat town with a BUILT wall; "the gates are shut and the fields
    around are theirs") on this town. The same facts war_leaguer._walk_refused reads. Never raises."""
    try:
        from db import war_engine as _we
        for w in _we.active_wars(_conn):
            if w.get("status") != "raging":
                continue
            sg = _we._det(w.get("detail")).get("siege") or {}
            if (sg.get("invest_day") and not sg.get("fallen_day") and sg.get("stage") == "town"
                    and str(sg.get("town_loc") or "") == str(town_id)):
                return True
    except Exception as exc:
        print(f"[settlement] the town's gate state unread for {town_id}: {exc}")
    return False


def _with_palisade(layout, stype, blob, river=None):
    """(PLAN_CT2 PAL) An unwalled rule-2 castle's PALISADE line (db/palisade.py), worked out as it is served (a cached
    layout gets it too): a town castle's on its feature (`palisade`, with the town wall's castle arc straightened and
    drawn by the town when that wall is built), a lone castle's on the layout. Old worlds' castles are served as they
    were (the client draws their reserved line). (PLAN_SALLY S2a) With it, the POSTERN (`postern` beside the line; a
    town wall's `sally` gate); `river`: a lone castle's dressed river, kept off. Never raises."""
    if not isinstance(layout, dict):
        return layout
    est = layout.get("kind") == "estate"      # (PLAN_ESTATES E5b) an estate castle: the palisade E3 laid into the estate
    if est and any(isinstance(f, dict) and f.get("kind") == "castle" and f.get("palisade") for f in layout.get("features") or []):
        return layout                         # layout (feature `palisade`) is served as it is - never computed twice
    try:
        from db import palisade as _pal
        if stype == "Fortification" and not est:
            st = (blob or {}).get("setting") if isinstance(blob, dict) else None
            if layout.get("reserved_curtain") and isinstance(st, dict) and int(st.get("crown_rule") or 1) >= 2:
                got = {}     # (its gardens cut to fit the line: palisade.fit_gardens)
                wet = []
                if isinstance(river, dict) and len(river.get("line") or ()) >= 2:
                    from shapely.geometry import LineString as _LS
                    wet = [_LS(river["line"]).buffer(float(river.get("width") or 8.0) / 2.0 + 1.0)]
                runs = _pal.for_grounds(layout, got, wet)
                return {**layout, "palisade": runs, **got} if runs else layout
            return layout
        # (review B1) a town's only under its rule-2 castle setting: a rule-1 fitted town (PLAN_FIT) is served as it was
        cs = ((blob or {}).get("setting") or {}).get("castle") if isinstance(blob, dict) else None
        if not est and not (isinstance(cs, dict) and int(cs.get("fit_rule") or 0) >= 2):
            return layout
        got = {}     # (the castle's gardens cut to fit the line: palisade.fit_gardens)
        runs, walls = _pal.for_town(layout, got)
        if runs or got or walls is not layout.get("walls"):
            # (nit 2: a palisade wholly within the town wall's zone still has its arc drawn by the town; arclip review
            # B4: and its gardens cut to that arc)
            feats = [{**f, **({"palisade": runs} if runs else {}), **got} if isinstance(f, dict) and f.get("kind") == "castle"
                     else f for f in layout.get("features") or []] if runs or got else layout.get("features")
            return {**layout, "features": feats, **({"walls": walls} if walls is not layout.get("walls") else {})}
    except Exception as exc:
        print(f"[settlement] no palisade line: {exc!r}")
    return layout


def _fort_besieged(fort_id):
    """(PLAN_CT2 W1) Is this fort under siege? A raging war's siege invested and unfallen on it, at any stage (the
    town's or the castle's: war_leaguer.siege_fort resolves the fort (target_loc, else the goal's fort)). Never raises."""
    return _fort_siege_stage(fort_id) is not None


def _fort_siege_stage(fort_id):
    """(PLAN_SALLY D10) The stage ("town" | "castle", war_leaguer.siege_stage) of the invested, unfallen siege of this
    fort, or None. Never raises."""
    try:
        from db import war_engine as _we, war_leaguer as _wl
        for w in _we.active_wars(_conn):
            if w.get("status") != "raging":
                continue
            sg = _we._det(w.get("detail")).get("siege") or {}
            if sg.get("invest_day") and not sg.get("fallen_day") and str(_wl.siege_fort(_conn, sg, w) or "") == str(fort_id):
                return _wl.siege_stage(sg)
    except Exception as exc:
        print(f"[settlement] the castle's siege state unread for {fort_id}: {exc}")
    return None


def _postern_out(layout, fort_id, town_id, stage="castle"):
    """(PLAN_SALLY D10) In a siege: where a foot walk out by the postern leads (war_leaguer.outside_place - never a
    County, never inside the walls), as `out_to` on the door(s) of the enclosure shut at this `stage` only (S2 review
    B2): the castle stage - the layout's (or its castle's) `postern` and the arc's `castle_sally` door (the town is the
    enemy's: its own sally door leads nowhere out); the town stage - the town wall's `sally` doors (the castle's own
    postern opens into the town, and its gate stands open). A shut town wall with no sally door gets one here (S2 review:
    a town whose castle is walled in stone, or none, has no palisade.for_town door). `fort_id` None (a town besieged
    with no castle of its own here): the fort whose siege shut this town."""
    try:
        from db import war_leaguer as _wl
        walls = layout.get("walls")
        if (stage == "town" and isinstance(walls, dict) and walls.get("shut") and walls.get("built", True)
                and (walls.get("line") or walls.get("lines")) and not any(g.get("sally") for g in walls.get("gates") or [])):
            from db import palisade as _pal
            _sf = []
            layout = {**layout, "walls": _pal._town_sally(walls, layout, _pal.town_avoid(layout, (), _sf), _sf)}
        if not fort_id:
            fort_id = next((f for _w, _d, sg, f in _wl._live_sieges(_conn) if str(sg.get("town_loc") or "") == str(town_id)),
                           None)
        out = _wl.outside_place(_conn, fort_id) if fort_id else None
        if not out:
            return layout
        put = lambda p: {**p, "out_to": out} if isinstance(p, dict) else p
        lay = {**layout}
        if stage == "castle" and isinstance(lay.get("postern"), dict):
            lay["postern"] = put(lay["postern"])
        if stage == "castle" and any(isinstance(f, dict) and f.get("postern") for f in lay.get("features") or []):
            lay["features"] = [{**f, "postern": put(f["postern"])} if isinstance(f, dict) and f.get("postern") else f
                               for f in lay["features"]]
        door = (lambda g: g.get("castle_sally")) if stage == "castle" else (lambda g: g.get("sally"))
        if isinstance(lay.get("walls"), dict) and any(door(g) for g in lay["walls"].get("gates") or []):
            lay["walls"] = {**lay["walls"], "gates": [put(g) if door(g) else g for g in lay["walls"]["gates"]]}
        return lay
    except Exception as exc:
        print(f"[settlement] the postern's way out unread: {exc}")
        return layout


def _pose_catch_up(settlement_id, x, z):
    """He stands on this place's node with no pose here: he stands at its arrival point (x, z). Never raises."""
    try:
        import mainref as _mr_pc
        import move_engine as _me_pc
        from db.pose_store import get_pose as _gp_pc, set_pose as _sp_pc
        _pid_pc = _me_pc.player_id()
        _m_pc = _mr_pc.live_main()
        _here_pc = (getattr(_m_pc, "character_locations", None) or {}).get(_pid_pc)
        _pose_pc = _gp_pc(_conn, _pid_pc) or {}
        if _pid_pc and _here_pc == settlement_id and _pose_pc.get("ref") != settlement_id:
            _sp_pc(_conn, _pid_pc, {"kind": "settlement", "ref": settlement_id,
                                    "x": x, "z": z, "station": None,
                                    "walk_carry_m": 0.0})
    except Exception as exc_pc:
        print(f"[settlement] arrival pose catch-up skipped: {exc_pc}")


def _attach_arrival_mounts(arrival, settlement_id, seat_id=None, pid=None):
    """Reclaim free home-return horses at own seat/county and populate arrival mount payload."""
    import mainref as _mr_mt
    import move_engine as _me_mt
    from db import stables as _st_mt, town_arrival as _ta_mt
    p = pid or _me_mt.player_id()
    if p:
        try:
            _st_mt.reclaim_home_horses(_conn, p, settlement_id)
        except Exception as exc:
            print(f"[settlement] reclaim_home_horses skipped: {exc}")
    _m_mt = _mr_mt.live_main()
    _locs_mt = getattr(_m_mt, "character_locations", None) if _m_mt is not None else None
    am = _ta_mt.arrival_mounts(_conn, settlement_id, pid=p, seat_id=seat_id, locations=_locs_mt)
    arrival["mounted"] = am["mounted"]
    arrival["mount"] = am["mount"]
    arrival["party_mounts"] = am["party_mounts"]


def _along_road(segs, start, toward, dist):
    """`dist` metres along the layout's road segments from `start` (a segment end within 2 m of it), at each joint the
    segment whose far end lies nearest `toward`. None when no road meets `start` (the caller takes the chord)."""
    cur, prev, left = start, None, float(dist)
    for _ in range(64):
        best = None
        for s in segs:
            a, b = (float(s["x1"]), float(s["z1"])), (float(s["x2"]), float(s["z2"]))
            for p, q in ((a, b), (b, a)):
                if (math.dist(p, cur) < 2.0 and math.dist(q, cur) > 0.01 and (prev is None or math.dist(q, prev) > 0.5)
                        and (best is None or math.dist(q, toward) < math.dist(best, toward))):
                    best = q
        if best is None:
            return None if prev is None else cur
        L = math.dist(best, cur)
        if L >= left:
            return cur[0] + (best[0] - cur[0]) * left / L, cur[1] + (best[1] - cur[1]) * left / L
        left, prev, cur = left - L, cur, best
    return cur


def _estate_arrival(fort_id, feat, shut, check_inside=None):
    """(PLAN_ESTATES E5b) Where the player stands entering an ESTATE fort, in the estate's metres (user 11-19): a few metres
    out from the castle's gate mouth on its road (`gate` "castle"), or - while the fort is besieged (`shut`: the gate is
    barred) - the estate's EDGE on the approach road, the layout's primary rim entry stepped 8 m in toward the gate
    (`gate` "edge"). `facing`: the unit vector into the estate (toward the gate). The one reading: /fort/{id}/entry and
    the estate payload's `arrival` both come here. Never raises beyond a missing gate mouth (the caller guards)."""
    mouth = feat.get("street_end") or feat.get("gate_mouth") or (feat.get("keep_door") or {}).get("stand")
    gx, gz = float(mouth[0]), float(mouth[1])
    way = [p for p in feat.get("gate_way") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
    nxt = next((p for p in way if math.hypot(float(p[0]) - gx, float(p[1]) - gz) > 1.0), None)
    ax, az, kind = gx, gz, "castle"
    if nxt is not None:
        d = math.hypot(float(nxt[0]) - gx, float(nxt[1]) - gz)
        t = min(4.0, d * 0.5) / d
        ax, az = gx + (float(nxt[0]) - gx) * t, gz + (float(nxt[1]) - gz) * t
    inside = False
    if shut and check_inside is not None:
        try:
            import move_engine as _me_pe
            from db import war_engine as _we_pe, war_leaguer as _wl_pe
            pn = (_me_pe.player_node() if getattr(_me_pe, "_get_locations", None) else None) or (
                (_we_pe._one(check_inside, "MATCH (p:Character)-[:LOCATED_IN]->(n:LocationNode) WHERE 'Player' IN p.roles RETURN n.id ORDER BY n.id LIMIT 1") or [None])[0])
            inside = bool(pn) and any(str(f) == str(fort_id) and _wl_pe.in_enclosure(check_inside, w, sg, pn, _we_pe._load_state(check_inside)) for w, _d, sg, f in _wl_pe._live_sieges(check_inside))
        except Exception:
            inside = False
    if inside and (stand := (feat.get("keep_door") or {}).get("stand")) and len(stand) == 2:
        ax, az = float(stand[0]), float(stand[1])
    elif shut:
        from db import estate as _est_arr
        elay = _est_arr.load_layout(fort_id) or {}
        ents = [e for e in elay.get("entries") or [] if isinstance(e, dict) and "x" in e]
        ent = (next((e for e in ents if e.get("primary") and e.get("joined")), None)      # (review nit: a joined entry
               or next((e for e in ents if e.get("joined")), None))                       # first - never the far bank)
        if ent is not None:
            ex, ez = float(ent["x"]), float(ent["z"])
            on = _along_road(elay.get("roads") or [], (ex, ez), (gx, gz), 8.0)
            d = math.hypot(gx - ex, gz - ez) or 1.0
            ax, az = on if on is not None else (ex + (gx - ex) / d * 8.0, ez + (gz - ez) / d * 8.0)
            kind = "edge"
        elif (far := (way[-1] if way else feat.get("gate"))) and len(far) >= 2:
            ax, az, kind = float(far[0]), float(far[1]), "edge"
    d = math.hypot(gx - ax, gz - az)
    fx, fz = ((gx - ax) / d, (gz - az) / d) if d > 0.01 else (0.0, 1.0)
    return {"gate": kind, "at": [round(ax, 2), round(az, 2)], "x": round(ax, 2), "z": round(az, 2),
            "facing": [round(fx, 3), round(fz, 3)], "stables": None, "mounted": False, **({"_inside": True} if inside else {})}


@router.get("/api/world/fort/{fort_id}/entry")
def world_fort_entry(fort_id: str):
    """(PLAN_CT2 T7b, D9) Where ENTERING a castle the town lays out lands (the county map's castle, the HUD's keep, a
    journey's end): {"town_id", "fort_id", "at": [x, z] in the town's metres, "gate": "castle" | "town",
    "castle_gate": [x, z]}: a few metres out from the castle's gate mouth on its gate street, or - while the town's
    gates are shut by war (_town_gates_shut) - outside the town gate nearest the castle. {"town_id": None} for every
    other fort (lone, rule 1, an old world): it keeps its own castle scene. A rule-2 seat whose town was never drawn
    has the town's layout drawn first (what opening the town does), so the first click lands as the second."""
    from db import generate_on_demand as god
    if _is_hidden_node(fort_id, _hidden_ids()):
        return {"town_id": None}
    link = god.castle_link(_conn, fort_id)
    if link is not None and link["fort_id"] != str(fort_id):
        link = None                                    # (castle_link also answers for a TOWN id: a fort is asked)
    # (E5c review S1: never waited for here - the click goes on to the fort's settlement scene, whose veil waits; its
    # arrival lands him at the gate. E5d: a LOOK - its job queued behind every waited one, deduped, the queue bounded)
    _est_now = (_estate_ready(fort_id, 0, look=True) if link is None and not _estate_store.running(fort_id) else
                "building" if link is None else None)
    if _est_now == "built":
        link = god.castle_link(_conn, fort_id)
    elif _est_now == "building":
        return {"town_id": None, "building": True}
    if link is None:
        try:
            b = _parse_json(next(iter(_rows("MATCH (l:LocationNode {id: $id}) WHERE l.type = 'Fortification' "
                                            "RETURN l.blob", {"id": fort_id})), [None])[0]) or {}
            tid = ((b.get("town_joint") or {}).get("seat_town_id") or (b.get("town_fit_pre") or {}).get("seat_town_id")
                   or b.get("seat_town_id")) if isinstance(b, dict) else None
            tb = _parse_json(next(iter(_rows("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": str(tid)})),
                                  [None])[0]) if tid else None
            cs = ((tb or {}).get("setting") or {}).get("castle") if isinstance(tb, dict) else None
            if (isinstance(cs, dict) and int(cs.get("fit_rule") or 0) >= 2 and str(cs.get("fort_id") or "") == fort_id
                    and not os.path.exists(god.layout_path(str(tid)))):
                with _generation_lock:
                    god.ensure_layout_geometry(_conn, str(tid), fit=True)
                link = god.castle_link(_conn, fort_id)
        except Exception as exc:
            print(f"[world] the castle's town unread for {fort_id}: {exc}")
    if link is None:
        return {"town_id": None}
    feat = link["feat"]
    mouth = feat.get("street_end") or feat.get("gate_mouth") or (feat.get("keep_door") or {}).get("stand")
    way = [p for p in feat.get("gate_way") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
    gx, gz = float(mouth[0]), float(mouth[1])
    nxt = next((p for p in way if math.hypot(float(p[0]) - gx, float(p[1]) - gz) > 1.0), None)
    if nxt is not None:
        d = math.hypot(float(nxt[0]) - gx, float(nxt[1]) - gz)
        t = min(4.0, d * 0.5) / d
        gx, gz = gx + (float(nxt[0]) - gx) * t, gz + (float(nxt[1]) - gz) * t
    out = {"town_id": link["town_id"], "fort_id": link["fort_id"], "gate": "castle",
           "castle_gate": [round(gx, 2), round(gz, 2)], "at": [round(gx, 2), round(gz, 2)]}
    if link.get("estate"):
        # (PLAN_ESTATES E5b) an estate's gate stands on its own road: at the gate, in war the estate's edge on the road
        # (its town_id is the fort's own: the county map's "in the castle already" step-in never reads `inside` for it)
        _bes = _fort_besieged(str(fort_id))
        arr = _estate_arrival(fort_id, link["feat"], _bes)
        _kst = (feat.get("keep_door") or {}).get("stand")
        out.update(gate=arr["gate"], at=arr["at"], **({"inside": [round(float(_kst[0]), 2), round(float(_kst[1]), 2)]} if _bes and _kst and len(_kst) == 2 else {}))
        return out
    # (sally final review) a siege at either stage: the lord already ON the fort steps into its bailey, by the keep's
    # door, not outside the shut castle gate or town gate (those landings are for one coming from without)
    _kst = (feat.get("keep_door") or {}).get("stand")
    if _kst and len(_kst) == 2 and _fort_siege_stage(link["fort_id"]):
        out["inside"] = [round(float(_kst[0]), 2), round(float(_kst[1]), 2)]
    if _town_gates_shut(link["town_id"]):
        try:
            from shapely.geometry import Point, Polygon
            lay = god.load_cached_layout(link["town_id"]) or {}
            wl = lay.get("walls") or {}
            wpoly = Polygon(wl["poly"])
            keep_off = Polygon(feat["poly"]).buffer(10.0) if len(feat.get("poly") or []) >= 3 else None
            gates = [g for g in wl.get("gates") or [] if g.get("kind") == "gate"
                     and not (keep_off is not None and keep_off.contains(Point(g["x"], g["z"])))]
            if gates and wl.get("built", True):
                g = min(gates, key=lambda q: math.hypot(q["x"] - float(mouth[0]), q["z"] - float(mouth[1])))
                a = math.radians(float(g.get("bearing_deg") or 0.0))      # town_plan's bearing: 0 = -z, 90 = +x
                ux, uz = math.sin(a), -math.cos(a)
                px, pz = g["x"] + ux * 9.0, g["z"] + uz * 9.0
                if wpoly.contains(Point(px, pz)):
                    px, pz = g["x"] - ux * 9.0, g["z"] - uz * 9.0
                out.update(gate="town", at=[round(px, 2), round(pz, 2)])
        except Exception as exc:
            print(f"[world] the town gate landing skipped for {fort_id}: {exc}")
    return out


@router.get("/api/world/settlement/{settlement_id}/life")
def world_settlement_life_route(settlement_id: str):
    """(on-foot R1) The HTTP read is the only caller that may CONSUME (consume=True): the
    lord's own client polling the street he stands in."""
    return world_settlement_life(settlement_id, consume=True)


def world_settlement_life(settlement_id: str, consume: bool = False):
    """The street-life read; the request-scoped schedule memo is ALWAYS closed, whatever the read
    throws (a leaked open memo on a worker thread keeps growing across clocks). Internal callers
    (earshot.spot_map, the probes) take the default consume=False: no consuming side effect."""
    try:
        return _world_settlement_life_impl(settlement_id, consume=consume)
    finally:
        try:
            from db import street_crowd as _sc_close
            _sc_close.life_memo_close()
        except Exception:
            pass


def _world_settlement_life_impl(settlement_id: str, consume: bool = False):
    """
    `consume` (on-foot R1): True only from the HTTP route. P1.1 adds no consuming side effect;
    a False read writes no Kuzu (earshot.spot_map runs it inside a talk's turn).

    Street life for outdoor rendering: the NPCs whose LIVE position
    (main.character_locations) puts them on this settlement or these castle
    grounds, each with a deterministic position. The schedule never decides
    WHO stands here (the live map does); it supplies the activity, and in a
    town the activity decides WHERE (Living Towns WP-M, db/street_crowd):
    the market's open ground for the market, a cookshop's door, the main
    streets weighted to the middle, the rim's tracks for the fields, a street
    at the edge for the bounds. Up to the place's drawing budget
    (street_crowd.budget: a share of the town's own people, never under a
    village's 12, a town's 36, a city's 48, more on a market day; the client
    draws the near ones as full figures and the rest as one instanced crowd,
    Towns M1). Each figure carries `written` (not a placeholder). Castle
    grounds keep the old road hash and their 20. Display-only — no LLM, no
    placeholder materialization.
    """
    import zlib

    import move_engine as _me_life
    from db import street_crowd as _sc_life
    from db import trade_catalog as _tc_life
    from db.generate_on_demand import load_cached_layout
    from db.schedule_model import resolve_schedule

    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        return {"people": [], "graves": [], "market_lot_index": None, "market_structure_id": None,
                "town_day": None, "green": None, "player": None, "departures": {}}

    # The roads as the settlement tier draws them (a moat's bank stops a
    # track; the king's road runs on over its bridge): _serve_castle_grounds.
    layout = _serve_castle_grounds(settlement_id, load_cached_layout(settlement_id) or {}, memo=True)
    if hidden:
        layout = _filter_layout_entries(layout, hidden)
    roads = layout.get("roads") or []
    size = layout.get("size", 100)
    # A TOWN OR VILLAGE (WP-M): its crowd's budget, its turn order and its
    # places. Castle grounds (a Fortification, or a castle_grounds layout)
    # keep exactly the old path: _town_life False below.
    try:
        _town_life = (_sc_life.node_type(_conn, settlement_id) in _sc_life.TOWN_TYPES
                      and layout.get("kind") != "castle_grounds")
    except Exception:
        _town_life = False
    _plan_life = None
    _cap_life = 20
    if _town_life:
        try:
            _plan_life = _sc_life.plan_for(settlement_id, layout)
            _cap_life = _sc_life.budget(_conn, settlement_id)
            if _plan_life.v2:
                # the households with no roof camp on the green (town_growth.camp; a v1 place has none)
                try:
                    from db import town_growth as _tg_life
                    _plan_life.camp_cids = frozenset(_tg_life.camp(_conn, settlement_id, layout=layout)["cids"])
                except Exception as _cex:
                    _plan_life.camp_cids = frozenset()
                    print(f"[life] the camp skipped: {_cex}")
        except Exception as _pex:
            print(f"[life] the crowd's plan skipped: {_pex}")
            _town_life, _plan_life, _cap_life = False, None, 20

    time_min = 480
    _clock_life = None
    for r in _rows("MATCH (g:GameState) RETURN g.current_time, g.current_date"):
        time_min = r[0] if r[0] is not None else 480
        _clock_life = (str(r[1]), int(time_min))
        break
    day_min = int(time_min) % 1440
    hour = (day_min // 60) % 24
    minute = day_min % 60

    # THE LAW: main.character_locations is THE one location of every soul.
    # Anything that paints or counts a soul reads it; nothing paints a soul
    # from a schedule, which may only supply an activity label. The old
    # fort-versus-village split lived here because the schedule could name a
    # NODE and no more — "at the fort" could not say whether a soul stood in
    # the bailey or scrubbed a pot indoors, so the whole household was either
    # painted or hidden by the `outdoor` flag. The live map is room-level and
    # that ambiguity is gone: a bailey room IS the grounds
    # (move_engine.on_grounds), an indoor room is not.

    met = _met_set()
    _pid_life = _player_id()
    # Who is sneaking, read ONCE: with no fort, sneak_state.hidden_from hides
    # exactly the toggled sneaks this names (Towns M1: asking it per figure
    # re-read GameState.sneaks for every soul, 130 ms of a 300-strong street).
    # If this read fails the loop falls back to asking per soul (fail-open).
    _sn_ok_life = True
    try:
        from db import sneak_state as _sn_life
        _sn_set_life = set(_sn_life.sneaking_now(_conn, None))
    except Exception:
        _sn_set_life = set()
        _sn_ok_life = False
    try:
        from db import name_knowledge as _nk_life
        _named_life = _nk_life.named_set(_conn, _pid_life)
    except Exception:
        _named_life = None
    people = []
    # Placeholders included: rendering a wisp costs nothing and their dossier
    # reads plain DB fields — the LLM only wakes when you truly MEET someone.
    # ORDER BY keeps the cap-20 selection stable across refetches so wisps
    # keep their identity from tick to tick.
    # Mood colours the wisp the SAME way the interior roster does (main.mood_for)
    # — a soul must not change colour at the castle door. main is always loaded
    # by the time a request arrives; fall back to no mood if not (probes).
    import mainref
    _main = mainref.live_main()
    _mood_now = 0
    if _main is not None:
        try:
            _mood_now = _main._mood_now(_conn)
        except Exception:
            _main = None
    # The ONE oracle of who stands here, hoisted above the loop — the walking
    # lane below reuses this same dict.
    _locs_life = _main.character_locations if _main is not None else {}
    # First sight of a street seeds a little company onto it. Idempotent:
    # souls already standing here count toward its cap (the place's drawing
    # budget, street_crowd.budget; castle grounds 20).
    # ONE SCHEDULE ANSWER PER SOUL IN THIS REQUEST (Towns M1): the sweep and
    # the seeding inside seed_street keep what they asked; the loop below
    # reads it before it asks again (street_crowd.life_memo_*).
    if _town_life and _clock_life is not None:
        _sc_life.life_memo_open(settlement_id, _clock_life)
    # (estates-scene2 review B3) an ESTATE fort's hamlet is out of doors on the estate: its folk whose hour puts them out
    # (the fields, the lane: schedule_model answers the Hamlet) stood on it, and those whose hour has gone home swept
    # back to their cottages (night: none out), as a street's; its own budget, on top of the castle's
    _ham_pid = None
    if not _town_life and isinstance(layout.get("derived_from"), dict) and layout["derived_from"].get("estate") is not None:
        try:
            from db import estate as _est_ham
            import tick_engine as _te_ham
            from db import drama_engine as _de_ham
            _ham_pid = ((_est_ham.load_layout(settlement_id) or {}).get("hamlet") or {}).get("place_id")
            if _ham_pid:
                _te_ham._street_home_sweep(_ham_pid, _locs_life, set(), _de_ham.now_abs(_conn),
                                           record_crossings=False)
                _me_life.seed_street(_ham_pid, cap=HAMLET_OUT_CAP)
        except Exception as _hsx:
            print(f"[life] the hamlet's seeding skipped for {settlement_id}: {_hsx}")
    try:
        # (a town's budget is the one read above: not read twice in a request)
        _me_life.seed_street(settlement_id, cap=_cap_life if _town_life else None)
    except Exception as _seed_ex:
        print(f"[life] street seeding skipped: {_seed_ex}")
    # PUBLIC JUSTICE (Living Towns P6): a soul held on the green stands on it in the live map
    # (the kept placement punishments makes; a sweep or a stale map must not lose him).
    try:
        from db import public_justice as _pj_keep
        from db import drama_engine as _de_keep
        _pj_keep.keep_held_on_green(_conn, settlement_id, _locs_life, _de_keep.now_abs(_conn))
    except Exception as _pjk:
        print(f"[life] the green's hold skipped: {_pjk}")
    _trow = next(iter(_rows("MATCH (g:GameState) RETURN g.current_date")), None)
    _today = _trow[0] if _trow else None

    def _age_ws(dob):
        if not dob or not _today:
            return 30
        return _today.year - dob.year - ((_today.month, _today.day) < (dob.month, dob.day))

    # Souls WALKING WITH the lord (tails, leads and hand in hand: the ONE
    # company set, idle_engine.player_company_cids - on-foot P1.1) stand on
    # these streets by their live position, not the schedule's theater — the
    # walk-and-talk S7 lane below appends them; the schedule loop skips them
    # so nobody is painted twice.
    _walkers_ws = set()
    _leaders_ws = set()
    try:
        from db.idle_engine import player_company_cids as _pc_ws
        from db.idle_engine import player_leaders as _pl_ws
        _leaders_ws = set(_pl_ws())
        _walkers_ws = _pc_ws(_pid_life)
    except Exception:
        _walkers_ws = set()
    # (on-foot P1.1, S6.4) the castle a town draws: its open bailey is these streets too, for
    # the lord's company (a follower on the bailey vanished from all three lanes)
    try:
        _lk_ws = _me_life.castle_link(settlement_id) if _town_life else None
        _fort_ws = _lk_ws["fort_id"] if _lk_ws and _lk_ws.get("town_id") == settlement_id else None
    except Exception:
        _fort_ws = None

    def _here_ws(loc):
        return _me_life.on_grounds(loc, settlement_id) or (
            _fort_ws is not None and _me_life.on_grounds(loc, _fort_ws))

    # THE WALK-UP OUTDOORS (on-foot P1.2a; S4.1, R1, R2): a soul staged walking up to the lord
    # where he stands (idle_engine._stage_arrival: a seeker, a word bearer, the page come back,
    # a courier, a petitioner) is delivered by GET /api/room's own consume_entry_event - and
    # ONLY on the HTTP read (consume=True), ONLY while he stands on these grounds, never while a
    # walk holds the travel lock (inside it). Before the talk's members are read below, so the
    # seeker it opens on stands in his ring, never culled by the cap. Asked only when a live
    # walk-up's soul stands where he does (one dict scan; the beats' read is not a poll's cost).
    _entry_life = None
    _lord_loc = _locs_life.get(_pid_life) if _pid_life else None
    if consume and _main is not None and _lord_loc and _here_ws(_lord_loc):
        # THE BUBBLE CONSEQUENCES OUTDOORS (on-foot P3.6, S5.4, R-W3 #8, R1):
        # hue pursuit / outlawry and caught-skulking challenges outrank every
        # walk-up. Runs inside earshot.lord_scope(cold=False) so street pursuit
        # checks `at_hand` against the previous poll's fresh spot map (never a
        # cold /life recursion); a cold miss defers seizure to the next poll.
        try:
            from db import earshot as _es_bc
            from db import sneak_state as _ss_bc
            with _es_bc.lord_scope(cold=False) as _ears_bc:
                _on_st_bc = (_ears_bc is not None and _ears_bc.mode == "street")
                if not (_on_st_bc and not _ears_bc.spots_ready):
                    _ee_here_bc = None
                    if not _on_st_bc and _ss_bc.peek_pending_challenge() is not None:

                        class _ShownRowBC(dict):
                            def __missing__(self, key):
                                if key != "name":
                                    raise KeyError(key)
                                self["name"] = _main._masked_name_of(_pid_life, self["id"]) or "someone"
                                return self["name"]

                        _ee_here_bc = [
                            _ShownRowBC(id=c) for c, loc in sorted(_locs_life.items())
                            if _here_ws(loc) and c != _pid_life
                        ]
                    _entry_life = _main.consume_bubble_consequences(
                        {"id": _pid_life,
                         "name": _main._true_name_roles(_conn, _pid_life)[0] or "the lord"},
                        _lord_loc, None, _ee_here_bc)
        except Exception as _bcx:
            print(f"[life] bubble consequences skipped: {_bcx}")
    if _entry_life is None and consume and _main is not None and _lord_loc and _here_ws(_lord_loc):
        try:
            from db import idle_engine as _ie_ee
            _ap_cids = {r.get("cid") for r in list(_ie_ee._live_approaches.values())
                        if _locs_life.get(r.get("cid")) == _lord_loc}
            if _ap_cids:

                class _ShownRow(dict):       # the shown name is read only for the beat's cast
                    def __missing__(self, key):
                        if key != "name":
                            raise KeyError(key)
                        self["name"] = _main._masked_name_of(_pid_life, self["id"]) or "someone"
                        return self["name"]

                _ee_here = [_ShownRow(id=c) for c, loc in sorted(_locs_life.items())
                            if loc == _lord_loc and c != _pid_life]
                # who WITNESSES the walk-up: his earshot (earshot.heard_now's own mode rule),
                # never the whole town standing on one street node
                from db import earshot as _es_ee
                _ears_ee = _es_ee.heard_now(_conn, _pid_life, _locs_life, members=_ap_cids)
                _entry_life = _main.consume_entry_event(
                    {"id": _pid_life,
                     "name": _main._true_name_roles(_conn, _pid_life)[0] or "the lord"},
                    _lord_loc, _ee_here, [r for r in _ee_here if r["id"] in _ears_ee],
                    sneaking=_pid_life in _sn_set_life, leave_welcome=True)
        except Exception as _eex:
            print(f"[life] the walk-up skipped: {_eex}")

    # THE RESTORE REPORT OUTDOORS (on-foot P1.5, R8): the keep's one builder
    # (main.restored_company_for), on the same terms as /api/room - the HTTP read only, while
    # he stands on these grounds, after the walk-up (never on the read that delivers one). The
    # KEY is sent only then: the client's once-a-session reopen is settled by a read of the
    # place he stands in, never by a look at a town he is not in. A report saved on other
    # ground than these (he was carried on before the read) is not this street's to reopen.
    _rc_life = {}
    if consume and _main is not None and _lord_loc and _here_ws(_lord_loc):
        try:
            _rc = _main.restored_company_for(_pid_life, _lord_loc, _entry_life)
            _rc_life = {"restored_company": (
                _rc if _rc and _here_ws(_rc.get("room")) else None)}
        except Exception as _rcx:
            print(f"[life] the restored company skipped: {_rcx}")
            _rc_life = {"restored_company": None}

    try:
        _parley_life = set(getattr(_main, "active_parley_members", None) or [])
    except Exception:
        _parley_life = set()

    # Titles for station descriptors ("A count" across the square): one
    # world-scan of the titled few, not a per-row query.
    _titles_ws = {}
    try:
        for _tcid, _tname in _rows(
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN c.id, t.name"):
            _titles_ws.setdefault(_tcid, []).append(_tname)
    except Exception:
        _titles_ws = {}

    _ids_life = sorted(cid for cid, loc in list(_locs_life.items())
                       if _me_life.on_grounds(loc, settlement_id))
    # Open-air town rooms (Market Ground): their occupants are drawn on the
    # market square through this same loop (_life_row) while keeping their live
    # Market Ground node (P1.2a two-places law).
    _plaza_life = ({cid for cid in _ids_life
                    if _locs_life.get(cid) not in (None, settlement_id)}
                   if _town_life else set())
    # (estates-scene2) an ESTATE fort's hamlet (its own light place under the county, estate.HAMLET_TYPE): the souls whose
    # live place is the hamlet are out of doors on the estate, so its scene draws them too - placed at the end, in the
    # estate's own metres (estate.hamlet_spots), never mapped from the grounds' frame
    _ham_life, _ham_lay = set(), None
    if _ham_pid:
        try:
            _ham_lay = _est_ham.load_layout(settlement_id) or {}
            _ham_life = {c for c, loc in list(_locs_life.items()) if loc == _ham_pid}
            _ids_life = sorted(set(_ids_life) | _ham_life)
            _cap_life += len(_ham_life)     # (review B3: the hamlet's folk never take the castle's places)
        except Exception as _hmx:
            print(f"[life] the hamlet's souls skipped for {settlement_id}: {_hmx}")
    # Who RULES is read from HOLDS_TITLE (one batch for the street AND the
    # walkers), never from the Ruler/Duke roles a deposed lord keeps for life.
    try:
        from db import lieges as _lg_ws
        _tiers_ws = _lg_ws.top_tiers_of(
            _conn, sorted(set(_ids_life) | set(_walkers_ws)))
    except Exception as _e_tw:
        print(f"[station] street top-tier batch failed: {_e_tw}")
        _tiers_ws = {}
    # The lord's muster on these grounds (travel_api): the party he waits on
    # stands TOGETHER at the gate — the spot SettlementTier.addPresence lands
    # a pose-less lord, (size/2, size*0.22) — not scattered down the tracks
    # by the hour hash, and it is painted before the 20-soul cap can cut it.
    try:
        import travel_api as _ta_life
        _muster_here = sorted(_ta_life.muster_spot_cids(settlement_id))
    except Exception:
        _muster_here = []
    # Where each soul of the lord's muster came FROM (travel_api stamps the
    # structure before the gathering moves her), unioned with recent outdoor
    # door crossings (db/thresholds, P3.2): a soul new to these grounds walks
    # out of that building's door on the client instead of appearing on her
    # spot (playtest 2026-09-23). Null for everyone else.
    _now_thr = (_today.toordinal() * 1440 + int(time_min)) if _today is not None else None
    try:
        import travel_api as _ta_cf
        _came_from = _ta_cf.muster_came_from(settlement_id, now_min=_now_thr)
        if _fort_ws:
            from db import thresholds as _thr_cf
            for _c_cf, _s_cf in _thr_cf.came_from(_fort_ws, now_min=_now_thr).items():
                _came_from.setdefault(_c_cf, _s_cf)
    except Exception:
        _came_from = {}
    # THE LORD'S COMPANY STANDS WITH HIM (Living Towns WP-B; bug inbox
    # 2026-11-09, "my travel companion is not with me"). Whoever walks at his
    # heels or leads him, and whoever rode in with him on the trip that ended
    # here, is drawn a pace or two from where the lord stands — not at the
    # hour hash's road segment, which put his sister down a far track the
    # moment the column reached the town. Only while the lord himself is on
    # these grounds; the muster keeps its own ring at the gate.
    from db import earshot as _ear_ring
    _ring_ws = []
    _talk_ws = []
    _keep_ring_ws = set()
    _fixed_ring_ws = set()
    _welcome_ws = set()
    _lord_xz = None
    # (E5c review B4) an ESTATE fort: the lord's spot, his ring and the muster are in the estate's metres already (his
    # pose, the estate's arrival) - only the figures drawn on the derived grounds are mapped there at the end
    _est_land_life = _estate_landing(settlement_id, layout) if _muster_here else None
    try:
        if _pid_life and _here_ws(_locs_life.get(_pid_life)):
            _lord_xz = _lord_spot(settlement_id, layout, size, _pid_life)
            # (on-foot P1.2a, S4.5) his page, ATTENDING, keeps at his elbow out of doors as in
            # the keep (the shadow walks him out of the gate): never down a far track, never culled
            _page_ws = set()
            try:
                from db import valet_engine as _ve_ws
                _page_ws = {p for p, lord in sorted(_ve_ws.serves_pairs(_conn).items())   # (cached)
                            if lord == _pid_life
                            and _ve_ws.page_state_word(_conn, p) == "attending"}
            except Exception as _pgx:
                print(f"[life] the page's place skipped: {_pgx}")
            # ONE TRUTH OF WHERE A SOUL STANDS (bug inbox 20261202-220031, user: "like they have
            # two positions in the world at the same time"): beside him only who is truly WITH
            # him - a tail, a leader or a hand on him (wherever on these grounds the step has
            # them), and his talk and his attending page while they stand on HIS ground (the
            # bailey's, the street's). Who merely rode in with him on his last trip (the old
            # _lord_company_here ring: knights and guards left in the castle yard were drawn at
            # his elbow in the town) stands where the map says, as everyone else does; an
            # arrival's company is his tail ("rode in with you", tick_engine).
            # (P3.1 R-W3 #3) Split the ring: `_ring_ws` is the MOVING ring (walkers + placeholder
            # guards of `journey_runtime.lord_company_at` + attending page; P3.3) drawn beside
            # the lord and translated on pose moves; `_talk_ws` is stationary parley members and
            # the welcoming head, drawn round their stand (`earshot.stand_of`) so walking away
            # leaves them where the talk was instead of gluing them to his elbow. A voiced
            # companion or knight stands in the moving ring only while her tail/hold is live.
            _lord_gr = _me_life.grounds_of(_locs_life.get(_pid_life))

            def _same_ring_ground(loc_):
                if _me_life.on_grounds(loc_, _lord_gr):
                    return True
                if _fort_ws is not None:
                    if _lord_gr == settlement_id and loc_ == _fort_ws:
                        return True
                    if _lord_gr == _fort_ws and _me_life.on_grounds(loc_, settlement_id):
                        return True
                return False

            _guards_ws = set()
            try:
                from db import journey_runtime as _jr_ws
                _guards_ws = _jr_ws.lord_company_at(
                    _conn, settlement_id, locations=_locs_life, guards_only=True)
            except Exception as _gx:
                print(f"[life] the lord's guards skipped: {_gx}")
            _ring_ws = sorted(
                c for c in (set(_walkers_ws)
                            | _guards_ws
                            | {m for m in _page_ws
                               if _same_ring_ground(_locs_life.get(m))})
                if c != _pid_life and c not in _muster_here
                and _here_ws(_locs_life.get(c)))
            _ring_set_ws = set(_ring_ws)
            _fixed_ring_ws = _ring_set_ws - set(_walkers_ws)
            _welcome_ws = _welcome_head_here(settlement_id, _locs_life)
            _talk_ws = sorted(
                c for c in (_welcome_ws
                            | {m for m in _parley_life
                               if _same_ring_ground(_locs_life.get(m))})
                if c != _pid_life and c not in _muster_here and c not in _ring_set_ws
                and _here_ws(_locs_life.get(c)))
            _keep_ring_ws = _ring_set_ws | set(_talk_ws)
    except Exception as _rx:
        print(f"[life] the lord's company ring skipped: {_rx}")
        _ring_ws, _talk_ws, _keep_ring_ws, _fixed_ring_ws, _welcome_ws, _lord_xz = [], [], set(), set(), set(), None

    def _talk_stand_xz(cid):
        _is_wel = cid in _welcome_ws
        _st = _ear_ring.stand_of(settlement_id, cid)
        if _st is None:
            _base_st = _ear_ring.anchor_of(settlement_id, cid) or _lord_xz
            _st = _ear_ring.note_stand(
                settlement_id, cid,
                _beside_lord(_base_st, len(_ring_ws) + _talk_ws.index(cid)),
                welcome=_is_wel)
        elif _is_wel:
            _ear_ring.note_stand(settlement_id, cid, _st, welcome=True)
        return _st

    # THE TOWN'S TURN ORDER (WP-M): after the muster and the lord's company,
    # the souls he has met, then written souls, then the rest, each in the
    # (soul, day, hour) order seed_street stood them by. A castle keeps its id
    # order. One bulk read context for the town's schedule labels.
    _sort_life = (lambda r: (r[0] not in _muster_here and r[0] not in _keep_ring_ws))
    _ctx_life = None
    _written_life = set()
    # WRITTEN souls (not placeholders): the town's turn order below, and the
    # per-figure `written` flag the client's near layer and the street's
    # enrichment read (Towns M1) - one read, castle grounds too.
    if _ids_life:
        try:
            _written_life = {r[0] for r in _rows(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_placeholder, false) = false RETURN c.id",
                {"ids": _ids_life})}
        except Exception:
            _written_life = set()
    _memo_life = {}
    if _town_life and _ids_life:
        _day_life = str(_today) if _today else "day"
        try:
            from db import town_fair as _tf_life
            _cast_life = _tf_life.cast_ids(_conn, settlement_id, _today) if _today else set()
        except Exception:
            _cast_life = set()
        try:
            # a village's manor court holds the green: its reeve and parties are drawn first
            from db import village_life as _vl_cast
            if _today:
                _cast_life = set(_cast_life) | _vl_cast.cast_ids(_conn, settlement_id, _today, time_min)
        except Exception:
            pass

        from db.schedule_model import (MARKET_WARDEN_ROLES as _MW_ROLES,
                                       TOWN_WATCH_ROLES as _TW_ROLES,
                                       town_watch_cids as _tw_cids_fn)
        _prio_roles_life = _MW_ROLES | _TW_ROLES
        _tw_cids_life = _tw_cids_fn(_conn, settlement_id, g_date=_today)

        def _sort_life(r):
            _rset = set(r[2] or ())
            return (r[0] not in _muster_here and r[0] not in _keep_ring_ws,
                    -1 if ("Visiting" in _rset or "Merchant" in _rset or r[0] in _cast_life or r[0] in _plaza_life
                           or bool(_rset & _prio_roles_life) or r[0] in _tw_cids_life) else   # staying/at-home merchants, wardens, watchmen, square cast & criers first
                    0 if r[0] in met else 1 if r[0] in _written_life else 2,
                    _sc_life.order_key(r[0], _day_life, hour, minute=day_min), r[0])
        # the answers the sweep and the seeding already gave in this request;
        # the bulk context is read only for the rest
        _memo_life = (_sc_life.life_memo_get(settlement_id, _clock_life)
                      if _clock_life is not None else {})
        _miss_life = [c for c in _ids_life if c not in _memo_life]
        try:
            _ctx_life = (_sc_life.street_ctx(_conn, settlement_id, _miss_life)
                         if _miss_life else None)
        except Exception as _cx:
            print(f"[life] the street's bulk reads skipped: {_cx}")
            _ctx_life = None
    # PUBLIC JUSTICE (Living Towns P6, db/public_justice): a soul held on the green (the
    # stocks, the lash) is drawn before the budget can cut her.
    _pj_held_life = set()
    if _town_life:
        try:
            from db import public_justice as _pj_life
            from db import drama_engine as _de_pj
            _pj_held_life = _pj_life.subjects_on(_conn, settlement_id, _de_pj.now_abs(_conn))
        except Exception as _pjx:
            print(f"[life] the green's held souls skipped: {_pjx}")
    if _pj_held_life:
        _sort_life_base = _sort_life
        _sort_life = (lambda r: (r[0] not in _pj_held_life, _sort_life_base(r)))
    # A STREET TALK / MEETING (P9 review Neon 9 / Carbon 7): its souls are kept ahead of
    # the budget's cut, or a talker is dropped while her partner is drawn and the
    # lord hears one side (stands_on cannot pin a pair that is not both drawn).
    # (estates and castle grounds too: the cap cuts them as well - review Neon diff2 #10)
    try:
        from db import npc_scene as _ns_tk
        _talk_life = _ns_tk.street_talkers(settlement_id, conn=_conn)
    except Exception as _tkx:
        print(f"[life] the street's talkers skipped: {_tkx}")
        _talk_life = set()
    if _talk_life:
        _sort_life_tk = _sort_life
        _sort_life = (lambda r: (r[0] not in _talk_life, _sort_life_tk(r)))
    # (on-foot P1.1, S1.6) TWO NPCs WALKING TOGETHER (a tail, arm in arm, hand in hand): both
    # halves drawn, or neither, and side by side (placed below, after the frame)
    _ids_set_life = set(_ids_life)
    _pair_life = {c: t for c in _ids_life if (t := _npc_partner(c, _pid_life)) in _ids_set_life}
    _pair_keep = set(_pair_life) | set(_pair_life.values())
    if _pair_keep:
        _sort_life_pr = _sort_life
        _sort_life = (lambda r: (r[0] not in _pair_keep, _sort_life_pr(r)))
    _door_of_life = {}
    _meta_life = {}          # cid -> (roles, gender) for server-side market_stalls staffing (not emitted)
    _stay_econ_life = []     # the econ state, loaded once, only if a staying merchant is on the page
    try:
        from db import idle_engine as _ie_hl
        _now_m_hl = time.monotonic()
        _hailed_life = {c for c, exp in list(_ie_hl._hailed.items()) if exp > _now_m_hl}
    except Exception:
        _hailed_life = set()
    for cid, name, roles, is_noble, _vis, _hid, _stress, _dob, _gender, _ptraits, _phys, _outl, _tt in sorted(
        _rows(
            """
            MATCH (c:Character)
            WHERE c.id IN $ids
              AND NOT 'Player' IN c.roles
              AND coalesce(c.is_dead, false) = false
            RETURN c.id, c.name, c.roles, coalesce(c.is_noble, false),
                   c.visible_traits, c.hidden_traits, c.stress,
                   c.dob, c.gender, c.physical_traits, coalesce(c.physique, ''),
                   coalesce(c.outlook, 50), coalesce(c.temp_traits, '[]')
            ORDER BY c.id LIMIT """ + (str(max(400, len(_ids_life))) if _town_life else "80"),
            # (a town's whole live street: the turn order below, not an id cut, picks who is drawn)
            {"ids": _ids_life},
        ) if _ids_life else [],
        # stable: id order otherwise. The muster and the lord's company are
        # painted before the cap can cut them.
        key=_sort_life,
    ):
        if cid in _walkers_ws:
            continue  # the walking lane below paints them, by live position
        from db.ages import is_infant as _is_inf_ws
        if _is_inf_ws(_age_ws(_dob)):
            continue  # carried babes ride their carrier's wisp, never standalone street wisps
        # The schedule is asked ONE thing now: what this soul is busy with.
        # Where they stand was settled by the live map above.
        if cid in _memo_life:
            sched = _memo_life[cid]   # asked already in this request (the sweep, the seeding)
        else:
            try:
                sched = resolve_schedule(_conn, cid, roles=roles, ctx=_ctx_life)
            except Exception:
                sched = None
        if sched and sched.get("door_of"):
            _door_of_life[cid] = sched["door_of"]   # for the seated, placed again below
        # A THIN SOUL WHOSE DAY IS INDOORS IS NOT PAINTED IN THE STREET (WP-H review): her
        # schedule names a building (the holy office at 09:30, her own house at dinner), the
        # tick's sweep has not taken her home yet, and the street must not show the faithful
        # in the road while their church holds its office. Only the UNENGAGED: not written
        # (the town pass owns a written soul's feet), not the lord's muster or company or
        # walkers (skipped above), not a soul in his talk.
        if ((_town_life or cid in _ham_life) and sched and cid not in _written_life
                and cid not in _plaza_life
                and cid not in _muster_here and cid not in _keep_ring_ws
                and cid not in _parley_life
                and ((sched.get("node") or {}).get("type") in (("Structure", "Room") if cid in _ham_life else ("Structure",)))):
            continue
        if (cid in _plaza_life and sched and sched.get("activity") == "Asleep"
                and cid not in _muster_here and cid not in _keep_ring_ws
                and cid not in _parley_life and cid not in _pj_held_life
                and cid not in _hailed_life):
            continue
        if (cid in _sn_set_life or not _sn_ok_life) and _sneak_hidden(_pid_life, cid):
            continue  # an unseen sneaker is not on the street you are shown
        # Position is a pure function of (character, game clock): a soul-phased
        # rolling epoch picks a road segment, and each game-minute drifts them
        # along it — people only move when time moves and never jump in lockstep at :00.
        _ep_life = _sc_life._soul_epoch(cid, day_min, 90)
        h = zlib.crc32(f"{cid}|e{_ep_life}".encode())
        if _plan_life is not None:
            # In a town the activity picks the PLACE (WP-M), keyed the same
            # way: (soul, epoch), drifting with the minute. A soul standing in
            # Market Ground (open-air town plaza) stands on the market square.
            _plz_pt = (_plan_life._market_ground(f"{cid}|e{_ep_life}|market", minute, True)
                       if cid in _plaza_life and _plan_life.market is not None else None)
            if _plz_pt is not None:
                x, z = float(_plz_pt[0]), float(_plz_pt[1])
            else:
                x, z = _plan_life.place(
                    cid, "At the market" if cid in _plaza_life else (sched or {}).get("activity"),
                    hour, minute,
                    door_of=(None if cid in _plaza_life else (sched or {}).get("door_of")),
                    home_of=(None if cid in _plaza_life else (sched or {}).get("home_of")),
                    day_ordinal=(_today.toordinal() if _today is not None else 0),
                    post=(None if cid in _plaza_life else (sched or {}).get("post")))
        elif roads:
            seg = roads[h % len(roads)]
            t0 = ((h >> 8) % 100) / 100.0
            direction = 1.0 if (h >> 16) & 1 else -1.0
            t = min(1.0, max(0.0, t0 + direction * (minute / 60.0) * 0.6))
            x = seg["x1"] + (seg["x2"] - seg["x1"]) * t
            z = seg["z1"] + (seg["z2"] - seg["z1"]) * t
        else:
            x = size / 2 + (h % 20) - 10
            z = size / 2 + ((h >> 5) % 20) - 10
        if cid in _muster_here:
            # A loose ring round the lord's landing spot, a few paces out.
            _mi = _muster_here.index(cid)
            _ma = 0.4 + 2 * math.pi * _mi / len(_muster_here)
            _mr = 3.2 + (_mi % 2) * 1.2
            # (round the gate's landing — a moated castle serves it clear
            # of the water, castle_moat._landing — else (size/2, size*0.22))
            _lx, _lz = (_est_land_life or (layout.get("moat") or {}).get("landing")
                        or (size / 2, size * 0.22))
            x = _lx + _mr * math.cos(_ma)
            z = _lz + _mr * math.sin(_ma)
        elif _lord_xz is not None and cid in _ring_ws:
            x, z = _beside_lord(_lord_xz, _ring_ws.index(cid))
        elif _lord_xz is not None and cid in _talk_ws:
            x, z = _talk_stand_xz(cid)
        people.append(_life_row(
            cid, name, roles, is_noble, _gender, _age_ws(_dob), _ptraits, _phys,
            _mood_src(_vis, _hid, _stress, _outl, _tt), met=met, named=_named_life,
            written=cid in _written_life, tier=_tiers_ws.get(cid), titles=_titles_ws.get(cid),
            x=x, z=z,
            activity=("waiting at the muster" if cid in _muster_here
                      # rode in with him: not her duty at home, which
                      # her schedule would name (WP-B)
                      else "in your company" if (_lord_xz is not None
                                                 and cid in _keep_ring_ws)
                      else "At the market" if (cid in _plaza_life and (
                          not sched or (sched.get("node") or {}).get("id") != settlement_id))
                      else sched["activity"] if sched
                      else "At the market" if cid in _plaza_life
                      else "about their business"),
            came_from=_came_from.get(cid), main=_main, mood_now=_mood_now))
        _act_life = people[-1]["activity"]
        people[-1]["patrol"] = bool((sched or {}).get("patrol") or _sc_life.is_patrol(_act_life))
        if people[-1]["patrol"] and _today is not None:
            import world_clock as _wc_life
            if (sched or {}).get("lantern") or ("lantern" not in (sched or {}) and _wc_life.is_dark(_today, day_min)):
                people[-1]["carries_light"] = "lantern"
        people[-1]["crier"] = bool((sched or {}).get("crier") or _sc_life.is_crier(_act_life))
        _meta_life[cid] = (roles, _gender, name)
        # BUYING AT A STALL (WP-M2, M1): a soul whose business is selling at the market carries
        # the day's stall line (Market keys, a pure pick by her id and the date) and the word
        # the menu names her by; the client offers "Buy at her stall" only to those it stood
        # behind a stall. Computed, never stored: this GET writes nothing.
        if _town_life and people[-1]["activity"] in _sc_life.SELLER_ACTS and _today is not None:
            people[-1]["stall"] = _tc_life.stall_line(cid, _today.toordinal())
            people[-1]["pronoun"] = "her" if _gender == "Female" else "his"
            if "Visiting" in (roles or []):
                # A MERCHANT STAYING IN THE TOWN (WP-M3, merchant_stay): his stall shows the retail
                # goods of his cargo's kind, and the client stands him behind a stall first (`trader`).
                people[-1]["trader"] = True
                try:
                    from db import econ as _econ_life, merchant_stay as _ms_life
                    if not _stay_econ_life:
                        _stay_econ_life.append(_econ_life.load(_conn))
                    _vstall = _ms_life.stall_of(_conn, cid, _stay_econ_life[0])
                    if _vstall:
                        people[-1]["stall"] = _vstall
                except Exception as _sx:
                    print(f"[life] a staying merchant's stall skipped: {_sx}")
        if len(people) >= _cap_life:
            break
    _sc_life.life_memo_close()
    # (PLAN_CT2 T4b) a town that draws its castle shows the castle's people too: those standing on the FORT's grounds
    # (seeded as a castle's own street is), in the town's metres. Nothing for any other place.
    if _town_life:
        try:
            _link_life = _me_life.castle_link(settlement_id)
            if _link_life is not None:
                try:
                    _me_life.seed_street(_link_life["fort_id"])
                except Exception as _bsx:
                    print(f"[life] the bailey's seeding skipped: {_bsx}")
                people.extend(_bailey_life(
                    settlement_id, _link_life, _locs_life, {p["id"] for p in people} | set(_walkers_ws) | _keep_ring_ws, met,
                    _named_life, _pid_life, hour, minute, _main, _mood_now, _today, _titles_ws, _came_from))
        except Exception as _bex:
            print(f"[life] the bailey's people skipped: {_bex}")
    # The walking lane (S7): whoever keeps to the lord's heels — or leads
    # him somewhere — stands on these streets by their LIVE position. The
    # live-map loop above knows nothing of them, and without this a
    # follower simply vanished the moment the walk stepped outdoors.
    # (on-foot P1.1) Hand in hand too, his talk and his ring wherever the cap or
    # the bailey's own lane left them out, and on the drawn bailey as on the street.
    try:
        _locs_ws = _locs_life
        _shown_ws = {p["id"] for p in people}
        for cid in sorted(set(_walkers_ws) | _keep_ring_ws):
            if cid in _shown_ws or not _here_ws(_locs_ws.get(cid)):
                continue
            if cid not in _walkers_ws and (cid in _sn_set_life or not _sn_ok_life) \
                    and _sneak_hidden(_pid_life, cid):
                continue    # an unseen sneaker is not on the street you are shown (as above)
            _wrow = next(iter(_rows(
                """
                MATCH (c:Character {id: $id})
                WHERE coalesce(c.is_dead, false) = false
                RETURN c.name, c.roles, c.visible_traits, c.hidden_traits,
                       c.stress, c.dob, c.gender, c.physical_traits,
                       coalesce(c.physique, ''), coalesce(c.outlook, 50),
                       coalesce(c.temp_traits, '[]'), coalesce(c.is_noble, false),
                       coalesce(c.is_placeholder, false)
                """, {"id": cid})), None)
            if not _wrow:
                continue
            (w_name, w_roles, w_vis, w_hid, w_stress, w_dob, w_gender,
             w_ptraits, w_phys, w_outl, w_tt, w_noble, w_ph) = _wrow
            from db.ages import is_infant as _is_inf_wk
            if _is_inf_wk(_age_ws(w_dob)):
                continue
            h = zlib.crc32(f"{cid}|e{_sc_life._soul_epoch(cid, day_min, 90)}".encode())
            if _lord_xz is not None and cid in _ring_ws:
                # at his heels, not down a road the hour picked (WP-B)
                x, z = _beside_lord(_lord_xz, _ring_ws.index(cid))
            elif _lord_xz is not None and cid in _talk_ws:
                x, z = _talk_stand_xz(cid)
            elif roads:
                seg = roads[h % len(roads)]
                x = seg["x1"] + (seg["x2"] - seg["x1"]) * 0.5
                z = seg["z1"] + (seg["z2"] - seg["z1"]) * 0.5
            else:
                x = size / 2 + (h % 20) - 10
                z = size / 2 + ((h >> 5) % 20) - 10
            _w_out = _life_row(
                cid, w_name, w_roles, w_noble, w_gender, _age_ws(w_dob), w_ptraits, w_phys,
                _mood_src(w_vis, w_hid, w_stress, w_outl, w_tt), met=met, named=_named_life,
                written=not w_ph, tier=_tiers_ws.get(cid), titles=_titles_ws.get(cid), x=x, z=z,
                activity=("leading the way" if cid in _leaders_ws
                          else "walking with you" if cid in _walkers_ws
                          else "in your company"),
                came_from=_came_from.get(cid), main=_main, mood_now=_mood_now)
            if _fort_ws is not None and _locs_ws.get(cid) == _fort_ws:
                _w_out["bailey"] = True
            people.append(_w_out)
    except Exception as _wex:
        print(f"[life] walking lane skipped: {_wex}")

    # ON THE GROUND (street-bodies, 2026-09-28): a soul who sat, knelt or lay
    # down out here (a floor hold in the pose book, db/pose_book.hold_floor)
    # is drawn so — `posture` is the stance (posture.ACT_STANCES), `ground`
    # the noun when she took the ground itself. A seated soul does not
    # drift down the road with the minutes: her spot is pinned to the moment
    # she sat (the hold's `since`) instead of the clock.
    _ham_holds = {}
    _pinned_spot_life = set()
    _b_pos = {}
    try:
        from db import pose_book as _pb_life
        from db import posture as _po_life
        from db import drama_engine as _de_life
        _book_life = _pb_life._load(_conn)
        _now_life = _de_life.now_abs(_conn)
        _bench_rows = []
        for p in people:
            _rec = _pb_life._live(_book_life, p["id"], _now_life)
            if not _rec or _rec.get("room") != _locs_life.get(p["id"]):
                continue
            if _pb_life.is_floor_hold(_rec) and _rec.get("verb") in ("sit", "lie", "kneel"):
                p["posture"] = _po_life.ACT_STANCES.get(_rec["verb"])
                p["ground"] = _rec.get("ground")
                p["manner"] = _rec.get("manner")     # a kneel's hands
                if p["id"] in _ham_life and _rec.get("since") is not None:
                    _ham_holds[p["id"]] = _rec.get("since")
                if (p["id"] not in _walkers_ws and p["id"] not in _muster_here
                        and not (_lord_xz is not None and p["id"] in _keep_ring_ws)):
                    _rx, _rz = _rec.get("x"), _rec.get("z")
                    if (isinstance(_rx, (int, float)) and not isinstance(_rx, bool)
                            and isinstance(_rz, (int, float)) and not isinstance(_rz, bool)):
                        p["x"], p["z"] = float(_rx), float(_rz)
                        _pinned_spot_life.add(p["id"])
                    elif p.get("bailey"):
                        continue    # sat in the castle's bailey: she stays at her bailey spot
                                    # (the town's plan would stand her 58 m off, P0 Q3)
                    elif _plan_life is not None:
                        # a town (WP-M): sat where her business is, pinned to the
                        # moment she sat, not drifting with the minutes
                        _sat_in_plaza = p["id"] in _plaza_life
                        _sat_pt = (_plan_life._market_ground(f"{p['id']}|sat|{_rec.get('since')}|market",
                                                             int(_rec.get("since") or 0) % 60, False)
                                   if _sat_in_plaza and _plan_life.market is not None else None)
                        if _sat_pt is not None:
                            p["x"], p["z"] = float(_sat_pt[0]), float(_sat_pt[1])
                        else:
                            p["x"], p["z"] = _plan_life.place(
                                p["id"], "At the market" if _sat_in_plaza else p.get("activity"),
                                hour, int(_rec.get("since") or 0) % 60,
                                key=f"sat|{_rec.get('since')}", drift=False,
                                door_of=(None if _sat_in_plaza else _door_of_life.get(p["id"])),
                                day_ordinal=(_today.toordinal() if _today is not None else 0))
                    elif roads:    # (E5d review nit: as the town's)
                        _hs = zlib.crc32(f"{p['id']}|{_rec.get('since')}".encode())
                        _sg = roads[_hs % len(roads)]
                        _t = ((_hs >> 8) % 100) / 100.0
                        p["x"] = _sg["x1"] + (_sg["x2"] - _sg["x1"]) * _t
                        p["z"] = _sg["z1"] + (_sg["z2"] - _sg["z1"]) * _t
            elif _rec.get("station") and not p.get("bailey"):
                _base_b, _ = _pb_life.split_slot(_rec.get("station"))
                if _base_b and _base_b.startswith("asset_street_"):
                    _bench_rows.append((p, _base_b))
        _bench_by_cid = {_bp["id"]: _bid for _bp, _bid in _bench_rows}
        if _pid_life:
            _prec_b = _pb_life._live(_book_life, _pid_life, _now_life)
            if _prec_b and _prec_b.get("room") == _locs_life.get(_pid_life) and _prec_b.get("station"):
                _pbase_b, _ = _pb_life.split_slot(_prec_b.get("station"))
                if _pbase_b and _pbase_b.startswith("asset_street_"):
                    _bench_by_cid[_pid_life] = _pbase_b
        if _bench_by_cid:
            from db import idle_engine as _ie_bp
            _by_id_bp = {p["id"]: p for p in people}
            for _hcid, _hbid in list(_bench_by_cid.items()):
                _hp = _ie_bp.pose_of(_hcid) or {}
                for _part in (_hp.get("partners") or ()):
                    if (_part and _part not in _bench_by_cid
                            and _part in _by_id_bp and not _by_id_bp[_part].get("bailey")):
                        _bench_rows.append((_by_id_bp[_part], _hbid))
                        _bench_by_cid[_part] = _hbid
        if _bench_rows:
            _b_ids = sorted({bid for _bp, bid in _bench_rows})
            for _br in _rows(
                "MATCH (a:LocationNode) WHERE a.id IN $ids AND a.type = 'AssetPoint' "
                "RETURN a.id, a.local_x, a.local_y",
                {"ids": _b_ids},
            ):
                if _br[1] is not None and _br[2] is not None:
                    _b_pos[_br[0]] = (float(_br[1]), float(_br[2]))
            for _bp, _bid in _bench_rows:
                if _bid in _b_pos:
                    _bp["x"], _bp["z"] = _b_pos[_bid]
                    _pinned_spot_life.add(_bp["id"])
    except Exception as _gex:
        print(f"[life] ground postures skipped: {_gex}")

    # PUBLIC JUSTICE (Living Towns P6, db/public_justice.dress_street): the condemned stands on
    # the green by the market cross, the town's watchers in a ring round it, each turned to it.
    if _town_life and _plan_life is not None:
        try:
            from db import public_justice as _pj_dress
            from db import drama_engine as _de_dress
            _pj_dress.dress_street(_conn, settlement_id, people, _plan_life,
                                   _de_dress.now_abs(_conn))
        except Exception as _pdx:
            print(f"[life] the green's dressing skipped: {_pdx}")
        # A VILLAGE's manor court (Living Towns P8, db/village_life.py): the reeve at the green's
        # middle, the parties before him, the watchers about, each turned to him.
        try:
            from db import village_life as _vl_dress
            from db import drama_engine as _de_vl
            _vl_dress.dress_street(_conn, settlement_id, people, _plan_life, _de_vl.now_abs(_conn))
        except Exception as _vlx:
            print(f"[life] the manor court's ring skipped: {_vlx}")

    # THE STREET KNOWS HIM (W8): `sees_lord` per drawn figure - does this soul
    # take the lord for gentry, as db/recognition.sees_lord would answer. The
    # lord-constant causes are read ONCE (street_recognition.lord_context) and
    # combined with the met set already in hand: no per-soul query. The client
    # bows / doffs a cap to those who see him.
    try:
        from db import street_recognition as _sr_life
        if _pid_life:
            _ctx_sr = _sr_life.lord_context(_conn, _pid_life, _locs_life)
            _seen_sr = _sr_life.sees_lord_many(
                _conn, _ctx_sr, [p["id"] for p in people], met, settlement_id)
            for pers in people:
                pers["sees_lord"] = bool(_seen_sr.get(pers["id"]))
        else:
            for pers in people:
                pers["sees_lord"] = False
    except Exception as _srx:
        print(f"[life] who sees the lord skipped: {_srx}")
        for pers in people:
            pers.setdefault("sees_lord", False)
    # Seeing the street IS seeing its people: remember where each was, so a
    # dossier can honestly say "last seen at the market" (belief, not oracle).
    try:
        from db import drama_engine as _de_ws
        from db.idle_engine import _note_sighting
        _now_ws = _de_ws.now_abs(_conn)
        # only a soul he could recognise: met, or his own company (SEEN_CAP keeps the newest 20,
        # and a town's two hundred strangers would wipe where he last saw his companions)
        _known_ws = set(met) | _keep_ring_ws | set(_muster_here) | set(_walkers_ws)
        for pers in people:
            if pers["id"] in _known_ws:
                _note_sighting(_pid_life, pers["id"], settlement_id, _now_ws)
    except Exception:
        pass
    # The town's Market lot (WP-M2, M1): its index in the layout (the client raises it on a stall
    # click through /lot/{idx}, exactly as "Trade at the counter" does) and its
    # structure id when it is already linked. Read off the cached layout: nothing materialised.
    _mkt_idx, _mkt_sid, _mkt_lot = None, None, None
    if _town_life:
        for _bi, _b in enumerate(layout.get("buildings") or []):
            _bname = str((_b or {}).get("name") or "")
            if _bname == "Market":
                _mkt_idx, _mkt_sid, _mkt_lot = _bi, (_b.get("structure_id") or None), _b
                break
            if _mkt_lot is None and "market" in _bname.lower() and "fish" not in _bname.lower():
                _mkt_idx, _mkt_sid, _mkt_lot = _bi, (_b.get("structure_id") or None), _b
    # The town's open-air Market counter (MKT-a): same read-only shape as
    # /api/room's `shop` (trade_engine.room_shop), so the street's parley/folio
    # bar knows the Market Warden and counter without entering an interior.
    _mkt_shop, _shop_sid = None, _mkt_sid
    if _town_life:
        try:
            if not _shop_sid:
                from db import merchant_travel as _mt_shop
                _shop_sid = _mt_shop.market_structure_of(_conn, settlement_id)
            if _shop_sid:
                from db import trade_engine as _te_mkt
                _mkt_shop = _te_mkt.room_shop(_conn, _shop_sid, pid=_pid_life)
        except Exception as _msx:
            print(f"[life] market shop skipped: {_msx}")
    # What the day is to the town (db/town_fair.py): a day of its fair (0..2), a feast of its faith,
    # a market day. Display words for the client and the stills; the street itself needs none of it.
    _town_day = None
    if _town_life and _today is not None:
        try:
            from db import town_fair as _tf_td
            _dk = _tf_td.day_kind(_conn, settlement_id, _today)
            _town_day = {"fair": _dk["fair"], "market": _dk["market"],
                         "feast": ((_dk["feast"] or {}).get("feast") or {}).get("name")}
        except Exception:
            _town_day = None
    # Server-authored market stalls (db/market_stalls.py): seasonal daylight hours, cross anchor,
    # open/closed stall pitches, visiting heraldry, and stallkeeper placement behind each open pitch.
    _mkt_pack = None
    if _town_life:
        try:
            from db import market_stalls as _ms_life
            _ms_lot = _mkt_lot or _ms_life.market_lot_from_layout(layout)
            _is_mkt_day = bool((_town_day or {}).get("market"))
            _is_fair_day = bool(_town_day is not None and _town_day.get("fair") is not None)
            _ms_people = [
                {**p, "name": _meta_life.get(p["id"], ((), "", p.get("name")))[2],
                 "roles": _meta_life.get(p["id"], ((), "", ""))[0],
                 "gender": _meta_life.get(p["id"], ((), "", ""))[1]}
                for p in people
            ]
            _mkt_pack = _ms_life.build_market_stalls(
                _conn, settlement_id, _ms_lot, (_mkt_sid or _shop_sid), _ms_people,
                _today, day_min, is_market_day=_is_mkt_day, is_fair=_is_fair_day)
            _ms_life.note_life_pack(settlement_id, _today, (_mkt_sid or _shop_sid), _mkt_pack)
            for _st in _mkt_pack.get("stalls") or ():
                _kcid = _st.get("keeper_cid")
                if _kcid and not (_kcid in met and (_named_life is None or _kcid in _named_life)):
                    _st["keeper_name"] = None
            for _p in people:
                _st = _ms_life.stall_for_keeper(_mkt_pack.get("stalls"), _p["id"])
                if _st and _st.get("open"):
                    _p["stall_id"] = _st["id"]
                    if (not _p.get("posture") and _p["id"] not in _walkers_ws
                            and _p["id"] not in _muster_here and _p["id"] not in _keep_ring_ws
                            and _p["id"] not in _pinned_spot_life):
                        _syaw = float(_st.get("yaw") or 0.0)
                        _ssin, _scos = math.sin(_syaw), math.cos(_syaw)
                        _p["x"] = round(float(_st["x"]) - 0.05 * _ssin, 2)
                        _p["z"] = round(float(_st["z"]) - 0.05 * _scos, 2)
                        _p["face"] = [round(float(_st["x"]) + 4.0 * _ssin, 2),
                                      round(float(_st["z"]) + 4.0 * _scos, 2)]
        except Exception as _mkx:
            print(f"[life] market stalls skipped: {_mkx}")
            _mkt_pack = None
    # A village's green (db/village_life.py): where its life gathers; None for a town or a castle.
    _green_life = None
    if _town_life and _plan_life is not None:
        try:
            from db import village_life as _vl_green
            _green_life = _vl_green.green_view(_plan_life)
        except Exception:
            _green_life = None
    _est_spots = False
    if isinstance(layout.get("derived_from"), dict) and layout["derived_from"].get("estate") is not None:
        # (PLAN_ESTATES E5b) an ESTATE fort's grounds layout is a derived view of its castle feature: its souls were drawn on
        # the grounds' own roads and doors; the scene is the estate's metres, so each stands where those points lie there
        # (the same turn castle_to_town gives the keep and lots), inside the ward as a town castle's bailey souls are
        try:
            from db import generate_on_demand as _god_el
            from db.castle_plan import load_cached_plan as _lcp_el
            _lk_el = _god_el.castle_link(_conn, settlement_id)
            if isinstance(_lk_el, dict) and _lk_el.get("estate"):
                _sh_el = ((_lcp_el(settlement_id) or {}).get("site") or {}).get("shift")
                _in_est = (
                    (set(_muster_here) if _est_land_life else set())
                    | (_keep_ring_ws if _lord_xz is not None else set())
                    | _pinned_spot_life
                )
                for _p in people:
                    if _p["id"] not in _in_est and _p["id"] not in _ham_life:
                        _p["x"], _p["z"] = _god_el.castle_to_town(_lk_el["feat"], layout, _sh_el, _p["x"], _p["z"])
                if _ham_life and _ham_lay:      # (scene2) the hamlet's souls: in its fields or on its lane
                    _est_ham.hamlet_spots(_ham_lay, [p for p in people if p["id"] in _ham_life and p["id"] not in _in_est],
                                          _today, hour, minute, holds=_ham_holds)
                _est_spots = True
        except Exception as _elx:
            print(f"[life] the estate frame skipped for {settlement_id}: {_elx}")
    # (on-foot P1.1, S1.6) TWO NPCs WALKING TOGETHER stand together: the one who follows (a tail,
    # arm in arm) at her guide's side, the later of a hand-in-hand pair by the earlier - in these
    # final metres, before the talkers' stands and the spot map. A seated soul keeps her seat.
    from db.idle_engine import following_target as _ft_pair
    _by_life = {p["id"]: p for p in people}
    for p in people:
        _t = _npc_partner(p["id"], _pid_life)
        _q = _by_life.get(_t)
        if _q is None or p.get("posture") or p["id"] in _walkers_ws or p["id"] in _muster_here:
            continue
        if _ft_pair(p["id"]) == _t or p["id"] > _t:
            p["x"], p["z"] = _q["x"] + 0.7, _q["z"]
    # THE ONE PRESENCE PAYLOAD (on-foot P1.1, db/presence_payload): the keys GET /api/room's
    # roster carries - before the talkers' stands, which read following_you to leave the lord's
    # company with him; in_earshot, the body truth and his own block once the spots are final.
    from db import presence_payload as _pp_life
    try:
        _pp_life.enrich_presence_rows(_conn, _pid_life, people, sneaking_ids=_sn_set_life, M=_main, outdoor=True)
    except Exception as _ppx:
        print(f"[life] the presence keys skipped: {_ppx}")
    # (bug inbox 20261120-215148; P3.1 one outdoor scope) the street's talkers stand together on
    # EVERY outdoor /life (towns, villages, rule-1 keeps, estates, lone castles): a live talk's
    # cast at its spot, a seeker at her stand beside the one she walks over to. AFTER the estate
    # frame and the hamlet (the stands are in these final metres) and BEFORE the spot map, so
    # the earshot reads them where they are drawn.
    try:
        from db import npc_scene as _ns_life
        _ns_life.stands_on(_conn, settlement_id, people)
    except Exception as _nsx:
        print(f"[life] the talkers' stands skipped: {_nsx}")
    try:
        from db import earshot as _ear_life, drama_engine as _de_ear
        _ear_life.note_spots(settlement_id, _de_ear.now_abs(_conn), people,
                             ring=_ring_ws, fixed_ring=_fixed_ring_ws)
    except Exception as _eax:
        print(f"[life] the earshot's spots unwritten: {_eax}")
    # (R7) in_earshot by earshot's own mode rule, on THIS map (never a /life inside /life); (R6)
    # the body truth per live node, read-only; the lord's own block, as /api/room sends it.
    _player_life = None
    try:
        from db import earshot as _ear_pp
        _pp_life.mark_earshot(people, _ear_pp.heard_now(
            _conn, _pid_life, _locs_life, members=_parley_life,
            spots={p["id"]: (p["x"], p["z"]) for p in people}))
    except Exception as _hex:
        print(f"[life] in_earshot fell back to the talk's members: {_hex}")
        _pp_life.mark_earshot(people, _parley_life)
    try:
        _truths_life = _pp_life.life_truths(
            _conn, _pid_life, people, _locs_life, M=_main,
            near={p["id"] for p in people if p.get("in_earshot")} | set(_walkers_ws) | _keep_ring_ws)
        _ppose, _pposture = _pp_life.apply_truths(
            _conn, [p for p in people if p["id"] in _truths_life], _truths_life, _pid_life)
        for p in people:        # beyond his earshot and company: unresolved, never a guess
            p.setdefault("pose", None)
            p.setdefault("posture_line", None)
        # Street bench sitters (on-foot P2.1b): draw at the bench's x/z so earshot agrees.
        _bench_post = []
        for _p in people:
            _st = (_p.get("pose") or {}).get("station_id")
            if not _st:
                continue
            _bid = str(_st).split(":", 1)[0]
            if _bid.startswith("asset_street_"):
                _bench_post.append((_p, _bid))
        if _bench_post:
            _miss_b = sorted({bid for _bp, bid in _bench_post if bid not in _b_pos})
            if _miss_b:
                for _br in _rows(
                    "MATCH (a:LocationNode) WHERE a.id IN $ids AND a.type = 'AssetPoint' "
                    "RETURN a.id, a.local_x, a.local_y",
                    {"ids": _miss_b},
                ):
                    if _br[1] is not None and _br[2] is not None:
                        _b_pos[_br[0]] = (float(_br[1]), float(_br[2]))
            _moved_bench = False
            for _bp, _bid in _bench_post:
                if _bid in _b_pos:
                    _bx, _bz = _b_pos[_bid]
                    if _bp["x"] != _bx or _bp["z"] != _bz:
                        _bp["x"], _bp["z"] = _bx, _bz
                        _moved_bench = True
            if _moved_bench:
                try:
                    from db import earshot as _ear_b, drama_engine as _de_b
                    _ear_b.note_spots(settlement_id, _de_b.now_abs(_conn), people,
                                      ring=_ring_ws, fixed_ring=_fixed_ring_ws)
                    _pp_life.mark_earshot(people, _ear_b.heard_now(
                        _conn, _pid_life, _locs_life, members=_parley_life,
                        spots={p["id"]: (p["x"], p["z"]) for p in people}))
                except Exception:
                    pass
        if consume and _lord_loc and _here_ws(_lord_loc):
            try:
                from db import body_truth as _bt_dr, drama_engine as _de_dr, pose_drift as _pd_life
                _dr_rows = [p for p in people
                            if _locs_life.get(p["id"]) == _lord_loc and not p.get("held")]
                _dr_acts = {p["id"]: p.get("activity") for p in _dr_rows}
                if _pid_life:
                    _dr_acts[_pid_life] = None
                _pd_life.remember_room(
                    _lord_loc, _de_dr.now_abs(_conn), _dr_acts,
                    _bt_dr.attending_of(_dr_rows), _pid_life)
            except Exception as _pdx:
                print(f"[pose_drift] outdoor context skipped: {_pdx}")
        if _pid_life:
            from db import sneak_state as _ss_pp
            _player_life = _pp_life.build_player_block(
                _conn, _pp_life.player_of(_conn, _pid_life), people, pose=_ppose,
                posture=_pposture, sneaking=bool(_ss_pp.is_sneaking(_conn, _pid_life)), M=_main)
    except Exception as _plx:
        print(f"[life] the lord's presence skipped: {_plx}")
    _bodies_life = []
    try:
        import move_engine as _me_b
        from db import bodies as _bodies_mod
        _body_nodes = _bodies_mod.outdoor_scope_nodes(_conn, settlement_id) or [settlement_id]
        _ploc_b = _locs_life.get(_pid_life) if _pid_life else None
        if _ploc_b and _ploc_b not in _body_nodes and _me_b.on_grounds(_ploc_b, settlement_id):
            _body_nodes = _body_nodes + [_ploc_b]
        _bodies_life = _pp_life.bodies_payload(_conn, _body_nodes, _pid_life)
    except Exception as _blx:
        print(f"[life] bodies skipped: {_blx}")
    _departures_life = {}
    try:
        from db import thresholds as _thr_dep
        _drawn_dep = {p["id"] for p in people}
        _dep_raw = _thr_dep.went_into(settlement_id, now_min=_now_thr)
        if _fort_ws:
            for _c_dp, _s_dp in _thr_dep.went_into(_fort_ws, now_min=_now_thr).items():
                _dep_raw.setdefault(_c_dp, _s_dp)
        _departures_life = {
            c: s for c, s in _dep_raw.items()
            if c not in _drawn_dep and c != _pid_life
        }
    except Exception as _dpx:
        print(f"[life] departures skipped: {_dpx}")
    _mkt_fields = ({
        "market_open": _mkt_pack["market_open"],
        "market_hours": _mkt_pack["market_hours"],
        "market_stalls": _mkt_pack["stalls"],
        "market_cross": _mkt_pack["market_cross"],
    } if _mkt_pack is not None else {})
    _infants_life = []
    try:
        from db import infant_care as _ic_ws
        _carried_ws = _ic_ws.all_carried(_conn)
        if _carried_ws:
            _by_car_ws = {car: iid for iid, car in _carried_ws.items()}
            _want_car = [p["id"] for p in people if p["id"] in _by_car_ws]
            if _player_life is not None and _pid_life in _by_car_ws:
                _want_car.append(_pid_life)
            _want_iids = sorted({_by_car_ws[c] for c in _want_car})
            if _want_iids:
                _day_ws = _today.toordinal() if _today else 0
                _irows = {r[0]: r for r in _rows(
                    "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.is_noble, false), coalesce(c.physique, '') "
                    "ORDER BY c.id", {"ids": _want_iids})}
                _inf_by_car = {}
                for _iid_w in _want_iids:
                    _ir = _irows.get(_iid_w)
                    if not _ir:
                        continue
                    _car_w = _carried_ws.get(_iid_w)
                    _pal_w = _ic_ws.infant_visual_palette(_iid_w, bool(_ir[4]), _ir[5] or "", _ir[3] or "")
                    _ent_w = {
                        "id": _iid_w, "name": _ir[1] or "Babe", "age": _age_ws(_ir[2]),
                        "gender": _ir[3] or "", "sleeps_at": None, "mother_id": _ic_ws.mother_of(_conn, _iid_w),
                        "station_id": None, "carrier_id": _car_w, "is_noble": bool(_ir[4]),
                        "mood": _ic_ws.infant_mood(_conn, _iid_w, _day_ws, day_min), **_pal_w,
                    }
                    _infants_life.append(_ent_w)
                    if _car_w:
                        _inf_by_car[_car_w] = _ent_w
                for _p_w in people:
                    _ci_w = _inf_by_car.get(_p_w["id"])
                    if _ci_w:
                        _p_w["carrying_infant_id"] = _ci_w["id"]
                        _p_w["carrying_infant_name"] = _ci_w["name"]
                        _p_w["carrying_infant"] = _ci_w
                if _player_life is not None and _pid_life in _inf_by_car:
                    _ci_p = _inf_by_car[_pid_life]
                    _player_life["carrying_infant_id"] = _ci_p["id"]
                    _player_life["carrying_infant_name"] = _ci_p["name"]
                    _player_life["carrying_infant"] = _ci_p
    except Exception as _iwx:
        print(f"[life] outdoor carried infants skipped: {_iwx}")
    for _p_va in people:
        _p_va["activity"] = _pp_life.visible_activity(
            _p_va.get("activity"), _p_va.get("met"))
    _graves_life = []
    try:
        if hasattr(_pp_life, "graves_payload"):
            _graves_life = _pp_life.graves_payload(_conn, settlement_id, _pid_life) or []
    except Exception as _glx:
        print(f"[life] graves skipped: {_glx}")
    return {"people": people, "infants": _infants_life, "bodies": _bodies_life, "graves": _graves_life, "market_lot_index": _mkt_idx, "market_structure_id": _mkt_sid,
            "shop": _mkt_shop, "town_day": _town_day, "green": _green_life, "player": _player_life,
            "entry_event": _entry_life, "departures": _departures_life, **_mkt_fields, **_rc_life}


@router.get("/api/world/settlement/{settlement_id}/lot/{lot_index}")
def world_settlement_lot(settlement_id: str, lot_index: int, fort_id: str = ""):
    """
    Materialize ONE building lot on click (structure + interior + occupants,
    ~0.1s) and return its structure id. Idempotent for already-linked lots.

    (PLAN_CT2 T4b) `fort_id`: the lot is a CASTLE lot drawn in this town's scene (tagged `fort_lot` in the payload,
    `lot_index` its index in the FORT's layout): it rises under the fort, never as a house under the town.
    """
    from db.generate_on_demand import materialize_fort_lot, materialize_single_lot

    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        raise HTTPException(
            status_code=404,
            detail=f"Location {settlement_id} not found in database",
        )
    if _estate_ready(fort_id or settlement_id, ESTATE_WAIT_S) == "building":   # (no lock held; E5d review B4: a fort's
        raise _ESTATE_BUSY                                                    # own lot too - a no-op for a town)
    try:
        with _generation_lock:
            if fort_id:
                structure_id, generated = materialize_fort_lot(_conn, settlement_id, fort_id, lot_index)
            else:
                structure_id, generated = materialize_single_lot(_conn, settlement_id, lot_index)
    except _estate_store.Busy:
        raise _ESTATE_BUSY
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lot materialization failed: {e}")
    if not fort_id and structure_id:
        try:
            import move_engine as _me_wl
            _me_wl.seed_plaza_staff(structure_id)
        except Exception as _exc_ps:
            print(f"[world] plaza staff seed skipped for {structure_id}: {_exc_ps}")
    return {"structure_id": structure_id, "generated": generated}


def _town_above(node_id):
    """The Settlement or Village at or above `node_id` (CONTAINS walked up at
    most five hops: a room, its building, the town), else ''. A keep, a mine,
    an inn on the road, a county: ''."""
    cur, seen = node_id, set()
    for _hop in range(6):
        if not cur or cur in seen:
            return ""
        seen.add(cur)
        row = _prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
        if not row:
            return ""
        if row[0] in ("Settlement", "Village"):
            return cur
        if row[0] in ("Fortification", "County", "Duchy", "Kingdom"):
            return ""
        up = _prestaff_one(
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return ""


RAISE_STEP_S = 3.0      # one request's share of a town's build (the client asks again)
_raising = {}           # settlement id -> perf_counter when this process laid its charter


@router.post("/api/world/raise/{node_id}")
def world_raise(node_id: str, charter_only: bool = False):
    """THE JOURNEY IS THE LOADING SCREEN (Living Towns, user 2026-11-09). The
    journey bar calls this for the ride's destination BEFORE its first tick,
    and again until it answers `done`: a town or village nobody has built yet
    gets the charter build the seat county got at world birth
    (generate_on_demand.raise_town: a village about a second, a town ten, a
    city a minute and a half), its shop names, and a house for its head. A
    place already built, or a destination that is no town (a keep, a mine, an
    inn), answers `done` at once.

    ONE SHORT STEP A REQUEST (review 2026-11-10: it was one request holding
    _generation_lock and one open transaction for the whole of a city, with a
    save, a lot click and an idle pulse all able to land inside it). Each call
    takes the lock for about RAISE_STEP_S seconds of work, a building a
    transaction, and lets go; `left` says how many buildings still want their
    people, so the ride can show how far along it is. A lock somebody else
    holds for long is answered `done: false, busy: true` and the client asks
    again. A failure is answered `ok: false` and never as an error: the ride
    goes on and the town is what it was.

    THE TOWN IS RAISED DURING THE RIDE (2026-11-12). `?charter_only=true` lays
    the charter (the drawn streets, then every building and room, in one write)
    and stops before the peopling, answering `charter: true` and `left`: the
    journey bar asks it the moment a journey is live and no tick can run, and
    asks the plain form (peopling, nearest the arrival point first) between
    legs. A place with nothing left to people answers `done` either way, and
    only a `done` answer seats the head and queues the cast."""
    import time as _time
    import world_manager
    out = {"ok": True, "built": False, "done": True, "busy": False, "left": 0,
           "structures": 0, "settlement_id": "", "seconds": 0.0, "charter": False}
    if _conn is None or world_manager.maintenance.is_set():
        return out
    t0 = _time.perf_counter()
    try:
        if _is_hidden_node(node_id, _hidden_ids()):
            out["seconds"] = round(_time.perf_counter() - t0, 2)
            return out
        # (a planning running: answered with no database read; else one step - a finished one committed HERE)
        if _estate_store.running(node_id, waited=True) or((_prestaff_one("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": node_id})
                                               or [None])[0] == "Fortification" and _estate_ready(node_id, 0) == "building"):
            # (PLAN_ESTATES E5a review B4) a marked lone fort's estate is being planned in the background: answered busy
            # (the journey's column waits, the settlement door polls) until it stands or fails; then `done` as any keep
            out["done"], out["busy"], out["estate"] = False, True, True
            out["seconds"] = round(_time.perf_counter() - t0, 2)
            return out
        sid = _town_above(node_id)
        if not sid:
            return out
        out["settlement_id"] = sid
        from db import generate_on_demand as _god
        if not _generation_lock.acquire(timeout=20):
            out["done"], out["busy"] = False, True
            return out
        try:
            if world_manager.maintenance.is_set() or _conn is None:
                return out
            step = _god.raise_town(_conn, sid, budget_s=RAISE_STEP_S, charter_only=charter_only)
            out["built"] = bool(step.get("built"))
            out["done"] = bool(step.get("done"))
            out["charter"] = bool(step.get("charter"))
            out["left"] = int(step.get("left") or 0)
            out["structures"] = int(step.get("structures") or 0)
            if out["built"]:
                _raising[sid] = t0
            if out["done"]:
                # A head, and a house for him now that the town has one.
                try:
                    from db import reeves as _reeves
                    _reeves.reeve_of(_conn, sid, create=True)
                    _reeves.seat_stamped(_conn, sid)
                except Exception as exc:
                    print(f"[raise] reeve of {sid} not seated: {exc}")
        finally:
            _generation_lock.release()
        if out["done"]:
            if sid in _raising:
                print(f"[raise] {sid} raised ahead of the lord in "
                      f"{_time.perf_counter() - _raising.pop(sid):.1f}s "
                      f"({out['structures']} buildings)")
            # Its head and its innkeepers are written while he rides (built
            # just now or long ago): someone to talk to when he gets down.
            # Queued and returned at once, outside the lock.
            try:
                from db import reeves as _reeves_cast
                n_cast = _reeves_cast.queue_town_cast(_conn, sid)
                if n_cast:
                    print(f"[raise] {sid}: {n_cast} of its people queued to be written")
            except Exception as exc:
                print(f"[raise] cast of {sid} not queued: {exc}")
    except Exception as exc:
        out["ok"] = False
        out["done"] = True      # do not make the client ask again for a build that throws
        print(f"[raise] {node_id} not raised: {exc}")
    out["seconds"] = round(_time.perf_counter() - t0, 2)
    return out


@router.get("/api/world/poi/{poi_id}")
def world_poi(poi_id: str):
    """
    Enterable county POI (castle / mine / inn): ensure it has a populated
    structure (generated on first visit) and return the structure list.
    """
    from db.generate_on_demand import ensure_poi_structures

    hidden = _hidden_ids()
    if _is_hidden_node(poi_id, hidden):
        raise HTTPException(status_code=404, detail=f"POI {poi_id} not found")
    if _estate_ready(poi_id, ESTATE_WAIT_S) == "building":     # (E5c review B1: planned with no lock held; a no-op
        raise _ESTATE_BUSY                                     # elsewhere)
    try:
        with _generation_lock:
            structures = ensure_poi_structures(_conn, poi_id)
    except _estate_store.Busy:
        raise _ESTATE_BUSY
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    from db import arrivals as _arr_fill      # (E5d review B2: a visit begun while its estate was planned, filled in -
    _arr_fill.fill_pending_visit(_conn, poi_id)   # a no-op unless it is this fort's; holding no lock)
    poi_hidden = hidden | _secret_hidden()
    if poi_hidden:
        structures = [s for s in structures if s.get("id") not in poi_hidden]
    non_scene = [s for s in structures if not str(s.get("id") or "").endswith("_scene")]
    if non_scene:
        structures = non_scene
    if not structures:
        crow = next(iter(_rows("MATCH (p:LocationNode {id: $id}) RETURN p.name, p.type", {"id": poi_id})), None)
        if crow and crow[1] == "Crossing":
            with _generation_lock:
                csid = _ensure_crossing_scene(poi_id)
            if csid and not _is_hidden_node(csid, poi_hidden):
                structures = [{"id": csid, "name": crow[0] or "Crossing"}]
    # A county inn walked into: the villages within an evening's walk are built
    # in the background so it has regulars tonight (db/inn_catchment).
    inn_regulars([poi_id], reason="walked into the inn")
    _record_visit_if_present(poi_id)
    return {"poi_id": poi_id, "structures": structures}


def _keep_door_for(fort_id, plan):
    """(G1, FW8) The keep-local door a town or estate castle chose
    (_town_keep_door, as _town_castle_view resolves it for the town scene),
    or None: the plan entrance's own. Read-only; None on any failure."""
    try:
        from db import generate_on_demand as god
        link = god.castle_link(_conn, fort_id)
        if not isinstance(link, dict) or not (link.get("feat") or {}).get("keep_door"):
            return None
        flay = god.load_cached_layout(fort_id)
        slot = next((b for b in (flay or {}).get("buildings") or [] if b.get("name") == "Keep"), None)
        if slot is None:
            return None
        return _town_keep_door(link["feat"], flay, ((plan or {}).get("site") or {}).get("shift"), slot, plan)
    except Exception as exc:
        print(f"[keep_dims] keep door of {fort_id} unread: {type(exc).__name__}: {exc}")
        return None


def _keep_lot_for(fort_id, plan, massing, style, windows=None, facade_windows=None, keep_door=None):
    """The fort's Keep lot as world_settlement serves it — the cached grounds
    layout's lot with this `style`, this (keep_dims) `massing`, derived
    blocks, outlines and all, these (plan-frame) `windows` and
    `facade_windows` (the fill, keep_dims.facade_windows), its index in
    the layout (the settlement builder keys each piece's shade on it) and its
    exterior door, by world_settlement's own door formula (walked out
    through this served massing, as there). None when the grounds are not
    cached or hold no Keep lot built from this plan (the gate compares the
    authored lists)."""
    from db.generate_on_demand import load_cached_layout
    from db.keep_dims import same_footprints

    layout = load_cached_layout(fort_id)
    if not isinstance(layout, dict):
        return None
    blds = layout.get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
    if idx is None:
        return None
    slot = blds[idx]
    if not slot.get("massing") or not same_footprints(slot["massing"], plan.get("massing")):
        return None
    lot = {**slot, "style": style, "massing": massing}
    if windows is not None:
        lot["windows"] = windows
    if facade_windows is not None:
        lot["facade_windows"] = facade_windows
    # MIRROR world_settlement's door loop for a lot that knows its entrance.
    door = None
    ent = slot.get("entrance")
    if keep_door is not None or (isinstance(ent, (list, tuple)) and len(ent) == 2):
        from db.castle_grounds import keep_exterior_door

        theta = math.radians(slot.get("angle", 0.0))
        if keep_door is not None:
            # (G1) the castle's chosen keep door (_keep_door_for), already on the shell
            ex, ey = float(keep_door[0]), float(keep_door[1])
        else:
            ex, ey = float(ent[0]), float(ent[1])
            out = keep_exterior_door((ex, ey), massing or slot.get("massing"))
            if out is not None:
                ex, ey = out
        door = [slot["x"] + ex * math.cos(theta) - ey * math.sin(theta),
                slot["z"] + ex * math.sin(theta) + ey * math.cos(theta)]
    return {"index": idx, "lot": lot, "door": door, "size": layout.get("size")}


def _plan_window_rows(building_id, plan, wins, rooms, angle, local_x, local_y, wealth=None, stored=None):
    """The plan's windows (castle_windows.compute_windows' list, `wins`) as
    the building payload's `windows` rows, transformed exactly as
    emit_interior transforms them, each blob {kind, lights, w, sill, head,
    glazing, transom} with its glazing resolved by the castle's `wealth` —
    for every room of the plan standing in this keep where that same
    transform puts it (its plan key's room, centroid within ROOM_FRAME_TOL),
    with the `stored` (Kuzu) rows of every other room beside them (FW4: an
    old world whose rooms drifted from its plan keeps those rooms' own
    windows) — or None, and the Kuzu rows stay, when no room matches (a keep
    emitted from another plan, or in another frame)."""
    from shapely import affinity
    from shapely.geometry import Point

    from db.castle_grammar.geometry import shape_of
    from db.castle_windows import window_rows

    ROOM_FRAME_TOL = 0.05
    by_key = {}
    for r in rooms or []:
        b = r.get("blob") if isinstance(r.get("blob"), dict) else _parse_json(r.get("blob"))
        k = (b or {}).get("plan_key") if isinstance(b, dict) else None
        if k:
            by_key[k] = r
    # (FW4) matched PER ROOM: a room standing where the plan puts it takes the
    # one list's windows; the rest of an old world's rooms keep their own
    matched = set()
    for pr in plan.get("rooms") or []:
        row = by_key.get(pr.get("key"))
        if row is None:
            continue
        c = shape_of(pr).centroid
        p = affinity.translate(affinity.rotate(Point(c.x, c.y), angle, origin=(0, 0), use_radians=False),
                               xoff=local_x, yoff=local_y)
        if (row.get("z_level") == pr.get("z")
                and math.hypot(float(row.get("local_x") or 0.0) - p.x, float(row.get("local_y") or 0.0) - p.y)
                <= ROOM_FRAME_TOL):
            matched.add(pr.get("key"))
    if not matched:
        print(f"[windows] {building_id}: no room stands where the plan puts it — the stored windows stay")
        return None
    if len(matched) < len(plan.get("rooms") or []) or len(matched) < len(rooms or []):
        print(f"[windows] {building_id}: {len(matched)} of {len(rooms or [])} rooms match the plan's "
              f"{len(plan.get('rooms') or [])} — the rest keep their stored windows")
    rows = window_rows([w for w in wins if w.get("room") in matched], angle, local_x, local_y, building_id, wealth)
    # ...and each stored window of a room the plan does not place (its storey's
    # nearest room within a wall's reach of it)
    # (G5) roofed rooms only (a court or a walk shares the wall its rooms'
    # windows open on), a tie to the matched room, and never a stored window
    # where a row of the one list already stands
    from db.keep_dims import OPEN_KINDS
    mine = {id(by_key[k]) for k in matched}
    rings = []
    for r in rooms or []:
        try:
            b = r.get("blob") if isinstance(r.get("blob"), dict) else _parse_json(r.get("blob"))
            b = b if isinstance(b, dict) else {}
            if b.get("room_role") in OPEN_KINDS or (b.get("style") or {}).get("kind") in OPEN_KINDS:
                continue
            ring = (r.get("polygon") or [None])[0]
            if ring and len(ring) >= 3:
                from shapely.geometry import Polygon
                rings.append((r.get("z_level"), Polygon(ring), id(r) in mine))
        except Exception:
            continue
    new = [(r["z_level"], float(r["local_x"]), float(r["local_y"])) for r in rows]
    for w in stored or []:
        wx, wy = float(w.get("local_x") or 0.0), float(w.get("local_y") or 0.0)
        cand = [(poly.exterior.distance(Point(wx, wy)), ok) for z, poly, ok in rings if z == w.get("z_level")]
        near = min(cand, default=None, key=lambda t: (round(t[0], 2), not t[1]))
        if near is not None and near[0] <= 1.0 and not near[1] \
                and not any(z == w.get("z_level") and math.hypot(x - wx, y - wy) < 0.5 for z, x, y in new):
            rows.append(w)
    return rows


def _building_lights(building_id):
    """light_state.building_lights for one building, or None when it cannot
    be read (the payload then carries no lights, as before)."""
    try:
        from db import light_state
        return light_state.building_lights(_conn, building_id)
    except Exception as exc:
        print(f"[building] lights skipped for {building_id}: {exc}")
        return None


@router.get("/api/world/building/{building_id}/lights")
def world_building_lights(building_id: str):
    """The building's lights now — re-read by an interior seen from afar as
    the clock moves (no room reads come to it)."""
    hidden = _hidden_ids()
    if _is_hidden_node(building_id, hidden):
        building_id = ""
    out = _building_lights(building_id)
    if out is None:
        raise HTTPException(status_code=404, detail="No lights for that building")
    return out


def _inn_county(inn_id):
    """{id, name} of the County a county inn (a Traveler's Inn POI) belongs to, or None.

    Its POI hangs off NO county by CONTAINS (the "ORPHANED INNS" note in world_county),
    so the county is found as world_county finds it: an old world's inn is named
    "{county} Inn"; a new world's (it stores its kind) stands inside its county's polygon."""
    row = next(iter(_rows("MATCH (i:LocationNode {id: $id}) RETURN i.name, i.x, i.y, i.blob",
                          {"id": inn_id})), None)
    if row is None:
        return None
    iname, ix, iy, iblob = row
    counties = list(_rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id, c.name, c.polygon ORDER BY c.id"))
    if _place_kind("Traveler's Inn", _parse_json(iblob)) is None:
        for cid, cname, _poly in counties:
            if cname and iname == f"{cname} Inn":
                return {"id": cid, "name": cname}
    if ix is not None and iy is not None:
        for cid, cname, poly in counties:
            if _point_in_rings(float(ix), float(iy), _polygon_rings(_parse_json(poly))):
                return {"id": cid, "name": cname}
    return None


def _ensure_crossing_scene(crossing_id: str, conn=None) -> str:
    """Mint an open-air riverbank/bridge wild scene for an untolled Crossing (no change to open_country.BIOMES)."""
    from db.generate_on_demand import _insert_nodes_edges
    db_c = conn if conn is not None else _conn
    def _qone(q, p=None):
        r = db_c.execute(q, p or {})
        return r.get_next() if r.has_next() else None
    row = _qone("MATCH (p:LocationNode {id: $id}) RETURN p.name, p.type, p.x, p.y, p.elevation, p.blob", {"id": crossing_id})
    if row is None or row[1] != "Crossing":
        raise LookupError(f"{crossing_id} is not a Crossing")
    cname, _t, px, py, elev, raw = row
    sid, rid = open_country.point_scene_id(crossing_id), open_country.scene_room_id(open_country.point_scene_id(crossing_id))
    c, h = open_country.CENTRE, open_country.HALF
    x, y, e = float(px or 0.0), float(py or 0.0), float(elev or 0.0)
    nodes, edges = [], []
    if _qone("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": sid}) is None:
        meta = open_country.scene_meta("Riverbank", crossing_id, _parse_json(raw) or {}, "Crossing")
        s_blob = {"wild_scene": True, "point_scene": True, "biome": "Riverbank", "kind": "Crossing",
                  "unpeopled": True, "scene": meta}
        nodes.append({"id": sid, "name": cname or "Crossing", "type": "Structure", "x": x, "y": y, "elevation": e,
                      "local_x": c, "local_y": c, "width": open_country.SCENE_SIZE, "height": open_country.SCENE_SIZE,
                      "z_level": 0, "polygon": "[]", "blob": s_blob})
        edges.append({"type": "CONTAINS", "from": crossing_id, "to": sid})
    if _qone("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"id": sid}) is None:
        lo, hi = c - h, c + h
        poly = json.dumps([[[lo, lo], [hi, lo], [hi, hi], [lo, hi], [lo, lo]]])
        r_blob = {"style": {"kind": "courtyard", "floor": "meadow", "wall": "stone", "wild": True, "biome": "Riverbank", "night": True},
                  "room_role": "wild", "privacy": 0}
        nodes.append({"id": rid, "name": cname or "Crossing", "type": "Room", "x": x, "y": y, "elevation": e,
                      "local_x": c, "local_y": c, "width": 0.0, "height": 0.0, "z_level": 0, "polygon": poly, "blob": r_blob})
        edges.append({"type": "CONTAINS", "from": sid, "to": rid})
        ap = json.dumps([[c, c]])
        edges += [{"type": "CONNECTS_TO", "from": crossing_id, "to": rid, "locked": False, "lock_dc": 0, "path": ap, "kind": "portal"},
                  {"type": "CONNECTS_TO", "from": rid, "to": crossing_id, "locked": False, "lock_dc": 0, "path": ap, "kind": "portal"}]
    if nodes or edges:
        db_c.execute("BEGIN TRANSACTION")
        try:
            _insert_nodes_edges(db_c, nodes, edges)
            db_c.execute("COMMIT")
        except Exception:
            try: db_c.execute("ROLLBACK")
            except Exception: pass
            raise
    return sid


def _crossing_place(crossing_id: str, hidden, conn=None) -> str:
    """Resolve a Crossing to its Toll House if tolled, else its open-air riverbank/bridge scene."""
    db_c = conn if conn is not None else _conn
    hid = hidden or ()
    res = db_c.execute(
        "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
        {"id": crossing_id},
    )
    while res.has_next():
        sid, sraw = res.get_next()
        if str(sid) not in hid and not (_parse_json(sraw) or {}).get("point_scene"):
            return str(sid)
    return _ensure_crossing_scene(crossing_id, conn=db_c)


def _wild_scene(building_id, blob, name):
    try:
        b = _parse_json(blob)
        sc = open_country.scene_payload(_conn, building_id, b, name)
        if sc is not None:
            return sc
        if isinstance(b, dict) and b.get("point_scene") and b.get("kind") == "Crossing":
            par = next(iter(_rows(
                "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) "
                "WHERE p.type = 'Crossing' RETURN p.id, p.blob ORDER BY p.id LIMIT 1",
                {"id": building_id},
            )), None)
            if par:
                meta = {**open_country.scene_meta("Riverbank", par[0], _parse_json(par[1]) or {}, "Crossing"),
                        **(b.get("scene") if isinstance(b.get("scene"), dict) else {})}
                return {"biome": "Riverbank", "kind": "Crossing", "water_bearing": meta.get("water_bearing"),
                        "water": meta.get("water") or "river", "woods": meta.get("woods"),
                        "relief": meta.get("relief"), "snow": open_country.snow_now(_conn, "Riverbank", par[0])}
        return None
    except Exception as exc:  # a scene is dressing: never let it block the door
        print(f"[world] no scene for {building_id}: {exc}")
        return None


def _sig_num(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    return [_sig_num(x) for x in v] if isinstance(v, list) else v


def _asset_blob_fields(blob_str):
    blob = _parse_json(blob_str)
    if not isinstance(blob, dict):
        return {"yaw": None, "rolled": None}
    yaw, r = blob.get("yaw"), blob.get("rolled")
    out = {"yaw": float(yaw) if yaw is not None else None, "rolled": bool(r) if r is not None else None}
    for k in ("scale", "tint"):
        if isinstance(blob.get(k), (int, float)):
            out[k] = float(blob[k])
    if blob.get("hang") is True:
        out["hang"] = True
    if isinstance(blob.get("arms"), str) and blob["arms"]:
        out["arms"] = blob["arms"]
    return out


def _building_fort_id(building_id: str, bdict=None):
    for r in _rows(
        "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
        "WHERE p.type IN ['Settlement', 'Village', 'Fortification'] "
        "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
        {"id": building_id},
    ):
        if r[1] == "Fortification":
            return r[0]
        try:
            from db import generate_on_demand as _god_f
            _lk = _god_f.castle_link(_conn, r[0])
            if _lk and _lk.get("fort_id"):
                return _lk["fort_id"]
        except Exception:
            pass
    try:
        from db import estate as _est_f
        for r in _rows(
            "MATCH (h:LocationNode {type: $t})-[:CONTAINS]->(b:LocationNode {id: $id}) "
            "RETURN h.blob ORDER BY h.id LIMIT 1",
            {"t": _est_f.HAMLET_TYPE, "id": building_id},
        ):
            if _fid := (_parse_json(r[0]) or {}).get("fort_id"):
                return _fid
    except Exception:
        pass
    return bdict["estate_of"] if isinstance(bdict, dict) and bdict.get("estate_mill") and bdict.get("estate_of") else None


def _compute_geo_sig(rooms, raw_windows, assets, doors, entrances, style, massing, besieged, massing_angle=0.0) -> str:
    payload = {
        "r": sorted(([r.get("id"), r.get("name"), r.get("z_level"), _sig_num(r.get("local_x")),
                      _sig_num(r.get("local_y")), _sig_num(r.get("polygon")),
                      (r.get("blob") or {}).get("room_role") if isinstance(r.get("blob"), dict) else None,
                      (r.get("blob") or {}).get("open_air") if isinstance(r.get("blob"), dict) else None]
                     for r in (rooms or ())), key=lambda x: str(x[0] or "")),
        "w": sorted(([w.get("id"), w.get("z_level"), _sig_num(w.get("local_x")),
                      _sig_num(w.get("local_y")), _sig_num(w.get("polygon"))]
                     for w in (raw_windows or ())), key=lambda x: str(x[0] or "")),
        "a": sorted(([a.get("id"), a.get("name"), a.get("room_id"), a.get("z_level"),
                      _sig_num(a.get("local_x")), _sig_num(a.get("local_y")), _sig_num(a.get("yaw")),
                      _sig_num(a.get("scale")), _sig_num(a.get("tint")), a.get("hang"), a.get("arms")]
                     for a in (assets or ())), key=lambda x: str(x[0] or "")),
        "d": sorted(([d.get("from"), d.get("to"), d.get("kind") or "normal", _sig_num(d.get("path"))]
                     for d in (doors or ())), key=lambda x: (str(x[0] or ""), str(x[1] or ""), str(x[2] or ""), str(x[3] or ""))),
        "e": sorted(([e.get("room"), e.get("kind") or "portal", _sig_num(e.get("path"))]
                     for e in (entrances or ())), key=lambda x: (str(x[0] or ""), str(x[1] or ""), str(x[2] or ""))),
        "s": style, "m": massing, "ma": _sig_num(massing_angle), "b": bool(besieged),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()[:16]


def _query_building_geo(building_id: str):
    def _kids(ltype):
        return [{"id": r[0], "name": r[1], "z_level": r[2], "local_x": r[3], "local_y": r[4],
                 "polygon": _parse_json(r[5]), "blob": _parse_json(r[6])}
                for r in _rows("MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = $t "
                               "RETURN r.id, r.name, r.z_level, r.local_x, r.local_y, r.polygon, r.blob",
                               {"id": building_id, "t": ltype})]

    assets = [{"id": r[0], "name": r[1], "room_id": r[2], "z_level": r[3], "local_x": r[4], "local_y": r[5],
               **_asset_blob_fields(r[6])}
              for r in _rows("MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(rm:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                             "WHERE rm.type = 'Room' AND a.type = 'AssetPoint' "
                             "RETURN a.id, a.name, rm.id, a.z_level, a.local_x, a.local_y, a.blob", {"id": building_id})]
    doors = [{"from": r[0], "to": r[1], "path": _parse_json(r[2]), "kind": r[3] or "normal"}
             for r in _rows("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode)<-[:CONTAINS]-(s2:LocationNode {id: $id}) "
                            "WHERE a.type = 'Room' AND b.type = 'Room' RETURN a.id, b.id, e.path, coalesce(e.kind, 'normal')",
                            {"id": building_id})]
    entrances = [{"room": r[0], "path": _parse_json(r[1]), "kind": r[2] or "portal"}
                 for r in _rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}), "
                                "(p)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s) "
                                "WHERE NOT p.type IN $interior AND r.type = 'Room' RETURN r.id, e.path, coalesce(e.kind, 'portal')",
                                {"id": building_id, "interior": INTERIOR_TYPES})]
    return _kids("Room"), _kids("Window"), assets, doors, entrances


@router.get("/api/world/building/{building_id}/stamp")
def world_building_stamp(building_id: str):
    """Lightweight keep-retention stamp: deterministic geo_sig + date + besieged + present."""
    if _is_hidden_node(building_id, _hidden_ids()):
        raise HTTPException(status_code=404, detail=f"Building {building_id} not found")
    res = _conn.execute("MATCH (b:LocationNode {id: $id}) RETURN b.type, b.blob", {"id": building_id})
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"Building {building_id} not found")
    btype, blob = res.get_next()
    if btype != "Structure":
        raise HTTPException(status_code=400, detail=f"{building_id} is a {btype}, not a Structure")
    _bdict = _parse_json(blob) or {}
    import kuzu_stmt_cache as _ksc_st
    _sc_st = _conn.__dict__.get("_sov_stmt_cache") if _conn is not None else None
    _hit = (_BLDG_GEO_CACHE.get((id(_conn), building_id, _ksc_st.loc_blob_gen()))
            if (_ksc_st._installed[0] and not (_sc_st and _sc_st.tx is not None)) else None)
    rooms, raw_windows, assets, doors, entrances = (
        (_hit["rooms"], _hit["windows"], _hit["assets"], _hit["doors"], _hit["entrances"])
        if _hit else _query_building_geo(building_id)
    )
    fort_id = _building_fort_id(building_id, _bdict)
    besieged = bool(_fort_besieged(fort_id)) if fort_id else False
    style, massing, massing_angle = None, None, 0.0
    if fort_id and isinstance(_bdict, dict) and _bdict.get("castle_plan_version") is not None:
        try:
            from db.castle_plan import load_cached_plan
            _plan = load_cached_plan(fort_id)
            if _plan and _plan.get("massing"):
                from db import keep_dims as _kd
                massing_angle = float(_bdict.get("angle", 0.0) or 0.0)
                try:
                    from db.castle_style import castle_style
                    style = castle_style(_conn, fort_id, _plan)
                except Exception as exc:
                    print(f"[castle_style] stamp skipped for {building_id}: {exc}")
                massing = _kd.serve_keep(_plan, None, style, _keep_door_for(fort_id, _plan))["massing"]
        except Exception as exc:
            print(f"[keep_dims] stamp skipped for {building_id}: {exc}")
            massing = None
    _drow = next(iter(_rows("MATCH (g:GameState) RETURN g.current_date")), None)
    return {
        "building_id": building_id,
        "geo_sig": _compute_geo_sig(rooms, raw_windows, assets, doors, entrances, style, massing, besieged, massing_angle),
        "date": str(_drow[0]) if (_drow and _drow[0] is not None) else "",
        "besieged": besieged,
        "present": bool(_player_present_in(building_id)),
    }


@router.get("/api/world/building/{building_id}")
def world_building(building_id: str):
    """Tier-4 payload: a structure's rooms, windows, props, doors, entrances."""
    hidden = _hidden_ids()
    if _is_hidden_node(building_id, hidden):
        raise HTTPException(status_code=404, detail=f"Building {building_id} not found")
    res = _conn.execute(
        """
        MATCH (b:LocationNode {id: $id})
        RETURN b.name, b.type, b.local_x, b.local_y, b.width, b.height, b.blob
        """,
        {"id": building_id},
    )
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"Building {building_id} not found")
    name, btype, local_x, local_y, width, height, blob = res.get_next()
    req_id = None
    if btype in open_country.BIOMES or btype == "Crossing":
        # A wilderness POINT is not a Structure; it is entered as its PLACE: the built
        # landmark that hosts it (the look spike, S1), else its ONE scene Structure
        # (open_country.place_of_point), made on first need. A Crossing enters its Toll
        # House when tolled, else its open-air riverbank/bridge scene.
        req_id = building_id
        with _generation_lock:
            building_id = _crossing_place(building_id, hidden) if btype == "Crossing" else open_country.place_of_point(_conn, building_id)
        if _is_hidden_node(building_id, hidden):
            raise HTTPException(status_code=404, detail=f"Building {req_id} not found")
        res = _conn.execute(
            """
            MATCH (b:LocationNode {id: $id})
            RETURN b.name, b.type, b.local_x, b.local_y, b.width, b.height, b.blob
            """,
            {"id": building_id},
        )
        name, btype, local_x, local_y, width, height, blob = res.get_next()
    if btype != "Structure":
        raise HTTPException(status_code=400, detail=f"{building_id} is a {btype}, not a Structure")
    # A house on a FALLEN or BURNT plot (v2, db/town_growth marks the Structure's blob) is a ruin: its rooms
    # are not served, as its door is not drawn (town_layout.NO_DOOR_STATES)
    try:
        if '"plot_state"' in (blob or ""):
            _ps = json.loads(blob).get("plot_state")
            if _ps in ("fallen", "burnt", "building", "abandoned"):
                raise HTTPException(status_code=410, detail=f"{building_id} stands in ruins" if _ps in ("fallen", "burnt") else f"{building_id} is not open to enter")
    except HTTPException:
        raise
    except Exception:
        pass
    # A BUILT wilderness landmark hosts its place (the look spike, S1): its interior
    # and the open ground before its door, made on first entry. The generation lock
    # is taken ONLY when there is a host to make (a settled castle never queues here).
    _wild_unbuilt = False
    try:
        if open_country.needs_host(_conn, building_id):
            with _generation_lock:
                open_country.ensure_landmark_host(_conn, building_id)
            blob = next(iter(_rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob",
                                   {"id": building_id})), (blob,))[0]
            _wild_unbuilt = bool(open_country.needs_host(_conn, building_id))
    except Exception as exc:  # the host is the look; the rooms still serve without it
        _wild_unbuilt = True
        print(f"[world] no wild host for {building_id}: {exc}")
    # A MILL whose stamp write was lost at the mint (rooms by the new planner, no `landmark_plan` / `machine` on its
    # blob), or a P1 landmark whose rooms say `plan_version` 2 and whose `landmark_plan` stamp is gone, is repaired
    # here, once: the cheap read answers False for everything else (a legacy v1 landmark included), and the lock is
    # taken only when there is something to write.
    try:
        from db import landmark_plans as _lp_stamp
        if _lp_stamp.landmark_stamp_wanted(_conn, building_id):
            with _generation_lock:
                if _lp_stamp.repair_landmark_stamp(_conn, building_id):
                    blob = next(iter(_rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob",
                                           {"id": building_id})), (blob,))[0]
    except Exception as exc:
        print(f"[world] mill stamp repair skipped for {building_id}: {exc}")

    parent = None
    _parent_type = None
    for r in _rows(
        """
        MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id})
        WHERE p.type IN ['Settlement', 'Village', 'Fortification']
        RETURN p.id, p.name, p.type ORDER BY p.id
        """,
        {"id": building_id},
    ):
        parent = {"id": r[0], "name": r[1]}
        _parent_type = r[2]
    if parent is not None:
        # (PLAN_CT2 T4b) a keep or a bailey building of a castle the TOWN draws: stepping out lands in the town, at
        # the door's own place in the town's metres (the keep's `stand`, a lot's door), not in a castle scene
        try:
            from db import generate_on_demand as _god_par
            _lk = _god_par.castle_link(_conn, parent["id"])
            if _lk is not None and _lk["fort_id"] == parent["id"]:
                _tn = next(iter(_rows("MATCH (t:LocationNode {id: $id}) RETURN t.name", {"id": _lk["town_id"]})), [""])[0]
                parent = {"id": _lk["town_id"], "name": _tn, "fort_id": _lk["fort_id"],
                          "door": _god_par.castle_door_of(_conn, _lk, building_id)}
        except Exception as exc:
            print(f"[world] the town's castle parent skipped for {building_id}: {exc}")
    if parent is None:
        # (estates-scene2 review B2) a hamlet's cottage: out onto its ESTATE (the fort's scene) at the cottage's door
        try:
            from db import estate as _est_wb
            for r in _rows("MATCH (h:LocationNode {type: $t})-[:CONTAINS]->(b:LocationNode {id: $id}) RETURN h.id, h.blob",
                           {"t": _est_wb.HAMLET_TYPE, "id": building_id}):
                _hid, _fid = r[0], (_parse_json(r[1]) or {}).get("fort_id")
                if _fid and _fort_besieged(_fid):
                    _ref = open_country.parent_ref(_conn, _hid)
                    parent = {**_ref, "type": "County"} if _ref else None; break
                _lot = next((q for q in ((_est_wb.load_layout(_fid) or {}).get("hamlet") or {}).get("lots") or []
                             if q.get("structure_id") == building_id), None) if _fid else None
                if _fid:
                    _fn = next(iter(_rows("MATCH (f:LocationNode {id: $id}) RETURN f.name", {"id": _fid})), [""])[0]
                    parent = {"id": _fid, "name": _fn, "fort_id": _fid, **({"door": {"sill": _lot["door"]}} if _lot and _lot.get("door") else {})}
        except Exception as exc:
            print(f"[world] the hamlet's way out skipped for {building_id}: {exc}")
    if parent is None:
        # (estates-int5) an ESTATE's mill (poi_generator._raise_estate_mill: the county Watermill its estate's scene
        # draws): out onto the estate at the mill's door, as a hamlet cottage's; in a siege its point, as a wild mill's
        try:
            _mb = _parse_json(blob)
            _mf = _mb.get("estate_of") if isinstance(_mb, dict) and _mb.get("estate_mill") else None
            _fr = next(iter(_rows("MATCH (f:LocationNode {id: $id}) RETURN f.name, f.blob", {"id": _mf})), None) if _mf else None
            if _fr is not None and not _fort_besieged(_mf):
                from db import estate as _est_mill
                _d = _est_mill.mill_door(_est_mill.load_layout(_mf), ((_parse_json(_fr[1]) or {}).get("setting") or {}).get("estate_mill"))
                parent = {"id": _mf, "name": _fr[0], "fort_id": _mf, **({"door": _d} if _d else {})}
            elif _fr is not None:
                # (estates-flip) besieged: out to its point on the county map, as a besieged hamlet cottage's (never
                # the bare point scene: the point's own scene is the estate's, behind the siege)
                _wp = open_country.wild_parent(_conn, building_id)
                parent = {**_wp, "type": "County"} if _wp else None
        except Exception as exc:
            print(f"[world] the estate mill's way out skipped for {building_id}: {exc}")
    if parent is None:
        # LEAVING a place that is no part of a town (Open Country phase 1, R1.5): the
        # payload names what you step OUT to, with its `type` and the County above it
        # ({id, name, type, county}), so the client can tell it from a town and ascend
        # to the county map. A town's parent (above) keeps its {id, name} exactly.
        #   a point's scene   -> the POINT      a wilderness landmark -> its point
        #   a county inn      -> what it stands under (its Traveler's Inn POI, else the County)
        # Anything else (a toll house, a mine, the camp, the war field) keeps None.
        try:
            parent = open_country.wild_parent(_conn, building_id)
            if parent is not None and parent.get("id") in hidden:
                parent = None
            if parent is None and (_parse_json(blob) or {}).get("point_scene"):
                _xrow = next(iter(_rows(
                    "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
                    "WHERE p.type = 'Crossing' RETURN p.id ORDER BY p.id LIMIT 1",
                    {"id": building_id},
                )), None)
                if _xrow and _xrow[0] not in hidden:
                    parent = open_country.parent_ref(_conn, _xrow[0])
            if parent is None:
                from db import venue_life
                _inn = venue_life.world_venues(_conn)["by_sid"].get(building_id)
                if _inn and _inn.get("county_inn") and _inn.get("parent"):
                    parent = open_country.parent_ref(_conn, _inn["parent"])
                    if parent is not None and parent.get("county") is None:
                        parent["county"] = _inn_county(_inn["parent"])   # an inn's POI sits under no county
        except Exception as exc:  # a way out is dressing: never let it block the door
            print(f"[world] no way out named for {building_id}: {exc}")
            parent = None

    def children_of_type(loc_type):
        return [
            {
                "id": r[0],
                "name": r[1],
                "z_level": r[2],
                "local_x": r[3],
                "local_y": r[4],
                "polygon": _parse_json(r[5]),
                "blob": _parse_json(r[6]),
            }
            for r in _rows(
                """
                MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)
                WHERE r.type = $ltype
                RETURN r.id, r.name, r.z_level, r.local_x, r.local_y, r.polygon, r.blob
                """,
                {"id": building_id, "ltype": loc_type},
            )
        ]

    import kuzu_stmt_cache as _ksc_wb
    _sc_wb = _conn.__dict__.get("_sov_stmt_cache") if _conn is not None else None
    _geo_cache_ok = bool(_ksc_wb._installed[0] and not (_sc_wb and _sc_wb.tx is not None)
                         and not _wild_unbuilt)
    _geo_gen0 = _ksc_wb.loc_blob_gen() if _geo_cache_ok else -1
    _geo_hit = _BLDG_GEO_CACHE.get((id(_conn), building_id, _geo_gen0)) if _geo_cache_ok else None
    rooms = [dict(r) for r in _geo_hit["rooms"]] if _geo_hit else children_of_type("Room")
    if not rooms:
        # Some world-gen wilderness structures shipped without interiors —
        # generate one the first time anyone steps inside.
        from db.generate_on_demand import ensure_structure_interior

        with _generation_lock:
            if ensure_structure_interior(_conn, building_id):
                rooms = children_of_type("Room")
                # a landmark that became a wild scene was stamped (open_country): serve it so
                blob = next(iter(_rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob",
                                       {"id": building_id})), (blob,))[0]

    # Plan-built castles sleep their whole household by design: assign the
    # plan's owner->room beds and re-home the fort household. Everything
    # else keeps the bedroll top-up when a household outgrew its furniture.
    from db.castle_household_assign import assign_castle_rooms
    from db.generate_on_demand import ensure_enough_beds
    from db.sleep_assign import ensure_sleep_assignments

    # A SETTLED BUILDING DOES NOT QUEUE BEHIND ANOTHER KEEP'S GENERATION
    # (2026-09-28). The heal passes below run on every call and take the one
    # generation lock, so the player's own, long-built castle waited 78-140s
    # while the intro spotlight staffed a keep across the realm. When the lock
    # is FREE nothing changes. When it is busy and this building has nothing
    # to heal — no soul still anchored on its fort node (the re-home and the
    # lord's seating) and every resident bedded (settled_only writes nothing)
    # — the payload is served without waiting; the plan-owner bed check and
    # the bedroll top-up simply run on the next call. Anything unsettled waits
    # for the lock exactly as before.
    _settled_sleepers = None
    if not _generation_lock.acquire(blocking=False):
        if rooms:
            try:
                _anchored = sum(r[0] for r in _rows(
                    "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
                    "WHERE p.type = 'Fortification' "
                    "MATCH (c:Character)-[:LOCATED_IN]->(p) RETURN count(c)",
                    {"id": building_id}))
                if not _anchored:
                    _settled_sleepers = ensure_sleep_assignments(
                        _conn, building_id, settled_only=True)
            except Exception as exc:
                print(f"[world] settled check failed for {building_id}: {exc}")
                _settled_sleepers = None
        if _settled_sleepers is None:
            _generation_lock.acquire()
        else:
            print(f"[world] {building_id}: generation busy elsewhere — "
                  f"served settled, heal passes deferred")
    if _settled_sleepers is None:
        try:
            try:
                is_castle = assign_castle_rooms(_conn, building_id)
            except Exception as exc:
                print(f"[world] castle room assignment failed for {building_id}: {exc}")
                is_castle = False
            if not is_castle:
                try:
                    ensure_enough_beds(_conn, building_id)
                except Exception as exc:  # never let a bedroll block the door
                    print(f"[world] ensure_enough_beds failed for {building_id}: {exc}")
        finally:
            _generation_lock.release()

    if _geo_cache_ok and _ksc_wb.loc_blob_gen() != _geo_gen0:
        _geo_hit = None
        rooms = children_of_type("Room")
    _geo_gen_read = _ksc_wb.loc_blob_gen() if (_geo_cache_ok and not _geo_hit) else -1
    windows = [dict(w) for w in _geo_hit["windows"]] if _geo_hit else children_of_type("Window")

    # Asset points hang off ROOMS, not the structure — two hops down.
    assets = [dict(a) for a in _geo_hit["assets"]] if _geo_hit else [
        {
            "id": r[0],
            "name": r[1],
            "room_id": r[2],
            "z_level": r[3],
            "local_x": r[4],
            "local_y": r[5],
            # A wild scene's nature props vary in size and shade (open_country:
            # `scale` 0.6-1.6, `tint` -1..1); the key is absent for every prop that has none.
            **_asset_blob_fields(r[6]),
        }
        for r in _rows(
            """
            MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(rm:LocationNode)-[:CONTAINS]->(a:LocationNode)
            WHERE rm.type = 'Room' AND a.type = 'AssetPoint'
            RETURN a.id, a.name, rm.id, a.z_level, a.local_x, a.local_y, a.blob
            """,
            {"id": building_id},
        )
    ]

    # Every resident gets a bedroom (idempotent; creates SLEEPS_AT edges).
    if _settled_sleepers is not None:
        sleepers = _settled_sleepers   # read above: every resident already bedded
    else:
        with _generation_lock:
            sleepers = ensure_sleep_assignments(_conn, building_id)

    doors = [dict(d) for d in _geo_hit["doors"]] if _geo_hit else [
        {
            "from": r[0],
            "to": r[1],
            "locked": r[2],
            "lock_dc": r[3],
            "path": _parse_json(r[4]),
            "kind": r[5] or "normal",
        }
        for r in _rows(
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode)<-[:CONTAINS]-(s2:LocationNode {id: $id})
            WHERE a.type = 'Room' AND b.type = 'Room'
            RETURN a.id, b.id, e.locked, e.lock_dc, e.path, coalesce(e.kind, 'normal')
            """,
            {"id": building_id},
        )
    ]

    entrances = [dict(e) for e in _geo_hit["entrances"]] if _geo_hit else [
        {
            "room": r[0],
            "locked": r[1],
            "lock_dc": r[2],
            "path": _parse_json(r[3]),
            "kind": r[4] or "portal",
        }
        for r in _rows(
            """
            MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}),
                  (p)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s)
            WHERE NOT p.type IN $interior AND r.type = 'Room'
            RETURN r.id, e.locked, e.lock_dc, e.path, coalesce(e.kind, 'portal')
            """,
            {"id": building_id, "interior": INTERIOR_TYPES},
        )
    ]
    _geo_raw = None if _geo_hit else (
        [dict(r) for r in rooms], [dict(w) for w in windows],
        [dict(a) for a in assets], [dict(d) for d in doors], [dict(e) for e in entrances],
    )
    try:
        from db import sneak_state as _ss_wb
        _sn_map = _ss_wb.sneaking_now(_conn, None)
    except Exception:
        _sn_map = None

    def fetch_occupants():
        met = _met_set()
        pid = _player_id()
        try:
            from db import name_knowledge as _nk_occ
            named = _nk_occ.named_set(_conn, pid)
        except Exception:
            named = None
        _trow = next(iter(_rows("MATCH (g:GameState) RETURN g.current_date")), None)
        _today = _trow[0] if _trow else None

        def _age_occ(dob):
            if not dob or not _today:
                return 30
            return _today.year - dob.year - ((_today.month, _today.day) < (dob.month, dob.day))

        # A mis-anchored world once put the whole census in one keep; a
        # bounded roster degrades that to a warning instead of 40k of JSON.
        _OCC_CAP = 150
        _crow = next(iter(_rows(
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $id}) "
            "RETURN count(c)", {"id": building_id})), None)
        if _crow and _crow[0] > _OCC_CAP:
            print(f"[home-doctor] structure {building_id} holds {_crow[0]} "
                  f"souls — roster capped at {_OCC_CAP}")

        out = []
        # list(): _rows is a GENERATOR — the tier batch below would drain it
        # and leave the roster empty.
        _occ_rows = list(_rows(
            """
            MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $id})
            RETURN c.id, c.name, coalesce(c.is_placeholder, false),
                   coalesce(c.is_noble, false), c.roles,
                   c.dob, c.gender, c.physical_traits, coalesce(c.physique, '')
            ORDER BY c.id LIMIT $cap
            """,
            {"id": building_id, "cap": _OCC_CAP},
        ))
        _seen_occ = {r[0] for r in _occ_rows}
        try:
            from db import workplace as _wp_occ
        except ImportError:
            _wp_occ = None
        if _wp_occ is not None and len(_occ_rows) < _OCC_CAP:
            _wp_ids = [w["id"] for w in (_wp_occ.workers_at(_conn, building_id) or [])
                       if w.get("id") and w["id"] not in _seen_occ]
            if _wp_ids:
                for _wr in _rows(
                    """
                    MATCH (c:Character) WHERE c.id IN $ids
                    RETURN c.id, c.name, coalesce(c.is_placeholder, false),
                           coalesce(c.is_noble, false), c.roles,
                           c.dob, c.gender, c.physical_traits, coalesce(c.physique, '')
                    ORDER BY c.id LIMIT $cap
                    """,
                    {"ids": _wp_ids, "cap": _OCC_CAP - len(_occ_rows)},
                ):
                    _occ_rows.append(_wr)
                    _seen_occ.add(_wr[0])
        # Who RULES comes from HOLDS_TITLE, one batch for the roster.
        try:
            from db import lieges as _lg_occ
            _occ_tiers = _lg_occ.top_tiers_of(_conn, [x[0] for x in _occ_rows])
        except Exception as _e_ot:
            print(f"[station] occupants top-tier batch failed: {_e_ot}")
            _occ_tiers = {}
        for r in _occ_rows:
            cid, name, is_ph, is_noble, roles, dob, gender, ptraits, phys = r
            if _sneak_hidden(pid, cid, sneaks=_sn_map):
                continue  # an unseen sneaker is in no household list
            is_player = "Player" in (roles or [])
            # met = acquaintance (HAS_MET); named = abstract name knowledge.
            # A face belongs only to the met; a NAME attaches to a person
            # only once you can tell WHICH hooded soul carries it — met AND
            # named. Knowing of Duke Aldric is not recognizing him.
            metf = is_player or cid in met
            namedf = (is_player
                      or ((cid in named) if named is not None
                          else (metf or bool(is_noble))))
            from db.name_knowledge import perceived_npc as _pnpc_occ
            out.append({
                "id": cid,
                "met": metf,
                "named": namedf,
                "name": _pnpc_occ(_conn, pid, cid, name, roles=roles,
                                  known=(metf and namedf))["name"],
                "is_placeholder": is_ph,
                "station": _outfit_store.station_kind(bool(is_noble), roles,
                                                       _occ_tiers.get(cid)),
                # Every soul is a body (bug inbox 10-20): the unmet carry a
                # figure too, or the client draws them adult-sized.
                "figure": physique_mod.figure_of(
                    physique_mod.get_physique(phys), gender, _age_occ(dob),
                    list(ptraits or [])),
                # priority 2, not 1: this lists a whole BUILDING. At 1 the keep's 33 souls
                # queued level with the room the player stands in, and after 7 minutes a
                # met soul in front of him was still a ghost (smoke, 11-14). The room
                # payload raises its own people to 1; the player himself is 0.
                "body": body_bake.body_for(_conn, cid, 0 if is_player else 2) if metf else None,
            })
        return out

    _bdict = _parse_json(blob) or {}
    try:
        _on_present_wild_entry(building_id, _bdict, name, parent, req_id)
    except Exception as exc:
        print(f"[world] present wild entry skipped for {building_id}: {exc}")
    occupants = fetch_occupants()
    if (not occupants and not _bdict.get("camp") and not _bdict.get("ever_staffed")
            and not _bdict.get("keeper_vacant") and not _bdict.get("witch_hut_vacant")
            and not open_country.is_unpeopled(_bdict, name)):
        # World-gen shipped many wilderness structures empty — fix on entry.
        # (The travelling party's camp is deliberately unpeopled, and so is a ruin, a
        # battlefield, a mound, a wreck, a peak, a cave, a hideout, a cove, a witch's hut
        # and every wild point's scene: open_country's table says which; they are
        # empty, never given a "Keeper" dressed as an officer.)
        from db.generate_on_demand import backfill_structure_occupants

        with _generation_lock:
            backfill_structure_occupants(_conn, building_id)
        from db.sleep_assign import ensure_sleep_assignments

        with _generation_lock:
            sleepers = ensure_sleep_assignments(_conn, building_id)
        occupants = fetch_occupants()

    # A hidden sneaker sleeps in no publicly-listed bed either.
    try:
        _pid_b = _player_id()
        sleepers = {room: [c for c in cids if not _sneak_hidden(_pid_b, c, sneaks=_sn_map)]
                    for room, cids in (sleepers or {}).items()}
    except Exception:
        pass

    # THE KEEP'S EXTERIOR: its massing at the heights both tiers draw
    # (db/keep_dims.py), its look (db/castle_style.py — the one resolver the
    # settlement tier's Keep lot carries too) and its exterior door, for the
    # interior tier's shell. Only a keep BUILT FROM the fort's plan carries
    # them (emit_interior's `castle_plan_version`): every other structure in
    # a castle's grounds — a stable, a chapel — used to be handed the keep's
    # massing too, and drew the keep's roofs over itself.
    _raw_windows = windows
    massing = None
    massing_angle = 0.0
    style = None
    keep_dims = None
    keep_lot = None
    try:
        _blob = _parse_json(blob) or {}
        if parent is not None and isinstance(_blob, dict) and _blob.get("castle_plan_version") is not None:
            from db.castle_plan import load_cached_plan
            # (G1) a town castle's parent is the TOWN (T4b above): its fort holds the plan
            _fid = parent.get("fort_id") or parent["id"]
            _plan = load_cached_plan(_fid)
            if _plan and _plan.get("massing"):
                from db import keep_dims as _kd
                massing_angle = float(_blob.get("angle", 0.0) or 0.0)
                try:
                    from db.castle_style import castle_style
                    style = castle_style(_conn, _fid, _plan)
                except Exception as exc:
                    print(f"[castle_style] no style for keep {building_id}: {exc}")
                _kdoor = _keep_door_for(_fid, _plan)
                served = _kd.serve_keep(_plan, None, style, _kdoor)    # (Phase W, RW1: the style first)
                keep_dims = served["dims"]
                massing = served["massing"]
                from db.castle_windows import served_glazing
                keep_lot = _keep_lot_for(_fid, _plan, massing, style,
                                         served_glazing(served["windows"], style), [], keep_door=_kdoor)
                # THE WINDOWS, ONE LIST (db/castle_windows.py): the storey
                # views cut the plan's window list, the very list the roof
                # view and the settlement tier draw, in place of the Window
                # rows emit_interior once wrote (display-only; only the
                # storey views and render/windowLight.ts read them) — so a
                # world built before the list existed shows the same windows
                # in every view. Only when this keep's rooms stand where the
                # plan puts them in this frame; else the rows stay.
                # (Phase W, RW3) the one list's non-blind windows, by `id`, at their fitted width
                rows = _plan_window_rows(building_id, _plan, served["plan_rows"], rooms,
                                         massing_angle, float(local_x or 0.0), float(local_y or 0.0),
                                         (style or {}).get("wealth"), windows)
                if rows is not None:
                    windows = rows
                    # (FW4) the storey views pair by `id` only where a room took the list's
                    if keep_lot is not None:
                        keep_lot["lot"]["window_list"] = 1
    except Exception as exc:
        print(f"[keep_dims] no exterior for {building_id}: {exc}")
        massing = None

    # THE WILD HOST'S LAND (the look spike, S3, db/wild_map.py): a structure with an
    # open-air WILD room (a landmark host, a point's scene, an outdoor landmark) serves
    # its heightmap's address and its layout -- the land, the roads, the water, the
    # trees, the building's exterior (`wild_layout.landmark`, S7). Built and cached on
    # first entry; a cache hit takes no lock. The wild room is served FIRST (Room 0).
    terrain = None
    wild_layout = None
    if any((r.get("blob") or {}).get("room_role") == "wild" for r in rooms) and not (isinstance(parent, dict) and parent.get("type") == "Crossing"):
        try:
            from db import wild_map
            got = wild_map.cached_map(building_id)
            if got is None:
                with _generation_lock:
                    got = wild_map.ensure_map(_conn, building_id)
            terrain, wild_layout = got["terrain"], got["wild_layout"]
            if isinstance(wild_layout, dict):
                _wws = _wild_work_state(building_id, blob, name)
                if _wws:
                    wild_layout = {**wild_layout, "work_state": _wws}
        except Exception as exc:  # the land is the look: never let it block the door
            print(f"[world] no wild map for {building_id}: {exc}")
        rooms.sort(key=lambda r: 0 if (r.get("blob") or {}).get("room_role") == "wild" else 1)
    scene = _wild_scene(building_id, blob, name)
    if scene and wild_layout and wild_layout.get("water_bearing") is not None:
        # the land's own water side (an old world's sea is where its raster or its roads say)
        scene["water_bearing"] = wild_layout["water_bearing"]

    _stamp_fort_id = _building_fort_id(building_id, _bdict)
    _b_besieged = bool(_fort_besieged(_stamp_fort_id)) if _stamp_fort_id else False
    _geo_sig = _compute_geo_sig(
        rooms, _raw_windows, assets, doors, entrances,
        style, massing, _b_besieged, massing_angle=massing_angle,
    )
    out = {
        "geo_sig": _geo_sig,
        # Every room's light level and every fitting's burning state, now
        # (light_state.building_lights): what the interior shows before its
        # first room read, and all a building seen from afar ever has.
        "lights": _building_lights(building_id),
        "building": {
            "id": building_id,
            "name": name,
            "local_x": local_x,
            "local_y": local_y,
            "width": width,
            "height": height,
            "blob": _parse_json(blob),
            # The castle's exterior blocks in the plan frame, for the client's
            # roof view. The rooms were emitted from that same frame by
            # emit_interior: rotate by massing_angle degrees about the origin,
            # then translate by (local_x, local_y). `h` is keep_dims' height;
            # the derived blocks follow the authored ones, one per keep_dims
            # block past them (keep_dims.blocks[i] describes massing[i]).
            "massing": massing,
            "massing_angle": massing_angle,
            # The Keep lot's own `style` (castle_style), and keep_dims' per-
            # block account (which grew, the storey on top, what it needed).
            "style": style,
            "keep_dims": keep_dims,
            # The Keep lot EXACTLY as the settlement payload serves it (its
            # index in the grounds layout, the lot with this style and this
            # massing, and its `doors` entry), so the interior's roof view is
            # built by the settlement tier's own builder from the same input.
            "keep_lot": keep_lot,
        },
        "parent": parent,
        # Where the ground is wild (open_country): the biome, the landmark kind, the side
        # the water is on, the woods and the relief. None for everything that is not a
        # wild scene or a wilderness landmark: the camp, the war field, an inn, a town.
        "scene": scene,
        "terrain": terrain,
        "wild_layout": wild_layout,
        "rooms": rooms,
        "windows": windows,
        "asset_points": assets,
        "doors": doors,
        "entrances": entrances,
        "occupants": occupants,
        "sleepers": sleepers,
    }
    try:
        from db import castle_style as _cs_wb
        _fid_arms = (parent.get("fort_id") if isinstance(parent, dict) else None) or (
            parent["id"] if isinstance(parent, dict) and _parent_type == "Fortification" else None
        )
        if style is not None or _fid_arms:
            _ka = ((style or {}).get("banner") or {}).get("arms") or (
                _cs_wb.fort_arms(_conn, _fid_arms) if _fid_arms else None
            )
            if _ka:
                out["keep_arms"] = _ka
        elif isinstance(parent, dict) and _parent_type in ("Settlement", "Village"):
            _pc_id = _cs_wb._parent(_conn, parent["id"], "County")
            _ta = _cs_wb.arms_for_county(_conn, _pc_id, prefer_holder=False) if _pc_id else None
            if _ta:
                out["town_arms"] = _ta
        elif building_id == "loc_travel_camp":
            _pid_camp = _player_id()
            if _pid_camp:
                from db import heraldry_store as _hs_camp
                _ca = (_hs_camp.arms_of_characters(_conn, [_pid_camp]).get(_pid_camp) or {}).get("arms")
                if _ca:
                    out["keep_arms"] = _ca
    except Exception as exc:
        print(f"[heraldry] building arms skipped for {building_id}: {exc}")
    try:
        from db import weather
        # the camp, the column and the ship's deck sit on no map node: the lord's own sky (F9)
        if building_id in ("loc_travel_camp", "loc_travel_column", "loc_travel_deck"):
            _w = weather.viewer_weather(_conn, _player_id())
        else:
            _w = weather.weather_at(_conn, node_id=building_id)
        if _w is not None:
            out["weather"] = _w
    except Exception as exc:
        print(f"[weather] building skipped: {exc}")
    try:
        # THE MILL'S MACHINE (the machine slice, CONTRACT v2): a mill minted by the new planner carries `machine`
        # (its gear train, written once at the mint) and `landmark_plan` on its blob; the payload serves the
        # machine with the drive of NOW (db/mill_drive.py), so the client can turn it. The Structure's blob is
        # re-read here: the local copy above predates a mint made during this very request. Nothing here may
        # break the payload.
        _mb = next(iter(_rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": building_id})), (None,))[0]
        _mblob = _parse_json(_mb)
        if isinstance(_mblob, dict) and _mblob.get("machine") and _mblob.get("landmark_plan"):
            from db import mill_drive
            out["machine"] = {**_mblob["machine"], "kind": str(_mblob["machine"].get("kind") or "").lower(),
                              **mill_drive.drive(_conn, building_id, weather=out.get("weather"))}
            out["building"]["blob"] = _mblob
    except Exception as exc:
        print(f"[mill] machine skipped: {exc}")
    try:
        # THE ROOFS SEEN FROM INSIDE (POI interiors P1, CONTRACT section 2): a landmark minted by the v2 planner (it
        # carries the `landmark_plan` stamp) serves one roof per enclosed top-storey room, derived from the exterior
        # block that draws the roof outside; an absent field is today's behaviour exactly (a legacy v1 landmark, a mill,
        # a town building). The rings are in the Room polygons' own frame.
        if _geo_hit is not None and _ksc_wb.loc_blob_gen() == _geo_gen0:
            _roofs = [dict(x) for x in _geo_hit["roofs"]]
        else:
            from db import landmark_plans as _lp_roof
            _roofs = _lp_roof.landmark_roofs_for(_conn, building_id)
            if (_geo_raw is not None and _geo_cache_ok and rooms
                    and not (_sc_wb and _sc_wb.tx is not None)
                    and _ksc_wb.loc_blob_gen() == _geo_gen_read):
                if len(_BLDG_GEO_CACHE) >= 64:
                    _BLDG_GEO_CACHE.clear()
                _BLDG_GEO_CACHE[(id(_conn), building_id, _geo_gen_read)] = {
                    "rooms": _geo_raw[0], "windows": _geo_raw[1], "assets": _geo_raw[2],
                    "doors": _geo_raw[3], "entrances": _geo_raw[4],
                    "roofs": [dict(x) for x in (_roofs or ())],
                }
        if _roofs:
            out["building"]["landmark_roofs"] = _roofs
    except Exception as exc:
        print(f"[landmark_roofs] skipped: {exc}")
    # P10 (known_places): entering a strange town's building learns its lot ONLY
    # when the lord is physically in that settlement (never on a spyglass look
    # from afar). Runs before town_enrich.note_door wakes its background thread.
    if parent is not None and parent.get("id") and not parent.get("type"):
        try:
            # F25: a GET of a building's card from the street learns nothing; he must be INSIDE
            # that building (the structure or a room of it).
            if _player_present_in(parent["id"]) and _player_present_in(building_id):
                from db import known_places as _kp_b
                _kp_b.learn_structure(
                    _conn, _player_id(), building_id, "enter", gen_lock=_generation_lock
                )
        except Exception as exc:
            print(f"[known_places] building entry skipped: {exc}")
    _record_visit_if_present(building_id)
    try:
        if rooms and _player_present_in(building_id):
            from db import holy_sites as _hs_wb, location_chain as _lc_wb, pilgrimage_vows as _pv_wb
            _hs = _hs_wb.sites_of(_conn) or {}
            if _site_id := next((nid for nid, _t in _lc_wb._chain(_conn, building_id) if nid in _hs), ""):
                _btxt = f"{_bdict.get('charter_subcategory') or _bdict.get('kind') or ''} {name or ''}".lower()
                _sac_rm = next((r["id"] for r in rooms if any(k in str(r.get("name") or "").lower() for k in ("altar", "sanctuary", "shrine", "chancel", "chapel", "nave", "prayer", "sacred", "mihrab", "ark", "sanctum", "hof", "afhus", "afhús", "mikveh"))), None)
                if _site_id == building_id or _bdict.get("religious_plan") or _bdict.get("charter_category") == "Religious" or _sac_rm or any(k in _btxt for k in ("church", "chapel", "cathedral", "shrine", "monastery", "abbey", "priory", "mosque", "synagogue", "temple", "altar", "sanctuary", "grove", "ovoo", "cairn", "hof", "sisterhouse", "mikveh")):
                    _rm_id = _sac_rm or next((r["id"] for r in rooms if (r.get("blob") or {}).get("room_role") != "wild"), rooms[0]["id"])
                    with _generation_lock: _pv_wb.ensure_shrine_relic(_conn, _site_id, _rm_id)
    except Exception as exc: print(f"[pilgrimage] shrine relic skipped for {building_id}: {exc}")
    # B8 (town_enrich): stepping into a signed building writes its keeper; after every
    # query of this handler is done (the enrichment thread shares the connection).
    try:
        from db import town_enrich as _te_b
        _te_b.note_door(_conn, building_id)
    except Exception as exc:
        print(f"[town_enrich] door skipped: {exc}")
    return out


def _player_present_in(settlement_id: str) -> bool:
    """Whether the player's live location is at or inside `settlement_id` —
    reuses `move_engine.player_inside` (the exact `present` flag served by
    `/api/player/presence` that `SettlementTier` reads), with an identical
    8-hop CONTAINS fallback for headless probes without `move_engine` wired."""
    if not settlement_id or _conn is None:
        return False
    import move_engine as _me_pres
    if _me_pres._conn is _conn and _me_pres._get_locations is not None:
        return bool(_me_pres.player_inside(settlement_id).get("present"))
    import mainref as _mr_pres
    pid = _player_id()
    if not pid:
        return False
    main_mod = _mr_pres.live_main()
    locs = getattr(main_mod, "character_locations", None) if main_mod is not None else None
    node = locs.get(pid) if isinstance(locs, dict) else None
    if not node:
        for r in _rows(
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"id": pid},
        ):
            node = r[0]
            break
    cur, seen = node, set()
    for _hop in range(8):
        if not cur or cur in seen:
            return False
        if cur == settlement_id:
            return True
        seen.add(cur)
        up = next(
            iter(
                _rows(
                    "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                    "RETURN p.id ORDER BY p.id LIMIT 1",
                    {"id": cur},
                )
            ),
            None,
        )
        cur = up[0] if up else None
    return False


@router.post("/api/world/settlement/{settlement_id}/learn")
def world_settlement_learn(settlement_id: str, body: dict = Body(default={})):
    """P10: record lots learned in `settlement_id` (`how` in 'sign'|'enter'|'told'|'trade').
    Refuses without writing unless the player's live location is inside `settlement_id`."""
    from db import known_places as _kp
    from db.generate_on_demand import load_cached_layout

    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    res = _conn.execute(
        "MATCH (s:LocationNode {id: $id}) RETURN s.type",
        {"id": settlement_id},
    )
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    stype = res.get_next()[0]
    if stype not in ("Settlement", "Village", "Fortification"):
        raise HTTPException(
            status_code=400,
            detail=f"{settlement_id} is a {stype}, not a Settlement/Village/Fortification",
        )
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    how = body.get("how", "sign")
    if not isinstance(how, str) or how not in _kp.HOW_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid 'how' {how!r}; expected one of {_kp.HOW_KINDS}",
        )
    raw_lots = body.get("lots")
    if not isinstance(raw_lots, list):
        raise HTTPException(status_code=400, detail="'lots' must be a list of lot indexes")
    cached = load_cached_layout(settlement_id)
    blds = cached.get("buildings") if isinstance(cached, dict) else None
    n_blds = len(blds) if isinstance(blds, list) and len(blds) > 0 else None
    lots = []
    for x in raw_lots:
        if not _kp._is_lot_int(x):
            raise HTTPException(status_code=400, detail=f"Invalid lot index {x!r}")
        if n_blds is not None and x >= n_blds:
            raise HTTPException(
                status_code=400,
                detail=f"Lot index {x} out of range for {settlement_id} (0..{n_blds - 1})",
            )
        lots.append(x)

    pid = _player_id()
    if not pid or not _player_present_in(settlement_id):
        return {
            "ok": False,
            "not_here": True,
            "reason": "You are not in this settlement.",
            "known": _kp.known_for(_conn, pid, settlement_id, layout=cached),
        }
    _kp.learn(_conn, pid, settlement_id, lots, how)
    return {
        "ok": True,
        "known": _kp.known_for(_conn, pid, settlement_id, layout=cached),
    }


_FURN_KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")


@router.post("/api/world/settlement/{settlement_id}/furniture")
def world_settlement_furniture(settlement_id: str, body: dict = Body(default={})):
    """(on-foot P2.1b, S3.8) Idempotently mint street benches as AssetPoint LocationNodes
    directly under `settlement_id`, outside any transaction, through
    `generate_on_demand._insert_nodes_edges` (Kuzu law 10). Refuses (409) when the lord is
    not in this settlement."""
    from db.generate_on_demand import _insert_nodes_edges

    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    res = _conn.execute(
        "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.x, s.y, s.elevation",
        {"id": settlement_id},
    )
    if not res.has_next():
        raise HTTPException(status_code=404, detail=f"Settlement {settlement_id} not found")
    stype, sx, sy, selev = res.get_next()
    if stype not in ("Settlement", "Village"):
        raise HTTPException(
            status_code=400,
            detail=f"{settlement_id} is a {stype}, not a Settlement/Village",
        )
    pid = _player_id()
    if not pid or not _player_present_in(settlement_id):
        raise HTTPException(status_code=409, detail="You are not in this settlement.")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    raw_pieces = body.get("pieces")
    if not isinstance(raw_pieces, list) or len(raw_pieces) > 256:
        raise HTTPException(status_code=400, detail="'pieces' must be a list of at most 256 items")

    def _num(v, field):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise HTTPException(status_code=400, detail=f"Invalid numeric '{field}': {v!r}")
        return float(v)

    candidates = []
    seen_ids = set()
    for pc in raw_pieces:
        if not isinstance(pc, dict):
            raise HTTPException(status_code=400, detail="Each piece must be an object")
        key = pc.get("key")
        if not isinstance(key, str) or not _FURN_KEY_RE.match(key):
            raise HTTPException(status_code=400, detail=f"Invalid furniture key {key!r}")
        if pc.get("kind") != "bench":
            raise HTTPException(status_code=400, detail=f"Unsupported furniture kind {pc.get('kind')!r}")
        px = _num(pc.get("x"), "x")
        pz = _num(pc.get("z"), "z")
        pyaw = _num(pc.get("yaw", 0.0) if pc.get("yaw") is not None else 0.0, "yaw")
        aid = f"asset_street_{settlement_id}_{key}"
        if aid in seen_ids:
            continue
        seen_ids.add(aid)
        # Name is always exactly "Bench" (never the dressing's label: opening_hook church lookup).
        candidates.append({
            "id": aid,
            "name": "Bench",
            "type": "AssetPoint",
            "x": float(sx or 0.0),
            "y": float(sy or 0.0),
            "elevation": float(selev or 0.0),
            "local_x": px,
            "local_y": pz,
            "width": 0.0,
            "height": 0.0,
            "z_level": 0,
            "polygon": "[]",
            "blob": {"street": True, "yaw": pyaw},
        })

    minted = 0
    with _generation_lock:
        if candidates:
            existing = {
                r[0]
                for r in _rows(
                    "MATCH (a:LocationNode) WHERE a.id IN $ids RETURN a.id",
                    {"ids": [n["id"] for n in candidates]},
                )
            }
            new_nodes = [n for n in candidates if n["id"] not in existing]
            if new_nodes:
                new_edges = [
                    {"type": "CONTAINS", "from": settlement_id, "to": n["id"]}
                    for n in new_nodes
                ]
                _insert_nodes_edges(_conn, new_nodes, new_edges)
                minted = len(new_nodes)

    assets = []
    for r in _rows(
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' "
        "RETURN a.id, a.name, a.local_x, a.local_y, a.blob ORDER BY a.id",
        {"sid": settlement_id},
    ):
        ab = _parse_json(r[4]) if r[4] else {}
        if not isinstance(ab, dict):
            ab = {}
        lx = float(r[2]) if r[2] is not None else 0.0
        ly = float(r[3]) if r[3] is not None else 0.0
        assets.append({
            "id": r[0],
            "name": r[1] or "Bench",
            "room_id": settlement_id,
            "x": lx,
            "z": ly,
            "local_x": lx,
            "local_y": ly,
            "z_level": 0,
            "yaw": float(ab.get("yaw") or 0.0),
            "blob": ab,
        })
    return {"ok": True, "minted": minted, "assets": assets}


@router.post("/api/world/settlement/{settlement_id}/intent")
def world_settlement_intent(settlement_id: str, body: dict = Body(default={})):
    """B8: the signs that the lord MEANS to talk to someone (db/town_enrich), the only
    thing that writes a thin street soul in the background. Body: `held` = the souls he
    is dwelling beside or hovering NOW (the client's dwell/hover; the whole current set:
    a soul dropped from it is dropped from the queue if her sheet has not begun), `door`
    = a building he stands at the door of (its keeper is queued). The parties of a live
    town matter are queued once on entering the town. No LLM here; queues only."""
    from db import town_enrich as _te
    import mainref
    hidden = _hidden_ids()
    if _is_hidden_node(settlement_id, hidden):
        return {"queued": [], "dropped": [], "ok": False}
    try:
        _node_type = next(iter(_rows(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": settlement_id})), (None,))[0]
    except Exception:
        _node_type = None
    if _node_type not in ("Settlement", "Village"):
        return {"queued": [], "dropped": [], "ok": False}
    _main = mainref.live_main()
    _locs = (_main.character_locations if _main is not None else {}) or {}
    _memo = {}

    def _locate(cid):
        loc = _locs.get(cid)
        if not loc:
            return ""
        if loc not in _memo:
            _memo[loc] = _town_above(loc)
        return _memo[loc]

    pid = _player_id()
    held = body.get("held") if isinstance(body, dict) else None
    door = body.get("door") if isinstance(body, dict) else None
    if door and _is_hidden_node(str(door), hidden):
        door = None
    out = {"ok": True, "queued": [], "dropped": [], "keeper": None, "matters": []}
    try:
        res = _te.note_intent(_conn, settlement_id, _locate,
                              [str(x) for x in held] if isinstance(held, list) else [],
                              str(door) if door else None, pid)
        out.update(res)
    except Exception as exc:
        print(f"[town_enrich] intent skipped: {exc}")
        out["ok"] = False
    return out


@router.get("/api/world/positions/{location_id}")
def world_positions(location_id: str):
    """
    Character positions within a location, in the unified position model
    (M1 §3). For now positions derive from LOCATED_IN — each character stands
    at its building's local coordinates. The M3 tick engine replaces this
    with live schedule/journey positions (including road travel with t).
    """
    from position_model import node_position, settlement_position

    hidden = _hidden_ids()
    if _is_hidden_node(location_id, hidden):
        return {"location_id": location_id, "characters": []}
    _pid_pos = _player_id()
    characters = []
    for r in _rows(
        """
        MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
        RETURN c.id, c.name, coalesce(c.is_placeholder, false), b.id, b.local_x, b.local_y
        """,
        {"id": location_id},
    ):
        if r[3] in hidden:
            continue
        if _sneak_hidden(_pid_pos, r[0]):
            continue
        characters.append(
            {
                "character_id": r[0],
                "name": r[1],
                "is_placeholder": r[2],
                "container_id": r[3],
                "position": settlement_position(location_id, r[4] or 0.0, r[5] or 0.0),
            }
        )

    for r in _rows(
        """
        MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $id})
        RETURN c.id, c.name, coalesce(c.is_placeholder, false)
        """,
        {"id": location_id},
    ):
        if _sneak_hidden(_pid_pos, r[0]):
            continue
        characters.append(
            {
                "character_id": r[0],
                "name": r[1],
                "is_placeholder": r[2],
                "container_id": location_id,
                "position": node_position(location_id),
            }
        )

    return {"location_id": location_id, "characters": characters}


_terrain_meta_cache = None


@router.get("/api/world/terrain/meta")
def world_terrain_meta():
    """
    Dimensions/scales the client needs to interpret the raw heightmaps.
    World coordinates are pixel coordinates on the overworld grid (polygons
    were rasterized with world coords directly), so width/height define the
    whole world's extent.
    """
    global _terrain_meta_cache
    if _terrain_meta_cache is None:
        from PIL import Image

        with Image.open(_asset_path("colormap.png")) as img:
            ow_w, ow_h = img.size
        hm_floats = os.path.getsize(_asset_path("heightmap.bin")) // 4
        if hm_floats != ow_w * ow_h:
            raise HTTPException(
                status_code=500,
                detail=f"heightmap.bin ({hm_floats} floats) does not match colormap {ow_w}x{ow_h}",
            )

        local_meta = None
        local_meta_path = _asset_path("local_meta.json")
        if os.path.exists(local_meta_path):
            with open(local_meta_path, "r", encoding="utf-8") as f:
                local_meta = json.load(f)

        _terrain_meta_cache = {
            "overworld": {"width": ow_w, "height": ow_h, "height_scale": 30.0},
            "local": local_meta,
        }
    return _terrain_meta_cache


_TIER3_ID_RE = re.compile(r"^loc_[0-9a-fA-F-]{8,64}$")
_TIER3_KINDS = {"heightmap": "_heightmap.bin", "colormap": "_colormap.png"}


def _drawn_joint(fort_id, jt):
    """(bugs-1124 L3) A fort's town_joint/town_fit_pre ONLY when its castle is actually drawn in its town (castle_link
    answers); a joined/citadel seat under CASTLE_FIT_RULE 1 is drawn by no town, so it keeps the lone castle's surround
    (woods, hedges, king's roads, river) instead of a bare plain. Its centre otherwise strips all four."""
    if not (isinstance(jt, dict) and jt.get("centre")):
        return jt
    try:
        from db import generate_on_demand as _god_dj
        return jt if _god_dj.castle_link(_conn, fort_id) is not None else None
    except Exception:
        return jt


def _castle_river(fort_id, blob, hm_path):
    """(PLAN_CT2 R1) settlement_dress.river_cached for a fort: its blob's setting and joint, its CACHED plan's site
    (read as a file: no plan is solved or written here). None without a river, a plan or a ground; never raises."""
    try:
        from db import castle_plan as _cp_rv
        from db import settlement_dress as _sd_rv
        st, jt = _sd_rv.fort_source(blob)
        jt = _drawn_joint(fort_id, jt)
        pp = _cp_rv._plan_path(fort_id)
        if st is None or not os.path.exists(pp) or not os.path.exists(hm_path):
            return None
        with open(pp, "r", encoding="utf-8") as fh:
            plan = json.load(fh)
        return _sd_rv.river_cached(fort_id, st, plan, jt, hm_path,
                                   os.path.join(ASSETS_DIR, "tier3", f"{fort_id}_river.json"))
    except Exception as exc:
        print(f"[settlement] {fort_id}: no river dressed ({type(exc).__name__}: {exc})")
        return None


@router.get("/api/world/terrain/tier3/{settlement_id}/{kind}")
def world_terrain_tier3(settlement_id: str, kind: str):
    """Per-settlement local terrain files from assets/tier3/."""
    if not _TIER3_ID_RE.match(settlement_id):
        raise HTTPException(status_code=400, detail="Bad settlement id")
    suffix = _TIER3_KINDS.get(kind)
    if suffix is None and kind != "surround":
        raise HTTPException(status_code=404, detail=f"Unknown tier3 asset kind '{kind}'")
    if _is_hidden_node(settlement_id, _hidden_ids()):
        raise HTTPException(status_code=404, detail=f"No {kind} for {settlement_id}")
    if kind == "surround":
        # W2s: a castle's served ground run on to 640 m (db/settlement_dress.py); cached beside it, the
        # grounds heightmap itself never touched. Float32 row-major, side/cell/origin in the payload's dress.
        hm = _asset_path("tier3", f"{settlement_id}_heightmap.bin")
        row = list(_rows("MATCH (s:LocationNode {id: $id}) RETURN s.type, s.blob", {"id": settlement_id}))
        if not os.path.exists(hm) or not row or row[0][0] != "Fortification":
            raise HTTPException(status_code=404, detail=f"No surround for {settlement_id}")
        from db import settlement_dress as _sd
        rv = _castle_river(settlement_id, _parse_json(row[0][1]), hm)     # (R1: its channel carved past the square)
        return FileResponse(_sd.surround_cached(hm, os.path.join(ASSETS_DIR, "tier3", f"{settlement_id}_surround.bin"), rv),
                            headers=_NO_HEURISTIC_CACHE)
    path = _asset_path("tier3", f"{settlement_id}{suffix}")
    if kind == "heightmap":
        path = _estate_ground(settlement_id) or path      # (PLAN_ESTATES E5a) an estate fort's ground: world_settlement's decision
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No {kind} for {settlement_id}")
    return FileResponse(path, headers=_NO_HEURISTIC_CACHE)


# A WILD HOST's heightmap (the look spike, S3): a landmark's id (`loc_<uuid>`) or a
# point's scene (`loc_<uuid>_scene`) -- the tier3 rule above is a uuid-only id, so this
# route has its own. Like that one it is a PATH-TRAVERSAL guard, not an id schema:
# '.', '/' and '\' stay out.
_WILD_ID_RE = re.compile(r"^[0-9A-Za-z_-]{8,128}$")


@router.get("/api/world/terrain/wild/{host_id}/heightmap")
def world_terrain_wild(host_id: str):
    """A wild host's 600 x 600 float32 heightmap (db/wild_map.py; row-major, rows run +z,
    metres from the host's pad), built on first request under the generation lock."""
    if not _WILD_ID_RE.match(host_id):
        raise HTTPException(status_code=400, detail="Bad host id")
    from db import wild_map
    hidden = _hidden_ids()
    if _is_hidden_node(host_id, hidden):
        raise HTTPException(
            status_code=404,
            detail=f"No wild host {host_id}: {host_id} is not a Structure",
        )
    path = wild_map.heightmap_path(host_id)
    if wild_map.cached_map(host_id) is None:
        try:
            with _generation_lock:
                if open_country.needs_host(_conn, host_id):
                    open_country.ensure_landmark_host(_conn, host_id)
                wild_map.ensure_map(_conn, host_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=f"No wild host {host_id}: {exc}")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No heightmap for {host_id}")
    return FileResponse(path, media_type="application/octet-stream", headers=_NO_HEURISTIC_CACHE)


@router.get("/api/world/terrain/{name}")
def world_terrain(name: str):
    """Serve terrain binaries/images from assets/ (allowlisted)."""
    fname = TERRAIN_FILES.get(name)
    if fname is None:
        raise HTTPException(status_code=404, detail=f"Unknown terrain asset '{name}'")
    path = _asset_path(fname)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"Terrain asset '{fname}' missing on disk")
    return FileResponse(path, headers=_NO_HEURISTIC_CACHE)


# The guard is a PATH-TRAVERSAL guard, not an id schema — and it was written as
# though every soul were a uuid4. They are not: only world-gen mints uuids. Every
# soul HIRED or BORN in play carries a crc32-derived `ch_<hex>` id
# (household_generator, council_engine, lifecycle_engine, death_engine), and
# neither 'h' nor '_' is hex — so the lord's own pages and handmaids were queued,
# painted and written to disk, state_of() found the file and said "ready" (the
# dossier even offered the reroll ↻), and then every request for the face itself
# came back 400 and the client dropped the plate. A face that exists and cannot
# be fetched. Match the alphabet the ids ACTUALLY use; '.', '/' and '\' stay out,
# which is the whole job — no '..', no separator, no escape from portraits/.
# (portrait_route_probe.py pins both halves.)
_CID_RE = re.compile(r"^[0-9A-Za-z_-]{8,64}$")
_PORTRAIT_KINDS = {"avatar": "_avatar.png", "full": ".png",
                   # The likeness a reroll replaced, held for the keep-or-revert
                   # chooser (portrait_engine.keep_portrait settles it).
                   "prev": "_prev.png"}


@router.get("/api/character/{cid}/portrait")
def character_portrait(cid: str, kind: str = "avatar"):
    """A painted face, from <world>/assets/portraits/.

    404 is the honest answer for a soul with no face — a stranger, or a met soul
    the painters have not reached yet. The client's initials circle is the
    placeholder and simply stays; the dossier payload carries the STATE (queued /
    painting) so the UI can say WHY, rather than divining it from a 404.

    _NO_HEURISTIC_CACHE is not optional: this URL is world-agnostic while the file
    behind it changes on every world switch, which is exactly the trap that once
    left stale terrain under fresh borders.
    """
    if not _CID_RE.match(cid):
        raise HTTPException(status_code=400, detail="Bad character id")
    suffix = _PORTRAIT_KINDS.get(kind)
    if suffix is None:
        raise HTTPException(status_code=404, detail=f"Unknown portrait kind '{kind}'")
    path = _asset_path("portraits", f"{cid}{suffix}")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="No portrait for this soul")
    # A face waits for the meeting, even when it is already painted (a tutorial
    # template paints ahead: db/template_cast). Same honest 404 as a stranger.
    import portrait_engine
    if _conn is not None and not portrait_engine.face_known(_conn, cid):
        raise HTTPException(status_code=404, detail="No portrait for this soul")
    return FileResponse(path, headers=_NO_HEURISTIC_CACHE)
