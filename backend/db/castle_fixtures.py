"""THE CASTLE-TERRAIN FIXTURES (P4c C3+C4 fix round): the forts castle_terrain_probe and
castle_site_probe plan, forged ONCE and kept in `db/fixtures/castle_terrain_fixtures.json`.

A forge's fort ids are uuid4 (and a seat town's layout, so its town_joint, is seeded by the
town's uuid), so two forges of one seed give different castles: a probe over a fresh forge saw
different castles every run. The fixture holds what a castle plan reads - each fort's id, its
envelope (tier, county wealth), its forge setting and town_joint - from the forges of fixed
seeds, the water variants (the same setting with a river or a coast moved within reach), and
for a few joined forts the seat town's heightfield cropped round the castle (cm, the 1 m grid
the client renders). Every probe run then sees the same castles.

    load()                -> the fixture (forged and written first if the file is missing)
    load(reforge=True)    -> forge again and overwrite (a probe's `--reforge` switch)
"""
import base64
import contextlib
import copy
import io
import json
import os
import random
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "fixtures", "castle_terrain_fixtures.json")
FIT_PATH = os.path.join(HERE, "fixtures", "castle_fit_fixtures.json")
CT_PATH = os.path.join(HERE, "fixtures", "castle_ct_fixtures.json")      # (PLAN_CT CT-4) the rule-2 seats
SEEDS = ((31, 70), (5, 40))
N_VARIANTS = 24
N_CROPS = 6
CROP_MARGIN_M = 24


def water_variant(setting, i):
    """The fort's own setting with a river (even i) or a coast (odd i) moved within reach."""
    from db import town_plan as tp
    st = copy.deepcopy(setting)
    R, b = st["grounds_m"] / 2.0, (37.0 * i) % 360.0
    if i % 2 == 0:
        st["river"] = {"dist": 0.75 * R * tp.WORLD_PER_M, "through": False, "bearing_deg": b,
                       "width_m": 18.0, "flow_bearing_deg": (b + 90.0) % 360.0, "crossings": []}
    else:
        st["coast"] = {"dist": 0.9 * R * tp.WORLD_PER_M, "bearing_deg": b,
                       "kind": ("shore", "beach", "cliff")[i % 3], "lake": False}
    return st


def _pack(a):
    a = np.asarray(a, dtype=np.float64)
    lo = float(np.floor(a.min() * 100.0) / 100.0)
    q = np.round((a - lo) * 100.0).astype(np.uint16)
    return {"shape": list(a.shape), "lo": lo, "cm": base64.b64encode(zlib.compress(q.tobytes(), 9)).decode()}


def unpack(rec):
    q = np.frombuffer(zlib.decompress(base64.b64decode(rec["cm"])), dtype=np.uint16)
    return (q.reshape(rec["shape"]).astype(np.float64) / 100.0 + rec["lo"]).astype(np.float32)


def _worlds(work):
    """The fixed seeds' worlds forged again: (their forts with a setting, every POI by id). A forge's
    ids are fresh uuid4s: the same world under other ids (repack_crops maps them back)."""
    from db.export_terrain import export_terrain_data
    from db.map_generator import MapGenerator
    from db.poi_generator import POIGenerator
    forts, places = [], {}
    for seed, n_c in SEEDS:
        print(f"--- forging seed {seed}, {n_c} counties ---")
        with contextlib.redirect_stdout(io.StringIO()):
            mg = MapGenerator(width=1600, height=900, num_counties=n_c, num_duchies=n_c // 10,
                              num_kingdoms=2, seed=seed)
            nodes, edges = mg.generate()
            hf_w = export_terrain_data(mg, nodes, out_dir=os.path.join(work, f"terrain_{seed}"))
            random.seed(seed)
            poi_nodes, _ = POIGenerator(nodes, edges, active_counties=set(), heightfield=hf_w).generate()
        forts += [n for n in poi_nodes if n["type"] == "Fortification" and (n.get("blob") or {}).get("setting")]
        places.update({n["id"]: n for n in poi_nodes})
    return forts, places


def _crop(f, jt, town, tid=None):
    """(the seat town's ground in metres cropped round its castle, packed as the forge keeps it; the town's layout)"""
    from db import town_layout
    from db import town_plan as tp
    with contextlib.redirect_stdout(io.StringIO()):
        lay, thf = town_layout.plan_v2(tid or town["id"], town_layout.kind_for(town["type"], town["blob"],
                                       town.get("name", "")), town["blob"], heightfield=True)
    thf = thf * tp.HEIGHT_SCALE
    half = int(round(max(float(f["setting"]["grounds_m"]), float(jt.get("grounds_m") or 0.0)) * 0.75)) + CROP_MARGIN_M
    cx, cz = (int(round(float(v))) for v in jt["centre"])
    x0, z0 = max(0, cx - half), max(0, cz - half)
    x1, z1 = min(thf.shape[1], cx + half + 1), min(thf.shape[0], cz + half + 1)
    return dict(_pack(thf[z0:z1, x0:x1]), origin=[x0, z0]), lay


def forge(work):
    from db import settlement_setting as ss
    old = ss.ESTATE_RULE
    ss.ESTATE_RULE = 1
    try:
        forts, places = _worlds(work)
    finally:
        ss.ESTATE_RULE = old
    out = {"v": 1, "seeds": [list(s) for s in SEEDS], "forts": [], "variants": [], "town_crops": {}}
    for f in forts:
        b = f["blob"]
        out["forts"].append({"id": f["id"], "envelope": b.get("envelope"), "setting": b["setting"],
                             "town_joint": b.get("town_joint")})
    lone = [f for f in out["forts"] if not f["town_joint"]]
    for i, f in enumerate(lone[:N_VARIANTS]):
        out["variants"].append({"id": f["id"] + "_w", "base": f["id"], "setting": water_variant(f["setting"], i)})
    for f in [f for f in out["forts"] if f["town_joint"]][:N_CROPS]:
        jt, town = f["town_joint"], places.get(f["town_joint"].get("seat_town_id"))
        if town is None:
            continue
        out["town_crops"][f["id"]] = _crop(f, jt, town)[0]
    return out


def forge_fit(work, rule=None):
    """(FIT-2) The FIT fixtures: for the joined and citadel seats of the same SEEDS, forged with the
    fit_rule code - the fort's id, envelope, setting (castle.fit_rule 1) and town_fit_pre, and the seat
    town's id, type, name and blob. No town_joint (the forge writes none in a fit world); probes
    compute plan (synthetic manifest) -> fit -> town plan at run time. Pure tools that plan the town
    from this blob get the PROVISIONAL (ceiling-square) plan.
    (PLAN_CT CT-4) `rule`=2 forges with CASTLE_FIT_RULE and CROWN_RULE forced to 2 IN MEMORY for this forge only
    (the constants in code stay 1): the seats then carry the rule-2 stamps (spot, envelope ground, town_fit_pre v 2,
    seat_stand) and the fort siting of e50bdf4b."""
    from db import settlement_setting as ss
    old = (ss.CASTLE_FIT_RULE, ss.CROWN_RULE, ss.ESTATE_RULE)
    ss.ESTATE_RULE = 1
    if rule:
        ss.CASTLE_FIT_RULE = ss.CROWN_RULE = int(rule)
    try:
        forts, places = _worlds(work)
    finally:
        ss.CASTLE_FIT_RULE, ss.CROWN_RULE, ss.ESTATE_RULE = old
    out = {"v": 1, "seeds": [list(s) for s in SEEDS], "seats": []}
    for f in forts:
        b = f["blob"]
        pre = b.get("town_fit_pre")
        town = places.get(pre.get("seat_town_id")) if isinstance(pre, dict) else None
        if town is None:
            continue
        out["seats"].append({
            "fort": dict({"id": f["id"], "envelope": b.get("envelope"), "setting": b["setting"], "town_fit_pre": pre},
                         **({"seat_stand": b.get("seat_stand")} if rule else {})),
            "form": (town["blob"].get("setting") or {}).get("castle", {}).get("form"),
            "town": {"id": town["id"], "type": town["type"], "name": town.get("name", ""), "blob": town["blob"]}})
    return out


def load_fit(reforge=False, work=None):
    """The fit fixtures (forged with the current code and written first if the file is missing)."""
    if reforge or not os.path.exists(FIT_PATH):
        import tempfile
        fx = forge_fit(work or tempfile.mkdtemp(prefix="castle_fit_fixtures_"))
        os.makedirs(os.path.dirname(FIT_PATH), exist_ok=True)
        with open(FIT_PATH, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(fx, fh, separators=(",", ":"), sort_keys=True)
        forms = [s["form"] for s in fx["seats"]]
        print(f"castle fit fixtures forged: {len(forms)} seats ({forms.count('joined')} joined, "
              f"{forms.count('citadel')} citadel) -> {FIT_PATH} ({os.path.getsize(FIT_PATH) // 1024} KB)")
    with open(FIT_PATH, encoding="utf-8") as fh:
        fx = json.load(fh)
    # (review B1) the file was forged (FIT-2) before FIT-1a put crown_rule on every new fort's setting
    # (settlement_setting fort_setting), so a fit seat read as forged never met the crown: the real new-world
    # pair (crown_rule + fit_rule) went untested. It is set here, as a new world's forge sets it, rather than
    # reforged: the seats' ids are named by probes and pages.
    for s in fx["seats"]:
        s["fort"]["setting"]["crown_rule"] = 1
    return fx


def load_ct(reforge=False, work=None):
    """(PLAN_CT CT-4) The rule-2 fixture set (castle_ct_fixtures.json): the SEEDS forged with the marker at 2, the
    shape of load_fit's (+ fort.seat_stand). Forged first if missing; never touches the fit or terrain files."""
    if reforge or not os.path.exists(CT_PATH):
        import tempfile
        fx = forge_fit(work or tempfile.mkdtemp(prefix="castle_ct_fixtures_"), rule=2)
        os.makedirs(os.path.dirname(CT_PATH), exist_ok=True)
        with open(CT_PATH, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(fx, fh, separators=(",", ":"), sort_keys=True)
    with open(CT_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _ids_to(a, b, m):
    """Walk a (the fixture's record) and b (a re-forge's) together: m[b's loc_ id] = a's."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() & b.keys():
            _ids_to(a[k], b[k], m)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for x, y in zip(sorted(a, key=_canon), sorted(b, key=_canon)):      # (a forge orders ties by id)
            _ids_to(x, y, m)
    elif isinstance(a, str) and isinstance(b, str) and a.startswith("loc_") and b.startswith("loc_"):
        m[b] = a


def _canon(v):
    """A record with its uuid ids blanked and its lists unordered (a forge orders ties by id), so the
    same fort in two forges compares equal."""
    def c(x):
        if isinstance(x, dict):
            return {k: c(y) for k, y in x.items()}
        if isinstance(x, list):
            return sorted((c(y) for y in x), key=lambda y: json.dumps(y, sort_keys=True))
        return "ID" if isinstance(x, str) and x.startswith("loc_") else x
    return json.dumps(c(v), sort_keys=True)


def repack_crops(fx, work):
    """(PLAN_T AM4) The fixture's town crops and their forts' town_joints re-made on the town plan as
    it is now (T1: a castle's ground in its town is natural, no levelled terrace), IN PLACE - the same
    forts under the same ids. The seed worlds are forged again; each cropped fort is found by its
    id-blind setting, its seat town given the fixture's ids back and planned under the fixture's
    town id (the plan is seeded by it). -> {fort id: (crop, town_joint)}; the caller checks and writes."""
    from db import town_plan as tp
    forts, places = _worlds(work)
    by_canon = {}
    for n in forts:
        by_canon.setdefault(_canon(n["blob"]["setting"]), []).append(n)
    out = {}
    for f in fx["forts"]:
        if f["id"] not in (fx.get("town_crops") or {}):
            continue
        hit = by_canon.get(_canon(f["setting"])) or []
        if len(hit) != 1:
            raise RuntimeError(f"{f['id']}: {len(hit)} re-forged forts match its setting")
        n, jt = hit[0], f["town_joint"]
        town = places[n["blob"]["town_joint"]["seat_town_id"]]
        m = {n["id"]: f["id"], town["id"]: jt["seat_town_id"]}
        _ids_to(f["setting"], n["blob"]["setting"], m)
        raw = json.dumps(town)
        for k, v in m.items():
            raw = raw.replace(k, v)
        crop, lay = _crop(f, jt, json.loads(raw), jt["seat_town_id"])
        out[f["id"]] = (crop, dict(tp.town_joint(lay), seat_town_id=jt["seat_town_id"]))
    return out


def load(reforge=False, work=None):
    if reforge or not os.path.exists(PATH):
        import tempfile
        fx = forge(work or tempfile.mkdtemp(prefix="castle_fixtures_"))
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        with open(PATH, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(fx, fh, separators=(",", ":"), sort_keys=True)
        print(f"castle fixtures forged: {len(fx['forts'])} forts, {len(fx['variants'])} variants, "
              f"{len(fx['town_crops'])} town crops -> {PATH} ({os.path.getsize(PATH) // 1024} KB)")
    with open(PATH, encoding="utf-8") as fh:
        return json.load(fh)


def town_crop(fx, fort_id):
    """(the cropped town heightfield in metres, its origin [x0, z0] in the town's frame) or None."""
    rec = (fx.get("town_crops") or {}).get(fort_id)
    return (unpack(rec), rec["origin"]) if rec else None
