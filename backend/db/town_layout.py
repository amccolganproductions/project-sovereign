"""THE TOWN LAYOUT VERSION -- the one branch between the two settlement generators (town-layout
epic, phase B2, 2026-11-13; logs/townlay/PLAN_B.md, "AFTER ARGON revB" #5 and #6).

  v1  the Voronoi generator (test_tier3_voronoi + tier3_map_generator through
      poi_generator.generate_blob_and_buildings). Every place WITHOUT the stamp is v1 for good:
      an old world keeps loading, and a lost layout file regenerates exactly as it always did.
  v2  db/town_plan.py (site -> reason -> skeleton -> plots -> landmarks -> edge).

THE STAMP is `layout_version: 2` on a Settlement / Village blob, written by the world forge
(poi_generator's setting pass) as `castle_plan_version` is written on a keep's blob; the layout
file a v2 place draws carries `version: 2`. Not meta.json (a probe's world copy has none) and
not "has a setting" (old worlds have one). `is_v2(blob)` is the ONE reading of the stamp:

  * `draw()` is the one door both the forge (poi_generator._materialize_detailed) and the lazy
    path (generate_on_demand._generate_layout_geometry) go through for a place's layout. The
    caller hands it the v1 call it always made, as a thunk, so the v1 path is byte-for-byte
    what it was.
  * `charter_roster()` is the one deterministic roster of a v2 place, used by the forge, the
    lazy raise (generate_on_demand._materialize_structures) and the plan itself.
  * `miniature()` derives the county map's `visual_buildings` / `visual_roads` from the plan.

A layout file's own `version` key (2) is what the consumers read (street_crowd, world_api,
town_arrival...): they hold a layout, not a blob.
"""
import collections
import copy
import json
import math
import os
import random
import threading
import time
import zlib

LAYOUT_V1 = 1
LAYOUT_V2 = 2
# What the world forge stamps on every town and village of a NEW world.
NEW_WORLD_LAYOUT_VERSION = LAYOUT_V2

PLOT_STATES = ("built", "spare", "empty", "fallen", "burnt", "building", "abandoned")
# A slot in one of these states has no building to enter: no door, never materialised.
NO_DOOR_STATES = ("spare", "fallen", "burnt", "building", "abandoned")
# A structure on a slot in one of these states is never refilled with strangers.
NO_REFILL_STATES = ("empty", "fallen", "burnt", "building", "abandoned")

FLAG_KEYS = ("has_river", "has_sea", "has_mountain", "has_forest", "has_plains")


def version_of(blob):
    """1 or 2: the layout generation a place's blob is stamped with (none = 1)."""
    if isinstance(blob, dict) and blob.get("layout_version") == LAYOUT_V2:
        return LAYOUT_V2
    return LAYOUT_V1


def is_v2(blob):
    return version_of(blob) == LAYOUT_V2


def is_v2_layout(layout):
    """A layout dict drawn by the v2 generator (its file carries `version: 2`)."""
    return isinstance(layout, dict) and layout.get("version") == LAYOUT_V2


def slot_state(slot):
    """A layout slot's plot state; a v1 slot (no key) is built."""
    st = (slot or {}).get("plot_state")
    return st if st in PLOT_STATES else "built"


def has_door(slot):
    return slot_state(slot) not in NO_DOOR_STATES


def kind_for(node_type, blob, name=""):
    """'Village' | 'Town' | 'City' for a place (generate_on_demand.is_city's rule)."""
    if node_type != "Settlement":
        return "Village"
    kind = blob.get("kind") if isinstance(blob, dict) else None
    if kind:
        return "City" if kind == "City" else "Town"
    return "City" if "City" in (name or "") else "Town"


def flags_of(blob):
    b = blob if isinstance(blob, dict) else {}
    return {k: bool(b.get(k, False)) for k in FLAG_KEYS}


# ----------------------------------------------------------------------------------------
# the roster
# ----------------------------------------------------------------------------------------
def _seeded(key):
    return random.Random(zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF)


def charter_roster(settlement_id, kind, flags=None, faith_id="rel_catholic"):
    """THE CHARTER of a v2 place: [{name, category, subcategory[, faith_override]}], the same
    on every call and for every caller (the forge, the lazy raise, the plan).

    Reconciled from the two v1 rosters: the lazy raise's (raise_town, 11-12) seeding --
    `random.Random(crc32(f"{id}|charter"))`, the blob's has_* flags -- and its diaspora rule
    (a Town or City with religion_geography.has_jewish_quarter(id) appends a Synagogue on the
    Chapel subcategory), with two changes so that the LIST OF BUILDINGS does not depend on the
    county's faith, which the forge does not know when it draws the plan (faith is painted after
    the places are placed):
      * the dedication of a holy name is drawn from its own Random (`name_rng`,
        crc32(f"{id}|charter-names")): from the main stream it moved every later draw;
      * the Synagogue is appended whenever the place has a Jewish quarter, the county's faith
        notwithstanding (v1 skipped it in a Jewish county: there it is a second synagogue).
    `faith_id` only names the holy buildings. `flags`: {has_river, has_sea, has_mountain,
    has_forest, has_plains} (the blob's, which a new world derives from its setting)."""
    from db.settlement_charter import SettlementCharter
    from db import religion_geography
    f = {k: bool((flags or {}).get(k, False)) for k in FLAG_KEYS}
    ch = SettlementCharter(kind, faith_id=faith_id, rng=_seeded(f"{settlement_id}|charter"),
                           name_rng=_seeded(f"{settlement_id}|charter-names"), **f)
    out = ch.generate_buildings()
    if kind in ("Town", "City") and religion_geography.has_jewish_quarter(settlement_id):
        out.append({"name": "Synagogue", "category": "Function",
                    "subcategory": "Chapel", "faith_override": "rel_jewish"})
    return out


def plan_roster(buildings):
    """The roster as the plan takes it: subcategory and category only (the plan places by
    what a building IS; the names are the county's faith's and stay off the plan)."""
    return [{"name": b["subcategory"], "category": b.get("category") or "",
             "subcategory": b["subcategory"]} for b in buildings]


def charter_structure_id(settlement_id, index):
    """The charter building's structure id (generate_on_demand._materialize_structures' rule:
    stable per place and charter index, so the seeded households hang off the same id)."""
    import uuid
    return f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, f'sovereign:charter:{settlement_id}:{index}')}"


# ----------------------------------------------------------------------------------------
# the plan
# ----------------------------------------------------------------------------------------
def plan_setting(blob):
    """The setting the plan reads: the blob's, with the blob's seat flag (setting v2 carries
    `seat` already; an older record gets it here)."""
    b = blob if isinstance(blob, dict) else {}
    st = dict(b.get("setting") or {})
    if "seat" not in st:
        st["seat"] = bool(b.get("seat"))
    return st


_PLAN_CACHE_MAX = 16
_PLAN_CACHE_MAX_HF = 2
_PLAN_CACHE = collections.OrderedDict()
_PLAN_CACHE_LOCK = threading.Lock()


def clear_plan_cache():
    """Empty the in-memory `plan_v2` geometry memo."""
    with _PLAN_CACHE_LOCK:
        _PLAN_CACHE.clear()


def _plan_cache_key(settlement_id, kind, setting, roster, hf_flag, seat_flag):
    try:
        # (Carbon review) the castle odds are module knobs the probes turn
        # (castle_spot_probe); a layout drawn under other odds is another plan.
        from db import town_plan as _tp_k
        odds = (float(_tp_k.CASTLE_WATER_ODDS),
                tuple(sorted((str(k), float(v)) for k, v in
                             (_tp_k.CASTLE_FEATURE_ODDS or {}).items())))
        key = (settlement_id, kind, json.dumps(setting, sort_keys=True, default=str),
               json.dumps(roster, sort_keys=True, default=str), hf_flag, seat_flag,
               odds)
        hash(key)
        return key
    except Exception:
        return None


def plan_v2(settlement_id, kind, blob, heightfield=False):
    """The v2 layout of a place (and its heightfield when asked), its plot states applied."""
    from db import town_plan
    from db import town_plots
    setting = plan_setting(blob)
    roster = plan_roster(charter_roster(settlement_id, kind, flags_of(blob)))
    hf_flag = bool(heightfield)
    seat_flag = bool((blob or {}).get("seat"))
    key = _plan_cache_key(settlement_id, kind, setting, roster, hf_flag, seat_flag)
    if key is None:
        out = town_plan.generate_town_layout(settlement_id, kind, setting, roster,
                                             heightfield=hf_flag, seat=seat_flag)
    else:
        with _PLAN_CACHE_LOCK:
            raw = _PLAN_CACHE.get(key)
            if raw is not None:
                _PLAN_CACHE.move_to_end(key)
        if raw is None:
            t0 = time.perf_counter()
            raw = town_plan.generate_town_layout(settlement_id, kind, setting, roster,
                                                 heightfield=hf_flag, seat=seat_flag)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            with _PLAN_CACHE_LOCK:
                was_new = key not in _PLAN_CACHE
                _PLAN_CACHE[key] = raw
                _PLAN_CACHE.move_to_end(key)
                if hf_flag:
                    hf_keys = [k for k in _PLAN_CACHE if k[4]]
                    while len(hf_keys) > _PLAN_CACHE_MAX_HF:
                        _PLAN_CACHE.pop(hf_keys.pop(0), None)
                while len(_PLAN_CACHE) > _PLAN_CACHE_MAX:
                    _PLAN_CACHE.popitem(last=False)
            if was_new:
                print(f"[town_layout] plan_v2 generated {settlement_id} ({elapsed_ms:.0f} ms)")
        out = ((copy.deepcopy(raw[0]), raw[1].copy() if hasattr(raw[1], "copy") else copy.deepcopy(raw[1]))
               if hf_flag else copy.deepcopy(raw))
    layout = out[0] if hf_flag else out
    town_plots.apply(layout, blob)
    return out


def write_heightmap(settlement_id, hf):
    """{id}_heightmap.bin, the same file and units v1 writes (poi_generator: hmap * 30)."""
    import numpy as np
    from db import world_paths
    from db.town_plan import HEIGHT_SCALE
    out_dir = world_paths.tier3_dir()
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"{settlement_id}_heightmap.bin"), "wb") as f:
        f.write((np.asarray(hf, dtype=np.float32) * HEIGHT_SCALE).astype(np.float32).tobytes())


def draw(settlement_id, node_type, blob, v1, name=""):
    """THE BRANCH. A place's layout dict: `v1()` (the caller's own legacy call, unchanged) for a
    place without the stamp; else the v2 plan, its heightmap written beside the layout as v1's
    is. The caller saves the layout file."""
    if not is_v2(blob):
        return v1()
    layout, hf = plan_v2(settlement_id, kind_for(node_type, blob, name), blob, heightfield=True)
    write_heightmap(settlement_id, hf)
    return layout


def slots_by_roster(layout, buildings):
    """A v2 layout's lot for each charter building (one entry per building: the slot dict or
    None): the slot the plan placed that roster item on (`roster_index`), unless its plot is
    spare, fallen or burnt or the slot is already linked to a structure. The plan placed them,
    so no matching is done."""
    by = {}
    for s in layout.get("buildings") or []:
        ri = s.get("roster_index")
        if ri is not None and has_door(s) and not s.get("structure_id"):
            by.setdefault(int(ri), s)
    return [by.get(k) for k in range(len(buildings))]


def unplaced_offset(settlement_id, index, reach):
    """A deterministic offset (map units) round the place's centre for a charter building the
    plan could not seat (v1 drew it from the global `random`)."""
    h = zlib.crc32(f"{settlement_id}|unplaced|{index}".encode("utf-8")) & 0xFFFFFFFF
    ang = (h % 6283) / 1000.0
    r = reach * (0.3 + 0.7 * ((h >> 13) % 1000) / 1000.0)
    return math.cos(ang) * r, math.sin(ang) * r


# ----------------------------------------------------------------------------------------
# the county map's miniature
# ----------------------------------------------------------------------------------------
MINIATURE_ROADS = ("kings_road", "arterial", "street", "lane", "bridge", "ford")


def miniature(layout, sx, sy):
    """(visual_buildings, visual_roads) of the county map from a v2 layout, in world map units:
    every BUILT building as [x, y, variant 0..3, angle] (the angle in radians from the house
    to its street door, as the old scatter faced its houses to their street), and the roads
    (not the tracks, not a ferry) chained into polylines. (None, None) when the plan has no
    building (a stored '[]' reads as damage: damage_scan)."""
    if not is_v2_layout(layout):
        return None, None
    S = float(layout["size"])
    k = 0.015

    def w(x, z):
        return [round(sx + (float(x) - S / 2.0) * k, 4), round(sy + (float(z) - S / 2.0) * k, 4)]

    blds = []
    for b in layout.get("buildings") or []:
        if slot_state(b) != "built":
            continue
        ang = math.atan2(float(b.get("door_z", b["z"])) - float(b["z"]),
                         float(b.get("door_x", b["x"])) - float(b["x"]))
        area = float(b.get("w") or 0) * float(b.get("l") or 0)
        variant = 0 if area < 70 else (1 if area < 140 else (2 if area < 300 else 3))
        blds.append(w(b["x"], b["z"]) + [variant, round(ang, 4)])
    if not blds:
        return None, None
    # chain the segments of each type into polylines (shared ends have identical coordinates)
    segs = [s for s in layout.get("roads") or [] if s.get("type") in MINIATURE_ROADS]
    ends = {}
    for i, s in enumerate(segs):
        for kk in ((s["x1"], s["z1"]), (s["x2"], s["z2"])):
            ends.setdefault((s["type"], kk), []).append(i)
    used = [False] * len(segs)
    lines = []
    for i, s in enumerate(segs):
        if used[i]:
            continue
        used[i] = True
        line = [(s["x1"], s["z1"]), (s["x2"], s["z2"])]
        for head in (False, True):
            while True:
                tip = line[0] if head else line[-1]
                nxt = next((j for j in ends.get((s["type"], tip), ()) if not used[j]), None)
                if nxt is None:
                    break
                used[nxt] = True
                t = segs[nxt]
                a, b = (t["x1"], t["z1"]), (t["x2"], t["z2"])
                other = b if a == tip else a
                if head:
                    line.insert(0, other)
                else:
                    line.append(other)
        lines.append([w(x, z) for x, z in line])
    return blds, lines
