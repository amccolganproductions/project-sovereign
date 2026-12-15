"""Economic sites of a county and their forge visibility (Package P1, Phase C2).

Single authority for which wilderness landmark Structures and Mine nodes count as
economic sites and whether a site is visible to a viewer (`is_visible`).

An existing world forged before P1 carries no `hidden_at_forge` flag in its blobs,
so every site in an old world is visible.
"""
import json
import threading

from db import pass_memo

# Wilderness landmark `Structure` kinds (`poi_generator.BIOME_LOCATIONS` plus
# Step 2's `"Iron Bog"`) that feed an industry in `econ_catalog.INDUSTRIES`:
#   mill -> ("Watermill", "Windmill")
#   fishery -> ("Fishing Shack",)
#   saltern -> ("Salt Pans",)
#   woodcutter -> ("Logging Camp",)
#   kiln -> ("Charcoal Burner's Kiln",)
#   quarry -> ("Quarry",)
#   shepherds -> ("Shepherd's Hut", "Grazing Pasture")
#   hunting_lodge -> ("Hunter's Cabin",)
#   mine (bog deposit) -> ("Iron Bog",)
ECON_KINDS = (
    "Quarry",
    "Logging Camp",
    "Salt Pans",
    "Shepherd's Hut",
    "Grazing Pasture",
    "Hunter's Cabin",
    "Charcoal Burner's Kiln",
    "Fishing Shack",
    "Watermill",
    "Windmill",
    "Iron Bog",
    "Vineyard",
)

MINE_ORES = (
    "Iron",
    "Copper",
    "Silver",
    "Gold",
    "Gemstone",
)

_ECON_KIND_SET = frozenset(ECON_KINDS)
_ECON_KINDS_BY_LEN = tuple(sorted(ECON_KINDS, key=lambda s: (-len(s), s)))
_MINE_ORE_BY_LOWER = {ore.lower(): ore for ore in MINE_ORES}
_NON_WILD_PARENTS = frozenset({
    "Settlement",
    "Village",
    "Fortification",
    "Mine",
    "Traveler's Inn",
    "Crossing",
    "Hamlet",
})


def _parse_blob(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            val = json.loads(raw)
            if isinstance(val, dict):
                return val
        except Exception:
            pass
    return {}


def _resolve_landmark_kind(name, blob):
    if blob.get("point_scene") or blob.get("wild_scene") or blob.get("unpeopled"):
        return ""
    stored = False
    for key in ("kind", "charter_subcategory"):
        val = blob.get(key)
        if isinstance(val, str) and val:
            stored = True
            if val in _ECON_KIND_SET:
                return val
    if stored:
        return ""
    text = str(name or "").strip()
    if not text:
        return ""
    if text in _ECON_KIND_SET:
        return text
    low = text.lower()
    for cand in _ECON_KINDS_BY_LEN:
        if cand.lower() in low:
            return cand
    return ""


def _resolve_mine_ore(name, blob):
    raw_ore = blob.get("ore")
    if isinstance(raw_ore, str) and raw_ore.strip():
        canon = _MINE_ORE_BY_LOWER.get(raw_ore.strip().lower())
        if canon:
            return canon
    low = f" {str(name or '').lower()} "
    for ore_low, canon in sorted(_MINE_ORE_BY_LOWER.items()):
        if f" {ore_low} mine" in low:
            return canon
    if "iron" in low:
        return "Iron"
    return ""


FOUND_KEY = "found"        # stamped on a site's blob the day it is found (P3 / legacy global stamp)
KNOWN_KEY = "known_sites"  # finance_state[KNOWN_KEY][lord_cid] -> list of site ids known to that lord (R5)


def is_visible(site_blob: dict, site_id: str, known_ids=(), worked_ids=()) -> bool:
    """True iff the site was not hidden at forge, or is found/worked, or is in `known_ids`."""
    blob = _parse_blob(site_blob)
    if not bool(blob.get("hidden_at_forge")) or bool(blob.get(FOUND_KEY)):
        return True
    return bool((site_id in worked_ids) or (site_id in known_ids))


def known_ids(state, lord_cid) -> frozenset:
    """Site ids discovered by `lord_cid` (character id, never title or county: R5). Pure."""
    if not isinstance(state, dict) or not lord_cid:
        return frozenset()
    cid = str(lord_cid).strip()
    by_lord = state.get(KNOWN_KEY) if cid else None
    items = by_lord.get(cid) if isinstance(by_lord, dict) else None
    if not isinstance(items, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(s for x in items if x for s in (str(x).strip(),) if s)


META_KEY = "known_sites_meta"  # finance_state[META_KEY][lord_cid][site_id] -> {"how", "day"} (P7: how it was found)


def known_meta(state, lord_cid) -> dict:
    """{site_id: {"how", "day"}} for what `lord_cid` knows and how he came by it. Pure; a find made before
    provenance was kept has no entry (the map then shows it without a 'how')."""
    by_lord = state.get(META_KEY) if isinstance(state, dict) else None
    m = by_lord.get(str(lord_cid or "").strip()) if isinstance(by_lord, dict) else None
    return {str(k): dict(v) for k, v in m.items() if isinstance(v, dict)} if isinstance(m, dict) else {}


def learn(state, lord_cid, site_id, how="prospect", day=0) -> bool:
    """Add `site_id` to `state[KNOWN_KEY][lord_cid]`; return True iff newly added (caller saves). The list
    stays plain ids; the first learn also records `{"how", "day"}` under `state[META_KEY]` (P7 provenance)."""
    if not isinstance(state, dict) or not lord_cid or not site_id:
        return False
    cid, sid = str(lord_cid).strip(), str(site_id).strip()
    if not cid or not sid:
        return False
    by_lord = state.get(KNOWN_KEY)
    if not isinstance(by_lord, dict):
        by_lord = {}
        state[KNOWN_KEY] = by_lord
    raw_cur = by_lord.get(cid)
    if isinstance(raw_cur, list):
        cur = raw_cur
    elif isinstance(raw_cur, (tuple, set, frozenset)):
        it = raw_cur if isinstance(raw_cur, tuple) else sorted(raw_cur, key=str)
        cur = [s for x in it if x for s in (str(x).strip(),) if s]
        by_lord[cid] = cur
    else:
        cur = []
        by_lord[cid] = cur
    if sid in cur or any(isinstance(x, str) and x.strip() == sid for x in cur):
        return False
    cur.append(sid)
    meta = state.setdefault(META_KEY, {})
    if isinstance(meta, dict):
        m = meta.setdefault(cid, {})
        if isinstance(m, dict):
            m.setdefault(sid, {"how": str(how or "prospect"), "day": int(day or 0)})
    return True


def _county_worked_site_ids(raw_blob) -> set:
    """Read worked site ids from a County blob (`works.built_sites` + `works.active.site_id`),
    matching `finance_works.works_of(blob)` without importing `finance_works`."""
    blob = _parse_blob(raw_blob)
    works = blob.get("works")
    if not isinstance(works, dict) or not works:
        return set()
    out = set()
    built_sites = works.get("built_sites")
    if isinstance(built_sites, (list, tuple, set, frozenset)):
        out.update(s for x in built_sites if x for s in (str(x).strip(),) if s)
    active = works.get("active")
    if isinstance(active, dict) and active and active.get("site_id"):
        s = str(active["site_id"]).strip()
        if s:
            out.add(s)
    return out


PASS_KEY = "_sov_sites_pass"      # (legacy name; the pass now lives in _TL below, per thread)
PLAYER_KEY = "_sov_sites_player"  # conn.__dict__: the player's id, resolved once (forget_player on succession)


# THE PASS IS THE OPENING THREAD'S OWN (first-pulse review, Neon 2026-12-04): main.py's one
# connection is shared by every request thread and the day-pass worker (tick_engine._dp_worker), so a
# pass kept on conn.__dict__ was seen - and closed - by whichever thread came next: a request's short
# read-only pass could hand a monthly sweep its own stale `state`, or end the sweep's pass mid-way.
# Keyed by connection within the thread (a probe may hold two worlds open at once).
_TL = threading.local()


def _pass(conn):
    m = getattr(_TL, "passes", None)
    e = m.get(id(conn)) if m else None
    return e[1] if e is not None and e[0] is conn else None


def begin_pass(conn, state=None):
    """P5 fix H7: a monthly pass (ruler_ai.month) reads the worked ids, the hidden candidates and each
    county's sites ONCE. The caller enters it and clears it in try/finally (end_pass): never a stale
    global. `state` is the pass's in-memory finance state (its works in progress, its known sites).
    Returns the pass's dict; visible only to the calling thread."""
    if conn is None:
        return None
    m = getattr(_TL, "passes", None)
    if m is None:
        m = _TL.passes = {}
    p = {"state": state, "county_sites": {}, "places": {}}
    m[id(conn)] = (conn, p)
    return p


def end_pass(conn):
    m = getattr(_TL, "passes", None)
    if m:
        m.pop(id(conn), None)


def preload_world_pass(conn):
    """Bulk-load every County's blob/name, 1-hop children (settlements, villages, forts, mines,
    structures, river biomes) and 2-hop structures into the open monthly pass (3 queries for the
    whole world instead of 15-25 per county). Only called by whole-world passes (ruler_ai.month)."""
    p = _pass(conn)
    if conn is None or p is None or p.get("_world_loaded"):
        return
    names = p.setdefault("names", {})
    c_blobs = {}
    children = {}
    mines = {}
    s_rows = {}
    worked_from_blobs = set()
    try:
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'}) RETURN c.id, c.name, c.blob ORDER BY c.id")
        while res.has_next():
            cid, cname, raw = res.get_next()
            cid = str(cid or "")
            if not cid:
                continue
            names[cid] = str(cname or "")
            c_blobs[cid] = _parse_blob(raw)
            children[cid] = []
            mines[cid] = []
            s_rows[cid] = []
            if raw and "works" in raw:
                worked_from_blobs.update(_county_worked_site_ids(raw))
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(n:LocationNode) "
            "WHERE n.type IN ['Settlement', 'Village', 'Fortification', 'Mine', 'Structure', 'Riverbank', 'Wetlands'] "
            "RETURN c.id, n.id, n.type, n.name, n.blob ORDER BY c.id, n.id")
        while res.has_next():
            cid, nid, ntype, nname, raw = res.get_next()
            cid = str(cid or "")
            if cid not in children:
                continue
            if nid:
                names[str(nid)] = str(nname or "")
            if ntype == "Mine":
                mines[cid].append((nid, nname, raw))
            else:
                children[cid].append((nid, ntype, nname, raw))
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
            "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
            "RETURN c.id, p.id, p.type, p.name, s.id, s.name, s.blob ORDER BY c.id, p.id, s.id")
        while res.has_next():
            cid, pid, ptype, pname, sid, sname, raw = res.get_next()
            cid = str(cid or "")
            if cid not in s_rows:
                continue
            if pid:
                names[str(pid)] = str(pname or "")
            if sid:
                names[str(sid)] = str(sname or "")
            s_rows[cid].append((pid, ptype, sid, sname, raw))
    except Exception as exc:
        print(f"[sites] world preload skipped: {exc}")
        return
    p["county_blobs"] = c_blobs
    p["county_children"] = children
    p["county_mines"] = mines
    p["struct_rows"] = s_rows
    p["_world_loaded"] = True
    st = p.get("state")
    building = (st.get("ruler_ai") or {}).get("building") if isinstance(st, dict) and isinstance(st.get("ruler_ai"), dict) else None
    for rec in (building or {}).values() if isinstance(building, dict) else ():
        if isinstance(rec, dict) and rec.get("site_id"):
            s = str(rec["site_id"]).strip()
            if s:
                worked_from_blobs.add(s)
    p["worked"] = frozenset(worked_from_blobs)


def player_id(conn) -> str:
    """The player's character id, resolved once and kept on the conn ('' when there is none).
    heir_seat.rekey drops it (forget_player) when the player passes to his heir."""
    d = getattr(conn, "__dict__", None)
    if isinstance(d, dict) and PLAYER_KEY in d:
        return d[PLAYER_KEY]
    pid = ""
    try:
        res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles "
                           "RETURN c.id, coalesce(c.is_dead, false) ORDER BY coalesce(c.is_dead, false), c.id LIMIT 1")
        if res.has_next():
            pid = str(res.get_next()[0] or "")
    except Exception as exc:
        print(f"[sites] player unread: {exc}")
        return ""
    if isinstance(d, dict):
        d[PLAYER_KEY] = pid
    return pid


def forget_player(conn):
    d = getattr(conn, "__dict__", None)
    if isinstance(d, dict):
        d.pop(PLAYER_KEY, None)


def _conn_blob_cached(slot):
    def deco(fn):
        def wrapper(conn):
            d = getattr(conn, "__dict__", None)
            try:
                import kuzu_stmt_cache as _ksc
                ok = (isinstance(d, dict) and _ksc._installed[0] and isinstance(conn, _ksc.kuzu.Connection)
                      and getattr(d.get("_sov_stmt_cache"), "tx", None) is None)
            except Exception:
                ok = False
            if not ok:
                return fn(conn)
            gen, hit = _ksc.loc_blob_gen(), d.get(slot)
            if hit is not None and hit[0] == gen:
                return list(hit[1]) if type(hit[1]) is list else hit[1]
            val = fn(conn)
            if _ksc.loc_blob_gen() == gen:
                d[slot] = (gen, list(val) if type(val) is list else val)
            return val
        return wrapper
    return deco


@pass_memo.memo("sites.county_worked", r"LocationNode|\.blob\b|\btype\b")
@_conn_blob_cached("_sov_sites_worked")
def _county_worked_ids(conn) -> frozenset:
    worked = set()
    res = conn.execute(
        "MATCH (c:LocationNode) WHERE c.type = 'County' AND c.blob CONTAINS 'works' "
        "RETURN c.blob ORDER BY c.id")
    while res.has_next():
        (raw_blob,) = res.get_next()
        worked.update(_county_worked_site_ids(raw_blob))
    return frozenset(worked)


def worked_ids(conn, state=None) -> frozenset:
    """Every site id worked NOW: `works.built_sites` or `works.active.site_id` of every county, and the
    site of every NPC work in progress (`finance_state["ruler_ai"]["building"]`, H7). Read once per
    monthly pass when one is open (begin_pass)."""
    if conn is None:
        return frozenset()
    p = _pass(conn)
    if p is not None and "worked" in p:
        return p["worked"]
    try:
        worked = set(_county_worked_ids(conn))
    except Exception as exc:
        print(f"[sites] worked_ids unread: {exc}")
        return frozenset()
    st = state if isinstance(state, dict) else (
        p["state"] if p is not None and isinstance(p.get("state"), dict) else _load_finance_state(conn))
    building = (st.get("ruler_ai") or {}).get("building") if isinstance(st.get("ruler_ai"), dict) else None
    for rec in (building or {}).values() if isinstance(building, dict) else ():
        if isinstance(rec, dict) and rec.get("site_id"):
            s = str(rec["site_id"]).strip()
            if s:
                worked.add(s)
    out = frozenset(worked)
    if p is not None:
        p["worked"] = out
    return out


def _load_finance_state(conn) -> dict:
    if conn is None:
        return {}
    try:
        from db import finance_engine as fe
        st = fe._load_state(conn)
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


@pass_memo.memo("sites.hidden_candidates",
                r"LocationNode|hidden_at_forge|found_by|worked_at_birth|\.blob\b|\btype\b")
@_conn_blob_cached("_sov_sites_hid")
def _scan_hidden_candidates(conn):
    candidates = []
    res = conn.execute(
        "MATCH (n:LocationNode) WHERE n.type IN ['Mine', 'Structure'] "
        "AND n.blob CONTAINS 'hidden_at_forge' RETURN n.id, n.blob ORDER BY n.id")
    while res.has_next():
        nid, raw = res.get_next()
        blob = _parse_blob(raw)
        if (blob.get("hidden_at_forge") and not blob.get(FOUND_KEY)
                and not blob.get("worked_at_birth")):
            candidates.append(str(nid))
    return candidates


def _hidden_candidates(conn):
    p = _pass(conn)
    if p is not None and "hid_cands" in p:
        return p["hid_cands"]
    candidates = _scan_hidden_candidates(conn)
    if p is not None:
        p["hid_cands"] = candidates
    return candidates


def hidden_ids(conn, viewer_cid=None, state=None) -> frozenset:
    """Package P3 + P5: the ids that must not reach the viewer or a prompt - every Mine or Structure
    stamped `hidden_at_forge` and not yet visible (blob[FOUND_KEY] falsy, not worked at birth, not in
    `worked_ids(conn)`, and not in `known_ids(state, viewer)`). NEVER its parent: a wilderness point is
    named for its land ("<Base> <Biome>"), not its site, and carries the local and cross-county roads;
    hiding it would erase open country and cut the road network (both diff reviews of P3, 11-15).
    Old worlds (no flag anywhere) return an empty set.
    THE VIEWER (P5 fix H1): `viewer_cid=None` is THE PLAYER (player_id, cached on the conn), so every
    map, scene, travel and talk door shows him the sites his prospectors found; `viewer_cid=""` is
    anonymous (what the world at large knows: an NPC soul's prompt facts, town_character); any other
    id is that lord. One read pass per call (`worked_ids` adds at most one county query): never per row."""
    if conn is None:
        return frozenset()
    try:
        candidates = _hidden_candidates(conn)
    except Exception as exc:
        print(f"[sites] hidden_ids unread: {exc}")
        return frozenset()
    if not candidates:
        return frozenset()
    viewer = player_id(conn) if viewer_cid is None else str(viewer_cid or "").strip()
    p = _pass(conn)
    eff_state = state if isinstance(state, dict) else (
        p["state"] if p is not None and isinstance(p.get("state"), dict) else _load_finance_state(conn))
    worked = worked_ids(conn, eff_state)
    known = known_ids(eff_state, viewer) if viewer else frozenset()
    return frozenset(nid for nid in candidates if nid not in worked and nid not in known)


SECRET_POI_KINDS = frozenset({"Bandit Hideout", "Smuggler's Cove"})


def _secret_poi_kind(name, blob) -> str:
    if blob.get("point_scene") or blob.get("wild_scene"):
        return ""
    for key in ("kind", "charter_subcategory"):
        val = blob.get(key)
        if isinstance(val, str) and val:
            return val if val in SECRET_POI_KINDS else ""
    low = str(name or "").lower()
    for cand in SECRET_POI_KINDS:
        if cand.lower() in low:
            return cand
    return ""


@pass_memo.memo("sites.secret_poi_candidates", r"LocationNode|\.blob\b|\btype\b")
@_conn_blob_cached("_sov_sites_secret")
def _scan_secret_poi_candidates(conn):
    out = []
    res = conn.execute(
        "MATCH (n:LocationNode) WHERE n.type = 'Structure' "
        "AND (coalesce(n.name, '') CONTAINS 'Hideout' OR coalesce(n.name, '') CONTAINS 'Cove' "
        "OR coalesce(n.blob, '') CONTAINS 'Hideout' OR coalesce(n.blob, '') CONTAINS 'Cove') "
        "RETURN n.id, n.name, n.blob ORDER BY n.id")
    while res.has_next():
        nid, nname, raw = res.get_next()
        s_id = str(nid or "")
        if not s_id or s_id.endswith("_scene"):
            continue
        blob = _parse_blob(raw)
        if not blob.get(FOUND_KEY) and _secret_poi_kind(nname, blob):
            out.append(s_id)
    return out


def hidden_secret_pois(conn, viewer_cid=None, state=None) -> frozenset:
    """Per-viewer hidden Bandit Hideout / Smuggler's Cove ids (same `known_sites` store; never in `hidden_ids`)."""
    if conn is None:
        return frozenset()
    try:
        p = _pass(conn)
        cands = p["secret_cands"] if (p is not None and "secret_cands" in p) else _scan_secret_poi_candidates(conn)
        if p is not None:
            p["secret_cands"] = cands
    except Exception as exc:
        print(f"[sites] hidden_secret_pois unread: {exc}")
        return frozenset()
    if not cands:
        return frozenset()
    viewer = player_id(conn) if viewer_cid is None else str(viewer_cid or "").strip()
    eff_state = state if isinstance(state, dict) else (
        p["state"] if p is not None and isinstance(p.get("state"), dict) else _load_finance_state(conn))
    known = known_ids(eff_state, viewer) if viewer else frozenset()
    return frozenset(nid for nid in cands if nid not in known)


def county_structure_rows(conn, county_id: str) -> list:
    """(p.id, p.type, s.id, s.name, s.blob) of every Structure two CONTAINS hops below the county,
    ORDER BY p.id, s.id. One read per county per monthly pass (county_sites and work_sites share it)."""
    p = _pass(conn)
    rows = p.setdefault("struct_rows", {}) if p is not None else None
    if rows is not None and county_id in rows:
        return rows[county_id]
    res = conn.execute(
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN p.id, p.type, s.id, s.name, s.blob "
        "ORDER BY p.id, s.id",
        {"cid": county_id},
    )
    out = []
    while res.has_next():
        out.append(tuple(res.get_next()))
    if rows is not None:
        rows[county_id] = out
    return out


def county_sites(conn, county_id: str) -> list[dict]:
    """Return every economic site of `county_id` (landmark Structures under its
    wilderness points and its Mine nodes) in deterministic order."""
    if conn is None or not county_id:
        return []
    p = _pass(conn)
    if p is not None and county_id in p["county_sites"]:
        return p["county_sites"][county_id]
    out = []

    for pid, ptype, sid, sname, sblob_raw in county_structure_rows(conn, county_id):
        if ptype in _NON_WILD_PARENTS:
            continue
        blob = _parse_blob(sblob_raw)
        kind = _resolve_landmark_kind(sname, blob)
        if not kind:
            continue
        hidden = bool(blob.get("hidden_at_forge", False))
        worked = bool(blob.get("worked_at_birth", not hidden))
        out.append({
            "id": sid or "",
            "kind": kind,
            "ore": "",
            "point_id": pid or "",
            "hidden_at_forge": hidden,
            "worked_at_birth": worked,
            "blob": blob,
        })

    p_mines = p.get("county_mines") if p is not None else None
    if isinstance(p_mines, dict) and county_id in p_mines:
        mine_rows = p_mines[county_id]
    else:
        res_m = conn.execute(
            "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(m:LocationNode {type: 'Mine'}) "
            "RETURN m.id, m.name, m.blob "
            "ORDER BY m.id",
            {"cid": county_id},
        )
        mine_rows = []
        while res_m.has_next():
            mine_rows.append(res_m.get_next())
    for mid, mname, mblob_raw in mine_rows:
        blob = _parse_blob(mblob_raw)
        ore = _resolve_mine_ore(mname, blob)
        hidden = bool(blob.get("hidden_at_forge", False))
        worked = bool(blob.get("worked_at_birth", not hidden))
        out.append({
            "id": mid or "",
            "kind": "Mine",
            "ore": ore,
            "point_id": "",
            "hidden_at_forge": hidden,
            "worked_at_birth": worked,
            "blob": blob,
        })

    if p is not None:
        p["county_sites"][county_id] = out
    return out


def sites_from_entries(landmarks=(), mines=()) -> list[dict]:
    """Build `county_sites`-shaped dicts from in-memory landmark and mine dicts."""
    out = []
    ordered_lms = sorted(
        (lm for lm in (landmarks or ()) if isinstance(lm, dict)),
        key=lambda x: str(x.get("id") or ""),
    )
    for lm in ordered_lms:
        blob = _parse_blob(lm.get("blob"))
        kind = _resolve_landmark_kind(lm.get("name"), blob)
        if not kind:
            continue
        hidden = bool(blob.get("hidden_at_forge", False))
        worked = bool(blob.get("worked_at_birth", not hidden))
        out.append({
            "id": str(lm.get("id") or ""),
            "kind": kind,
            "ore": "",
            "point_id": str(lm.get("point_id") or lm.get("parent") or ""),
            "hidden_at_forge": hidden,
            "worked_at_birth": worked,
            "blob": blob,
        })
    ordered_mines = sorted(
        (m for m in (mines or ()) if isinstance(m, dict)),
        key=lambda x: str(x.get("id") or ""),
    )
    for m in ordered_mines:
        blob = _parse_blob(m.get("blob"))
        ore = _resolve_mine_ore(m.get("name"), blob)
        hidden = bool(blob.get("hidden_at_forge", False))
        worked = bool(blob.get("worked_at_birth", not hidden))
        out.append({
            "id": str(m.get("id") or ""),
            "kind": "Mine",
            "ore": ore,
            "point_id": "",
            "hidden_at_forge": hidden,
            "worked_at_birth": worked,
            "blob": blob,
        })
    return out


def has_forge_site_markers(site_entry: dict) -> bool:
    """True when `site_entry` carries P1 Phase C2 forge flags or new site kinds."""
    blob = _parse_blob(site_entry.get("blob") if isinstance(site_entry, dict) else None)
    kind = site_entry.get("kind") if isinstance(site_entry, dict) else ""
    return bool(
        "hidden_at_forge" in blob
        or kind in ("Iron Bog", "Vineyard")
        or blob.get("kind") in ("Iron Bog", "Vineyard")
        or blob.get("vein")
    )


def county_exists(conn, county_id: str) -> bool:
    """True when `county_id` is a County LocationNode in `conn`."""
    if conn is None or not county_id:
        return False
    res = conn.execute(
        "MATCH (c:LocationNode {id: $cid, type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1",
        {"cid": county_id},
    )
    return bool(res.has_next())


def world_has_forged_sites(conn) -> bool:
    """True when any economic site in `conn` carries P1 Phase C2 flags or kinds."""
    if conn is None:
        return False
    if conn.__dict__.get("_sov_forged_sites_world"):
        return True
    p = _pass(conn)
    if p is not None and "forged" in p:
        return p["forged"]           # an old world answers False once per monthly pass (H7)
    if p is not None:
        p["forged"] = False
    res_m = conn.execute(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(m:LocationNode {type: 'Mine'}) "
        "RETURN m.blob ORDER BY m.id"
    )
    while res_m.has_next():
        (mblob_raw,) = res_m.get_next()
        blob = _parse_blob(mblob_raw)
        if "hidden_at_forge" in blob or blob.get("vein"):
            conn.__dict__["_sov_forged_sites_world"] = True
            return True
    res_s = conn.execute(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN p.type, s.blob ORDER BY p.id, s.id"
    )
    while res_s.has_next():
        ptype, sblob_raw = res_s.get_next()
        if ptype in _NON_WILD_PARENTS:
            continue
        blob = _parse_blob(sblob_raw)
        if "hidden_at_forge" in blob or blob.get("kind") in ("Iron Bog", "Vineyard"):
            conn.__dict__["_sov_forged_sites_world"] = True
            return True
    return False


def counties_held(conn, holder_cid) -> list:
    """Every county that is the capital of a title `holder_cid` holds, by id."""
    if conn is None or not holder_cid:
        return []
    out = []
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
            "(l:LocationNode {type: 'County'}) RETURN DISTINCT l.id ORDER BY l.id", {"c": str(holder_cid)})
        while res.has_next():
            out.append(res.get_next()[0])
    except Exception as exc:
        print(f"[sites] counties_held unread: {exc}")
    return out


_RICH_ORES = frozenset({"silver", "gold", "gemstone"})


def known_rich_sites_in_counties(conn, state, viewer_cid, county_ids) -> int:
    """How many rich sites (silver/gold/gem mines, salt pans, any with richness >= 0.6) in `county_ids`
    the viewer knows or sees worked (for P7's weighing of a county by an NPC lord). Reads `county_sites`."""
    if conn is None or not viewer_cid:
        return 0
    known = known_ids(state, viewer_cid)
    worked = worked_ids(conn, state)
    n = 0
    for cid in sorted({str(c) for c in (county_ids or ()) if c}):
        for st in county_sites(conn, cid):
            sid = st.get("id")
            blob = st.get("blob") or {}
            if not sid or not is_visible(blob, sid, known, worked):
                continue
            if (str(st.get("ore") or "").lower() in _RICH_ORES or st.get("kind") == "Salt Pans"
                    or float(blob.get("richness") or 0.0) >= 0.6):
                n += 1
    return n


# What a man riding by sees on ground that hides a site (P7 / U5): signs only, never the site's name.
_SIGNS = {
    "Iron Bog": "The water in the ditches here runs rust-red.",
    "Quarry": "Some of the stone lying about here has been worked, long ago, by a mason's tool.",
    "Salt Pans": "The ground here is crusted white, and the pools taste of brine.",
    "Logging Camp": "Old stumps stand in the thicket here, cut clean with the axe.",
    "Charcoal Burner's Kiln": "Black rings of old burning mark the ground here.",
    "Fishing Shack": "Rows of old stakes stand in the shallows here.",
    "Hunter's Cabin": "Game-trails run beaten through the brush here, and a rotted snare hangs from a bough.",
    "Shepherd's Hut": "Sheep-paths, cropped short, thread the turf here.",
    "Grazing Pasture": "The grass here grows thick and sweet, and is cropped short.",
    "Watermill": "A broken mill-race, half silted, runs by the stream here.",
    "Windmill": "A rotted post-mill's footings show in the turf here.",
    "Mine": "Spoil heaps and the slumped mouths of old adits show on the hillside here.",
    "Bandit Hideout": "Cold ash and boot-tracks lead off the path into the brush here.",
    "Smuggler's Cove": "Keel-marks drag up the shingle here, and wax drippings spot the rocks.",
}


def _wild_point_of(conn, node_id):
    """The wilderness POINT an arrival id stands for: the id itself when it is a biome point, else the
    nearest ancestor by CONTAINS that is one (a `<point>_scene_ground` room, a `<point>_scene`, a landmark
    host's `<host>_ground` room: arrival hands over rooms, never the point). None when there is none."""
    from db.open_country import BIOMES
    cur = str(node_id)
    for _ in range(5):
        res = conn.execute("MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": cur})
        if not res.has_next():
            return None
        if res.get_next()[0] in BIOMES:
            return cur
        res = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1",
                           {"i": cur})
        if not res.has_next():
            return None
        cur = res.get_next()[0]
    return None


def notice_on_walk(conn, lord_cid, point_id, day_ord, state=None, skill=None):
    """U5, the lord's own eyes: arriving on a wilderness point that hides a site he does not know, he may
    (a seeded chance by site and day, 0.15 and a little more with his stewardship) notice its signs.
    Only THE PLAYER: any other id returns None. On success the site is learned (`how="noticed"`, saved)
    and a plain line of what his eyes see is returned for the arrival's events; otherwise None. The roll is
    keyed by site and day (the same walk twice in a day rolls the same), and a find is known thereafter.
    No rng draw: its own h01. The line names the signs, never the site."""
    if conn is None or not lord_cid or not point_id:
        return None
    try:
        if str(lord_cid) != player_id(conn):
            return None
        pid = _wild_point_of(conn, str(point_id))
        if not pid:
            return None
        rows = []
        res = conn.execute(
            "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Structure', 'Mine'] "
            "AND s.blob CONTAINS 'hidden_at_forge' RETURN s.id, s.name, s.blob ORDER BY s.id", {"p": pid})
        while res.has_next():
            rows.append(res.get_next())
        # a forged Mine is never CONTAINED by a point: the county holds it and a road ties it to the nearest point
        res = conn.execute(
            "MATCH (p:LocationNode {id: $p})-[:HAS_ROAD]->(s:LocationNode {type: 'Mine'}) "
            "WHERE s.blob CONTAINS 'hidden_at_forge' RETURN DISTINCT s.id, s.name, s.blob ORDER BY s.id", {"p": pid})
        seen = {r[0] for r in rows}
        while res.has_next():
            r = res.get_next()
            if r[0] not in seen:
                rows.append(r)
        sec_rows, sec_seen = [], set()
        for q in (
            "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id, s.name, s.blob ORDER BY s.id",
            "MATCH (p:LocationNode {id: $p})-[:HAS_ROAD]->(s:LocationNode {type: 'Structure'}) RETURN DISTINCT s.id, s.name, s.blob ORDER BY s.id",
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode {id: $p}) MATCH (c)-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN DISTINCT s.id, s.name, s.blob ORDER BY s.id",
        ):
            res = conn.execute(q, {"p": pid})
            while res.has_next():
                r = res.get_next()
                if r[0] and r[0] not in sec_seen and not str(r[0]).endswith("_scene") and _secret_poi_kind(r[1], _parse_blob(r[2])):
                    sec_seen.add(r[0]); sec_rows.append(r)
        if not rows and not sec_rows:
            return None
        from db import finance_engine as fe
        st = state if isinstance(state, dict) else fe._load_state(conn)
        hidden = hidden_ids(conn, viewer_cid=str(lord_cid), state=st) if rows else frozenset()
        stw = skill if skill is not None else fe.stewardship_of(conn, str(lord_cid))
        chance = min(0.30, 0.15 + 0.005 * max(0, int(stw or 0)))
        from db.alliances import h01
        for sid, sname, raw in rows:
            if sid not in hidden:
                continue
            blob = _parse_blob(raw)
            kind = _resolve_landmark_kind(sname, blob)
            if not kind and (blob.get("ore") or "mine" in str(sname or "").lower()):
                kind = "Mine"
            if h01(f"notice|{sid}|{int(day_ord)}") >= chance:
                continue
            if learn(st, str(lord_cid), sid, how="noticed", day=int(day_ord)):
                fe._save_state(conn, st)
                return _SIGNS.get(kind, "Something about the ground here is not as it first looked.")
        hidden_sec = hidden_secret_pois(conn, viewer_cid=str(lord_cid), state=st) if sec_rows else frozenset()
        for sid, sname, raw in sec_rows:
            if sid not in hidden_sec or h01(f"notice|{sid}|{int(day_ord)}") >= chance:
                continue
            kind = _secret_poi_kind(sname, _parse_blob(raw))
            if learn(st, str(lord_cid), sid, how="noticed", day=int(day_ord)):
                fe._save_state(conn, st)
                return _SIGNS.get(kind, "Something about the ground here is not as it first looked.")
    except Exception as exc:
        print(f"[sites] notice_on_walk skipped: {exc}")
    return None
