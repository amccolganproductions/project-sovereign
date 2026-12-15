"""Wilderness place staging and census for the Open Country look bench.

Generalises `db/wild_map.stage_spike_place` across every wilderness biome in
`db/open_country.BIOMES` and every landmark kind in `db/open_country.KINDS`
without modifying `stage_spike_place` (which the three `place_*` spike scenes
continue to use):

  * `"built"` kind (`KINDS[k]["mode"] == "built"`): the first Structure of that
    kind (ordered by `s.id, p.id`) under a biome point whose point it hosts
    (`open_country.landmark_host_of_point(conn, pid) == sid`); builds its
    interior and wild room via `open_country.ensure_landmark_host(conn, sid)`
    and its terrain/layout via `wild_map.ensure_map(conn, sid)`.
  * `"scene"` kind (`KINDS[k]["mode"] == "scene"`): the first Structure of that
    kind under a biome point; stages that point's scene via
    `open_country.ensure_point_scene(conn, pid)` and builds its terrain/layout
    via `wild_map.ensure_map(conn, host_id)`.
  * `"branch"` kind (`KINDS[k]["mode"] == "branch"` — Windmill, Watermill,
    Isolated Monastery, Farmstead): the first Structure of that kind under a
    biome point; staged as a built kind is (it hosts its point's place since
    bug inbox 10-21 eve): `open_country.ensure_landmark_host(conn, sid)` and
    `wild_map.ensure_map(conn, sid)`.
  * `"biome"` (`key in open_country.BIOMES`): the first point of that biome
    type (`ORDER BY p.id`) that has a `HAS_ROAD` edge and no hosting landmark
    (`open_country.landmark_host_of_point(conn, pid) is None`); stages its
    scene via `open_country.ensure_point_scene(conn, pid)` and
    `wild_map.ensure_map`. A world with NO point of that biome (the test
    world has no Highland Pass) gets one MINTED beside a point of its kin
    biome (`BIOME_KIN`, `mint_biome_point`), as a missing built kind is minted
    beside a fitting point, so the bench can show every biome.
  * a missing `"scene"` kind (Griffon's Peak, Peat Bog in the test world) is
    minted the same way, through `wild_map.stage_spike_place` (which stands a
    scene kind under a point of its biome, by `poi_generator.BIOME_LOCATIONS`).

CLI usage (always copies the world to a temp directory first via
`db/scenario_harness.copy_world`, never opening the original):

    backend/.venv/Scripts/python.exe backend/db/wild_stage.py --world-db <path-to-world.kuzu> --census
"""
import argparse
import os
import re
import shutil
import sys
import tempfile

_DB_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_DB_DIR)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from db import open_country as oc
from db import wild_map


def slug_of(name: str) -> str:
    """Lowercase hyphen-separated slug with apostrophes stripped
    (e.g. "Hunter's Cabin" -> "hunters-cabin")."""
    s = str(name or "").strip().lower()
    s = s.replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def scene_key(canon_key: str) -> str:
    """Scene key used by `look_bench.py` for a canonical wilderness key
    (e.g. "Hunter's Cabin" -> "place_hunters_cabin")."""
    return "place_" + slug_of(canon_key).replace("-", "_")


ALL_KEYS = tuple(list(oc.BIOMES.keys()) + list(oc.KINDS.keys()))

_KEY_LOOKUP = {}
for _k in ALL_KEYS:
    _KEY_LOOKUP[_k.lower()] = _k
    _sl = slug_of(_k)
    _KEY_LOOKUP[_sl] = _k
    _KEY_LOOKUP[_sl.replace("-", "_")] = _k
    _KEY_LOOKUP["place_" + _sl.replace("-", "_")] = _k
    _KEY_LOOKUP["place-" + _sl] = _k


def resolve_key(raw: str) -> str:
    """Resolve `raw` (exact, case-insensitive, or slug form such as
    'hunters-cabin' or 'place_hunters_cabin') to its canonical key in
    `open_country.BIOMES` or `open_country.KINDS`. Raises ValueError if unknown."""
    if not raw or not str(raw).strip():
        raise ValueError(f"empty wilderness place key: {raw!r}")
    s = str(raw).strip()
    if s in oc.BIOMES or s in oc.KINDS:
        return s
    low = s.lower()
    if low in _KEY_LOOKUP:
        return _KEY_LOOKUP[low]
    sl = slug_of(s)
    if sl in _KEY_LOOKUP:
        return _KEY_LOOKUP[sl]
    raise ValueError(
        f"unknown wilderness place key {raw!r}; expected a biome in "
        f"{tuple(oc.BIOMES)} or a kind in {tuple(oc.KINDS)}"
    )


def mode_for_key(canon_key: str) -> str:
    """Return 'biome' | 'built' | 'scene' | 'branch' for a canonical key."""
    if canon_key in oc.BIOMES:
        return "biome"
    if canon_key in oc.KINDS:
        return str(oc.KINDS[canon_key].get("mode") or "scene")
    raise ValueError(f"unknown wilderness place key: {canon_key!r}")


def _find_candidate(conn, canon_key: str):
    """Find the deterministic candidate for `canon_key` without mutating `conn`.

    Returns a dict `{id, name, point_id, point_name, structure_id, mode}` or
    `None` when absent in this world.
    """
    mode = mode_for_key(canon_key)
    if mode == "biome":
        road_res = conn.execute(
            "MATCH (p:LocationNode)-[:HAS_ROAD]-(q:LocationNode) "
            "WHERE p.type = $t RETURN DISTINCT p.id ORDER BY p.id",
            {"t": canon_key},
        )
        road_pids = set()
        while road_res.has_next():
            (rpid,) = road_res.get_next()
            if rpid:
                road_pids.add(str(rpid))
        res = conn.execute(
            "MATCH (p:LocationNode) WHERE p.type = $t "
            "RETURN p.id, p.name ORDER BY p.id",
            {"t": canon_key},
        )
        while res.has_next():
            pid, pname = res.get_next()
            pid = str(pid)
            if pid not in road_pids:
                continue
            if oc.landmark_host_of_point(conn, pid) is not None:
                continue
            return {
                "id": pid,
                "name": str(pname or ""),
                "point_id": pid,
                "point_name": str(pname or ""),
                "structure_id": None,
                "mode": mode,
            }
        return None

    res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE p.type IN $biomes AND s.type = 'Structure' "
        "RETURN s.id, s.name, s.blob, p.id, p.name ORDER BY s.id, p.id",
        {"biomes": list(oc.BIOMES)},
    )
    while res.has_next():
        sid, sname, sblob, pid, pname = res.get_next()
        sid, pid = str(sid), str(pid)
        b = oc._blob(sblob)
        # Skip synthetic `{point_id}_scene` nodes. Do NOT skip `b.get("wild_scene")`,
        # because `ensure_landmark_host` sets `wild_scene: True` on a built
        # landmark Structure when staging it, and a second call must remain
        # idempotent and find the same Structure.
        if b.get("point_scene"):
            continue
        if oc.kind_of(b, sname) != canon_key:
            continue
        if mode == "built" and oc.landmark_host_of_point(conn, pid) != sid:
            continue
        return {
            "id": sid,
            "name": str(sname or ""),
            "point_id": pid,
            "point_name": str(pname or ""),
            "structure_id": sid,
            "mode": mode,
        }
    return None


# The biome a minted built landmark stands in, for a world that has none of that kind.
# (A Mine Shaft is high ground: poi_generator.BIOME_LOCATIONS stands it on a Mountainside or a Pass, S2.)
BUILT_BIOME = {
    "Hunter's Cabin": "Forest", "Shepherd's Hut": "Hills", "Lighthouse": "Cliffs",
    "Alpine Cabin": "Mountainside", "Fishing Shack": "Coastline", "Ferry Crossing": "Riverbank",
    "Charcoal Burner's Kiln": "Forest", "Mine Shaft": "Mountainside", "Ranger's Outpost": "Forest",
    "Swamp Witch's Hut": "Wetlands", "Smuggler's Cove": "Cliffs", "Bandit Hideout": "Scrubland",
    "Iron Bog": "Wetlands", "Vineyard": "Hills",
}

# The biome a missing biome's point is minted beside (its own land nearest in kind), in order of preference.
BIOME_KIN = {
    "Highland Pass": ("Mountainside", "Foothills", "Hills"),
    "Mountainside": ("Highland Pass", "Foothills", "Hills"),
    "Foothills": ("Hills", "Mountainside", "Scrubland"),
    "Hills": ("Foothills", "Plains", "Scrubland"),
    "Cliffs": ("Coastline", "Beach"),
    "Coastline": ("Beach", "Cliffs"),
    "Beach": ("Coastline", "Cliffs"),
    "Wetlands": ("Riverbank", "Plains"),
    "Riverbank": ("Wetlands", "Plains"),
    "Forest": ("Scrubland", "Hills", "Plains"),
    "Scrubland": ("Plains", "Hills", "Forest"),
    "Plains": ("Scrubland", "Hills", "Riverbank"),
}


def mint_biome_point(conn, biome):
    """The id of a point of `biome` MINTED for the bench beside a road-served point of its kin biome
    (BIOME_KIN; else any road-served wilderness point), or None when the world has no such point.

    Idempotent (the id is deterministic: a second call finds it). The point copies its template's
    position (a few tenths of a map unit off), elevation and blob (marked `staged_biome`), is CONTAINED
    by the template's parent, and is given a HAS_ROAD edge each way to the template with an EMPTY path
    -- so it counts as road-served (wild_stage's candidate rule) while `wild_map.world_roads` reads no
    new road from it (an edge with fewer than two path points is skipped), and its scene's roads are
    the template's own. Every STRING column is written (Kuzu law 10)."""
    import json
    import uuid
    kin = list(BIOME_KIN.get(biome, ())) + [b for b in oc.BIOMES if b != biome]
    tpl = None
    for kb in kin:
        res = conn.execute(
            "MATCH (p:LocationNode)-[:HAS_ROAD]->(q:LocationNode) WHERE p.type = $t "
            "RETURN DISTINCT p.id ORDER BY p.id", {"t": kb})
        while res.has_next():
            (pid,) = res.get_next()
            if pid and oc.landmark_host_of_point(conn, str(pid)) is None:
                tpl = str(pid)
                break
        if tpl:
            break
    if tpl is None:
        return None
    nid = "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign-stage-biome|{tpl}|{biome}"))
    got = conn.execute("MATCH (p:LocationNode {id: $id}) RETURN p.id", {"id": nid})
    if got.has_next():
        return nid
    res = conn.execute(
        "MATCH (p:LocationNode {id: $id}) RETURN p.name, p.x, p.y, p.elevation, p.local_x, p.local_y, "
        "p.width, p.height, p.blob", {"id": tpl})
    if not res.has_next():
        return None
    tname, tx, ty, te, tlx, tly, tw, th, tblob = res.get_next()
    blob = oc._blob(tblob)
    blob = dict(blob) if isinstance(blob, dict) else {}
    blob["staged_biome"] = biome
    blob["staged_from"] = tpl
    parent = conn.execute(
        "MATCH (q:LocationNode)-[:CONTAINS]->(p:LocationNode {id: $id}) RETURN q.id ORDER BY q.id", {"id": tpl})
    parent_id = str(parent.get_next()[0]) if parent.has_next() else None
    name = f"{biome} above {tname}" if tname else biome
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute(
            "CREATE (s:LocationNode {id: $id, name: $n, type: $t, x: $x, y: $y, elevation: $e, "
            "local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: 0, polygon: '[]', "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": nid, "n": str(name), "t": biome, "x": float(tx or 0.0) + 0.35, "y": float(ty or 0.0) + 0.2,
             "e": float(te or 0.0), "lx": float(tlx or 0.0), "ly": float(tly or 0.0),
             "w": float(tw or 0.0), "h": float(th or 0.0), "b": json.dumps(blob)})
        if parent_id:
            conn.execute("MATCH (q:LocationNode {id: $q}), (s:LocationNode {id: $s}) CREATE (q)-[:CONTAINS]->(s)",
                         {"q": parent_id, "s": nid})
        for a, b in ((nid, tpl), (tpl, nid)):
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                         "CREATE (a)-[:HAS_ROAD {travel_cost: 1, path: '[]'}]->(b)", {"a": a, "b": b})
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    print(f"[wild_stage] minted a {biome} point ({nid}) beside {tname} ({tpl})")
    return nid


# The land a relabelled mill is stood on, best first (a Watermill wants water, a Windmill open ground).
MILL_BIOMES = {"Watermill": ("Riverbank", "Wetlands", "Plains"),
               "Windmill": ("Plains", "Scrubland", "Hills", "Foothills")}


def _fresh_mill_candidate(conn, canon: str):
    """The Structure a bench of a MILL (`canon` Watermill | Windmill) stages, so that `--place watermill` always
    shows the NEW plan (the machine slice): in order
      1. a mill of the kind already minted by the new planner (it carries the `landmark_plan` stamp): a second call
         finds the one the first staged (idempotent);
      2. a mill of the kind with NO rooms yet (it will be minted by the new planner on this very staging);
      3. an unminted landmark of any other 'built'/'branch' kind, RELABELLED to `canon` on this copy (blob.kind,
         charter_subcategory and name -- the same relabel game/tools/look_bench.py's LANDMARK_STAGE does), on the
         land that suits it best (MILL_BIOMES);
    or None, when the world has no unminted landmark at all (the caller falls back on the first mill there is).
    Returns the same dict `_find_candidate` does."""
    from db import landmark_plans as lp
    import json as _json
    res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE p.type IN $biomes AND s.type = 'Structure' "
        "RETURN s.id, s.name, s.blob, p.id, p.name, p.type ORDER BY s.id, p.id",
        {"biomes": list(oc.BIOMES)},
    )
    rows = []
    while res.has_next():
        sid, sname, sblob, pid, pname, ptype = res.get_next()
        b = oc._blob(sblob)
        if b.get("point_scene") or b.get("wild_scene"):
            continue
        rows.append((str(sid), sname, b, str(pid), str(pname or ""), str(ptype)))

    def cand(row, name=None):
        sid, sname, _b, pid, pname, _t = row
        return {"id": sid, "name": str(name or sname or ""), "point_id": pid, "point_name": pname,
                "structure_id": sid, "mode": "branch"}

    mills = [r for r in rows if oc.kind_of(r[2], r[1]) == canon]
    for r in mills:
        if lp.is_stamped_mill(r[2], canon):
            return cand(r)
    for r in mills:
        if not oc._has_room(conn, r[0]):
            return cand(r)
    pref = MILL_BIOMES.get(canon, ())
    pool = []
    for r in rows:
        k = oc.kind_of(r[2], r[1])
        if not k or k == canon or oc.mode_of(k) not in ("built", "branch") or oc._has_room(conn, r[0]):
            continue
        pool.append(((pref.index(r[5]) if r[5] in pref else len(pref)), r[0], r))
    if not pool:
        return None
    _rank, _sid, row = min(pool, key=lambda t: (t[0], t[1]))
    b = dict(row[2])
    b["kind"] = canon
    b["charter_subcategory"] = canon
    conn.execute("MATCH (s:LocationNode {id: $i}) SET s.blob = $b, s.name = $n",
                 {"i": row[0], "b": _json.dumps(b), "n": canon})
    print(f"[wild_stage] relabelled {row[0]} ({row[1]}) to a {canon} on this copy")
    return cand(row, canon)


def _fresh_landmark_candidate(conn, canon: str):
    """The Structure a bench of one of the TWELVE built kinds (or the lighthouse) stages, so that `--place <kind>` shows
    the v2 plan (POI interiors P1) rather than a landmark minted before it (served the frozen v1 plan by design): in
    order
      1. a landmark of the kind already minted by the v2 planner (it carries the `landmark_plan` stamp): a second call
         finds the one the first staged (idempotent);
      2. a landmark of the kind with NO rooms yet (it will be minted by the v2 planner on this very staging);
    or None -- the caller then MINTS a fresh one beside a fitting point (wild_map.stage_spike_place) rather than stage a
    v1 interior. (The mills' relabelling of an unminted landmark of another kind stays _fresh_mill_candidate's.)"""
    from db import landmark_plans as lp
    res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE p.type IN $biomes AND s.type = 'Structure' "
        "RETURN s.id, s.name, s.blob, p.id, p.name ORDER BY s.id, p.id",
        {"biomes": list(oc.BIOMES)},
    )
    rows = []
    while res.has_next():
        sid, sname, sblob, pid, pname = res.get_next()
        b = oc._blob(sblob)
        if b.get("point_scene") or oc.kind_of(b, sname) != canon:
            continue
        if oc.landmark_host_of_point(conn, str(pid)) != str(sid):
            continue                      # (as _find_candidate: only the structure that hosts its point's place)
        rows.append((str(sid), str(sname or ""), b, str(pid), str(pname or "")))

    def cand(row):
        sid, sname, _b, pid, pname = row
        return {"id": sid, "name": sname, "point_id": pid, "point_name": pname, "structure_id": sid, "mode": "built"}

    for r in rows:
        if lp.landmark_opts_of(r[2], canon) is not None:
            return cand(r)
    for r in rows:
        if not oc._has_room(conn, r[0]):
            return cand(r)
    return None


def stage_place(conn, key: str):
    """Stage a wilderness place (`key` is a biome name in `open_country.BIOMES`
    or a landmark kind in `open_country.KINDS`, case-insensitive or slug form)
    and return `(host_id | None, note)`.

    Deterministic (`ORDER BY id` everywhere) and idempotent (a second call on
    the same connection returns the same `host_id`). Returns
    `(None, "no <key> in this world")` when absent.
    """
    canon = resolve_key(key)
    cand = _find_candidate(conn, canon)
    if canon in MILL_BIOMES:
        # the mills: the bench shows the NEW plan (a Structure with no rooms yet, or one relabelled), never an
        # old world's already-minted 10x10 box
        cand = _fresh_mill_candidate(conn, canon) or cand
    else:
        from db import landmark_plans as _lp_stage
        if canon in _lp_stage.PLANNERS and canon in BUILT_BIOME:
            # the twelve: a stamped-v2 or unminted landmark of the kind, else None (then a fresh one is minted below)
            cand = _fresh_landmark_candidate(conn, canon)
    if cand is None and canon in oc.BIOMES:
        # A world with no point of this biome (S2: the test world has no Highland Pass):
        # one is minted beside a point of its kin biome, and staged as any biome point is.
        pid = mint_biome_point(conn, canon)
        if pid is None:
            return None, f"no {canon} in this world, and no point to mint one beside"
        cand = _find_candidate(conn, canon)
        if cand is None:
            return None, f"minted a {canon} point ({pid}) but it is not a candidate"
    if cand is None and mode_for_key(canon) == "scene":
        # A missing scene kind (Griffon's Peak, Peat Bog): stood under a point of its biome
        # exactly as the spike bench stands one (stage_spike_place takes scene kinds).
        try:
            return wild_map.stage_spike_place(conn, canon), "scene (minted under a point of its biome)"
        except (LookupError, KeyError) as exc:
            return None, f"no {canon}: {exc}"
    if cand is None and canon in BUILT_BIOME:
        # Most worlds hold few built landmarks (the test world: none). The bench
        # needs every kind, so one is MINTED beside a fitting point exactly as
        # the spike bench mints its three (wild_map.stage_spike_place, by its
        # SPIKE kind -> biome table; this only widens that table).
        wild_map.SPIKE.setdefault(canon, BUILT_BIOME[canon])
        try:
            return wild_map.stage_spike_place(conn, canon), f"built (minted beside a {BUILT_BIOME[canon]} point)"
        except LookupError as exc:
            return None, f"no {canon}: {exc}"
    if cand is None:
        return None, f"no {canon} in this world"

    mode = cand["mode"]
    pid = cand["point_id"]
    pname = cand["point_name"]
    sid = cand["structure_id"]
    sname = cand["name"]

    if mode in ("built", "branch"):
        # (a branch kind hosts its point's place too since bug inbox 10-21 eve: its
        # interior and the wild room before its door, not the point's own scene)
        rid = oc.ensure_landmark_host(conn, sid)
        if not rid:
            return None, f"ensure_landmark_host({sid}) returned no wild room for {canon}"
        if wild_map.ensure_map(conn, sid) is None:
            print(f"[wild_stage] stage_place({canon!r}): ensure_map({sid}) produced no map")
        return sid, f"{mode}: {sid} ({sname}) at {pid} ({pname})"

    if mode == "scene":
        # A scene kind is entered as ITSELF (generate_on_demand -> mint_scene_room on
        # the Structure): its own open-air room, dressed with its set-piece. Its point's
        # scene is a different, undressed place (the first census shot that: a Shipwreck
        # with no wreck).
        oc.mint_scene_room(conn, sid)
        if wild_map.ensure_map(conn, sid) is None:
            print(f"[wild_stage] stage_place({canon!r}): ensure_map({sid}) produced no map")
        return sid, f"scene: {sid} ({sname}) at {pid} ({pname})"

    host_id = oc.ensure_point_scene(conn, pid)
    if not host_id:
        return None, f"ensure_point_scene({pid}) returned no host for {canon}"
    if wild_map.ensure_map(conn, host_id) is None:
        print(f"[wild_stage] stage_place({canon!r}): ensure_map({host_id}) produced no map")
    if mode == "biome":
        return host_id, f"biome: {host_id} at {pid} ({pname})"
    return (
        host_id,
        f"{mode}: {host_id} for {sid} ({sname}) at {pid} ({pname}; point scene only, landmark unbuilt)",
    )


def census(conn) -> list[dict]:
    """Return one row per biome (`open_country.BIOMES`) and per landmark kind
    (`open_country.KINDS`) without staging or mutating anything:
    `{key, mode, present, id, name, point_id, point_name, structure_id}`."""
    rows = []
    for key in ALL_KEYS:
        mode = mode_for_key(key)
        cand = _find_candidate(conn, key)
        rows.append({
            "key": key,
            "mode": mode,
            "present": cand is not None,
            "id": cand["id"] if cand else None,
            "name": cand["name"] if cand else None,
            "point_id": cand["point_id"] if cand else None,
            "point_name": cand["point_name"] if cand else None,
            "structure_id": cand["structure_id"] if cand else None,
        })
    return rows


def _format_census_table(rows: list[dict]) -> str:
    headers = ("key", "mode", "present", "id", "name", "point")
    table_rows = []
    for r in rows:
        pt = (
            f"{r['point_id']} ({r['point_name']})"
            if r.get("point_id") and r.get("point_id") != r.get("id")
            else (r.get("point_id") or "-")
        )
        table_rows.append((
            str(r["key"]),
            str(r["mode"]),
            "yes" if r["present"] else "NO",
            str(r["id"] or "-"),
            str(r["name"] or "-"),
            str(pt),
        ))
    widths = [
        max(len(headers[i]), *(len(tr[i]) for tr in table_rows))
        for i in range(len(headers))
    ]
    fmt = " | ".join(f"{{:<{w}}}" for w in widths)
    sep = "-+-".join("-" * w for w in widths)
    lines = [fmt.format(*headers), sep]
    for tr in table_rows:
        lines.append(fmt.format(*tr))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Copy a world database to a temp dir and print the Open Country wilderness census."
    )
    ap.add_argument(
        "--world-db",
        required=True,
        help="Path to a world.kuzu file (or world directory). Copied to a temp dir before opening.",
    )
    ap.add_argument(
        "--census",
        action="store_true",
        help="Print the census table and missing keys.",
    )
    args = ap.parse_args(argv)

    import kuzu
    try:
        import kuzu_stmt_cache
        kuzu_stmt_cache.install()
    except Exception as exc:
        print(f"[wild_stage] warning: kuzu_stmt_cache.install() failed: {exc}", file=sys.stderr)

    from db import scenario_harness

    src_path = os.path.abspath(args.world_db)
    if not os.path.exists(src_path):
        print(f"[wild_stage] world path does not exist: {src_path}", file=sys.stderr)
        return 1

    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if work_root:
        os.makedirs(work_root, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="wild_stage_census_", dir=work_root or None)
    conn = None
    db = None
    try:
        copied_db = scenario_harness.copy_world(src_path, tmp_dir)
        if os.path.isdir(copied_db):  # copy_world answers the world DIRECTORY
            copied_db = os.path.join(copied_db, "world.kuzu")
        if os.path.normcase(os.path.abspath(copied_db)) == os.path.normcase(src_path):
            raise RuntimeError(f"refusing to open original world db: {src_path}")
        os.environ["SOVEREIGN_WORLD_DIR"] = tmp_dir
        db = kuzu.Database(copied_db)
        conn = kuzu.Connection(db)
        rows = census(conn)
        print(_format_census_table(rows))
        missing = [r["key"] for r in rows if not r["present"]]
        present_count = len(rows) - len(missing)
        print(f"\nTotal: {present_count}/{len(rows)} present, {len(missing)} missing")
        if missing:
            print("Missing keys: " + ", ".join(missing))
        else:
            print("Missing keys: (none)")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                print(f"[wild_stage] warning: conn.close() failed: {exc}", file=sys.stderr)
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                print(f"[wild_stage] warning: db.close() failed: {exc}", file=sys.stderr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
