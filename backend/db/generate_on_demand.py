"""
On-demand tier-3 settlement materialization.

Importable service (used by world_api's /api/world/settlement/{id}) plus the
original CLI entry point. The layout geometry is deterministic per settlement
(seeded from its map coordinates in poi_generator), so it can be regenerated
for settlements whose structures already exist in KuzuDB but whose layout
JSON file has been lost.

Historical note: the old script called generate_house_interior with 10 args
while the signature takes 11 (parent_id) — it would crash with a TypeError.
parent_id is the settlement id; it wires each building's entrance room to the
outdoors via CONNECTS_TO (the "front door" edge). Fixed here.
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import sys
import os
import json
import re
import uuid
import random
import zlib
import math

# Allow flat imports when loaded either as db.generate_on_demand or as a script
from db.poi_generator import generate_blob_and_buildings, generate_house_interior
from db.poi_generator import (MARKET_SLOT, NON_ENTERABLE_SHAPES, assign_charter_slots,
                              slot_kin, slot_takes)
from db.settlement_charter import SettlementCharter
from db import world_paths
from db import religion
from db import religion_catalog
from db import religion_geography
from db import venues
from db import open_country
from db import town_layout
from db import town_plots

ASSETS_TIER3_DIR = world_paths.tier3_dir()


def _tier3():
    """The world's tier3 dir: the one resolved when this module was imported (ASSETS_TIER3_DIR;
    a probe may point it elsewhere on purpose). NOT world_paths.tier3_dir() per call: tried on the
    first-pulse branch (11-24) and world_fold_probe went red 3 runs in 4 (the household starved
    after the fold; 2 of 2 green once reverted). The forge child imports this with its own
    SOVEREIGN_WORLD_DIR already set, so the import-time dir is the forging world's."""
    return ASSETS_TIER3_DIR


def layout_path(settlement_id):
    return os.path.join(_tier3(), f"{settlement_id}_layout.json")


def load_cached_layout(settlement_id):
    p = layout_path(settlement_id)
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def save_layout(settlement_id, layout_dict):
    from db.castle_plan import _resave_plan
    _resave_plan(settlement_id, layout_dict, "layout", path=layout_path(settlement_id), indent=2, raise_err=True)


# --- (PLAN_CT2 T4b) a town that lays out its castle: the fort and the town are ONE outdoor place -------------------
# Only a T2 layout (features[castle] with `lots` and `keep_door`: db/town_castle) links them; every other town and
# every fort (a lone castle, a rule-1 seat, an apart castle the town did not lay out) answers None, as before.
_CASTLE_FEAT = {}     # town id -> ((mtime_ns, size), features[castle] or None): read again when the layout file changes


def _town_castle_feat(town_id, estate_fort=False):
    """`estate_fort` (PLAN_ESTATES E5a): town_id is a FORT whose stored estate layout (tier3/est_<fort>.json) is read."""
    from db import estate as _est
    if estate_fort and not os.path.exists(_est.heightmap_path(town_id)):
        return None
    try:
        st = os.stat(_est.layout_path(town_id) if estate_fort else layout_path(town_id))
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    ck = ("est", town_id) if estate_fort else town_id
    hit = _CASTLE_FEAT.get(ck)
    if hit is not None and hit[0] == key:
        return hit[1]
    feat = None
    try:
        lay = (_est.load_layout(town_id) if estate_fort else load_cached_layout(town_id)) or {}
        feat = next((f for f in lay.get("features") or []
                     if f.get("kind") == "castle" and "lots" in f and f.get("keep_door") and f.get("fort_id")), None)
    except Exception:
        feat = None
    _CASTLE_FEAT[ck] = (key, feat)
    return feat


def castle_link_for_fort(fort_id, blob):
    """`castle_link` for a Fortification whose blob is already in hand (0 Kuzu queries)."""
    try:
        b = json.loads(blob) if isinstance(blob, str) else (blob or {})
    except Exception:
        return None
    b = b if isinstance(b, dict) else {}
    from db import estate as _est
    if _est.marked(b.get("setting"), b.get("town_joint") or b.get("town_fit_pre")):      # (review: as estate._fort)
        # (PLAN_ESTATES E5a) an estate fort IS its own town: town_id == fort_id, the stored estate layout its town layout
        feat = _town_castle_feat(str(fort_id), estate_fort=True)
        return ({"town_id": str(fort_id), "fort_id": str(fort_id), "feat": feat, "estate": True}
                if feat is not None and str(feat.get("fort_id")) == str(fort_id) else None)
    tid = ((b.get("town_joint") or {}).get("seat_town_id") or (b.get("town_fit_pre") or {}).get("seat_town_id")
           or b.get("seat_town_id"))
    feat = _town_castle_feat(str(tid)) if tid else None
    if feat is None or str(feat.get("fort_id")) != str(fort_id):
        return None
    return {"town_id": str(tid), "fort_id": str(fort_id), "feat": feat}


def castle_link(conn, node_id):
    """{"town_id", "fort_id", "feat"} when `node_id` (a town or a fort) is one half of a town that draws its castle
    (module note above), else None. Read-only: two cheap reads on a town, one blob on a fort."""
    row = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob", {"id": str(node_id)})
    if not row.has_next():
        return None
    typ, blob = row.get_next()
    if typ in ("Settlement", "Village"):
        feat = _town_castle_feat(str(node_id))
        return ({"town_id": str(node_id), "fort_id": str(feat["fort_id"]), "feat": feat} if feat is not None else None)
    if typ != "Fortification":
        return None
    return castle_link_for_fort(node_id, blob)


SHARED_ARC_M = 1.5    # m: a ring wall/gate lot whose centre lies this near the town wall's shared arc lies ON it (`on_arc`)


def _on_arc(b, arc_line, pt):
    """Does ring lot `b` (centre `pt`, the town's metres) lie on the shared arc? A tower's centre sits ~w/2 inside the
    arc (the ward outline traces the tower's rim), so a tower is tested at w/2 + 1.0 as town_plan does."""
    r = float(b.get("w") or 0.0) / 2.0 + 1.0 if b.get("shape") == "tower" else SHARED_ARC_M
    return arc_line.distance(pt) <= r


def _fort_works_built(conn, fort_id):
    try:
        from db import finance_works as fw
        row = fw._one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) WHERE c.type = 'County' RETURN c.blob", {"f": str(fort_id)})
        return (fw.works_of(fw._blob_of(row[0])).get("built") or None) if row else None
    except Exception:
        return None


def raise_built_walls(conn, fort_id):
    """(T4b review) A town castle whose walls work finished while its town was unvisited (an NPC lord's) never raised
    them: on first serve, if its county's works hold "walls" and the layout still holds the reserved line, raise now.
    True when raised. Never raises."""
    try:
        from db import finance_works as fw, castle_envelope
        row = fw._one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                            "WHERE c.type = 'County' RETURN c.blob", {"f": str(fort_id)})
        lvl = castle_envelope.walls_level(fw.works_of(fw._blob_of(row[0])).get("built") or {}) if row else 0
        return bool(lvl) and (raise_castle_walls(conn, fort_id, lvl) or raise_lone_castle_walls(conn, fort_id, lvl))
    except Exception as exc:
        print(f"[castle_walls] {fort_id}: built walls not raised: {exc}")
        return False


def raise_castle_walls(conn, fort_id, level=1):
    """(PLAN_CT2 T4b) A town castle's walls WORK finished (finance_works.after_built): its grounds layout - the one store the
    town's castle view reads - gains the curtain on the reserved line (castle_grounds, `works_built`): the ring's lots are
    APPENDED (no slot index moves), `curtain_level` stamped, `reserved_curtain` (the line the palisade stands on) dropped.
    The stretch lying on the town wall's SHARED ARC (CT-6: the town pays it) is flagged `on_arc`: served only while the
    town's wall is unbuilt (the castle's work then builds the whole ring); a built town wall draws it (world_api).
    Only an unwalled-at-birth castle that a town lays out (castle_link) whose layout holds no curtain yet; any other fort
    answers False and nothing changes. Outside any transaction (a big STRING SET)."""
    link = castle_link(conn, fort_id)
    if link is None:
        return False
    from db import castle_grounds as cg
    from db.castle_plan import load_cached_plan
    lay, _gen = ensure_poi_grounds_layout(conn, fort_id)     # (first: it caches the plan and the fit this reads)
    plan = load_cached_plan(fort_id)
    if not isinstance(plan, dict) or plan.get("curtain"):
        return False
    lvl = max(1, int(level or 1))
    if lay.get("curtain_level"):
        if int(lay["curtain_level"]) >= lvl:
            return False
        lay["curtain_level"] = lvl
        save_layout(fort_id, lay)
        return True
    if not lay.get("reserved_curtain"):
        return False
    new = cg.build_castle_grounds_layout(fort_id, fort_id, 0.0, 0.0, plan=plan, works_built={"walls": {"level": lvl}})
    if not new.get("curtain_level"):
        return False
    key = lambda b: (b.get("name"), round(float(b["x"]), 1), round(float(b["z"]), 1))   # noqa: E731
    old = {key(b) for b in lay.get("buildings") or []}
    ring = [b for b in new.get("buildings") or [] if key(b) not in old and b.get("shape") in ("wall", "tower", "gate")]
    arc = (link["feat"].get("shared") or {}).get("arc") or []
    if len(arc) >= 2 and ring:
        from shapely.geometry import LineString, Point
        al, shift = LineString(arc), ((plan.get("site") or {}).get("shift"))
        for b in ring:      # (the stretch the town's wall may own is FLAGGED, not dropped: _town_castle_view decides)
            if _on_arc(b, al, Point(*castle_to_town(link["feat"], lay, shift, b["x"], b["z"]))):
                b["on_arc"] = True
    for b in ring:
        b["town_ring"] = True
    lay["buildings"] = list(lay.get("buildings") or []) + ring
    lay["curtain_level"] = lvl
    lay.pop("reserved_curtain", None)
    lay.pop("reserved_curtain_fallback", None)
    save_layout(fort_id, lay)
    return True


def raise_lone_castle_walls(conn, fort_id, level=1, layout=None):
    """Raise or upgrade a non-estate lone fort's stone curtain (level 1..3), preserving slot indices."""
    if conn is not None and castle_link(conn, fort_id) is not None:
        return False
    from db import castle_grounds as cg
    from db.castle_plan import load_cached_plan
    lay = layout if isinstance(layout, dict) else load_cached_layout(fort_id)
    if lay is None:
        lay, _gen = ensure_poi_grounds_layout(conn, fort_id)
    plan = load_cached_plan(fort_id)
    if not isinstance(plan, dict):
        return False
    lvl = max(1, int(level or 1))
    if plan.get("curtain") or lay.get("curtain_level"):
        if int(lay.get("curtain_level") or 1) >= lvl:
            return False
        lay["curtain_level"] = lvl
        save_layout(fort_id, lay)
        return True
    if not lay.get("reserved_curtain"):
        return False
    new = cg.build_castle_grounds_layout(fort_id, fort_id, 0.0, 0.0, plan=plan, works_built={"walls": {"level": lvl}})
    if not new.get("curtain_level"):
        return False
    key = lambda b: (b.get("name"), round(float(b["x"]), 1), round(float(b["z"]), 1))   # noqa: E731
    old = {key(b) for b in lay.get("buildings") or []}
    ring = [b for b in new.get("buildings") or [] if key(b) not in old and b.get("shape") in ("wall", "tower", "gate")]
    lay["buildings"] = list(lay.get("buildings") or []) + ring
    lay["curtain_level"] = lvl
    lay.pop("reserved_curtain", None)
    lay.pop("reserved_curtain_fallback", None)
    save_layout(fort_id, lay)
    return True


def castle_lot_map(fort_layout, feat):
    """[(the town's castle lot, its slot index in the fort's layout or None)], by name and size in order (the two
    gardens differ in size). The Keep is no lot here (it has its own record)."""
    slots, used, out = (fort_layout or {}).get("buildings") or [], set(), []
    for lot in feat.get("lots") or []:
        hit = None
        for i, s in enumerate(slots):
            if (i not in used and s.get("name") == lot.get("name") and s.get("name") != "Keep"
                    and abs(float(s.get("w") or 0) - float(lot.get("w") or 0)) < 0.01
                    and abs(float(s.get("l") or 0) - float(lot.get("l") or 0)) < 0.01):
                hit = i
                break
        if hit is not None:
            used.add(hit)
        out.append((lot, hit))
    return out


def castle_to_town(feat, fort_layout, shift, x, z):
    """A point of the fort's grounds layout in the TOWN's metres (town_castle.place's turn about the placement)."""
    S = float(fort_layout.get("size") or 0)
    sh = shift or [0.0, 0.0]
    rx, rz = float(x) - S / 2.0 - float(sh[0]), float(z) - S / 2.0 - float(sh[1])
    a = math.radians(float(feat.get("turn_deg") or 0.0) % 360.0)
    return [round(float(feat["x"]) + math.cos(a) * rx - math.sin(a) * rz, 2),
            round(float(feat["z"]) + math.sin(a) * rx + math.cos(a) * rz, 2)]


def castle_door_of(conn, link, structure_id):
    """Where a fort structure's door stands in the TOWN's metres: {"sill", "stand"} for the Keep, {"sill"} for an
    outbuilding (its lot's door), else None. For the way out of a keep or a lot onto the town's streets."""
    lay = load_cached_layout(link["fort_id"]) or {}
    slots = lay.get("buildings") or []
    idx = next((i for i, s in enumerate(slots) if structure_id and s.get("structure_id") == structure_id), None)
    if idx is None:
        return None
    if slots[idx].get("name") == "Keep":
        kd = link["feat"].get("keep_door") or {}
        return {"sill": kd.get("sill"), "stand": kd.get("stand")}
    for lot, i in castle_lot_map(lay, link["feat"]):
        if i == idx and lot.get("door"):
            return {"sill": lot["door"]}
    return None


def materialize_fort_lot(conn, town_id, fort_id, lot_index, populate=True):
    """A castle lot drawn in the town scene is the FORT's: it rises under the fort (materialize_single_lot's fort path,
    `lot_index` an index of the fort's layout, which holds the town's lots as it reads them), never as a house under the town.
    -> (structure_id, generated)."""
    link = castle_link(conn, town_id)
    if link is None or link["fort_id"] != str(fort_id):
        raise ValueError(f"{fort_id} is no castle of {town_id}")
    return materialize_single_lot(conn, link["fort_id"], lot_index, populate=populate)


DOCKS_LOT_W, DOCKS_LOT_L = 12.0, 24.0       # a quay lot (test_tier3_voronoi.BUILDING_CATALOG 'Docks' min 10x20)


def ensure_docks_slot(settlement_id, layout_dict):
    """A COASTAL TOWN OR CITY'S LAYOUT HAS A LOT NAMED "Docks" (take-ship). New layouts get one at
    the draw (VoronoiLayoutGenerator._ensure_docks_lot); this is the same guarantee for a layout
    ALREADY CACHED by an older world (the lazy pattern of reeves.reeve_of / shire_session.sheriff_of:
    stamped on first ask, no migration, no revision bump). Idempotent: a layout with a Docks lot, a
    river-only or inland town, a village (its boathouse) are left alone and cost a dict lookup.

    Writes nothing but `layout_dict` (the caller saves it). Where the lot goes, from the town's own
    heightmap (water = the same <0.05 the layout drew its sea with):
      1. the FREE lot (no structure raised on it) nearest the water that holds the Docks' footprint,
         renamed "Docks" - an un-raised town takes it as the charter's Docks;
      2. else (every lot already raised - the town is built) a NEW lot APPENDED at the end of the
         lot list (every existing lot keeps its index, which the click-to-enter path reads) on the
         dry ground nearest the water that clears every existing building by 4 m.
    Returns True when the layout changed."""
    name = str(layout_dict.get("name") or "")
    if not layout_dict.get("has_coast") or not (name.startswith("Town_") or name.startswith("City_")):
        return False
    slots = layout_dict.setdefault("buildings", [])
    if any(s.get("name") == "Docks" for s in slots):
        return False
    size = int(layout_dict.get("size") or 0)
    hp = os.path.join(_tier3(), f"{settlement_id}_heightmap.bin")
    if size <= 0 or not os.path.exists(hp):
        print(f"[docks] {settlement_id}: no heightmap, no Docks lot made")
        return False
    try:
        import numpy as np
        import scipy.ndimage
        raw = np.fromfile(hp, dtype=np.float32)
        if raw.size != size * size:
            return False
        water = raw.reshape(size, size) < 1.5            # hmap*30 < 0.05*30
        if not water.any():
            return False
        dist = scipy.ndimage.distance_transform_edt(~water)
    except Exception as exc:
        print(f"[docks] {settlement_id}: heightmap unread ({exc})")
        return False

    def d_at(x, z):
        return float(dist[max(0, min(size - 1, int(z))), max(0, min(size - 1, int(x)))])

    best = None
    for i, s in enumerate(slots):
        if s.get("structure_id") or s.get("shape") in NON_ENTERABLE_SHAPES:
            continue
        if s.get("name") not in ("Small House", "Big House", "House"):
            continue
        short, long_ = min(s.get("w", 0), s.get("l", 0)), max(s.get("w", 0), s.get("l", 0))
        if short < 10 or long_ < 20:
            continue
        key = (d_at(s["x"], s["z"]), -(s["w"] * s["l"]), i)
        if best is None or key < best[0]:
            best = (key, i)
    if best is not None:
        s = slots[best[1]]
        s["name"] = "Docks"
        s["shape"] = "rect"
        s["district"] = "Port"
        print(f"[docks] {settlement_id}: lot {best[1]} is now the Docks")
        return True

    # Every lot is raised: a new lot on the shore, clear of the buildings that stand there.
    boxes = [(s["x"], s["z"], max(s.get("w", 0), s.get("l", 0)) / 2.0 + 4.0 + max(DOCKS_LOT_W, DOCKS_LOT_L) / 2.0)
             for s in slots if s.get("shape") not in ("wall", "moat")]
    band = (dist > 8.0) & (dist < 40.0)                 # dry ground a quay's width back from the water
    ys, xs = np.nonzero(band)
    if xs.size == 0:
        return False
    order = np.lexsort((xs, ys, dist[ys, xs]))          # nearest the water first, then a stable order
    gy, gx = np.gradient(dist.astype(np.float32))
    for k in order[:3000:5]:
        x, z = float(xs[k]), float(ys[k])
        if any((x - bx) ** 2 + (z - bz) ** 2 < r * r for bx, bz, r in boxes):
            continue
        # the quay faces the water: the long side runs along the shore, i.e. across the gradient
        ang = float(np.degrees(np.arctan2(gy[int(z), int(x)], gx[int(z), int(x)]))) + 90.0
        slots.append({"x": x, "z": z, "name": "Docks", "district": "Port",
                      "w": DOCKS_LOT_W, "l": DOCKS_LOT_L, "angle": ang, "shape": "rect",
                      "structure_id": ""})
        print(f"[docks] {settlement_id}: a Docks lot appended on the shore at ({x:.0f}, {z:.0f})")
        return True
    return False


def _fetch_settlement(conn, settlement_id, types=("Settlement", "Village")):
    res = conn.execute(
        "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.x, s.y, s.elevation, s.blob",
        {"id": settlement_id},
    )
    if not res.has_next():
        raise LookupError(f"Location {settlement_id} not found in database")
    s_name, s_type, sx, sy, s_elevation, s_blob_str = res.get_next()
    if s_type not in types:
        raise ValueError(f"Node {settlement_id} is of type {s_type}, not one of {types}")
    s_blob = json.loads(s_blob_str) if s_blob_str else {}
    return s_name, s_type, sx, sy, s_elevation, s_blob


def is_city(s_name, s_blob):
    """A Settlement is a City by its stored kind (blob.kind, new worlds); an old
    world's has none and is told by "City" in its name, as it always was."""
    kind = s_blob.get("kind") if isinstance(s_blob, dict) else None
    if kind:
        return kind == "City"
    return "City" in (s_name or "")


def _generate_layout_geometry(conn, settlement_id):
    """Regenerate the deterministic layout for a settlement (no DB writes)."""
    s_name, s_type, sx, sy, s_elevation, s_blob = _fetch_settlement(conn, settlement_id)
    mult = 2.0 if is_city(s_name, s_blob) else 1.0
    # A place with a setting (new worlds, settlement-setting epic) is laid out
    # with its REAL King's Road and its own ground (on_hills); its has_* flags
    # are the corrected ones already. An old world's place has no setting and
    # is laid out exactly as before (no King's Road, has_mountain for hills).
    setting = s_blob.get("setting") if isinstance(s_blob, dict) else None
    kings_road, on_hills = None, None
    if isinstance(setting, dict):
        kings_road = setting.get("kings_road")
        on_hills = bool(setting.get("on_hills"))

    def _v1():
        _rings, _bldgs, _roads, v1_layout = generate_blob_and_buildings(
            sx, sy, s_type, mult, [], None,
            s_blob.get("has_river", False), s_blob.get("has_sea", False),
            s_blob.get("has_mountain", False), s_blob.get("has_forest", False),
            s_blob.get("has_plains", False), settlement_id, kings_road,
            is_detailed=True, on_hills=on_hills,
        )
        return v1_layout

    # THE ONE BRANCH (db/town_layout.draw): a place stamped layout_version 2 (a new world) is
    # drawn by db/town_plan, exactly as the forge drew it; every other place by the call above,
    # unchanged.
    layout_dict = town_layout.draw(settlement_id, s_type, s_blob, _v1, name=s_name)
    if not layout_dict:
        raise RuntimeError(f"Failed to generate layout_dict for {settlement_id}")
    return s_name, s_type, sx, sy, s_elevation, s_blob, layout_dict


def existing_structures(conn, settlement_id):
    """All Structure children of a settlement, with parsed blobs."""
    res = conn.execute(
        """
        MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)
        WHERE b.type = 'Structure'
        RETURN b.id, b.name, b.local_x, b.local_y, b.width, b.height, b.blob
        """,
        {"id": settlement_id},
    )
    out = []
    while res.has_next():
        bid, name, lx, ly, w, h, blob = res.get_next()
        try:
            blob_dict = json.loads(blob) if blob else {}
        except (TypeError, ValueError):
            blob_dict = {}
        out.append(
            {
                "id": bid,
                "name": name,
                "local_x": lx,
                "local_y": ly,
                "width": w,
                "height": h,
                "blob": blob_dict,
            }
        )
    return out


# NON_ENTERABLE_SHAPES now lives in poi_generator (imported above; the forge's
# charter matcher reads it too). "moat": a cached layout's old inner-moat lots
# (castle_grounds, before the water moved out beyond the curtain —
# db/castle_moat.py) are water, not a building: no door, no spur into them,
# never materialized.


def _structure_subcategory(st):
    """What a structure IS, for matching it to a lot: its charter subcategory,
    else (a structure with no blob) its name."""
    return (st.get("blob") or {}).get("charter_subcategory") or st.get("name") or ""


def _match_structures_into_layout(layout_dict, structures):
    """
    Re-attach pre-existing structure ids to regenerated layout slots. The
    geometry is deterministic, so a same-name slot at (almost) the same local
    position is the same building. Never onto a lot `slot_takes` refuses: the
    Market's lot holds the market alone, a hall lot a hall (WP-D) — the
    distance rule alone glued a Town Hall standing beside the square onto it.
    Returns how many were attached.
    """
    attached = 0
    if town_layout.is_v2_layout(layout_dict):
        # A v2 layout places each charter building itself (roster_index), and a v2 structure
        # carries its charter index: the same building goes back on the same slot, exactly.
        by_ri = {s.get("roster_index"): s for s in layout_dict["buildings"]
                 if s.get("roster_index") is not None}
        rest = []
        for st in structures:
            ci = (st.get("blob") or {}).get("charter_index")
            slot = by_ri.get(ci) if ci is not None else None
            if slot is not None and not slot["structure_id"]:
                slot["structure_id"] = st["id"]
                attached += 1
            else:
                rest.append(st)
        structures = rest
    for st in structures:
        target = _structure_subcategory(st)
        best, best_score = None, None
        for slot in layout_dict["buildings"]:
            if slot["structure_id"]:
                continue
            if slot.get("shape") in NON_ENTERABLE_SHAPES:
                continue  # an orphan must never be glued into a wall
            if not town_layout.has_door(slot):
                continue  # a spare, fallen or burnt plot holds no building to glue onto
            if not slot_takes(slot["name"], target):
                continue
            # a structure with no recorded position (seen 11-14 on a real town: local_x None)
            # is matched by kind alone; it used to raise TypeError and abort the whole layout
            if st.get("local_x") is None or st.get("local_y") is None:
                d2 = 0.0
            else:
                d2 = (slot["x"] - st["local_x"]) ** 2 + (slot["z"] - st["local_y"]) ** 2
            score = d2 if slot_kin(slot["name"]) == slot_kin(target) else d2 * 25.0  # strongly prefer name matches
            if best_score is None or score < best_score:
                best_score, best = score, slot
        if best is not None:
            best["structure_id"] = st["id"]
            attached += 1
    return attached


def _heal_market_lots(buildings, by_id):
    """THE MARKET'S LOT HOLDS THE MARKET (bug inbox 11-09, WP-D): a cached layout
    whose Market lot is linked to something else (every further town of a rich
    county forged before the fix: the Town Hall on the Market lot, the Market
    Square on the Cathedral lot). The tenant is taken off the Market lot; the
    market, when it stands on another lot, moves onto its own; the tenant goes to
    a free lot of its own kind, nearest first, else to the lot the market left (a
    swap: no third lot is touched), else it is left for the orphan pass, which
    never puts it back on the Market lot. Links only: the layout json is a cache,
    the world is not touched. Returns how many Market lots were healed."""
    healed = 0
    for i, slot in enumerate(buildings):
        sid = slot.get("structure_id")
        if slot.get("name") != MARKET_SLOT or not sid or sid not in by_id:
            continue
        sub = _structure_subcategory(by_id[sid])
        if sub == MARKET_SLOT:
            continue
        market_at = next(
            (j for j, s in enumerate(buildings)
             if j != i and s.get("name") != MARKET_SLOT and s.get("structure_id") in by_id
             and _structure_subcategory(by_id[s["structure_id"]]) == MARKET_SLOT), None)
        own = sorted(
            (j for j, s in enumerate(buildings)
             if not s.get("structure_id") and s.get("shape") not in NON_ENTERABLE_SHAPES
             and town_layout.has_door(s)
             and s.get("name") != MARKET_SLOT and slot_kin(s.get("name")) == slot_kin(sub)),
            key=lambda j: ((buildings[j]["x"] - slot["x"]) ** 2 + (buildings[j]["z"] - slot["z"]) ** 2, j))
        slot["structure_id"] = ""
        if market_at is not None:
            slot["structure_id"] = buildings[market_at]["structure_id"]
            buildings[market_at]["structure_id"] = ""
        if own:
            buildings[own[0]]["structure_id"] = sid
        elif market_at is not None:
            buildings[market_at]["structure_id"] = sid
        healed += 1
    return healed


# Layout lot archetypes that hold a family rather than a trade.
RESIDENTIAL_SLOTS = {
    "Small House", "Big House", "Large Farm House", "Farmhouse", "Farmstead",
    "Cottage", "Longhouse",
}


def _current_game_date(conn):
    res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    return res.get_next()[0] if res.has_next() else None


def _insert_nodes_edges(conn, new_nodes, new_edges):
    stmt_node = """
        CREATE (l:LocationNode {
            id: $id, name: $name, type: $type, x: $x, y: $y, elevation: $elevation,
            local_x: $local_x, local_y: $local_y, width: $width, height: $height,
            z_level: $z_level, polygon: $polygon, footprint: '', blob: $blob,
            visual_buildings: '', visual_roads: ''
        })
    """
    for n in new_nodes:
        conn.execute(
            stmt_node,
            {
                "id": n["id"],
                "name": n["name"],
                "type": n["type"],
                "x": float(n["x"]),
                "y": float(n["y"]),
                "elevation": float(n["elevation"]),
                "local_x": float(n["local_x"]),
                "local_y": float(n["local_y"]),
                "width": float(n["width"]),
                "height": float(n["height"]),
                "z_level": int(n["z_level"]),
                "polygon": n.get("polygon") or "",
                "blob": json.dumps(n.get("blob")) if n.get("blob") else "",
            },
        )
    for e in new_edges:
        if e["type"] == "CONTAINS":
            conn.execute(
                """
                MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid})
                CREATE (a)-[:CONTAINS]->(b)
                """,
                {"fid": e["from"], "tid": e["to"]},
            )
        elif e["type"] == "CONNECTS_TO":
            path_str = e.get("path")
            if path_str is None:
                path_str = ""
            conn.execute(
                """
                MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid})
                CREATE (a)-[:CONNECTS_TO {locked: $locked, lock_dc: $lock_dc, path: $path, kind: $kind}]->(b)
                """,
                {
                    "fid": e["from"],
                    "tid": e["to"],
                    "locked": e.get("locked", False),
                    "lock_dc": int(e.get("lock_dc", 0)),
                    "path": path_str,
                    "kind": e.get("kind") or "normal",
                },
            )
    # INVENTORY / ADJACENCY INVALIDATION: Newly materialised rooms and their
    # CONNECTS_TO edges are now live in Kuzu. Invalidate the in-memory door
    # and building-topology caches so navigation immediately sees the new paths.
    try:
        from db import sneak_state
        sneak_state.clear_cache()
    except Exception:
        pass
    try:
        from db import idle_engine
        idle_engine.clear_topology_cache()
    except Exception:
        pass



def _keep_fort_housed(conn, structure_id):
    """True when the Fortification containing this Keep already holds a household
    (household_generator._residents). Callers ensure the household BEFORE they populate."""
    try:
        r = conn.execute("MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(b:LocationNode {id: $id}) "
                         "RETURN f.id", {"id": structure_id})
        if not r.has_next():
            return False
        fid = r.get_next()[0]
        from db.household_generator import _residents
        if _residents(conn, fid):
            return True
        # a RULED fort counts as housed even if the household ensure failed transiently
        # (bugs-1124 round 2): only a truly unruled, unhouseholded keep gets the stub
        from db.household_roles import lord_of_keep
        return bool(lord_of_keep(conn, fid))
    except Exception:
        return False


def _ensure_fort_household(conn, fort_id):
    """household_generator.ensure_castle_household, OUTSIDE any transaction (it forbids one),
    never failing the caller (as ensure_poi_structures guards it)."""
    try:
        from db.household_generator import ensure_castle_household
        ensure_castle_household(conn, fort_id)
    except Exception as exc:
        print(f"[household] ensure failed for {fort_id}: {exc}")

def _stamp_ever_staffed(conn, structure_id):
    try:
        r = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": str(structure_id)})
        raw = r.get_next()[0] if r.has_next() else ""
        blob = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
        if isinstance(blob, dict) and blob.get("ever_staffed") is not True:
            blob["ever_staffed"] = True
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": str(structure_id), "b": json.dumps(blob)})
    except Exception:
        pass


def _populate_farmstead_family(conn, structure_id, current_date, seed_key=None):
    """Seat a real peasant farming family (Farmer head + spouse/kin via generate_placeholder_household),
    honoring ever_staffed / keeper_vacant so a vacated farmstead never respawns."""
    import random as _rnd, zlib as _zl
    from db import placeholder_generator as _pg, religion as _rel, workplace as _wp
    from db.physique import SECULAR as _NO_FAITH
    _r = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
    _bl = _wp._blob(_r.get_next()[0]) if _r.has_next() else {}
    if _bl.get("ever_staffed") or _bl.get("keeper_vacant"):
        return
    _sk = str(seed_key or f"{structure_id}|farmstead")
    _rng = _rnd.Random(_zl.crc32(_sk.encode("utf-8")) & 0xFFFFFFFF)
    _hid = "ch_%08x" % (_zl.crc32(f"{_sk}|head".encode("utf-8")) & 0xFFFFFFFF)
    if conn.execute("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _hid}).has_next():
        _hid = str(uuid.uuid4())
    _gen = _rng.choice(["Male", "Female"])
    _name = f"{_rng.choice(_pg.MALE_NAMES if _gen == 'Male' else _pg.FEMALE_NAMES)} {_rng.choice(_pg.PEASANT_SURNAMES)}"
    try:
        _faith = _rel.roll_faith(_rel.county_faith(conn, structure_id), f"house|{structure_id}")
    except Exception:
        _faith = None
    _pg.insert_placeholder_char(conn, _hid, _name, _pg.generate_dob(_rng.randint(28, 54), current_date, rng=_rng),
                                _gen, roles=["Resident", "Farmer"], religion_id=_faith or _NO_FAITH)
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": _hid, "s": structure_id})
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $s", {"c": _hid, "s": str(structure_id)})
    except Exception:
        pass
    _wp.set_workplace(conn, _hid, structure_id, role="Farmer")
    if _faith:
        try:
            _rel.follow(conn, _hid, _faith)
        except Exception:
            pass
    _pg.generate_placeholder_household(conn, structure_id, current_date, leader_id=_hid,
                                       seed_key=_sk, head_house="village")


def _populate_structure(conn, structure_id, category, subcategory, current_date, seed_key=None):
    """Occupants for a structure: a household if residential, staff otherwise.
    Everyone gets a SLEEPS_AT room."""
    from db.placeholder_generator import generate_placeholder_household, generate_placeholder_staff
    from db.sleep_assign import ensure_sleep_assignments

    from db import workplace as _workplace
    if _workplace.is_workplace_occupied(conn, structure_id):
        ensure_sleep_assignments(conn, structure_id)
        if category != "Residential":
            _stamp_ever_staffed(conn, structure_id)
        return
    if subcategory == "Swamp Witch's Hut":
        from db import witch_pois
        if witch_pois.populate_swamp_witch_hut(conn, structure_id, current_date=current_date, ensure_ddl=False): _stamp_ever_staffed(conn, structure_id)
        return
    if category == "Residential":
        from db import reeves as _reeves
        # the town's first reeve is stamped at world birth with no house; the house he will be
        # seated in is peopled with HIS family (not a random one he is later seated among)
        if not _reeves.raise_house(conn, structure_id, current_date):
            generate_placeholder_household(conn, structure_id, current_date, seed_key=seed_key)
    elif subcategory == "Farmstead":
        _populate_farmstead_family(conn, structure_id, current_date, seed_key=seed_key)
    elif subcategory != "Keep" or not _keep_fort_housed(conn, structure_id):
        # A Keep whose fort keeps its own household is staffed ONLY by
        # household_generator.ensure_castle_household: the ("Castellan", 5) stub on top of
        # it minted a stray Castellan + 4 Hands beside the lord's people (bug inbox
        # 20261120-221306, and again 20261124-000548 by the lot-click path). An unruled,
        # unhouseholded keep still gets its castellan: he holds it for an absent lord.
        generate_placeholder_staff(conn, structure_id, subcategory, current_date, seed_key=seed_key)
    ensure_sleep_assignments(conn, structure_id)
    if category != "Residential" and _workplace.is_workplace_occupied(conn, structure_id):
        _stamp_ever_staffed(conn, structure_id)


def _hall_wealth(conn, settlement_id, names):
    """The town's wealth tier for a planned town building about to be raised among `names` -- a Town Hall / City Hall,
    or a shop (town_shop_plan.SHOP_KINDS, 2026-11-12) -- (town_hall_plan.town_wealth), else None (none among them:
    nothing read)."""
    from db import town_hall_plan
    from db import town_house_plan
    from db import town_shop_plan
    if not any(n in town_hall_plan.HALL_KINDS or n in town_shop_plan.SHOP_KINDS or n in town_house_plan.HOUSE_KINDS
               for n in names):
        return None
    return town_hall_plan.town_wealth(conn, settlement_id)


def _shop_lot(slot, layout, archetype):
    """A v2 town shop's or house's lot's own facts for its interior's form (town_shop_plan.lot_context: a corner or a
    mid-row plot, a yard behind it), or None (neither a shop nor a planned house, or a v1 lot that knows none of it).
    A house's (db/town_house_plan.py, P8b) rides on the blob under the same `shop_lot` key: one lot record, read by
    one fill (ensure_structure_interior)."""
    from db import town_house_plan
    from db import town_shop_plan
    if ((archetype not in town_shop_plan.SHOP_KINDS and archetype not in town_house_plan.HOUSE_KINDS)
            or not town_layout.is_v2_layout(layout or {})):
        return None
    return town_shop_plan.lot_context(slot, layout)


def _place_faith(conn, place_id, names):
    """The faith a house of worship raised at `place_id` is fitted out for (bug batch 11-21 P10, db/religious_plan.py):
    a fort's own (religion.fort_faith: its lord's, else the county's) or the county's. None when no religious building
    is among `names` (no query) or the world cannot say (the plan's Latin default, renamed by holy_fittings_rename)."""
    from db import religious_plan
    if not any(n in religious_plan.RELIGIOUS_KINDS for n in names):
        return None
    try:
        res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": place_id})
        ptype = res.get_next()[0] if res.has_next() else None
        if ptype == "Fortification":
            return religion.fort_faith(conn, place_id)
        return religion.county_faith(conn, place_id)
    except Exception as exc:
        print(f"[religious_plan] no faith for {place_id}: {exc}")
        return None


def _build_slot_nodes(new_nodes, new_edges, settlement_id, slot, sid, seq,
                      sx, sy, s_elevation, size, venue_ctx=None, hall_wealth=None, layout=None, faith=None):
    """
    Append the Structure node, CONTAINS edge and full interior for one layout
    lot to new_nodes/new_edges. Returns (category, archetype) for the
    occupant-population step.

    `venue_ctx` is (settlement_type, wealth_mult) - venues.settlement_context -
    for a lot whose archetype is a tavern or an inn: the grade is written on the
    blob here because the lot's name ("Tavern [3]") will not say it later.
    """
    archetype = slot["name"]
    category = "Residential" if archetype in RESIDENTIAL_SLOTS else "Function"
    local_x = slot["x"]
    local_y = slot["z"]

    # A castle keep builds from its cached CastlePlan (written when the
    # grounds were first served — always before any lot materialization).
    plan = None
    if archetype == "Keep":
        try:
            from db.castle_plan import PLAN_VERSION, emit_interior, load_cached_plan
            plan = load_cached_plan(settlement_id)
        except Exception as exc:
            print(f"[castle_plan] lot fallback for {settlement_id}: {exc}")
            plan = None

    b_blob = {
        "charter_category": category,
        "charter_subcategory": archetype,
        "parent_settlement_id": settlement_id,
        "local_x": local_x,
        "local_y": local_y,
        "angle": slot["angle"],
    }
    if plan:
        b_blob["castle_plan_version"] = PLAN_VERSION
        b_blob["bed_rows_v"] = 1   # laid by THE BEDS STAND AGAINST THE WALLS; 1, not noble_lodging.BED_ROWS_VERSION: its v2 pass (the guard rooms) runs once on it
    if venue_ctx is not None:
        b_blob.update(venues.blob_fields(sid, archetype, archetype, venue_ctx[0], venue_ctx[1]))
    shop_lot = None if plan else _shop_lot(slot, layout, archetype)
    if shop_lot is not None:
        # (on the blob too: a hollow shop filled later by ensure_structure_interior reads its lot from here)
        b_blob["shop_lot"] = shop_lot
    new_nodes.append(
        {
            "id": sid,
            "name": f"{archetype} [{seq}]",
            "type": "Structure",
            "x": sx + (local_x - size / 2.0) * 0.015,
            "y": sy + (local_y - size / 2.0) * 0.015,
            "elevation": s_elevation,
            "local_x": float(local_x),
            "local_y": float(local_y),
            "width": float(plan["width"]) if plan else float(slot["w"]),
            "height": float(plan["length"]) if plan else float(slot["l"]),
            "z_level": 0,
            "blob": b_blob,
        }
    )
    new_edges.append({"type": "CONTAINS", "from": settlement_id, "to": sid})
    if plan:
        emit_interior(
            plan, new_nodes, new_edges, sid,
            local_x, local_y, slot["angle"], s_elevation, settlement_id,
        )
    else:
        generate_house_interior(
            new_nodes, new_edges, sid, archetype,
            local_x, local_y, slot["w"], slot["l"], slot["angle"], s_elevation,
            settlement_id, venue_kind=b_blob.get("venue_kind"), hall_wealth=hall_wealth, shop_lot=shop_lot,
            faith=slot.get("faith") or faith,
        )
    return category, archetype


def _rename_holy_fittings(conn, place_id=None, *, faith_id=None, structure_id=None):
    """Align lazily-raised holy-building fittings (altars, pews) with their faith,
    honouring per-structure `blob['faith']` (e.g. a Jewish Synagogue in a Christian
    county) and falling back to the county's state religion."""
    try:
        from db.population_engine import holy_fittings_rename
        rel_id = faith_id
        if not rel_id:
            target = place_id or structure_id
            rel_id = religion.county_faith(conn, target) if target else None
        holy_fittings_rename(conn, None, rel_id, place_id=place_id, structure_id=structure_id)
    except Exception as exc:
        print(f"[faith] lazy holy-fittings rename skipped ({place_id or structure_id}): {exc}")


def _forget_holy(settlement_id):
    """A structure was created or linked in this place: db/holy_day remembers the town's houses
    of worship and its always-manned houses, and a church raised after the first ask must be
    found (WP-H review)."""
    try:
        from db import holy_day
        holy_day.forget(settlement_id)
    except Exception:
        pass
    try:
        # a village raised mid-day gives its kin a house the half-day's table has not seen
        from db import outings
        outings.reset_tables()      # the tables only: the souls already placed in a house stay known
    except Exception:
        pass


def _reconcile_chests_after_keep(conn):
    """A keep's rooms now exist: the treasury chest (and its keys) and statecraft books are placed now, not at midnight."""
    try:
        from db import treasury_chest
        treasury_chest.reconcile_all(conn)
    except Exception as exc:
        print(f"[treasury-chest] after the keep: {exc}")
    try:
        from db import statecraft_books
        statecraft_books.reconcile_all(conn)
    except Exception as exc:
        print(f"[statecraft-books] after the keep: {exc}")


def materialize_missing_slots(conn, settlement_id, layout_dict):
    """
    "Every building is enterable": turn every still-decorative layout lot into
    a real structure with rooms and occupants (household for residential
    archetypes, trade staff otherwise). Idempotent; returns lots created.
    """
    # A spare plot (kept for growth), a fallen or a burnt one is never raised here
    # (town_layout.NO_DOOR_STATES; v1 lots carry no plot_state and are all built).
    pending = [s for s in layout_dict.get("buildings", [])
               if not s.get("structure_id") and town_layout.has_door(s)]
    if not pending:
        return 0

    s_name, s_type, sx, sy, s_elevation, _s_blob = _fetch_settlement(conn, settlement_id)
    size = layout_dict.get("size", 1000 if s_type == "Settlement" else 800)
    current_date = _current_game_date(conn)
    venue_ctx = venues.settlement_context(conn, settlement_id) if any(
        venues.kind_for_subcategory(s.get("name")) for s in pending) else None
    hall_wealth = _hall_wealth(conn, settlement_id, (s.get("name") for s in pending))
    place_faith = _place_faith(conn, settlement_id, [s.get("name") for s in pending])

    # The same Keep test as _backfill_unpopulated (a "Keep ..." name, a stored kind): R3-P6
    if any(occupation_subcategory(sl, sl.get("name", "")) == "Keep" for sl in pending):
        _ensure_fort_household(conn, settlement_id)     # OUTSIDE the txn, before _populate_structure reads it
    new_nodes = []
    new_edges = []
    created = []
    name_counts = {}
    left_empty = set()       # structures raised on an EMPTY plot (town_growth): never peopled here

    conn.execute("BEGIN TRANSACTION")
    try:
        for slot in pending:
            sid = f"loc_{uuid.uuid4()}"
            slot["structure_id"] = sid
            archetype = slot["name"]
            name_counts[archetype] = name_counts.get(archetype, 0) + 1
            category, archetype = _build_slot_nodes(
                new_nodes, new_edges, settlement_id, slot, sid,
                name_counts[archetype], sx, sy, s_elevation, size,
                venue_ctx=venue_ctx, hall_wealth=hall_wealth, layout=layout_dict, faith=place_faith,
            )
            # an EMPTY plot's house is raised (it has a door) but never peopled (fix round L3)
            created.append((sid, category, archetype,
                            town_layout.slot_state(slot) in town_layout.NO_REFILL_STATES))

        _insert_nodes_edges(conn, new_nodes, new_edges)
        for sid, category, archetype, shut in created:
            if not shut:
                _populate_structure(conn, sid, category, archetype, current_date)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    _rename_holy_fittings(conn, settlement_id)
    _forget_holy(settlement_id)
    if any(c[2] == "Keep" for c in created):
        _reconcile_chests_after_keep(conn)
    print(f"Materialized {len(pending)} outlying lots for {s_name} ({settlement_id}).")
    return len(pending)


def sanitize_layout_links(conn, settlement_id, layout_dict):
    """
    Heal a cached layout against the CURRENT database: clear structure_id
    links that point at nodes which don't exist (layouts cached from an older
    world), and re-link any DB structures the layout has lost track of.
    Returns True if the layout changed.
    """
    existing = existing_structures(conn, settlement_id)
    by_id = {s["id"]: s for s in existing}
    changed = False
    buildings = layout_dict.get("buildings", [])
    for slot in buildings:
        sid = slot.get("structure_id")
        if sid and sid not in by_id:
            slot["structure_id"] = ""
            changed = True
    healed = _heal_market_lots(buildings, by_id)
    if healed:
        changed = True
    linked = {slot["structure_id"] for slot in buildings if slot.get("structure_id")}
    orphans = [s for s in existing if s["id"] not in linked]
    attached = _match_structures_into_layout(layout_dict, orphans) if orphans else 0
    if attached:
        # Only when a link was made: a structure no lot may take (a market in a
        # town whose layout has no Market lot) stays an orphan, and the layout
        # was re-saved on every serve for it.
        changed = True
    if changed:
        n_linked = sum(1 for s in buildings if s.get("structure_id"))
        print(
            f"Sanitized layout links for {settlement_id}: "
            f"{n_linked} linked, {attached} re-attached, {healed} Market lot(s) healed."
        )
    return changed


def finish_and_save_layout(settlement_id, layout_dict, changed=False, generated=True):
    """The shared tail of a layout's draw: a coastal port gets its Docks lot (take-ship; idempotent,
    older worlds too), then the layout is saved when it changed or was just drawn. Used by the lazy
    path (ensure_layout_geometry) and by the forge's own save (poi_generator, first-pulse fix)."""
    try:
        changed = ensure_docks_slot(settlement_id, layout_dict) or changed
    except Exception as exc:
        print(f"[docks] lot for {settlement_id} skipped: {exc}")
    if changed or generated:
        save_layout(settlement_id, layout_dict)
    return layout_dict, generated


def ensure_layout_geometry(conn, settlement_id, fit=False):
    """
    LAZY entry point used by the world API: layout geometry only (~0.5s for a
    fresh city), NO structure/room/occupant materialization. Buildings are
    materialized one at a time via materialize_single_lot when the player
    clicks them. Returns (layout_dict, generated).
    `fit` (PLAN_FIT F0-1): True only where a PLAYER needs the town: a seat town still waiting
    for its castle (castle_fit.pending_fort) is fitted round it first. False (background passes:
    growth, raids, map reading): such a town is drawn PROVISIONALLY, neither saved nor its
    heightmap written, so a cached square never pre-empts the fit at the first visit.
    """
    layout_dict = load_cached_layout(settlement_id)
    generated = False
    if layout_dict is None:
        from db import castle_fit
        if fit:
            castle_fit.fit_town(conn, settlement_id)
        elif castle_fit.pending_fort(conn, settlement_id):
            s_name, s_type, _x, _y, _e, s_blob = _fetch_settlement(conn, settlement_id)
            return town_layout.plan_v2(settlement_id, town_layout.kind_for(s_type, s_blob, s_name), s_blob), True
        _n, _t, _x, _y, _e, _b, layout_dict = _generate_layout_geometry(conn, settlement_id)
        generated = True
    changed = sanitize_layout_links(conn, settlement_id, layout_dict)
    return finish_and_save_layout(settlement_id, layout_dict, changed, generated)


def castle_town_ground(conn, poi_id):
    """(src, joint, town_hf): the fort's site source (castle_plan.site_source), its town_joint, and a
    joined castle's seat town ground in METRES (its heightmap file, else its v2 plan); town_hf None
    for a castle standing apart. Reads only."""
    import numpy as np
    from db import castle_plan, town_layout
    from db.town_plan import HEIGHT_SCALE
    src = castle_plan.site_source(conn, poi_id) or {}
    jt = src.get("joint")
    town_hf = None
    tid = (jt or {}).get("seat_town_id") or src.get("seat_town_id") if isinstance(jt, dict) else None
    if tid:
        S = int(jt.get("size") or 0)
        hp = os.path.join(_tier3(), f"{tid}_heightmap.bin")
        raw = np.fromfile(hp, dtype=np.float32) if os.path.exists(hp) else None
        if raw is not None and S and raw.size == S * S:
            town_hf = raw.reshape(S, S)          # (the file is in metres: hf/30 x 30)
        else:
            res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.type, s.blob, s.name", {"id": tid})
            if res.has_next():
                t_, b_, n_ = res.get_next()
                b_ = json.loads(b_) if isinstance(b_, str) and b_ else (b_ or {})
                if town_layout.is_v2(b_):
                    town_hf = town_layout.plan_v2(tid, town_layout.kind_for(t_, b_, n_ or ""), b_,
                                                  heightfield=True)[1] * HEIGHT_SCALE
    return src, jt, town_hf


def write_castle_ground(conn, poi_id, plan, layout, ground_src=None, natural=None):
    """(P4c C4, A7) A castle on its ground: its heightmap written under the fort id in
    town_layout.write_heightmap's units (metres / HEIGHT_SCALE: the 30x trap), and its terrace
    level put on the layout as it is generated (the served moat's grade reads it). Here, never
    in the pure build_castle_grounds_layout. A failure costs the ground only (a flat castle).
    `ground_src`: castle_town_ground's triple when the caller already has it; `natural`
    castle_site.natural_ground's (fix round S5: the site's ground built once)."""
    try:
        from db import castle_site, town_layout
        from db.town_plan import HEIGHT_SCALE
        if layout.get("town_read"):
            # (PLAN_CT2 T4c) a castle the TOWN laid out: its floored ground is READ (castle_grounds.town_ground), never
            # levelled a second time, and the town's own moat stands (no ring stamped)
            from db import castle_grounds
            got = castle_grounds.town_ground(plan)
            if got is not None:
                town_layout.write_heightmap(poi_id, got[0] / HEIGHT_SCALE)
                if got[1]:
                    layout["terrace"] = got[1]
            return
        src, jt, town_hf = ground_src or castle_town_ground(conn, poi_id)
        hf, ter = castle_site.scene_ground(poi_id, src.get("setting"), plan, layout, jt, town_hf, natural=natural)
        if hf is None:
            return
        town_layout.write_heightmap(poi_id, hf / HEIGHT_SCALE)
        if ter:
            layout["terrace"] = ter
            # (PLAN_T AT4) the natural ground under the wet moat's ring: its water level, or a dry ditch
            # (S3: the same record build_castle_grounds_layout laid the lots and paths round)
            from db import castle_moat
            castle_moat.stamp_ring(layout, plan, poi_id, src.get("setting"), jt, town_hf,
                                   nat=natural[0] if natural is not None else None)
    except Exception as exc:
        print(f"[castle_site] {poi_id}: no ground written ({type(exc).__name__}: {exc})")


_PLAN_UNDER_LAYOUT_OK = set()


def _replan_under_cached_layout(conn, poi_id, layout_dict):
    """(lofts A1, L2) A fort whose grounds were cached under an older plan version but whose
    keep was never entered: castle_grounds.upgrade_legacy_castles re-emits only built keeps,
    and load_cached_plan refuses the old plan, so the served keep, its shift and the lot's
    first entry would have no plan at all. The plan is solved and cached again here, as the
    generate branch below does; PLAN_SEED_VERSION keeps its footprints, so the cached layout
    stands with the keep lot's blocks taken from the new plan. Footprints that differ: None,
    and the layout is laid again (an estate's through its restash)."""
    from db import estate as _estate
    from db.castle_plan import ensure_castle_plan, load_cached_plan
    from db.keep_dims import same_footprints
    if poi_id in _PLAN_UNDER_LAYOUT_OK:
        return layout_dict            # (once per fort per process: the grounds are served often)
    if load_cached_plan(poi_id) is not None:
        _PLAN_UNDER_LAYOUT_OK.add(poi_id)
        return layout_dict
    try:
        from db.household_generator import ensure_castle_household
        ensure_castle_household(conn, poi_id)
        plan = _estate.restash(poi_id, ensure_castle_plan(conn, poi_id))
    except _estate.Busy:
        raise                         # (the caller answers busy, as for the estate itself)
    except Exception as exc:
        print(f"[castle_plan] {poi_id}: no plan re-solved under the cached grounds ({exc})")
        _PLAN_UNDER_LAYOUT_OK.add(poi_id)
        return layout_dict
    keep = next((b for b in layout_dict.get("buildings") or []
                 if b.get("name") == "Keep" and b.get("massing")), None)
    if keep is None or not isinstance(plan, dict):
        return layout_dict
    if not same_footprints(keep["massing"], plan.get("massing")):
        print(f"[castle_plan] {poi_id}: the re-solved keep's footprints moved - grounds laid again")
        return None
    keep["massing"] = plan["massing"]
    save_layout(poi_id, layout_dict)
    _PLAN_UNDER_LAYOUT_OK.add(poi_id)
    return layout_dict


def ensure_poi_grounds_layout(conn, poi_id, hamlet=True):
    """
    Castle grounds for a Fortification POI: same layout-JSON contract as
    settlements (cached in assets/tier3/), so the whole lazy pipeline and the
    tier-3 renderer work unchanged. Existing keeps (materialized before the
    grounds existed) re-link into the Keep lot via the sanitizer.
    """
    from db import estate as _estate
    # (PLAN_ESTATES E5a/E5c) a marked lone fort's estate first (no plan is cached on other ground): in the server never
    # waited for under the caller's locks - estate.Busy while it is planned (the caller answers busy / 503)
    _est_st = _estate.need(conn, poi_id, hamlet=hamlet)
    layout_dict = old_view = load_cached_layout(poi_id)
    if layout_dict is not None and _estate.is_stale(poi_id, layout_dict):
        layout_dict = None            # (the derived view's stamp disagrees with its estate: re-derived; links re-attach below)
    if layout_dict is not None:
        layout_dict = _replan_under_cached_layout(conn, poi_id, layout_dict)
    generated = False
    if layout_dict is None:
        s_name, _t, sx, sy, _e, _b = _fetch_settlement(conn, poi_id, types=("Fortification",))
        from db.castle_grounds import build_castle_grounds_layout

        # The CastlePlan comes first: household staffed, plan solved and
        # cached — the bailey and the keep lot take their size from it.
        plan = None
        try:
            from db.household_generator import ensure_castle_household
            from db.castle_plan import ensure_castle_plan
            ensure_castle_household(conn, poi_id)
            plan = _estate.restash(poi_id, ensure_castle_plan(conn, poi_id))   # (E5a review B1: the stash read from the store)
        except Exception as exc:
            print(f"[castle_plan] grounds fallback for {poi_id}: {exc}")
        # (PLAN_FIT D1) a fit-rule seat castle fits its town round it now, before its grounds are laid:
        # the roads read the plan's fitted gate, the scene ground the fitted town_joint and heightmap
        if isinstance(plan, dict):
            from db import castle_fit
            if castle_fit.fit_fort(conn, poi_id) is not None:
                plan = ensure_castle_plan(conn, poi_id)        # (re-read: the fit patched its gate)

        # (PLAN_T T3, AT2) a joined castle's lots and paths read the TOWN's natural ground under it, one
        # standing apart its own site's; (fix round S5) read here for EVERY castle on its ground from the
        # fort's own setting - a plan cached before the branch keeps none on its site, and its lots and paths
        # would skip their falls - and loaded once: the scene ground and the moat's ring reuse it
        ground_src, ground, natural = None, None, None
        from db import castle_grounds as _cg
        if isinstance(plan, dict) and plan.get("site") and _cg.town_castle(plan) is None:   # (T4c: a town's castle reads its town)
            try:
                from db import castle_site
                ground_src = castle_town_ground(conn, poi_id)
                src_, jt_, thf_ = ground_src
                if isinstance(src_.get("setting"), dict):
                    natural = castle_site.natural_ground(poi_id, src_["setting"], plan,
                                                         int(round(float(plan["grounds_size"]))), jt_, thf_)
                    ground = natural[0] if natural else None
            except Exception as exc:
                print(f"[castle_site] {poi_id}: no natural ground for the lots ({type(exc).__name__}: {exc})")
        wb_lone = (_fort_works_built(conn, poi_id)
                   if (not isinstance(plan, dict) or _cg.town_castle(plan) is None) else None)
        layout_dict = build_castle_grounds_layout(poi_id, s_name, sx, sy, plan=plan, ground=ground,
                                                  works_built=wb_lone)
        generated = True
        if isinstance(plan, dict) and plan.get("site"):
            write_castle_ground(conn, poi_id, plan, layout_dict, ground_src, natural)
        if layout_dict.get("town_read") and _estate.feature_hash(poi_id):
            layout_dict["derived_from"] = {"estate": _estate.feature_hash(poi_id)}      # (E5a: the view's stamp)
            for o, n in zip((old_view or {}).get("buildings") or [], layout_dict.get("buildings") or []):
                if o.get("structure_id") and o.get("name") == n.get("name") and not n.get("structure_id"):
                    n["structure_id"] = o["structure_id"]      # (review B1: a re-derived slot keeps its building)
        elif _est_st == "held":
            layout_dict["derived_from"] = {"fallback": True}   # (E5c review B3: a marked fort's grounds while its estate is
                                                               # held - re-derived once it stands, never read as legacy)
    else:
        # A plan cached before the room-lighting epic gains the castle's
        # wealth here, before any keep lot can materialize from it (the lot
        # path loads the cached plan with no conn). Once per fort per process.
        try:
            from db.castle_plan import stamp_cached_wealth
            stamp_cached_wealth(conn, poi_id)
        except Exception as exc:
            print(f"[castle_plan] wealth stamp skipped for {poi_id}: {exc}")
    if sanitize_layout_links(conn, poi_id, layout_dict) or generated:
        save_layout(poi_id, layout_dict)
    if generated and layout_dict.get("derived_from") and raise_built_walls(conn, poi_id):
        layout_dict = load_cached_layout(poi_id) or layout_dict   # (review B1: the county's built walls laid again)
    elif not layout_dict.get("derived_from") and not layout_dict.get("town_read"):
        from db import castle_envelope as _ce
        lvl = _ce.walls_level(_fort_works_built(conn, poi_id))
        cur_lvl = int(layout_dict.get("curtain_level") or (0 if layout_dict.get("reserved_curtain") else 1))
        if lvl > cur_lvl and raise_lone_castle_walls(conn, poi_id, lvl, layout=layout_dict):
            layout_dict = load_cached_layout(poi_id) or layout_dict
    return layout_dict, generated


def materialize_single_lot(conn, settlement_id, lot_index, populate=True):
    """
    Materialize ONE layout lot on demand (player clicked the building):
    structure + interior rooms/windows/props + occupants, ~0.1s. Idempotent —
    an already-linked lot returns its existing structure id. Works for both
    settlements and Fortification grounds. Returns (structure_id, generated).
    `populate=False` (town_growth): the house is raised EMPTY, its household seated by the caller;
    a lot on an EMPTY plot (v2) is raised empty whatever is asked.
    """
    kind_row = conn.execute(
        "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": settlement_id})
    parent_type = kind_row.get_next()[0] if kind_row.has_next() else None
    if parent_type == "Fortification":
        layout_dict, _ = ensure_poi_grounds_layout(conn, settlement_id)
        allowed_types = ("Fortification",)
    else:
        layout_dict, _ = ensure_layout_geometry(conn, settlement_id, fit=True)
        allowed_types = ("Settlement", "Village")

    buildings = layout_dict.get("buildings", [])
    if not (0 <= lot_index < len(buildings)):
        raise ValueError(f"Lot index {lot_index} out of range (0..{len(buildings) - 1})")
    slot = buildings[lot_index]
    if slot.get("shape") in NON_ENTERABLE_SHAPES:
        raise ValueError("Only wind lives in the walls — there is nothing to enter here.")
    if slot.get("structure_id"):
        return slot["structure_id"], False
    if not town_layout.has_door(slot):
        # a v2 town's spare plot (a garden or an empty toft), or a fallen or burnt house:
        # nothing stands there to enter, and nothing is raised on a click
        raise ValueError(f"Nothing stands on this plot ({town_layout.slot_state(slot)}).")

    s_name, s_type, sx, sy, s_elevation, _s_blob = _fetch_settlement(
        conn, settlement_id, types=allowed_types)
    size = layout_dict.get("size", 1000 if s_type == "Settlement" else 800)
    current_date = _current_game_date(conn)
    archetype = slot["name"]
    seq = sum(1 for s in buildings if s["name"] == archetype and s.get("structure_id")) + 1

    sid = f"loc_{uuid.uuid4()}"
    new_nodes = []
    new_edges = []
    venue_ctx = (venues.settlement_context(conn, settlement_id)
                 if venues.kind_for_subcategory(archetype) else None)
    hall_wealth = _hall_wealth(conn, settlement_id, (archetype,))
    if archetype == "Keep" and parent_type == "Fortification":
        _ensure_fort_household(conn, settlement_id)     # before: _populate_structure reads it (bugs-1124 P6)
    conn.execute("BEGIN TRANSACTION")
    try:
        category, archetype = _build_slot_nodes(
            new_nodes, new_edges, settlement_id, slot, sid, seq, sx, sy, s_elevation, size,
            venue_ctx=venue_ctx, hall_wealth=hall_wealth, layout=layout_dict,
            faith=_place_faith(conn, settlement_id, (archetype,)),
        )
        _insert_nodes_edges(conn, new_nodes, new_edges)
        if populate and town_layout.slot_state(slot) not in town_layout.NO_REFILL_STATES:
            # an EMPTY plot's house (layout v2, db/town_plots) opens on a click but nobody is
            # minted into it: its household died or left (fix round L3). `populate=False`: the
            # growth pass raises a house for a household that is already waiting (town_growth).
            _populate_structure(conn, sid, category, archetype, current_date)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    if archetype == "Keep" and parent_type == "Fortification":
        _ensure_fort_household(conn, settlement_id)     # top-up: seat them in the keep just raised
    slot["structure_id"] = sid
    save_layout(settlement_id, layout_dict)
    _rename_holy_fittings(conn, settlement_id, structure_id=sid)
    _forget_holy(settlement_id)
    if archetype == "Keep":
        _reconcile_chests_after_keep(conn)
    if populate:
        try:
            import move_engine as _me_lot
            _me_lot.seed_plaza_staff(sid)
        except Exception as _exc_ps:
            print(f"[lot] plaza staff seed skipped for {sid}: {_exc_ps}")
    print(f"Materialized lot {lot_index} ('{archetype}') of {s_name} -> {sid}.")
    return sid, True


def _materialize_structures(conn, settlement_id, s_name, s_type, sx, sy, s_elevation, s_blob, layout_dict,
                            populate=True):
    """Create Structure/Room/Window/AssetPoint nodes, edges and households in KuzuDB.
    `populate=False` (raise_town): the buildings and their rooms only; the
    caller peoples them afterwards, a building a transaction, so that a city
    is not one ninety-second write on the shared connection."""
    print(f"Generating on-demand layout for {s_type} '{s_name}' (ID: {settlement_id})...")

    # SettlementCharter expects exactly "Village" | "Town" | "City" — the old
    # script passed the settlement NAME here, which silently yielded zero
    # buildings for every Town/City.
    if s_type == "Settlement":
        charter_type = "City" if is_city(s_name, s_blob) else "Town"
    else:
        charter_type = "Village"
    # The county's state religion decides what the holy buildings are called
    # and which faith the structures carry in their blobs (religion epic, M3).
    try:
        faith_id = religion.county_faith(conn, settlement_id)
    except Exception:
        faith_id = "rel_catholic"
    # A v2 place (town_layout): THE roster the forge and the plan drew, each building on the
    # slot the plan placed it on. Both the stamp and the layout must say v2 (a stray v1 file
    # under a v2 stamp keeps the v1 matching).
    v2 = town_layout.is_v2(s_blob) and town_layout.is_v2_layout(layout_dict)
    if v2:
        charter_buildings = town_layout.charter_roster(
            settlement_id, charter_type, town_layout.flags_of(s_blob), faith_id=faith_id)
    else:
        charter = SettlementCharter(
            charter_type,
            has_river=s_blob.get("has_river", False),
            has_sea=s_blob.get("has_sea", False),
            has_mountain=s_blob.get("has_mountain", False),
            has_forest=s_blob.get("has_forest", False),
            has_plains=s_blob.get("has_plains", False),
            faith_id=faith_id,
            rng=random.Random(zlib.crc32(f"{settlement_id}|charter".encode("utf-8")) & 0xFFFFFFFF),
        )

        # THE CHARTER IS THE SAME EVERY TIME (raise-during-the-ride, 2026-11-12): drawn
        # from a generator seeded by the settlement's id, so a town laid in any order or
        # after any halt has the same buildings. SettlementCharter takes its own Random (rng=),
        # the process-global generator is never seeded or restored (a Kuzu call lets other threads run).
        charter_buildings = charter.generate_buildings(guarantee_docks=False)

        # Diaspora quarter: ~30% of towns/cities host a Jewish community —
        # a Synagogue rides the Chapel footprint/interior (canonical subcategory).
        if charter_type in ("Town", "City") and faith_id != "rel_jewish" \
                and religion_geography.has_jewish_quarter(settlement_id):
            charter_buildings.append({
                "name": "Synagogue", "category": "Function",
                "subcategory": "Chapel", "faith_override": "rel_jewish",
            })

        # A COASTAL TOWN'S DOCKS (take-ship) comes LAST - after the synagogue as after every guaranteed
        # shop - so no building's charter index, and so no deterministic structure id, shifts in a town of
        # an existing world that is raised only now (settlement_charter.SettlementCharter.ensure_docks).
        # (v1 places only: a v2 place takes its roster, Docks included, from town_layout.charter_roster.)
        charter.ensure_docks(charter_buildings)

    new_nodes = []
    new_edges = []
    venue_wealth = venues.settlement_context(conn, settlement_id)[1]
    hall_wealth = _hall_wealth(conn, settlement_id, (b.get("subcategory") for b in charter_buildings))
    # Each building's lot: the forge's matcher (poi_generator.assign_charter_slots,
    # THE MARKET IS THE MARKET) — this copy of the old first-empty-slot loop
    # handed the Market's lot to whatever had no lot of its own. A v2 plan placed each one.
    if v2:
        lots = town_layout.slots_by_roster(layout_dict, charter_buildings)
        # Not raised: a charter building whose plot has FALLEN or BURNT (town_plots: nothing
        # stands there), and one whose lot was already raised on a click (that "<Archetype> [n]"
        # structure IS this building: v1 sent the charter's copy to another free lot; a v2
        # plan has none to spare, so it would stand lotless beside it).
        # A SPARE charter slot (a growth/decay pass gave the plot back, fix round L3) is not
        # raised either: it would stand lotless as an orphan at the place's middle.
        gone = {int(s["roster_index"]) for s in layout_dict.get("buildings", [])
                if s.get("roster_index") is not None
                and (town_layout.slot_state(s) in town_layout.NO_DOOR_STATES or s.get("structure_id"))}
        # and a building on an EMPTY plot is raised (it has its door) but never peopled
        shut = {int(s["roster_index"]) for s in layout_dict.get("buildings", [])
                if s.get("roster_index") is not None
                and town_layout.slot_state(s) in town_layout.NO_REFILL_STATES}
    else:
        lots = assign_charter_slots(layout_dict, charter_buildings)
        gone = set()
        shut = set()

    left_empty = set()       # charter houses raised on an EMPTY plot (v2, town_growth): never peopled here
    conn.execute("BEGIN TRANSACTION")
    try:
        for b_idx, b in enumerate(charter_buildings):
            if b_idx in gone:
                continue
            # Stable per (place, charter index): the seeded households of a building
            # (backfill_structure_occupants) hang off its id, so a town raised twice
            # in different orders holds the same people.
            sid = f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, f'sovereign:charter:{settlement_id}:{b_idx}')}"

            bx = sx
            by = sy
            local_x = 0.0
            local_y = 0.0
            bw = 5.0
            bl = 5.0
            b_angle = 0.0

            matched_slot = lots[b_idx]
            if matched_slot:
                matched_slot["structure_id"] = sid
                if town_layout.slot_state(matched_slot) in town_layout.NO_REFILL_STATES:
                    left_empty.add(sid)
                local_x = matched_slot["x"]
                local_y = matched_slot["z"]
                bw = matched_slot["w"]
                bl = matched_slot["l"]
                b_angle = matched_slot["angle"]
                size = layout_dict.get("size", 1000 if s_type == "Settlement" else 800)
                bx = sx + (local_x - size / 2.0) * 0.015
                by = sy + (local_y - size / 2.0) * 0.015
            elif v2:
                # the plan could not seat it: a keyed offset (no draw from `random`)
                ox, oy = town_layout.unplaced_offset(settlement_id, b_idx, 1.5)
                bx, by = sx + ox, sy + oy
            else:
                # Fallback random offset close to center
                bx = sx + random.uniform(-1.5, 1.5)
                by = sy + random.uniform(-1.5, 1.5)

            b_blob = {
                "charter_category": b["category"],
                "charter_subcategory": b["subcategory"],
                "parent_settlement_id": settlement_id,
                "local_x": local_x,
                "local_y": local_y,
                "angle": b_angle,
                "faith": b.get("faith_override") or faith_id,
            }
            if v2:
                b_blob["charter_index"] = b_idx   # its slot's roster_index (re-linking)
            # Religious buildings carry an exterior motif for the renderer
            # (spire / dome / minaret / poles / none) on their layout slot.
            if b["subcategory"] in religion.RELIGIOUS_SUBCATS:
                _motif = religion_catalog.get(b_blob["faith"])["motif"]
                b_blob["motif"] = _motif
                if matched_slot is not None:
                    matched_slot["motif"] = _motif
            # A tavern or an inn keeps its grade on the blob from the day it is
            # raised: the charter NAME ("Great Tavern", "Merchant's Inn", "Village
            # Tavern") is the only place it is ever said.
            b_blob.update(venues.blob_fields(sid, b["subcategory"], b["name"],
                                             charter_type, venue_wealth))
            shop_lot = _shop_lot(matched_slot, layout_dict, b["subcategory"]) if matched_slot else None
            if shop_lot is not None:
                b_blob["shop_lot"] = shop_lot

            new_nodes.append(
                {
                    "id": sid,
                    "name": b["name"],
                    "type": "Structure",
                    "x": bx,
                    "y": by,
                    "elevation": s_elevation,
                    "local_x": float(local_x),
                    "local_y": float(local_y),
                    "width": float(bw),
                    "height": float(bl),
                    "z_level": 0,
                    "blob": b_blob,
                }
            )
            new_edges.append({"type": "CONTAINS", "from": settlement_id, "to": sid})

            # Rooms/windows/props for this structure. parent_id = the
            # settlement, so the entrance room gets its front-door edge.
            generate_house_interior(
                new_nodes, new_edges, sid, b["subcategory"],
                local_x, local_y, bw, bl, b_angle, s_elevation,
                settlement_id, venue_kind=b_blob.get("venue_kind"), hall_wealth=hall_wealth, shop_lot=shop_lot,
                faith=b_blob.get("faith"),
            )

        _insert_nodes_edges(conn, new_nodes, new_edges)

        # Occupants: households for homes, trade staff for everything else.
        if populate:
            print("Populating charter structures with households and staff...")
        current_date = _current_game_date(conn)
        for n in (new_nodes if populate else ()):
            if n.get("type") != "Structure" or n["id"] in left_empty:
                continue
            blob = n.get("blob") or {}
            if isinstance(blob, str):
                try:
                    blob = json.loads(blob)
                except (TypeError, ValueError):
                    blob = {}
            if blob.get("charter_index") in shut:
                continue      # an EMPTY plot's house: nobody minted into it (fix round L3)
            _populate_structure(
                conn,
                n["id"],
                blob.get("charter_category", "Function"),
                blob.get("charter_subcategory", ""),
                current_date,
                seed_key=f"{n['id']}|people",
            )

        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    _rename_holy_fittings(conn, settlement_id, faith_id=faith_id)
    _forget_holy(settlement_id)
    print(f"Successfully generated detailed layout and KuzuDB structures/rooms for {settlement_id}.")


def ensure_settlement_layout(conn, settlement_id):
    """
    Single entry point used by the world API. Returns (layout_dict, generated).
    Guarantees the charter structures exist AND every remaining layout lot is
    materialized — every building in the settlement is enterable + populated.
    """
    layout_dict, generated = _ensure_charter_layout(conn, settlement_id)
    # The Market lot heal here too (WP-D): a cached layout comes back from the
    # charter path unsanitized, and the full build used to leave the Town Hall
    # on the Market's lot. Before the missing lots are raised, so a Market lot
    # left empty is raised as the market.
    by_id = {s["id"]: s for s in existing_structures(conn, settlement_id)}
    if _heal_market_lots(layout_dict.get("buildings", []), by_id):
        save_layout(settlement_id, layout_dict)
    extra = materialize_missing_slots(conn, settlement_id, layout_dict)
    if extra:
        save_layout(settlement_id, layout_dict)
        generated = True
    filled = _backfill_unpopulated(conn, settlement_id)
    if generated or filled:
        try:
            from db import kin_web
            kin_web.weave_settlement(conn, settlement_id)
        except Exception as exc:
            print(f"[kin_web] weave_settlement({settlement_id}) skipped: {exc}")
    return layout_dict, generated


def _backfill_unpopulated(conn, settlement_id):
    """
    Populate any structure with zero occupants — heals buildings materialized
    by older code paths that only staffed residential ones. Idempotent.
    """
    all_structs = {}
    res = conn.execute(
        """
        MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)
        WHERE b.type = 'Structure'
        RETURN b.id, b.blob, b.name
        """,
        {"id": settlement_id},
    )
    names = {}
    while res.has_next():
        bid, blob, bname = res.get_next()
        names[bid] = bname or ""
        try:
            all_structs[bid] = json.loads(blob) if blob else {}
        except (TypeError, ValueError):
            all_structs[bid] = {}

    occupied = set()
    res = conn.execute(
        """
        MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure'
        RETURN DISTINCT b.id
        """,
        {"id": settlement_id},
    )
    while res.has_next():
        occupied.add(res.get_next()[0])

    from db import workplace as _workplace
    todo = [bid for bid, bl in all_structs.items()
            if bid not in occupied and not _workplace.is_workplace_occupied(conn, bid)
            and not (isinstance(bl, dict) and (bl.get("keeper_vacant") or bl.get("witch_hut_vacant")
                     or (bl.get("ever_staffed") and str(bl.get("charter_category") or "").strip() != "Residential")))]
    if todo:
        # AN EMPTIED HOUSE STAYS EMPTY (v2 plot states, db/town_plots): a house whose plot is
        # empty, fallen or burnt is never refilled with strangers. No plot states: no read.
        shut = town_plots.unrefillable(conn, settlement_id)
        todo = [bid for bid in todo if bid not in shut]
    if not todo:
        return 0

    current_date = _current_game_date(conn)
    if any(occupation_subcategory(all_structs[b], names.get(b, "")) == "Keep" for b in todo):
        _ensure_fort_household(conn, settlement_id)     # OUTSIDE the txn (a no-op unless a Fortification)
    conn.execute("BEGIN TRANSACTION")
    try:
        for bid in todo:
            blob = all_structs[bid]
            _populate_structure(
                conn,
                bid,
                blob.get("charter_category", "Function"),
                occupation_subcategory(blob, names.get(bid, "")) or blob.get("charter_subcategory", ""),
                current_date,
                seed_key=f"{bid}|people",
            )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    print(f"Backfilled occupants for {len(todo)} previously-empty structures in {settlement_id}.")
    return len(todo)


def _ensure_charter_layout(conn, settlement_id, populate=True):
    """
    Layout + charter-mandated structures (`populate=False`: buildings and rooms only, the
    caller peoples them: the player's seat town raised at world birth, PLAN_FIT F0-2). Paths:
    - Cached layout file        -> load and return it.
    - Structures already in DB  -> regenerate the deterministic geometry,
                                   re-link existing structure ids, save, return.
    - Nothing yet               -> full generation (layout + structures +
                                   rooms + occupants), save, return.
    """
    cached = load_cached_layout(settlement_id)
    already = existing_structures(conn, settlement_id)

    if cached is not None:
        # An old coastal layout gets its Docks lot BEFORE the charter takes the lots (take-ship F11).
        try:
            if ensure_docks_slot(settlement_id, cached):
                save_layout(settlement_id, cached)
        except Exception as exc:
            print(f"[docks] lot for {settlement_id} skipped: {exc}")
        linked = sum(1 for s in cached.get("buildings", []) if s.get("structure_id"))
        if already and linked == 0:
            # Old world-gen layout file + structures created separately: re-link ids.
            _match_structures_into_layout(cached, already)
            save_layout(settlement_id, cached)
            print(f"Linked {len(already)} existing structures into cached layout for {settlement_id}.")
            return cached, False
        if not already:
            # Decorative world-gen layout that was never materialized: create
            # the structures/rooms/households against the cached geometry.
            s_name, s_type, sx, sy, s_elevation, s_blob = _fetch_settlement(conn, settlement_id)
            _materialize_structures(
                conn, settlement_id, s_name, s_type, sx, sy, s_elevation, s_blob, cached, populate=populate
            )
            save_layout(settlement_id, cached)
            return cached, True
        return cached, False

    from db import castle_fit
    castle_fit.fit_town(conn, settlement_id)        # (PLAN_FIT F0-1: a pending seat town is fitted first)
    s_name, s_type, sx, sy, s_elevation, s_blob, layout_dict = _generate_layout_geometry(
        conn, settlement_id
    )

    if already:
        _match_structures_into_layout(layout_dict, already)
        matched = sum(1 for s in layout_dict["buildings"] if s["structure_id"])
        print(
            f"Rebuilt layout for {settlement_id}: re-linked {matched}/{len(already)} existing structures."
        )
        save_layout(settlement_id, layout_dict)
        return layout_dict, False

    _materialize_structures(
        conn, settlement_id, s_name, s_type, sx, sy, s_elevation, s_blob, layout_dict, populate=populate
    )
    save_layout(settlement_id, layout_dict)
    return layout_dict, True


# POIs that grow an enterable structure the first time someone walks up:
# type -> (structure name, interior/occupation subcategory, width, length)
# (A Traveler's Inn's width and length here are only the fallback: ensure_poi_structures
# sizes an inn from its grade, venues.PROFILES[kind]["footprint"].)
POI_STRUCTURE_SPECS = {
    "Fortification": ("Keep", "Keep", 14.0, 18.0),
    "Mine": ("Mine Works", "Mine", 9.0, 11.0),
    "Traveler's Inn": ("Inn", "Inn", 10.0, 12.0),
}


def ensure_poi_structures(conn, poi_id):
    """
    Guarantee a county POI (castle/mine/inn) has an enterable, populated
    structure. Returns [{id, name}] of its structures. Idempotent.
    """
    res = conn.execute(
        "MATCH (p:LocationNode {id: $id}) RETURN p.name, p.type, p.x, p.y, p.elevation, p.blob",
        {"id": poi_id},
    )
    if not res.has_next():
        raise LookupError(f"POI {poi_id} not found")
    p_name, p_type, px, py, p_elevation, _p_blob_raw = res.get_next()
    try:
        p_blob = json.loads(_p_blob_raw) if isinstance(_p_blob_raw, str) and _p_blob_raw else (
            _p_blob_raw if isinstance(_p_blob_raw, dict) else {}
        )
    except (TypeError, ValueError):
        p_blob = {}

    # A castle staffs its full household BEFORE any interior exists, so the
    # castle plan generator can size rooms and beds to the real roster.
    # Idempotent top-up — repeat visits keep the quota filled.
    _household_staffed = False
    if p_type == "Fortification":
        from db import estate as _estate
        _estate.need(conn, poi_id)      # (PLAN_ESTATES E5a/E5c) before any plan is cached on other ground (Busy: never waited)
        try:
            from db.household_generator import ensure_castle_household, _residents
            ensure_castle_household(conn, poi_id)
            # A keep whose own household now lives in it is NOT staffed again by
            # the generic Keep pass below (bug inbox 20261120-221306: it minted a
            # stray Castellan + 4 Castellan's Hands on top of the lord's
            # household). Unruled / unhouseholded keeps still get it.
            _household_staffed = bool(_residents(conn, poi_id))
        except Exception as exc:
            print(f"[household] ensure failed for {poi_id}: {exc}")
        # AND THE HALL IS WARMED WHILE THE STONES GO UP. The ruling family and
        # the sworn officers of this keep are generated thin (db/enrich_tier.py);
        # writing them one at a time at the moment somebody speaks would stall
        # the first conversation in the hall, once per person. Queued on the
        # ambient slot, so it never blocks this request and never races a paint.
        try:
            from db import enrichment_warm
            enrichment_warm.warm_fort_async(
                conn, poi_id, reason=f"first approach to {p_name}")
        except Exception as exc:
            print(f"[warm] ensure failed for {poi_id}: {exc}")

    existing = []
    res = conn.execute(
        """
        MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)
        WHERE s.type = 'Structure'
        RETURN s.id, s.name
        """,
        {"id": poi_id},
    )
    while res.has_next():
        row = res.get_next()
        existing.append({"id": row[0], "name": row[1]})
    if existing:
        return existing

    spec = POI_STRUCTURE_SPECS.get(p_type)
    if spec is None:
        return []
    s_name, subcategory, w, l = spec

    # Package P5c (R1, R2, D4-D6): in a world forged with sites, an unworked Mine
    # stands bare (no Mine Works building or miners) until a work or seeded level >= 1 opens it.
    if p_type == "Mine":
        from db import econ, sites
        if sites.world_has_forged_sites(conn):
            poi_s = str(poi_id or "").strip()
            c_res = conn.execute(
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode {id: $id}) "
                "RETURN c.id, c.blob ORDER BY c.id LIMIT 1",
                {"id": poi_id},
            )
            county_id, raw_cblob = c_res.get_next() if c_res.has_next() else ("", "")
            try:
                c_blob = json.loads(raw_cblob) if isinstance(raw_cblob, str) and raw_cblob else (
                    raw_cblob if isinstance(raw_cblob, dict) else {}
                )
            except (TypeError, ValueError):
                c_blob = {}
            raw_works = (c_blob or {}).get("works") if isinstance(c_blob, dict) else None
            raw_works = raw_works if isinstance(raw_works, dict) else {}
            raw_built_sites = raw_works.get("built_sites")
            built_sites = (
                [str(x).strip() for x in raw_built_sites if x and str(x).strip()]
                if isinstance(raw_built_sites, (list, tuple, set, frozenset))
                else []
            )
            worked = bool(poi_s and poi_s in built_sites)
            if not worked and county_id and poi_s:
                cdict = getattr(conn, "__dict__", None)
                econ_st = None
                if isinstance(cdict, dict):
                    if isinstance(cdict.get("_sov_econ_live"), dict):
                        econ_st = cdict["_sov_econ_live"]
                    elif isinstance(cdict.get("_sov_last_ctx_econ"), dict):
                        econ_st = cdict["_sov_last_ctx_econ"]
                if econ_st is None:
                    try:
                        econ_st = econ.load(conn)
                    except Exception:
                        econ_st = {}
                c_rec = ((econ_st or {}).get("counties") or {}).get(str(county_id)) if isinstance(econ_st, dict) else None
                inds = (c_rec.get("industries") or ()) if isinstance(c_rec, dict) else ()
                worked = any(
                    isinstance(ind, dict)
                    and str(ind.get("site_id") or "").strip() == poi_s
                    and int(ind.get("level") or 0) >= 1
                    for ind in inds
                )
            if not worked:
                return []

    # Fortifications build from their CastlePlan: the keep's footprint and
    # anchor come from the plan/grounds so both entry paths agree.
    plan = None
    anchor_x, anchor_y = 50.0, 50.0
    if p_type == "Fortification":
        try:
            from db.castle_plan import PLAN_VERSION, emit_interior, ensure_castle_plan
            plan = ensure_castle_plan(conn, poi_id)
            w, l = plan["width"], plan["length"]
            anchor_x = anchor_y = plan["grounds_size"] / 2.0
        except Exception as exc:
            print(f"[castle_plan] POI fallback for {poi_id}: {exc}")
            plan = None

    new_nodes = []
    new_edges = []
    sid = f"loc_{uuid.uuid4()}"
    b_blob = {
        "charter_category": "Function",
        "charter_subcategory": subcategory,
        "parent_settlement_id": poi_id,
        "local_x": anchor_x,
        "local_y": anchor_y,
        "angle": 0.0,
    }
    if plan:
        b_blob["castle_plan_version"] = PLAN_VERSION
        b_blob["bed_rows_v"] = 1   # laid by THE BEDS STAND AGAINST THE WALLS; 1, not noble_lodging.BED_ROWS_VERSION: its v2 pass (the guard rooms) runs once on it
    if p_type == "Traveler's Inn":
        # The county decides how good an inn it keeps (its wealth, the King's
        # Road, its toll houses - venues.county_inn_context), and the grade
        # decides the building: a coaching inn is bigger than an alehouse.
        try:
            v_kind = venues.county_inn_kind(conn, poi_id)
        except Exception as exc:
            print(f"[venues] county inn grade failed for {poi_id}: {exc}")
            v_kind = "inn"
        # The sign is keyed on the inn's MAP POINT, not the building's fresh
        # uuid: the county map's card names the house before anyone has walked
        # in, and the sign it shows is the one that goes up.
        b_blob.update({"venue_kind": v_kind, "venue_grade": v_kind,
                       "sign_name": venues.sign_name(poi_id)})
        w, l = venues.PROFILES[v_kind]["footprint"]
    mine_plan = None
    if p_type == "Mine":
        from db import landmark_plans as _lp_mine
        _m_biome = "Hills" if bool((p_blob or {}).get("vein")) else "Mountainside"
        mine_plan = _lp_mine.plan_landmark("Mine Shaft", sid, headcount=2, water_bearing=None,
                                           opts={"angle": 0.0, "biome": _m_biome})
        w, l = mine_plan["w"], mine_plan["l"]
        b_blob["landmark_plan"] = {
            "kind": "Mine Shaft", "version": _lp_mine.PLAN_VERSION,
            "kit": mine_plan.get("kit"), "mirror": bool(mine_plan["mirrored"]), "angle": 0.0,
        }
    new_nodes.append(
        {
            "id": sid,
            "name": f"{p_name} — {s_name}",
            "type": "Structure",
            "x": px,
            "y": py,
            "elevation": p_elevation or 0.0,
            "local_x": anchor_x,
            "local_y": anchor_y,
            "width": float(w),
            "height": float(l),
            "z_level": 0,
            "blob": b_blob,
        }
    )
    new_edges.append({"type": "CONTAINS", "from": poi_id, "to": sid})
    if plan:
        emit_interior(
            plan, new_nodes, new_edges, sid, anchor_x, anchor_y, 0.0,
            p_elevation or 0.0, poi_id
        )
    elif mine_plan:
        from db import landmark_plans as _lp_mine
        _lp_mine.emit_landmark_interior(
            mine_plan, new_nodes, new_edges, sid, anchor_x, anchor_y, 0.0,
            float(p_elevation or 0.0), poi_id,
        )
    else:
        generate_house_interior(
            new_nodes, new_edges, sid, subcategory, 50.0, 50.0, w, l, 0.0, p_elevation or 0.0, poi_id,
            venue_kind=b_blob.get("venue_kind"),
        )

    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, new_nodes, new_edges)
        if not (_household_staffed and subcategory == "Keep"):
            _populate_structure(conn, sid, "Function", subcategory, _current_game_date(conn))
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    _rename_holy_fittings(conn, poi_id, structure_id=sid)
    if p_type == "Fortification":
        _reconcile_chests_after_keep(conn)
    print(f"Materialized POI structure '{p_name} — {s_name}' ({sid}).")
    return [{"id": sid, "name": f"{p_name} — {s_name}"}]


def ensure_structure_interior(conn, building_id):
    """
    Generate rooms/windows/props for a structure that has none (some
    world-gen wilderness structures shipped hollow). Idempotent; returns
    True if an interior was created.
    """
    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)
        WHERE r.type = 'Room'
        RETURN count(r)
        """,
        {"id": building_id},
    )
    if res.has_next() and res.get_next()[0] > 0:
        return False

    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})
        RETURN b.name, b.local_x, b.local_y, b.width, b.height, b.elevation, b.blob
        """,
        {"id": building_id},
    )
    if not res.has_next():
        return False
    b_name, lx, ly, w, l, elevation, blob_str = res.get_next()
    try:
        blob = json.loads(blob_str) if blob_str else {}
    except (TypeError, ValueError):
        blob = {}

    parent_id = None
    parent_type = None
    res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) RETURN p.id, p.type ORDER BY p.id LIMIT 1",
        {"id": building_id},
    )
    if res.has_next():
        parent_id, parent_type = res.get_next()
    if parent_id is None:
        return False

    # OPEN COUNTRY (db/open_country.py): the table is asked FIRST. A point's scene
    # Structure, and a wilderness landmark of an outdoor kind (a Quarry, a Burial
    # Mound, a Watchtower Ruin...), is an open-air scene -- one Room, no walls --
    # never the walled Workshop the cascade below would fall back to (nor the
    # intact watchtower of its `watchtower` branch). The PARENT test is the point:
    # a village lot whose subcategory is also "Quarry" is a building of that village.
    # A "built" or "branch" kind falls through to the cascade, as it always did.
    if parent_type in open_country.BIOMES and (
            blob.get("point_scene") or open_country.mode_of(open_country.kind_of(blob, b_name)) == "scene"):
        return open_country.mint_scene_room(conn, building_id)

    # OPEN COUNTRY phase 4 (db/landmark_plans.py): a wilderness landmark whose kind the table calls "built"
    # (Hunter's Cabin, Lighthouse, Mine Shaft...) is laid out by its own planner, never the cascade's
    # two-room Workshop. Keyed on the TABLE's mode (not BUILT_READY, which only says whether the county map
    # may call it purpose-built), and on the PARENT being a wilderness point, as above: a town lot whose
    # subcategory happens to be "Lighthouse" is a building of that town. A kind with no planner gets None
    # and carries on down the cascade, as it always did.
    if parent_type in open_country.BIOMES and open_country.mode_of(open_country.kind_of(blob, b_name)) == "built":
        from db import landmark_plans

        # THE KEEPER FIRST (POI interiors P1, F7): a peopled landmark's keeper is backfilled BEFORE the interior is
        # laid out, so the zones engine reads his real traits and faith (the Pious man's shrine, the Drunkard's jugs)
        # instead of planting archetype marks on someone else's life. This is the one place both entries reach (the
        # host step's ensure_landmark_host and world_building's heal-on-entry), and it runs only for a structure with
        # no rooms yet. An unpeopled kind (the witch's hut, the cove, the hideout) has no keeper: the backfill refuses it.
        try:
            if not open_country.is_unpeopled(blob, b_name) and not (blob.get("witch_hut_vacant") or blob.get("keeper_vacant") or blob.get("ever_staffed")):
                from db import workplace as _workplace
                if not _workplace.is_workplace_occupied(conn, building_id):
                    backfill_structure_occupants(conn, building_id)
        except Exception as exc:       # the interior is the look; a keeper that fails to mint is minted on entry
            print(f"[landmark_plans] keeper backfill before the interior of {building_id} failed: {exc}")
        made = landmark_plans.ensure_landmark_interior(conn, building_id, b_name, blob, parent_id, lx, ly, elevation)
        if made is not None:
            # The keeper was minted BEFORE the rooms existed, and _populate_structure's ensure_sleep_assignments ran
            # while the structure had none (it returns {} for a house with no bedrooms): bed him now, whichever
            # entry minted the interior (the move engine, the wild stage and the building endpoint all reach here).
            # Idempotent: a soul already bedded keeps his bed. Never blocks the interior it follows.
            try:
                from db.sleep_assign import ensure_sleep_assignments
                ensure_sleep_assignments(conn, building_id)
            except Exception as exc:
                print(f"[landmark_plans] bedding the keeper of {building_id} failed: {exc}")
            return made

    # THE MILLS (the machine slice, 2026-11-01): a wilderness Watermill or Windmill that has NO rooms yet (this
    # function runs only for such a structure) is laid out by its own planner -- the gear train drawn inside, the
    # plan stamped on its blob -- instead of poi_generator's 10x10 box. Its table mode stays "branch" (the
    # Monastery and the Farmstead are poi_generator's still, and every branch reader keeps working). A mill that
    # already has rooms never reaches this line (an old world's keeps its minted interior: the reroll policy), and
    # a town's mill (parent not a wilderness point) keeps the cascade.
    if parent_type in open_country.BIOMES and open_country.kind_of(blob, b_name) in ("Watermill", "Windmill"):
        from db import landmark_plans

        made = landmark_plans.ensure_landmark_interior(conn, building_id, b_name, blob, parent_id, lx, ly, elevation)
        if made is not None:
            return made

    # TOLL HOUSES & MOUNTAIN PASS TOLLGATES (OI-4248): purpose-built v2 interiors via TOLL_PLANNERS
    # under Crossing / Highland Pass / County parents (NEVER Settlement/Village).
    if parent_type in ("Crossing", "Highland Pass", "County"):
        from db import tolls as _tolls_int
        _tk = _tolls_int.toll_kind(b_name, blob)
        if _tk in ("bridge", "road", "ferry", "pass"):
            from db import landmark_plans
            _toll_kind = "Mountain Pass Tollgate" if _tk == "pass" else "Toll House"
            made = landmark_plans.ensure_toll_interior(
                conn, building_id, b_name, blob, parent_id, lx, ly, elevation, _toll_kind
            )
            if made is not None:
                return made

    # KIND FIRST: a structure of a new world stores what it is (a wilderness
    # landmark's blob.charter_subcategory is its BIOME_LOCATIONS kind, whatever
    # its name says); only an old world's, which has no blob, is told by its name.
    subcategory = blob.get("charter_subcategory") or blob.get("kind") or (b_name or "Cottage")
    angle = float(blob.get("angle", 0.0))
    # Kuzu stores LocationNode.local_x/local_y/width/height as 32-bit FLOAT (schema.py:64).
    # Prefer the exact 64-bit local_x/local_y stored on the blob when present so lot_key
    # (:.1f) never flips at a .x5 midpoint and room polygons match materialize_single_lot;
    # strip float32 tail noise from width/height (error <= 3.8e-6 m for lots <= 128 m, so
    # 3-decimal v2 lots and form thresholds like 8.4 round-trip exactly).
    lx_val = float(blob["local_x"]) if isinstance(blob.get("local_x"), (int, float)) else float(lx or 50.0)
    ly_val = float(blob["local_y"]) if isinstance(blob.get("local_y"), (int, float)) else float(ly or 50.0)
    w_raw = round(float(w), 5) if w else 8.0
    l_raw = round(float(l), 5) if l else 9.0
    from db import town_house_plan
    from db import town_shop_plan
    from db import religious_plan
    if subcategory in town_shop_plan.SHOP_KINDS:
        w = max(town_shop_plan.MIN_LOT[0], w_raw)
        l = max(town_shop_plan.MIN_LOT[1], l_raw)
    elif subcategory in town_house_plan.HOUSE_KINDS:
        # (the house's own least, as its raise had it: a 3.8 m cottage filled hollow is the cottage its lot raises)
        _mw, _ml = town_house_plan.MIN_LOT[town_house_plan.HOUSE_KINDS[subcategory]]
        w = max(_mw, w_raw)
        l = max(_ml, l_raw)
    elif subcategory in religious_plan.RELIGIOUS_KINDS:
        # (its own least, not the 6x7 m floor: a 3x5 m wayside shrine filled hollow stays the shrine its lot raises; Neon diff2 #13)
        _mw, _ml = religious_plan.MIN_LOT[subcategory]
        w = max(_mw, w_raw)
        l = max(_ml, l_raw)
    else:
        w = max(6.0, w_raw)
        l = max(7.0, l_raw)

    # A hollow tavern or inn from an old world has no grade yet: venue_of grades
    # it from its settlement and writes it once. (Only a structure with NO rooms
    # reaches here; one that already has its rooms returned above and keeps them.)
    venue_kind = blob.get("venue_kind")
    if venue_kind is None and venues.kind_for_subcategory(subcategory) is not None:
        try:
            v = venues.venue_of(conn, building_id)
            venue_kind = v["kind"] if v else None
        except Exception as exc:
            print(f"[venues] grading {building_id} failed: {exc}")

    new_nodes = []
    new_edges = []
    generate_house_interior(
        new_nodes, new_edges, building_id, subcategory,
        lx_val, ly_val, w, l, angle, float(elevation or 0.0),
        parent_id, venue_kind=venue_kind, hall_wealth=_hall_wealth(conn, parent_id, (subcategory,)),
        shop_lot=blob.get("shop_lot") if isinstance(blob.get("shop_lot"), dict) else None,
        faith=blob.get("faith") or _place_faith(conn, parent_id, (subcategory,)),
    )

    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, new_nodes, new_edges)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    _rename_holy_fittings(conn, parent_id, structure_id=building_id)
    print(f"Generated interior for hollow structure '{b_name}' ({building_id}).")
    return True


def ensure_enough_beds(conn, building_id):
    """
    Top up a structure's sleeping capacity to match its residents by laying
    floor Bedrolls along free wall stretches of its sleeping rooms (a straw
    mat on the floor beats the street). Idempotent: counts every visit, only
    adds the shortfall. Returns how many bedrolls were added.
    """
    import math
    import re as _re

    from db.sleep_assign import BED_CAPACITY

    res = conn.execute(
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) RETURN count(c)",
        {"id": building_id},
    )
    n_res = res.get_next()[0] if res.has_next() else 0
    if n_res == 0:
        return 0

    srow = conn.execute(
        "MATCH (b:LocationNode {id: $id}) RETURN b.name, b.blob",
        {"id": building_id},
    )
    sname, sblob = srow.get_next() if srow.has_next() else ("", "")
    rooms = {}
    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)
        WHERE r.type = 'Room'
        RETURN r.id, r.name, r.z_level, r.polygon, r.x, r.y, r.elevation, r.blob
        """,
        {"id": building_id},
    )
    import move_engine as _me_beds

    while res.has_next():
        rid, name, z, poly, x, y, elev, rblob = res.get_next()
        try:
            _rb = (json.loads(rblob) if isinstance(rblob, str) and rblob else rblob or {})
            if not isinstance(_rb, dict):
                _rb = {}
        except (TypeError, ValueError, AttributeError):
            _rb = {}
        _rrole = _rb.get("room_role")
        if _rrole == "loft":
            continue    # a castle's loft is nobody's bedroom (db/castle_lofts)
        if _me_beds.grounds_target_types(_rb, struct_blob=sblob, struct_name=sname):
            continue    # open-air grounds / plaza room (e.g. courtyard, Market Ground): never bedded
        rooms[rid] = {"name": name or "", "z": z, "poly": poly,
                      "x": x, "y": y, "elev": elev, "assets": []}
    if not rooms:
        return 0

    capacity = 0
    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode)
        WHERE r.type = 'Room' AND a.type = 'AssetPoint'
        RETURN r.id, a.name, a.local_x, a.local_y
        """,
        {"id": building_id},
    )
    while res.has_next():
        rid, aname, ax, ay = res.get_next()
        if rid in rooms:
            rooms[rid]["assets"].append((ax, ay))
        capacity += BED_CAPACITY.get(aname, 0)

    shortfall = n_res - capacity
    if shortfall <= 0:
        return 0

    bedroomish = _re.compile(r"sleep|chamber|bed|loft|quarters|dormit|solar|hall", _re.I)
    candidates = [rid for rid, v in rooms.items()
                  if bedroomish.search(v["name"]) and "stair" not in v["name"].lower()]
    if not candidates:
        candidates = [rid for rid, v in rooms.items() if "stair" not in v["name"].lower()]
    if not candidates:
        candidates = list(rooms.keys())

    new_nodes, new_edges = [], []
    added = 0
    for rid in candidates:
        if added >= shortfall:
            break
        v = rooms[rid]
        try:
            ring = json.loads(v["poly"])[0]
        except (TypeError, ValueError, IndexError):
            continue
        pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
        if len(pts) < 4:
            continue
        cxr = sum(p[0] for p in pts) / len(pts)
        cyr = sum(p[1] for p in pts) / len(pts)
        spots = []
        for i in range(len(pts)):
            ax_, ay_ = pts[i]
            bx_, by_ = pts[(i + 1) % len(pts)]
            ex, ey = bx_ - ax_, by_ - ay_
            elen = math.hypot(ex, ey)
            if elen < 3.0:
                continue  # wall too short for a bedroll plus walkway
            nx_, ny_ = -ey / elen, ex / elen
            mx_, my_ = (ax_ + bx_) / 2.0, (ay_ + by_) / 2.0
            if (cxr - mx_) * nx_ + (cyr - my_) * ny_ < 0:
                nx_, ny_ = -nx_, -ny_
            # A bedroll is ~1.9 m long and faces away from the wall, so its
            # centre must sit well clear of it.
            for t in (0.3, 0.7, 0.5):
                spots.append((ax_ + ex * t + nx_ * 1.15, ay_ + ey * t + ny_ * 1.15))
        for px, py in spots:
            if added >= shortfall:
                break
            if any(math.hypot(px - qx, py - qy) < 1.1 for qx, qy in v["assets"]):
                continue
            ap_id = f"loc_{uuid.uuid4()}"
            new_nodes.append({
                "id": ap_id,
                "name": "Bedroll",
                "type": "AssetPoint",
                "x": float(v["x"] or 0.0),
                "y": float(v["y"] or 0.0),
                "elevation": float(v["elev"] or 0.0),
                "local_x": float(px),
                "local_y": float(py),
                "width": 0.0,
                "height": 0.0,
                "z_level": int(v["z"] or 0),
                "polygon": json.dumps([]),
            })
            new_edges.append({"type": "CONTAINS", "from": rid, "to": ap_id})
            v["assets"].append((px, py))
            added += 1

    if not new_nodes:
        return 0
    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, new_nodes, new_edges)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    print(f"Added {added} bedroll(s) to {building_id} "
          f"({n_res} residents vs capacity {capacity}).")
    return added


def occupation_subcategory(blob, name):
    """The placeholder_generator.OCCUPATIONS subcategory a structure's staff
    follows: the blob's, else a name match against OCCUPATIONS (an old world's
    wilderness structures have no blob and are named by their bare kind).

    KIND FIRST (the naming phase): a NEW world's landmark stores what it is
    (blob.kind, charter_subcategory = its BIOME_LOCATIONS name) and its
    occupation follows the KIND, never the place's name ("Dengate Lighthouse").
    A kind OCCUPATIONS does not key exactly ("Mine Shaft", "Isolated
    Monastery", "Salt Pans", "Watchtower Ruin", the pass tollgate) maps as the
    name rule always mapped it -- the first OCCUPATIONS key found inside the
    kind -- so every kind keeps the trade it always had; the rest stay a
    generic Keeper."""
    from db.placeholder_generator import OCCUPATIONS

    blob = blob if isinstance(blob, dict) else {}
    subcategory = blob.get("charter_subcategory", "")
    if (subcategory == "Keep" or blob.get("subcategory") == "Keep" or blob.get("kind") == "Keep"
            or (not subcategory and re.match(r"Keep\b(?!er)", str(name or "")))):
        return "Keep"
    if not subcategory:
        name_lower = (name or "").lower()
        for key in OCCUPATIONS:
            if key.lower() in name_lower:
                return key
        return subcategory
    if blob.get("kind") and subcategory not in OCCUPATIONS:
        kind_lower = subcategory.lower()
        for key in OCCUPATIONS:
            if key.lower() in kind_lower:
                return key
    return subcategory


def backfill_structure_occupants(conn, building_id):
    """
    Populate a single occupant-less structure (wilderness tollgates,
    farmsteads etc. from world-gen shipped empty). Subcategory comes from the
    blob, else a name match against OCCUPATIONS, else a generic Keeper.
    """
    res = conn.execute(
        "MATCH (b:LocationNode {id: $id}) RETURN b.name, b.blob", {"id": building_id}
    )
    if not res.has_next():
        return False
    b_name, blob_str = res.get_next()
    try:
        blob = json.loads(blob_str) if blob_str else {}
    except (TypeError, ValueError):
        blob = {}

    # EMPTY MEANS EMPTY (open country): a ruin, a battlefield, a mound, a wreck, a
    # peak, a cave, a hideout, a cove, a witch's hut and every point's scene hold no
    # soul. The table wins over OCCUPATIONS ("Watchtower Ruin" has watchmen there);
    # without this the generic fallback minted a "Keeper" into each, dressed as an officer.
    if open_country.is_unpeopled(blob, b_name):
        return False
    # VACANCY & FINITE-POPULATION LAW (keeper_franchises / witch_pois): once staffed or vacated, never respawn.
    # Town Residential houses stay governed by town_plots.unrefillable (not ever_staffed).
    if isinstance(blob, dict) and (blob.get("witch_hut_vacant") or blob.get("keeper_vacant")
                                   or (blob.get("ever_staffed") and str(blob.get("charter_category") or "").strip() != "Residential")):
        return False
    # AN EMPTIED HOUSE STAYS EMPTY: a town building on an empty, fallen or burnt plot (layout
    # v2, db/town_plots) is not refilled with strangers. A place with no plot states: one read.
    _town = blob.get("parent_settlement_id") if isinstance(blob, dict) else None
    if _town and building_id in town_plots.unrefillable(conn, str(_town)):
        return False
    from db import workplace as _workplace
    if _workplace.is_workplace_occupied(conn, building_id):
        return False
    if open_country.kind_of(blob, b_name) == "Swamp Witch's Hut":
        from db import witch_pois
        return witch_pois.populate_swamp_witch_hut(conn, building_id) is not None

    subcategory = occupation_subcategory(blob, b_name)
    _keep_fort = None
    if subcategory == "Keep":
        _fr = conn.execute("MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(b:LocationNode {id: $id}) "
                           "RETURN f.id", {"id": building_id})
        if _fr.has_next():
            _keep_fort = _fr.get_next()[0]
            _ensure_fort_household(conn, _keep_fort)    # before: _populate_structure reads it (bugs-1124 P6)

    conn.execute("BEGIN TRANSACTION")
    # A building's people do not depend on WHEN it is peopled (the raise goes
    # nearest the gate first, in whatever order the ride's steps fall): its
    # household is drawn from a Random seeded by its id (seed_key), never the global one.
    try:
        _populate_structure(
            conn,
            building_id,
            blob.get("charter_category", "Function"),
            subcategory,
            _current_game_date(conn),
            seed_key=f"{building_id}|people",
        )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    if _keep_fort:
        _ensure_fort_household(conn, _keep_fort)       # top-up
    try:
        import move_engine as _me_bf
        _me_bf.seed_plaza_staff(building_id)
    except Exception as _exc_ps:
        print(f"[backfill] plaza staff seed skipped for {building_id}: {_exc_ps}")
    return True


def ensure_keepers_and_titles(conn, settlement_id, budget=8):
    """
    People at most `budget` unpeopled non-Residential Structures directly under
    `settlement_id` (in id order) and ensure working-building titles.
    Caller holds `_generation_lock`. Returns {"staffed": n, "titled": m}.
    """
    if conn is None or not settlement_id:
        return {"staffed": 0, "titled": 0}
    from db import shop_names

    sid = str(settlement_id)
    working_ids = []
    res = conn.execute(
        """
        MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)
        WHERE b.type = 'Structure'
        RETURN b.id, b.blob
        ORDER BY b.id
        """,
        {"id": sid},
    )
    while res.has_next():
        bid, blob_str = res.get_next()
        try:
            blob = json.loads(blob_str) if blob_str else {}
        except (TypeError, ValueError):
            blob = {}
        if not isinstance(blob, dict):
            blob = {}
        if str(blob.get("charter_category") or "").strip() != "Residential" and not (blob.get("ever_staffed") or blob.get("keeper_vacant") or blob.get("witch_hut_vacant")):
            working_ids.append(bid)

    from db import workplace as _workplace
    occupied = set()
    if working_ids:
        _occ_qs = [
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
            RETURN DISTINCT b.id
            """,
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
            RETURN DISTINCT b.id
            """,
        ]
        if _workplace.has_table(conn):
            _occ_qs.append(
                """
                MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:WORKS_AT]-(c:Character)
                WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
                RETURN DISTINCT b.id
                """
            )
        for q in _occ_qs:
            res = conn.execute(q, {"id": sid})
            while res.has_next():
                occupied.add(res.get_next()[0])

    todo = [bid for bid in working_ids if bid not in occupied]
    if todo:
        shut = town_plots.unrefillable(conn, sid)     # empty/fallen/burnt plots (v2): not refilled
        todo = [bid for bid in todo if bid not in shut]
    limit = max(0, int(budget))
    staffed = 0
    for bid in todo:
        if staffed >= limit:
            break
        if backfill_structure_occupants(conn, bid) and _workplace.is_workplace_occupied(conn, bid):
            staffed += 1

    titled = shop_names.ensure_titles(conn, sid)
    return {"staffed": staffed, "titled": titled}


_LOT_BUILT_NAME = re.compile(r" \[\d+\]$")
# Structures a raise has already offered people to in this process and that
# took nobody (a wellhouse, a shrine with no keeper): not asked again.
_RAISE_TRIED = {}
# Buildings a raise has offered once this process and that still showed empty (or threw): a
# second such offer settles them as tried. A building is NEVER tried before it has run.
_RAISE_OFFERED = {}


def reset_raise_memo():
    """A NEW WORLD or a restored save (idle_engine.reset_town_memos calls this): the charter ids
    are minted from the settlement id, so a stale memo would leave the same ids unpeopled for good."""
    _RAISE_TRIED.clear()
    _RAISE_OFFERED.clear()


def _charter_built(structs):
    """Has this place had its CHARTER build? A lot raised on a click (or an inn
    raised for a halt on the road: lodging.materialise_halt) is named
    "<Archetype> [n]" (_build_slot_nodes); a charter building carries its
    charter name ("Big House #4", "Great Tavern"). So a place with structures
    but none of them charter-named has only stray lots: it is still to be
    raised. (review 2026-11-10: "has any Structure" left every town a journey
    had once halted in unraisable for good.)"""
    return any(not _LOT_BUILT_NAME.search(str(st.get("name") or "")) for st in structs or ())


def _rows_god(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _unpeopled_structures(conn, settlement_id):
    """Ids (in id order) of the place's Structures with nobody LOCATED_IN the
    building or one of its rooms. Plain reads, the difference in Python."""
    from db import workplace as _wp_u
    ids = [bid for bid, raw in _rows_god(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id", {"id": settlement_id})
           if not ((bl := _wp_u._blob(raw)).get("keeper_vacant") or bl.get("witch_hut_vacant")
                   or (bl.get("ever_staffed") and str(bl.get("charter_category") or "").strip() != "Residential"))]
    if not ids:
        return []
    peopled = {r[0] for r in _rows_god(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' RETURN DISTINCT b.id", {"id": settlement_id})}
    peopled |= {r[0] for r in _rows_god(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->"
        "(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' RETURN DISTINCT b.id", {"id": settlement_id})}
    # a house on an empty, fallen or burnt plot (v2, db/town_plots) is not to be peopled
    peopled |= town_plots.unrefillable(conn, settlement_id)
    from db import workplace as _workplace
    if _workplace.has_table(conn):
        peopled |= {r[0] for r in _rows_god(
            conn,
            "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:WORKS_AT]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false RETURN DISTINCT b.id",
            {"id": settlement_id})}
    return _nearest_the_gate(conn, settlement_id, [b for b in ids if b not in peopled])


def _nearest_the_gate(conn, settlement_id, ids):
    """`ids` ordered by the distance of each building's lot from the town's
    ARRIVAL POINT (town_arrival.arrival_point: where the party stands on riding
    in), the gate's street first; a building with no lot, or a town with no
    layout, keeps id order after them. The same order on every call (the layout
    and the last trip's approach do not change between steps), so a resumed
    raise goes on where it stopped."""
    try:
        from db import town_arrival
        layout = load_cached_layout(settlement_id)
        arr = town_arrival.arrival_for(conn, settlement_id, layout) if layout else None
        if not arr:
            return ids
        ax, az = float(arr["x"]), float(arr["z"])
        at = {}
        for slot in layout.get("buildings") or []:
            sid = slot.get("structure_id")
            if sid and "x" in slot and "z" in slot:
                at[sid] = (float(slot["x"]) - ax) ** 2 + (float(slot["z"]) - az) ** 2
        return sorted(ids, key=lambda b: (at.get(b, float("inf")), b))
    except Exception as exc:
        print(f"[raise] arrival order not drawn for {settlement_id}: {exc}")
        return ids


def raise_town(conn, settlement_id, budget_s=None, charter_only=False):
    """THE TOWN IS RAISED ON THE ROAD (Living Towns, 2026-11-10).

    Only the county the world is born in is built at birth
    (poi_generator._materialize_detailed). Every Settlement and Village of every
    other county is a bare node: no Structure, nobody living in it, nothing
    with a name, until a lot is clicked (measured on the testbed: 394 of 398
    places). So a town a day away had empty streets and a directory of
    nameless lots, and its reeve had no house.

    This gives such a place, ONCE, the charter build the seat county got at
    birth (the charter's halls, shops and houses matched into the layout's
    free lots, their rooms, their households and staff), then its shop names.
    A village is about a second, a town ten, a city a minute and a half, so:

    IN STEPS, AND RESUMABLE (review 2026-11-10). The buildings and rooms go in
    first, in one write, WITHOUT their people; then the unpeopled buildings
    are peopled one building a transaction (backfill_structure_occupants)
    until `budget_s` seconds of this call are spent. A call that runs out
    answers `done: False` and the next call goes on where it stopped, in this
    process or after a save and load: "still to do" is read from the world
    (a building with nobody in it), never remembered. `budget_s=None` does it
    all in one call. So no write is longer than one building, the caller can
    let go of its lock between steps, and a ride can show how far along it is.

    A place whose charter stands (`_charter_built`) keeps its buildings; its
    still-empty ones are peopled the same way (a seat-county shop nobody has
    entered). Anything that is not a Settlement or Village is left alone.
    `charter_only=True` (the ride's first step, JourneyBar: laid before the
    first tick, the people raised between legs): lays the charter and stops
    before the peopling, answering "charter": True and `left` (the unpeopled
    buildings); a place whose charter already stands answers the same without
    doing anything. The peopling is nearest the arrival point first
    (_nearest_the_gate).
    Takes no lock: the caller holds world_api._generation_lock, as for
    materialize_single_lot.
    Returns {"built": bool (the charter was laid by THIS call), "done": bool,
    "structures": n, "left": n unpeopled still to offer, "staffed": n peopled
    by this call, "titled": n}."""
    import time as _time
    t0 = _time.perf_counter()
    out = {"built": False, "done": True, "structures": 0, "left": 0, "staffed": 0, "titled": 0,
           "charter": False}
    if conn is None or not settlement_id:
        return out
    row = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                       {"id": settlement_id})
    stype = row.get_next()[0] if row.has_next() else None
    if stype not in ("Settlement", "Village"):
        return out
    if not _charter_built(existing_structures(conn, settlement_id)):
        # The layout through the lazy door: cached or drawn now, its links
        # healed against THIS database (a stale structure_id would hide a lot
        # from assign_charter_slots), any lot already raised kept as it is.
        fresh = load_cached_layout(settlement_id) is None
        layout_dict, _gen = ensure_layout_geometry(conn, settlement_id, fit=True)
        if fresh and budget_s is not None:
            # Drawing a city's streets and lots is the longest single piece
            # (measured: most of a 45 s first step). It writes nothing to the
            # database, so it is a step of its own: the next call lays the
            # buildings on the layout just saved.
            out["done"] = False
            return out
        s_name, s_type, sx, sy, s_elevation, s_blob = _fetch_settlement(conn, settlement_id)
        _materialize_structures(conn, settlement_id, s_name, s_type, sx, sy, s_elevation,
                                s_blob, layout_dict, populate=False)
        save_layout(settlement_id, layout_dict)
        out["built"] = True
        _RAISE_TRIED.pop(str(settlement_id), None)     # a charter just laid: nothing of it was ever offered
        _RAISE_OFFERED.pop(str(settlement_id), None)
    tried = _RAISE_TRIED.setdefault(str(settlement_id), set())
    offered = _RAISE_OFFERED.setdefault(str(settlement_id), set())
    todo = [b for b in _unpeopled_structures(conn, settlement_id) if b not in tried]
    left = len(todo)
    out["charter"] = True
    if charter_only and left:
        out["done"] = False
        out["left"] = left
        out["structures"] = len(existing_structures(conn, settlement_id))
        return out
    # (charter_only with nobody left to people falls through to the finishing below)
    for bid in todo:
        if budget_s is not None and (_time.perf_counter() - t0) >= budget_s:
            break
        _threw = False
        try:
            if backfill_structure_occupants(conn, bid):
                out["staffed"] += 1
                _again = True
            else:
                tried.add(bid)      # backfill found nothing to do here (a wellhouse, a shrine): not asked again
                _again = False
        except Exception as exc:
            print(f"[raise] {bid} not peopled: {exc}")
            _threw = True
            _again = True
        if _again:
            # offered, and it may still read empty: the second offer in this process settles it
            if bid in offered:
                tried.add(bid)
            offered.add(bid)
        # `left` falls only for a building that completed (ran without throwing) or was marked
        # tried: one that threw is still owed, so `done` cannot come early (second review F4).
        if bid in tried or not _threw:
            left -= 1
    out["left"] = left
    out["done"] = left == 0
    out["structures"] = len(existing_structures(conn, settlement_id))
    if out["done"] and out["structures"]:
        from db import shop_names
        out["titled"] = int(shop_names.ensure_titles(conn, settlement_id) or 0)
        if out["built"] or out["staffed"]:
            try:
                from db import kin_web
                kin_web.weave_settlement(conn, settlement_id)
            except Exception as exc:
                print(f"[kin_web] weave_settlement({settlement_id}) skipped: {exc}")
    return out


def main():
    import kuzu

    if len(sys.argv) < 2:
        print("Usage: python generate_on_demand.py <settlement_id>")
        sys.exit(1)

    settlement_id = sys.argv[1]

    db_path = world_paths.db_file()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    from db.sleep_assign import ensure_schema

    ensure_schema(conn)

    try:
        layout, created = ensure_settlement_layout(conn, settlement_id)
        state = "generated" if created else "loaded/relinked"
        print(f"Layout {state}: {len(layout.get('buildings', []))} building slots.")
    except (LookupError, ValueError, RuntimeError) as e:
        print(str(e))
        sys.exit(1)

    del conn
    del db


if __name__ == "__main__":
    main()
