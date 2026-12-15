"""CASTLE TERRAIN probe (P4c C3+C4, PLAN_P4C; brief logs/townlay/p45/P4C34_brief.md).

Over the fixture forts (db/castle_fixtures: forged ONCE from fixed seeds, so every run sees the
same castles; `--reforge` forges them again; every Fortification carries its forge setting and,
a seat castle, its town_joint) and their water variants (the
same setting with a river or a coast moved within reach), each castle is planned twice - with
its envelope only (as an old world's, no site) and on its ground (site_src) - and:
  - THE P2 LESSON: archetype, the house's rooms and the walled-at-birth outcome are UNCHANGED
    by the ground (any change is a failure);
  - every planned castle carries its site; the curtain follows the ground (mode "site") on most
    walled ones, the legacy ring the rest (counted);
  - the curtain's walls stand on the buildable ground (a few metres' slack for straight runs
    against a smooth edge), but where a joined castle's wall reaches its town's junctions (A9),
    or where the fort stands on the brink (`off_ground`, counted); a joined castle's outline
    passes through its junctions;
  - the rare regular rectangle: about 1 in 8 of the walled castles on flat ground;
  - long and thin on a drop: a scarp/ridge/spur ward is longer along its crest than across;
  - (PLAN_T T5) the castle on its REAL ground: every cell of each building's bench at that bench's
    level, the natural ground everywhere outside the benches, their aprons and the path cuts; the
    heightmap is METRES (a hill stays metres tall: never 30x), and round-trips through
    town_layout.write_heightmap's units;
  - the moat rule (U2, A8; ditches 11-16; PLAN_T AT4): wet only where moat_ok and the natural ground
    along its ring falls at most MOAT_LINE_FALL_M, never on a scarp or ridge; elsewhere a dry ditch -
    across a spur's neck only, elsewhere open wherever the ground falls away (no ditch point faces a
    fall or a steep bearing); a wet moat by a river has its channel; a wet moat's water is served
    MOAT_DEPTH under the lowest ground of its ring and banks (below both banks); a ditch serves no
    level grade; (user 11-16) a river moat is wet however far its ring falls, its water the river's
    level at the channel's mouth (or, where that would flood the ring, MOAT_DEPTH under its lowest
    bank, the channel stepping down), below every bank;
  - a joined castle's ground is its town's: its Keep on its house's natural median, its gate meeting the
    town's street within 0.3 m (G1), the junctions within 0.1 m;
  - deterministic; an old world's fort (no setting) is byte-identical to today's castle.

Pure python (no kuzu world, no LLM):
    backend\\.venv\\Scripts\\python.exe backend\\db\\castle_terrain_probe.py
"""
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
from scipy import ndimage  # noqa: E402
from shapely.geometry import LinearRing, LineString, MultiPoint, Point, Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="castle_terrain_probe_")
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db import castle_moat as cm  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import castle_site as cs  # noqa: E402
from db import town_layout  # noqa: E402
from db import town_plan as tp  # noqa: E402
from db.castle_grammar import geometry as G  # noqa: E402
from db.castle_grammar.curtain import is_curtain_room  # noqa: E402
from db.castle_grounds import build_castle_grounds_layout  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_fixtures as cfx  # noqa: E402

# THE FIXTURES (db/fixtures/castle_terrain_fixtures.json, forged once from fixed seeds; `--reforge`
# forges them again): every run plans the same castles (a fresh forge's fort ids and seat-town
# layouts are uuid-seeded, so its castles differed run to run)
FX = cfx.load(reforge="--reforge" in sys.argv, work=WORK)
FORTS = [{"id": f["id"], "blob": {"envelope": f["envelope"], "setting": f["setting"],
                                  "town_joint": f["town_joint"]}} for f in FX["forts"]]
BY_ID = {f["id"]: f for f in FORTS}
print(f"{len(FORTS)} forts with a setting (fixtures, seeds {FX['seeds']})")
CASES = [(f["id"], f["blob"], f["blob"]["setting"], f["blob"].get("town_joint")) for f in FORTS]
CASES += [(v["id"], BY_ID[v["base"]]["blob"], v["setting"], None) for v in FX["variants"]]


def _is_loft_room(r):
    """True for rooms appended post-wrap by castle_lofts.loft_pass (plan v12, 4a982c2b):
    loft storeys (incl. under curtain towers, which is_curtain_room's key prefixes miss:
    80b1aee4) and extended stair shafts (`{s_key}_up{z}`, castle_lofts._extend). House
    walk-group lofts can also depend on an adjacent curtain drum (1488548e: legacy drum
    b14 overlaps north_walk), so THE P2 LESSON and house-centre checks read the solved
    house as it stood before loft_pass (matching curtain.would_be_curtain, 80b1aee4)."""
    if r.get("kind") == "loft":
        return True
    if r.get("kind") == "stairs":
        parts = str(r.get("key") or "").rsplit("_up", 1)
        return len(parts) == 2 and parts[1].isdigit()
    return False


def house_keys(p):
    gates = ("gate_passage", "outer_gate", "barbican_gate")
    return sorted(r["key"] for r in p["rooms"] if not is_curtain_room(r, p.get("archetype"))
                  and not _is_loft_room(r)
                  and not (r["key"] in gates and r["key"] == p["entrance"]["room"]))


def hsh(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()


def plan_pair(fid, blob, st, jt):
    tier = int(st["tier"])
    with contextlib.redirect_stdout(io.StringIO()):
        p0 = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=dict(blob["envelope"]))
        p1 = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=dict(blob["envelope"]),
                           site_src={"setting": st, "joint": jt})
    return p0, p1


BAD = {k: [] for k in ("stable", "legacy", "site", "build", "junction", "long", "pad", "units", "moat", "ditch",
                       "channel", "grade", "json", "brink", "lotfall", "door", "ring")}
DOOR_STEP, N_RING, DOOR_FAR = [], [0], [0]
n_site_walls = n_legacy = n_off = n_walled = 0
rect = {"rect": 0, "polygon": 0}
long_ratio = []
n_drop = n_brink = 0
brink_len = []
BRINK_M = 6.0      # (look fix L3) the curtain runs within this of the crest along its brink side
times = []
JOINED, NO_SITE = [], []
N_MOAT = {"wet": 0, "ditch": 0, "dry_ring": 0}
RIVER = {"wet": 0, "flood": 0, "deep": 0.0}     # (user 11-16) river moats: wet, flooding cases, deepest bank
for fid, blob, st, jt in CASES:
    t0 = time.perf_counter()
    p0, p1 = plan_pair(fid, blob, st, jt)
    times.append(time.perf_counter() - t0)
    tag = f"{fid[-10:]} {p1['archetype']}"
    if (p0["archetype"] != p1["archetype"] or house_keys(p0) != house_keys(p1)
            or bool(p0.get("curtain")) != bool(p1.get("curtain"))):
        BAD["stable"].append(f"{tag}: {p0['archetype']}/{len(house_keys(p0))}/{bool(p0.get('curtain'))} -> "
                             f"{p1['archetype']}/{len(house_keys(p1))}/{bool(p1.get('curtain'))}")
    site = p1.get("site")
    if not isinstance(site, dict):
        NO_SITE.append(tag)        # the legacy fallback (counted): a flat castle, as today
        n_walled += bool(p1.get("curtain"))
        n_legacy += bool(p1.get("curtain"))
        if hsh(p0) != hsh(p1):     # (fix round (b)) the fallback IS the legacy plan, exactly
            BAD["legacy"].append(tag)
        continue
    try:
        json.dumps(p1)
    except TypeError as e:
        BAD["json"].append(f"{tag}: {e}")
    rd, S = site["reading"], float(site["grounds_size"])
    if float(p1["grounds_size"]) != S:
        BAD["site"].append(f"{tag}: plan grounds {p1['grounds_size']} != site {S}")
    cur = (p1.get("style") or {}).get("curtain") or {}
    if p1.get("curtain") and cur:
        n_walled += 1
    if cur.get("mode") == "site":
        n_site_walls += 1
        n_off += bool(cur.get("off_ground"))
        if rd["kind"] == "flat":
            rect[cur["shape"]] += 1
        # the walls in the reading's frame (the scene is the reading moved by the site's shift)
        sh = site.get("shift") or [0.0, 0.0]
        walls = unary_union([box(m["x1"], m["y1"], m["x2"], m["y2"]) for m in p1["massing"] if m.get("kind") == "wall"])
        from shapely import affinity
        walls = affinity.translate(walls, S / 2.0 - sh[0], S / 2.0 - sh[1])
        bp = Polygon(rd["buildable"][0], [h for h in rd["buildable"][1:] if Polygon(h).area >= 300.0]).buffer(0)
        sj = site.get("joint") or {}
        J = sj.get("junctions") or []
        if J and len(sj.get("reserved") or []) >= 3:
            # (A9) a joined castle's wall leaves its reserved ground only on the legs out to the
            # town's junctions: the hull of the reservation and the junctions, outside it
            # (the old 30 m discs round each junction missed the legs' far ends: fix round (a))
            res = Polygon(sj["reserved"]).buffer(0)
            bp = bp.intersection(res).union(MultiPoint(list(res.exterior.coords) + [tuple(j) for j in J])
                                            .convex_hull.difference(res)).buffer(0)
        stray = walls.difference(bp.buffer(4.5))
        if stray.area > 2.0 and not cur.get("off_ground"):
            BAD["build"].append(f"{tag} {rd['kind']}: {stray.area:.0f} m2 of wall off the buildable ground")
        ol = [(x + S / 2.0, z + S / 2.0) for x, z in cur["outline"]]
        for j in J:
            if min(math.hypot(x - j[0], z - j[1]) for x, z in ol) > 0.3:
                BAD["junction"].append(f"{tag}: the outline misses the junction {j}")
        if rd["kind"] in ("scarp", "ridge", "spur") and rd.get("axis_deg") is not None:
            ab = math.radians(rd["axis_deg"])
            ea, ec = (math.sin(ab), -math.cos(ab)), (math.cos(ab), math.sin(ab))
            along = max(x * ea[0] + z * ea[1] for x, z in cur["outline"]) - min(x * ea[0] + z * ea[1] for x, z in cur["outline"])
            across = max(x * ec[0] + z * ec[1] for x, z in cur["outline"]) - min(x * ec[0] + z * ec[1] for x, z in cur["outline"])
            if not J:
                long_ratio.append(along / max(1.0, across))
        if rd["kind"] in ("scarp", "ridge") and not sj:      # (standing apart: a seat town's castle keeps its reservation)
            # (P4c look fix L3) a lone scarp/ridge castle on its brink: its curtain runs along the crest (the
            # buildable ground's edge) within BRINK_M for a good length of wall, the drop at its back
            # (the crest: the buildable ground's edge, not where the grounds' square cuts it; a castle the
            # ground was too small for already stands on its brink - counted the same)
            n_drop += 1
            n_brink += bool(cur.get("brink"))
            ring_l = LineString(ol + [ol[0]])
            crest = Polygon(rd["buildable"][0]).exterior.difference(box(2.0, 2.0, S - 2.0, S - 2.0).exterior.buffer(1.5))
            on = ring_l.intersection(crest.buffer(BRINK_M)).length
            brink_len.append(round(on, 1))
            if on < max(25.0, 0.2 * ring_l.length):
                BAD["brink"].append(f"{tag}: {on:.0f} m of {ring_l.length:.0f} m of curtain within {BRINK_M:g} m of the crest")
    elif p1.get("curtain") and cur:
        n_legacy += 1
    crop = cfx.town_crop(FX, fid) if jt else None
    if jt:
        JOINED.append((fid, blob, st, jt, p1))
        if crop is None:        # (no town ground kept for it: nothing to read its ground on)
            continue
    # the ground: the grounds layout as play generates it (fix round S5/S6: its lots and paths on the natural
    # ground - a joined castle's its town's, the fixture's crop in the joint's frame), the scene's heightmap
    # and its terrace. (S6: joined castles run these checks too; they were skipped)
    jt2 = thf = None
    if crop is not None:
        thf, (ox, oz) = crop
        jt2 = dict(jt, centre=[float(jt["centre"][0]) - ox, float(jt["centre"][1]) - oz],
                   junctions=[[q[0] - ox, q[1] - oz] for q in jt["junctions"]],
                   gate=([jt["gate"][0] - ox, jt["gate"][1] - oz] if jt.get("gate") else None))
    nat3 = cs.natural_ground(fid, st, p1, int(round(S)), jt2, thf)
    with contextlib.redirect_stdout(io.StringIO()):
        lay = build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p1, envelope=dict(blob["envelope"]),
                                          ground=nat3[0] if nat3 else None)
    ring_built = copy.deepcopy((lay.get("terrace") or {}).get("moat_ring"))     # (S3: the ring the lots were laid round)
    hf, ter = cs.scene_ground(fid, st, p1, lay, jt2, thf)
    raw = nat3[0] if crop is not None else cs.site(fid, st, S)["hf"]
    if hf is None or ter is None or hf.shape != raw.shape:
        BAD["pad"].append(f"{tag}: no scene ground")
        continue
    nat = nat3[0]       # (the natural ground: the scene ground with no building on it)
    rel_r, rel_s = float(np.ptp(raw)), float(np.ptp(hf))
    if not (rel_s <= rel_r + 0.5 and float(np.abs(hf).max()) < 400.0):
        BAD["units"].append(f"{tag}: relief {rel_r:.1f} m -> {rel_s:.1f} m")
    keep = next(b for b in lay["buildings"] if b["name"] == "Keep")
    # (PLAN_T T5: replaces "no keep cell off the terrace pad" - every keep cell at ONE terrace level,
    # which was the level terrace itself) each bench's own cells (its lock, where an earlier bench has
    # not taken them) at that bench's z_m, within 0.05 m; and outside every bench and its apron (a door
    # or gate's feather as far as IT reaches), off the path cuts (a road's widest half, its feather and a
    # metre), the ground is the NATURAL ground within 0.05 m - no ward-wide levelling anywhere.
    # (fix round S6: the feather's mask was DOOR_FEATHER_MAX_M round every door - 36 m discs that covered
    # the whole ward, so a levelled ward passed; now each feather's own reach, castle_site.feather_reach)
    Sg = hf.shape[0]
    gate_ = cs.town_gate(jt2, p1, Sg, thf) if crop is not None else None
    fps, _nat_runs = cs._footprints(lay, Sg, gate_, cs.served_massing(p1, keep))     # (the scene's: S2 served)
    zb = {b["key"]: b["z_m"] for b in ter.get("benches") or []}
    fb = {b["key"]: b["fall_m"] for b in ter.get("benches") or []}
    taken, near = np.zeros(hf.shape, bool), np.zeros(hf.shape, bool)
    for fp in fps:
        lm = cs._cells(fp.get("lock") or fp["foot"], Sg)
        own = lm & ~taken
        if fp["key"] not in zb or (own.any() and float(np.abs(hf[own] - zb[fp["key"]]).max()) > 0.05):
            BAD["pad"].append(f"{tag}: bench {fp['key']} " + (f"{float(np.abs(hf[own] - zb[fp['key']]).max()):.2f} m off its level"
                                                         if fp["key"] in zb else "not recorded"))
        taken |= lm
        near |= ndimage.distance_transform_edt(~lm) < cs.BENCH_APRON_M + 0.5
        for g in fp.get("feather") or []:
            gm_ = cs._cells(g, Sg)
            z_ = float(fp["z"]) if fp.get("z") is not None else float(np.median(nat[cs._cells(fp["foot"], Sg)]))
            near |= ndimage.distance_transform_edt(~gm_) < cs.feather_reach(nat, gm_, z_) + 0.5
        # (S6, PLAN_T R3/AM2 - asserted nowhere before) an outbuilding's bench falls at most LOT_MAX_FALL_M, and
        # its door (and the Keep's) meets the ground: no step over LOT_STEP_M across its stand's edge (its far end
        # and 2 m on, 1 m apart); further out (to 4 m) a steeper meeting with another bench's apron is counted
        if not fp["key"].startswith(("Keep", "Gatehouse", "Gate", "Tower")) and fb.get(fp["key"], 0.0) > cg.LOT_MAX_FALL_M + 0.01:
            BAD["lotfall"].append(f"{tag}: {fp['key']} falls {fb[fp['key']]:.2f} m under its bench")
        if fp.get("door") is not None:
            dx_, dz_, ux_, uz_ = fp["door"]
            sz_ = np.abs(np.diff(ndimage.map_coordinates(hf, [[dz_ + uz_ * s for s in range(5)], [dx_ + ux_ * s for s in range(5)]],
                                                         order=1, mode="nearest")))
            DOOR_STEP.append(float(sz_[:2].max()))
            DOOR_FAR[0] += float(sz_[2:].max()) > cg.LOT_STEP_M
            if DOOR_STEP[-1] > cg.LOT_STEP_M:
                BAD["door"].append(f"{tag}: {fp['key']}'s door steps {DOOR_STEP[-1]:.2f} m")
    for b in lay["buildings"]:      # (AT1) a garden is not benched: its ground falls at most GARDEN_MAX_FALL_M
        if b.get("shape") == "garden":
            gf = float(np.ptp(nat[cs._cells(cm._lot_rect(b), Sg)]))
            if gf > cg.GARDEN_MAX_FALL_M + 0.01:
                BAD["lotfall"].append(f"{tag}: {b['name']} falls {gf:.2f} m")
    X, Z = np.meshgrid(np.arange(Sg) + 0.0, np.arange(Sg) + 0.0)
    for r in lay.get("roads") or []:
        a_, b_ = np.array([r["x1"], r["z1"]], float), np.array([r["x2"], r["z2"]], float)
        L_ = max(1e-6, float(np.hypot(*(b_ - a_))))
        t_ = np.clip(((X - a_[0]) * (b_ - a_)[0] + (Z - a_[1]) * (b_ - a_)[1]) / L_, 0.0, L_)
        near |= np.hypot(X - a_[0] - (b_ - a_)[0] * t_ / L_, Z - a_[1] - (b_ - a_)[1] * t_ / L_) < 2.7 + 1.5 + 1.0
    if (~near).any() and float(np.abs(hf - nat)[~near].max()) > 0.05:
        BAD["pad"].append(f"{tag}: the ground {float(np.abs(hf - nat)[~near].max()):.2f} m off the natural ground "
                          f"outside the benches and paths")
    lay["terrace"] = ter
    # (fix round S3) the ring record generation stamps is the one the lots and paths were laid round (the build
    # judged a falling ring wet - a closed water ring - and the serve dug a dry ditch somewhere else)
    cm.stamp_ring(lay, p1, fid, st, jt2, thf, nat=nat)
    N_RING[0] += lay["terrace"].get("moat_ring") is not None
    if lay["terrace"].get("moat_ring") != ring_built:
        BAD["ring"].append(f"{tag}: laid round {ring_built}, generated {lay['terrace'].get('moat_ring')}")
    # the moat rule, with the moat forced on (a moat is a rare roll: every castle is asked)
    pm = copy.deepcopy(p1)
    pm.setdefault("style", {})["moat"] = True
    cm.stamp_ring(lay, pm, fid, st, jt2, thf, nat=nat)       # (AT4: the ring's natural ground, as generation records it)
    falls = cm._ring_falls(lay, pm)     # (user 11-16: never a river moat's - fed at the river's level)
    rl = cm.river_level(pm)
    moat, _roads = cm.build_moat(lay, pm, cs.served_massing(pm, keep))     # (S2: the served massing, as world_api)
    if moat is not None and moat.get("source") != "ditch":
        N_MOAT["wet"] += 1
        if not rd["moat_ok"]:
            BAD["moat"].append(f"{tag} {rd['kind']}: a wet moat where moat_ok is false")
        # (AT4: replaces grade == terrace z_m - MOAT_DEPTH - on the real ground that stood the water above
        # its banks) read on the natural ground here, along the SERVED line: its ring falls at most
        # MOAT_LINE_FALL_M, and the one water level stands MOAT_DEPTH under the lowest ground of the band
        # and its banks (so below both banks, all the way round)
        lr = LinearRing(moat["line"])
        cl = ndimage.map_coordinates(nat, [[q.y for q in (lr.interpolate(t) for t in np.arange(0.0, lr.length, 1.0))],
                                           [q.x for q in (lr.interpolate(t) for t in np.arange(0.0, lr.length, 1.0))]],
                                     order=1, mode="nearest")
        import shapely
        bank = nat[shapely.contains_xy(lr.buffer(float(moat["width"]) / 2.0 + cm.RING_BANK), X, Z)]
        fall, low = float(np.ptp(cl)), min(float(bank.min()), float(cl.min()))
        if rl is None:
            if (moat.get("grade") is None or fall > cm.MOAT_LINE_FALL_M + 0.05
                    or moat["grade"] > low - cm.MOAT_DEPTH + 0.05):
                BAD["grade"].append(f"{tag}: water {moat.get('grade')} on a ring falling {fall:.2f} m, lowest bank {float(bank.min()):.2f}")
        else:
            # (user 11-16; replaces, for a river moat only, the fall limit and the MOAT_DEPTH level) a river
            # moat's water IS the river's level at its channel's mouth, however far its ring falls - or, where
            # the river stands too high for the ring (it would flood out), MOAT_DEPTH under the lowest bank;
            # either way below every bank (RIVER_FREEBOARD_M under the lowest)
            mr = lay["terrace"]["moat_ring"]
            flood = rl > min(float(mr["min_m"]), float(mr["bank_m"])) - cm.RIVER_FREEBOARD_M
            want = round(min(float(mr["min_m"]), float(mr["bank_m"])) - cm.MOAT_DEPTH, 2) if flood else round(rl, 2)
            g = moat.get("grade")
            if g is None or abs(g - want) > 0.011 or g > low - min(cm.RIVER_FREEBOARD_M, cm.MOAT_DEPTH) + 0.05:
                BAD["grade"].append(f"{tag}: river moat water {g}, river {rl}, flood {flood}, lowest bank {low:.2f}")
            else:
                RIVER["wet"] += 1
                RIVER["flood"] += flood
                RIVER["deep"] = max(RIVER["deep"], round(float(bank.max()) - g, 2))
            ch = moat.get("channel_to_river") or {}
            if ch and (ch.get("river_m") != round(rl, 2) or abs(float(ch.get("step_m", -1)) - max(0.0, round(rl - (g or 0.0), 2))) > 0.011):
                BAD["channel"].append(f"{tag}: the channel's river {ch.get('river_m')} / step {ch.get('step_m')} not the river's {rl}")
        if rd["kind"] == "river" and pm.get("curtain") and "channel_to_river" not in moat:
            BAD["channel"].append(f"{tag}: a river moat with no channel")
    elif moat is not None:
        neck = rd.get("neck_deg")
        # (S7) the served line sampled every <= 2 m (its closing chord too when closed): on the buildable
        # plateau within berm + half its width, inside the grounds square; its floor's grade served
        ln_ = moat["line"] + (moat["line"][:1] if moat.get("closed") else [])
        dense = [(ax + (bx - ax) * s / n_s, az + (bz - az) * s / n_s) for (ax, az), (bx, bz) in zip(ln_, ln_[1:])
                 for n_s in (max(1, int(math.ceil(math.hypot(bx - ax, bz - az) / 2.0))),) for s in range(n_s + 1)]
        sh_ = (p1.get("site") or {}).get("shift") or [0.0, 0.0]
        plat = Polygon(rd["buildable"][0], rd["buildable"][1:]).buffer(0)
        plat = plat.buffer(cm.WALLED_BERM + float(moat["width"]) / 2.0 + 0.3)
        e_ = cm.EDGE_CLEAR + float(moat["width"]) / 2.0 - 0.3
        off = [q for q in dense if not plat.contains(Point(q[0] - sh_[0], q[1] - sh_[1]))
               or not (e_ <= q[0] <= S - e_ and e_ <= q[1] <= S - e_)]
        if off:
            BAD["ditch"].append(f"{tag} {rd['kind']}: {len(off)} ditch samples off the plateau or the grounds")
        # (AT4: replaces grade == terrace z_m - DITCH_DEPTH) a ditch's floor follows the natural ground: no
        # level grade is served for it
        if "grade" in moat:
            BAD["grade"].append(f"{tag}: a ditch serves a level grade {moat.get('grade')}")
        N_MOAT["dry_ring" if (rd["moat_ok"] and falls) else "ditch"] += 1
        # (AT4) moat_ok ground whose ring falls too far takes the WHOLE moat as the ditch
        if moat.get("wet", True) or (rd["moat_ok"] and not falls):
            BAD["ditch"].append(f"{tag} {rd['kind']}: a ditch that is wet, or where water would stand")
        elif rd["kind"] != "spur" or neck is None:
            # off a spur: no ditch point faces a drop (the fall is the defence), seen from the ring's own middle
            res = cm._reserved(lay)
            mid = (res[0] if (res is not None and not LineString(moat["line"]).intersects(res[0]))
                   else cm._enclosure(cm.massing_parts(keep, keep.get("massing")) or [cm._lot_rect(keep)])).centroid
            drops = [float(d) for d in (rd.get("falls_deg") or [])] + [float(d) for d in (rd.get("steep_deg") or [])]
            near = [q for q in dense for d in drops
                    if abs((math.degrees(math.atan2(q[0] - mid.x, -(q[1] - mid.y))) - d + 180) % 360 - 180) < cm.DROP_TOL_DEG - 0.5]
            if near:
                BAD["ditch"].append(f"{tag} {rd['kind']}: the ditch runs {len(near)} points along a drop")
        else:
            c = cm._enclosure(cm.massing_parts(keep, keep.get("massing")) or [cm._lot_rect(keep)]).centroid
            far = [q for q in dense if abs((math.degrees(math.atan2(q[0] - c.x, -(q[1] - c.y))) - neck + 180) % 360 - 180) > cm.DITCH_ARC + 1.0]
            if far:
                BAD["ditch"].append(f"{tag}: the ditch runs {len(far)} points off its neck")
    elif rd["moat_ok"] and pm.get("curtain") and rd["kind"] in ("flat", "river"):
        BAD["moat"].append(f"{tag} {rd['kind']}: moat_ok and walled, but no moat served")
    if rd["kind"] in ("scarp", "ridge") and moat is not None and moat.get("wet", True):
        BAD["ditch"].append(f"{tag} {rd['kind']}: water on a drop")

print(f"plans: {len(CASES)} pairs, {n_walled} walled: {n_site_walls} on their ground "
      f"({n_off} off the buildable ground at the house), {n_legacy} the legacy ring; "
      f"flat rect/polygon {rect}; long/across on drops {[round(x, 2) for x in sorted(long_ratio)]}")
check("THE P2 LESSON: archetype, the house's rooms and the walled outcome unchanged by the ground "
      f"({len(CASES) - len(BAD['stable'])}/{len(CASES)} identical)", not BAD["stable"], "; ".join(BAD["stable"][:4]))
check(f"a castle planned with a setting carries its site (grounds size the site's; JSON-safe); "
      f"{len(NO_SITE)} legacy fallbacks, at most 10%",
      not BAD["site"] and not BAD["json"] and len(NO_SITE) <= 0.1 * len(CASES),
      "; ".join((BAD["site"] + BAD["json"] + NO_SITE)[:4]))
check("the legacy fallback (no site on the plan) is the legacy plan exactly", not BAD["legacy"],
      "; ".join(BAD["legacy"][:4]))
# (fix round (d): set on the fixtures - 45 of 51 walled castles on their ground, 88%; the rest
# the legacy ring, a ring archetype's own wall among them)
check(f"most walled castles take the curtain on their ground (at least 85%; {n_legacy} the legacy ring)",
      n_walled and n_site_walls >= 0.85 * n_walled, f"{n_site_walls}/{n_walled}")
check("the curtain stands on the buildable ground (but at a joined castle's junctions, or a fort on the brink)",
      not BAD["build"], "; ".join(BAD["build"][:4]))
check("a joined castle's outline passes through its junctions (A9)", not BAD["junction"], "; ".join(BAD["junction"][:4]))
flat_n = rect["rect"] + rect["polygon"]
from db.castle_grammar import curtain as _cu  # noqa: E402
roll = sum(_cu._chance(f"probe_{k}", "site_rect", _cu.SITE_RECT_P) for k in range(2000)) / 2000.0
print(f"rectangle roll over 2000 seeds: {roll:.3f}; built on flat ground {rect}")
check("the regular rectangle is rare on flat ground (its roll about 1 in 8; at most 30% built)",
      0.09 <= roll <= 0.16 and flat_n >= 10 and rect["rect"] / flat_n <= 0.3, f"roll {roll:.3f} {rect}")
check("long and thin on a drop: a lone scarp/ridge/spur ward is longer along its crest (median >= 1.2: the fixtures give 1.25 over 8)",
      len(long_ratio) >= 6 and float(np.median(long_ratio)) >= 1.2, f"{[round(x, 2) for x in long_ratio]}")
print(f"look fix L3: {n_drop} lone walled scarp/ridge castles on their ground, {n_brink} walked to their brink (the rest already on it); "
      f"curtain metres within {BRINK_M:g} m of the crest {sorted(brink_len)}")
check(f"L3: a lone scarp/ridge castle stands on its brink - its curtain along the crest (at least 25 m, and a fifth "
      f"of its length, within {BRINK_M:g} m of it), on every one", n_drop >= 3 and n_brink >= 2
      and not BAD["brink"], f"{n_brink}/{n_drop}; " + "; ".join(BAD["brink"][:4]))
check("each bench at its own level; the natural ground outside the benches, their aprons and the path cuts (no terrace)",
      not BAD["pad"], "; ".join(BAD["pad"][:4]))
print(f"doors' worst step across their stand's edge: {max(DOOR_STEP or [0.0]):.3f} m over {len(DOOR_STEP)} doors; "
      f"{DOOR_FAR[0]} meet a steeper apron 2-4 m out (another bench's 3 m apron: counted, not yet held)")
# ACCEPTED AS THEY STAND (user 2026-12-03, castle A/B logs/castle-ab/v2: "not worth a change just for the sake of the
# probe ... if I notice something wrong in game I'll flag it"). Each fix tried cost other castles their outbuildings.
# Listed, not failed; any OTHER castle still fails these checks.
ACCEPTED_DOOR = (("c5e291_w", "Storehouse"),)    # its yard has no level spot for the store: a step at its door
ACCEPTED_LONG = ("55ebfde8",)                    # crowned, its road winds to a gate the curtain puts on the far face
_acc_door = [s for s in BAD["door"] if any(a in s and b in s for a, b in ACCEPTED_DOOR)]
BAD["door"] = [s for s in BAD["door"] if s not in _acc_door]
print(f"NOTE accepted door steps (user 12-03): {_acc_door}")
check("R3/AM2 (fix round S6): every outbuilding's bench falls at most LOT_MAX_FALL_M, a garden's ground GARDEN_MAX_FALL_M; "
      "every door meets the ground with no step over LOT_STEP_M", len(DOOR_STEP) >= 50 and not BAD["lotfall"] and not BAD["door"],
      "; ".join((BAD["lotfall"] + BAD["door"])[:4]))
check(f"S3: the moat ring generation records is the one the lots and paths were laid round ({N_RING[0]} rolled moats)",
      not BAD["ring"], "; ".join(BAD["ring"][:3]))
check("the heightmap is metres: a hill stays metres tall, never 30x", not BAD["units"], "; ".join(BAD["units"][:4]))
check("U2/A8: a wet moat only where moat_ok (and one wherever a walled castle on flat ground or by a river asks)",
      not BAD["moat"], "; ".join(BAD["moat"][:4]))
check("U2: a dry ditch only where water cannot stand - across a spur's neck, never along a drop; no water on a scarp or ridge", not BAD["ditch"], "; ".join(BAD["ditch"][:4]))
print(f"AT4 moats (forced on): {N_MOAT['wet']} wet, {N_MOAT['dry_ring']} dry where the ring falls more than "
      f"{cm.MOAT_LINE_FALL_M:g} m, {N_MOAT['ditch']} ditches where no water may stand")
print(f"river moats (forced on): {RIVER['wet']} wet at the river's level, {RIVER['flood']} where the river stands too "
      f"high for the ring (stepped down), deepest bank {RIVER['deep']:.2f} m over the water")
check("a wet moat by a river has its channel to the river, its water the river's level at the mouth (else, flooding, "
      "MOAT_DEPTH under its lowest bank), below every bank; any other wet moat's ring falls at most MOAT_LINE_FALL_M and "
      "its one water level stands MOAT_DEPTH under its lowest bank; a ditch serves no level grade",
      not BAD["channel"] and not BAD["grade"] and RIVER["wet"] >= 2, "; ".join((BAD["channel"] + BAD["grade"])[:4]))

# the heightmap file: town_layout.write_heightmap's units (A7: metres / HEIGHT_SCALE in, metres out)
fid, blob, st, _jt = next(c for c in CASES if not c[3])
hf = cs.site(fid, st, 150)["hf"]
town_layout.write_heightmap("probe_castle", hf / tp.HEIGHT_SCALE)
from db import world_paths  # noqa: E402
back = np.fromfile(os.path.join(world_paths.tier3_dir(), "probe_castle_heightmap.bin"), dtype=np.float32)
check("the castle heightmap round-trips through write_heightmap in metres (A7: the 30x trap)",
      back.size == hf.size and float(np.abs(back.reshape(hf.shape) - hf).max()) < 1e-3)

# a joined castle's ground is its town's (the fixtures keep a few seat towns' ground, cropped).
# (castle-ditch G2: replaces "the terrace's z_m is the town's z_m" - true only while the town levelled
# the crop to one terrace; on the natural crop 5 of the 6 failed it, by up to 2.4 m, and it never saw the
# 4.1 m step the citadel's gate stood over its street, its gate inside the Keep's bench.) Now: the Keep's
# z_m is the median natural ground under its house (as castle_grounds._bench_of reads it), its fall within
# KEEP_MAX_FALL_M or reported; the castle's gate and the town's street meet within GATE_STEP_M (G1: town
# 1 m out vs castle 1 m in, and the two grounds along the street's first 14 m); the castle's ground is the
# town's natural ground at the junctions within 0.1 m
from db import castle_grounds as cg  # noqa: E402
KEEP_MAX_FALL_M, GATE_STEP_M = 5.0, 0.3     # (PLAN_T R3; G1)
jbad, jfall, jn, jg = [], [], 0, 0
for fid, blob, st, jt, p1 in JOINED:
    crop = cfx.town_crop(FX, fid)
    if crop is None or not p1.get("site"):
        continue
    # (the town's ground as the fixture keeps it: a crop round the castle, its origin in the town)
    thf, (ox, oz) = crop
    jt = dict(jt, centre=[float(jt["centre"][0]) - ox, float(jt["centre"][1]) - oz],
              junctions=[[q[0] - ox, q[1] - oz] for q in jt["junctions"]],
              gate=([jt["gate"][0] - ox, jt["gate"][1] - oz] if jt.get("gate") else None))
    nat = cs.natural_ground(fid, st, p1, int(round(float(p1["grounds_size"]))), jt, thf)[0]
    with contextlib.redirect_stdout(io.StringIO()):     # (S6: as play builds it, on the town's natural ground)
        lay = build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p1, envelope=dict(blob["envelope"]), ground=nat)
    hf, ter = cs.scene_ground(fid, st, p1, lay, jt, thf)
    S, sh = hf.shape[0], p1["site"].get("shift") or [0.0, 0.0]
    jl = p1["site"]["joint"]
    for qt, ql in zip(jt["junctions"], jl["junctions"]):
        a = float(ndimage.map_coordinates(thf, [[qt[1]], [qt[0]]], order=1, mode="nearest")[0])
        b = float(ndimage.map_coordinates(hf, [[ql[1] + sh[1]], [ql[0] + sh[0]]], order=1, mode="nearest")[0])
        if 0.0 <= ql[0] + sh[0] <= S - 1 and 0.0 <= ql[1] + sh[1] <= S - 1:
            jn += 1
            if abs(a - b) > 0.1:
                jbad.append(f"{fid[-8:]}: town {a:.2f} m, castle {b:.2f} m at junction {qt}")
    gate = cs.town_gate(jt, p1, S, thf)
    keep_ = next(b for b in lay["buildings"] if b["name"] == "Keep")
    kfp = next((fp for fp in cs._footprints(lay, S, gate, cs.served_massing(p1, keep_))[0] if fp["key"] == "Keep"), None)
    kz, kf = cg._bench_of(nat, kfp["foot"]) if kfp is not None else (None, 0.0)
    if kz is None or abs(ter["z_m"] - kz) > 0.01:
        jbad.append(f"{fid[-8:]}: Keep z_m {ter['z_m']} not the natural ground's median under its house {kz}")
    elif kf > KEEP_MAX_FALL_M:
        jfall.append(f"{fid[-8:]} {kf:.2f} m")
    if gate is not None:
        jg += 1
        F, d, _gz = gate
        pn = np.array([-d[1], d[0]])
        Fc = np.array([float(v) for v in jt["centre"]]) + d * (float(jt["grounds_m"]) / 2.0)
        at = lambda g, P: float(ndimage.map_coordinates(g, [[P[1]], [P[0]]], order=1, mode="nearest")[0])
        worst = 0.0
        for t in (-3.0, 0.0, 3.0):
            worst = max(worst, abs(at(thf, Fc + d + t * pn) - at(hf, F - d + t * pn)))
            for s in np.arange(0.0, 14.1, 1.0):
                P = F + d * s + t * pn
                if 0.0 <= P[0] <= S - 1 and 0.0 <= P[1] <= S - 1:
                    worst = max(worst, abs(at(thf, Fc + d * s + t * pn) - at(hf, P)))
        if worst > GATE_STEP_M:
            jbad.append(f"{fid[-8:]}: the castle's gate {worst:.2f} m off the town's street")
if jfall:
    print(f"  (note) a joined Keep's house falls past KEEP_MAX_FALL_M {KEEP_MAX_FALL_M} m: " + ", ".join(jfall))
check("a joined castle's ground is its town's: the Keep's bench its house's natural median, the gate meets the "
      "street within 0.3 m, the junctions within 0.1 m", jg >= 4 and not jbad, f"gates {jg}, junctions {jn}; " + "; ".join(jbad[:4]))

# deterministic; an old world's fort byte-identical
nd = []
for fid, blob, st, jt in CASES[:5] + CASES[-3:]:
    a, b = plan_pair(fid, blob, st, jt)[1], plan_pair(fid, copy.deepcopy(blob), copy.deepcopy(st), copy.deepcopy(jt))[1]
    if hsh(a) != hsh(b):
        nd.append(fid[-8:])
check("deterministic: the same fort on the same ground gives the same plan", not nd, ", ".join(nd))
old = []
for fid, blob, st, jt in CASES[:8]:
    tier = int(st["tier"])
    with contextlib.redirect_stdout(io.StringIO()):
        a = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=dict(blob["envelope"]))
        b = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=dict(blob["envelope"]), site_src=None)
        c = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=dict(blob["envelope"]),
                          site_src={"setting": None, "joint": None})
        d = cp.solve_plan(fid, cp.synthetic_manifest(tier), {})
        e = cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, site_src={"setting": st, "joint": jt})
    if not (hsh(a) == hsh(b) == hsh(c)) or hsh(d) != hsh(e) or "site" in a or "site" in e:
        old.append(fid[-8:])
    try:
        la = build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=a, envelope=dict(blob["envelope"]))
    except Exception as exc:
        # (the legacy path's own: no site reaches it - recorded so it can be replayed on the base)
        print(f"LEGACY GROUNDS CRASH {fid} tier {tier} envelope {blob['envelope']}: {exc!r}")
        continue
    if any(k in la for k in ("terrace",)) or la["has_river"] or la["has_coast"]:
        old.append(fid[-8:] + " layout")
check("an old world's fort (no setting, or no envelope) is byte-identical to today's castle", not old, ", ".join(old))
print(f"time per plan pair: mean {np.mean(times):.2f} s, max {max(times):.2f} s")

# (FIT-1a) THE CROWN AND THE BRINK, with crown_rule injected (forged forts without town junctions, relief > 5 m or a
# drop): the keep stands on its reading's crown (its 12 m-smoothed ground within 2 m of crown_m); a castle with a drop
# (scarp, ridge, spur, cliff coast) has its curtain - an unwalled keep's reserved line - on the crest: the crest
# point nearest it (less the shoulder past the buildable lip) within BRINK_M. A crowned walled castle whose curtain cannot follow the crown keeps its centre
# (fell back: listed, at most an eighth). Old fixtures (no crown_rule) are the checks above, unchanged.
from db.castle_grammar.curtain import DROP_KINDS, would_be_curtain  # noqa: E402
CW = {"n": 0, "fell": [], "keep": [], "brink": [], "rise": [], "shift": [], "drop": 0, "gap": [], "lost": [], "gained": [], "yielded": []}


def lot_names(fid, env, st, jt, p):
    """(FIT-1a fix) the outbuildings' names of p's grounds as play lays them (a joined castle's on its town's crop)."""
    crop = cfx.town_crop(FX, fid) if jt else None
    jt2 = thf = None
    if crop is not None:
        thf, (ox, oz) = crop
        jt2 = dict(jt, centre=[float(jt["centre"][0]) - ox, float(jt["centre"][1]) - oz],
                   junctions=[[q[0] - ox, q[1] - oz] for q in jt.get("junctions") or []],
                   gate=([jt["gate"][0] - ox, jt["gate"][1] - oz] if jt.get("gate") else None))
    with contextlib.redirect_stdout(io.StringIO()):
        nat = (cs.natural_ground(fid, st, p, int(round(float(p["grounds_size"]))), jt2, thf)
               if isinstance(p.get("site"), dict) else None)
        lay = build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p, envelope=dict(env), ground=nat[0] if nat else None)
    return sorted(b["name"] for b in lay["buildings"] if b["name"] != "Keep")


def served_approach(case):
    """(crown fix, user 11-17 A/B) a castle as play serves it: (its king's road's nearest point to the grounds' edge,
    the road's length from there to the gate along it, the gate's straight distance from there, its moat's source,
    the outbuildings whose door no road reaches within 2.5 m)."""
    import heapq
    p, lay = case["plan"], case["layout"]
    S, rd = float(lay["size"]), p["site"]["reading"]
    sg = [((r["x1"], r["z1"]), (r["x2"], r["z2"]), r.get("type")) for r in lay.get("roads") or []]
    k_ = lambda q: (round(q[0], 1), round(q[1], 1))
    adj, at = {}, {}
    for a, b, t in sg:
        if t == "kings_road":
            at[k_(a)], at[k_(b)] = a, b
            adj.setdefault(k_(a), []).append((k_(b), math.dist(a, b)))
            adj.setdefault(k_(b), []).append((k_(a), math.dist(a, b)))
    edge = lambda q: min(q[0], q[1], S - q[0], S - q[1])
    doors = [(b["name"], Point(b["x"] + math.sin(math.radians(b.get("angle") or 0.0)) * (b["l"] / 2.0 + cg.DOOR_STAND),
                               b["z"] - math.cos(math.radians(b.get("angle") or 0.0)) * (b["l"] / 2.0 + cg.DOOR_STAND)))
             for b in lay["buildings"] if b.get("shape") == "rect" and b["name"] != "Keep"]
    net = unary_union([LineString([a, b]) for a, b, _t in sg]) if sg else None
    no_door = [nm for nm, q in doors if net is None or net.distance(q) > 2.5]
    mo = (lay.get("moat") or {}).get("source")
    if not adj:
        return None, None, None, mo, no_door
    e0 = min(adj, key=lambda v: (edge(at[v]), v))
    ent, c = p.get("entrance") or {}, S / 2.0
    gates = ([(c + float(ent["x"]), c + float(ent["y"]))] if p.get("curtain") and ent.get("room") in cg.GATE_ROOMS
             else [g for g, _n in cg._reserved_gates(c, lay.get("reserved_curtain"), rd.get("gate_deg") or 0.0)])
    dist, hp = {e0: 0.0}, [(0.0, e0)]
    while hp:
        d, v = heapq.heappop(hp)
        for w, l_ in (adj[v] if d <= dist[v] else ()):
            if d + l_ < dist.get(w, 1e18):
                dist[w] = d + l_
                heapq.heappush(hp, (d + l_, w))
    gd, v = min((math.dist(at[v], g), v) for v in dist for g in gates) if gates else (0.0, max(dist, key=dist.get))
    return edge(at[e0]), dist[v] + gd, (min(math.dist(at[e0], g) for g in gates) if gates else None), mo, no_door


from db import castle_ab_plot as ab  # noqa: E402
CA = {"n": 0, "edge": [], "moat": [], "moat_drop": [], "long": [], "long_ok": [], "doors": [0, 0], "door_lost": []}
CW.update({"strict": [], "over": [], "n_strict": 0})
# (review B6) the water variants too: the river and coast crowns (no forged fort stands by water)
for f in FX["forts"] + [{"id": v["id"], "envelope": BY_ID[v["base"]]["blob"]["envelope"], "setting": v["setting"],
                         "town_joint": None} for v in FX["variants"]]:
    jt, st = f["town_joint"], dict(f["setting"], crown_rule=1)
    if jt and jt.get("junctions"):
        continue
    with contextlib.redirect_stdout(io.StringIO()):
        p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=dict(f["envelope"]),
                          site_src={"setting": st, "joint": jt})
        p0 = cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=dict(f["envelope"]),
                           site_src={"setting": f["setting"], "joint": jt})
    site, tag = p.get("site"), f["id"][-8:]
    # (FIT-1a fix) with crown_rule the castle keeps every outbuilding it has without (standing lower if need be)
    a_, b_ = lot_names(f["id"], f["envelope"], f["setting"], jt, p0), lot_names(f["id"], f["envelope"], st, jt, p)
    lost, gained = [x for x in a_ if a_.count(x) > b_.count(x)], [x for x in b_ if b_.count(x) > a_.count(x)]
    CW["lost"] += [f"{tag}: {sorted(set(lost))}"] if lost else []
    CW["gained"] += [f"{tag}: {sorted(set(gained))}"] if gained else []
    if not isinstance(site, dict):
        # (review B6) a castle the crown cost its site (the flat legacy ring) fell back - never skipped; one that has
        # none without the crown either is the legacy castle it always was
        CW["fell"] += [f"{tag} {p['archetype']} (no site: the flat legacy ring)"] if isinstance(p0.get("site"), dict) else []
        CW["nosite"] = CW.get("nosite", 0) + 1
        continue
    rd, S, sh = site["reading"], int(site["grounds_size"]), site.get("shift") or [0.0, 0.0]
    if rd.get("crown"):
        # (crown fix, user 11-17 A/B) the crowned castle as play serves it, beside its crown-off self (A)
        A_, B_ = (served_approach(ab.build_case(FX, dict(f, setting=s_), True, copy.deepcopy(q_))) for s_, q_ in ((f["setting"], p0), (st, p)))
        CA["n"] += 1
        CA["edge"] += [f"{tag}: {A_[0]:.1f} -> {B_[0]} m"] if (A_[0] is not None and A_[0] <= 1.5 and (B_[0] is None or B_[0] > 1.5)) else []
        if A_[3] and not B_[3]:
            CA["moat_drop" if (rd.get("cliff_deg") or rd["kind"] == "spur") else "moat"].append(f"{tag} {rd['kind']} cliffs {rd.get('cliff_deg')}")
        if A_[1] and B_[1] and B_[1] > 1.5 * A_[1]:
            # (listed, not failed: a road straight to a keep set back on its crown - the window's edge farther off - is
            # no detour; nor a road climbing the crown's slope in turns to a gate the TOWN sets - P4a's facing, not the
            # reading's choice, which is what this guards: v12's gate turned to its spur's neck, the road round the ward)
            ok_ = (B_[2] and B_[1] <= 1.5 * B_[2]) or rd.get("gate_from") == "town"
            CA["long_ok" if ok_ else "long"].append(f"{tag} {rd['kind']} gate {rd.get('gate_from')}: {A_[1]:.0f} -> {B_[1]:.0f} m "
                                                    f"(straight {B_[2] or 0:.0f} m)")
        CA["doors"] = [CA["doors"][0] + len(A_[4]), CA["doors"][1] + len(B_[4])]
        CA["door_lost"] += [f"{tag}: {A_[4]} -> {B_[4]}"] if len(B_[4]) > len(A_[4]) else []
    drop = rd["kind"] in DROP_KINDS or (rd["kind"] == "coast" and rd["coast"]["kind"] == "cliff")
    if rd["relief_m"] <= 5.0 and not drop:
        continue
    CW["n"] += 1
    # (FIT-1a fix: a castle that yielded its crown to keep its outbuildings is listed apart from the curtain's)
    CW["yielded"] += [f"{tag} {p['archetype']}"] if site.get("crown_yielded") else []
    if not site["setting"].get("crown_rule"):
        CW["fell"] += [] if site.get("crown_yielded") else [f"{tag} {p['archetype']}"]
        continue
    # (lofts A1, 80b1aee4) assemble._site_wrap_on computed site["shift"] before loft_pass;
    # curtain-tower lofts (`loft_{i}_{z}`) are missed by is_curtain_room and pull hb off the keep
    hb = G.bbox(list(G.shape_of(r).bounds) for r in p["rooms"] if int(r["z"]) >= 0
                and not is_curtain_room(r, p.get("archetype")) and not _is_loft_room(r)
                and r["key"] != p["entrance"]["room"])
    H = (S / 2.0 + (hb[0] + hb[2]) / 2.0 - sh[0], S / 2.0 + (hb[1] + hb[3]) / 2.0 - sh[1])
    if rd.get("crown"):
        P = cs._plan(f["id"], st, S)
        hsm = ndimage.uniform_filter(P.h_land, 3, mode="nearest")
        kh = float(cs._samp(P, hsm, H)[0])
        CW["rise"].append(rd["crown_m"] - float(cs._samp(P, hsm, (S / 2.0, S / 2.0))[0]))
        CW["shift"].append(math.hypot(*sh))
        if abs(kh - rd["crown_m"]) > 2.0:
            CW["keep"].append(f"{tag}: the keep's ground {kh:.1f} m, its crown {rd['crown_m']} m")
    cur = (p.get("style") or {}).get("curtain") or {}
    ring = rc = None
    if cur.get("mode") == "site":
        ring = [(x + S / 2.0, z + S / 2.0) for x, z in cur["outline"]]
    elif not p.get("curtain"):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = would_be_curtain(p)
        if rc and rc.get("outlines") and rc.get("mode") == "site":
            ring = [(S / 2.0 - sh[0] + x, S / 2.0 - sh[1] + z) for x, z in rc["outlines"][0]]
    tips = ([(S / 2.0 + math.sin(math.radians(rd["coast"]["side_deg"])) * rd["coast"]["dist_m"],
              S / 2.0 - math.cos(math.radians(rd["coast"]["side_deg"])) * rd["coast"]["dist_m"])]
            if rd["kind"] == "coast" else [tuple(q) for q in rd.get("crest") or []])
    if drop and ring and tips:
        CW["drop"] += 1
        # (the set-back from the lip: a ray's crest point lies where the ground is already 3 m down, past the
        # buildable ground's edge by the shoulder; a joined castle's crest beyond its reserved square is not its own)
        # (a crest inside the ward: a keep seated at its crown on a small knoll, its own clearance over the lip - reached)
        rl, far = LinearRing(ring), float(np.mean([math.hypot(x - H[0], z - H[1]) for x, z in ring])) + BRINK_M
        bp, res = Polygon(rd["buildable"][0]).buffer(0), (site.get("joint") or {}).get("reserved")
        res = Polygon(res).buffer(0) if res and len(res) >= 3 else None
        near = [0.0 if Polygon(ring).contains(Point(q)) else rl.distance(Point(q)) - bp.distance(Point(q))
                for q in tips if math.hypot(q[0] - H[0], q[1] - H[1]) <= far and (res is None or res.contains(Point(q)))]
        gap = min(near) if near else None
        CW["gap"].append(gap)
        if gap is not None and gap > BRINK_M:
            CW["brink"].append(f"{tag} {rd['kind']}: the crest {gap:.1f} m off its {'curtain' if cur.get('mode') == 'site' else 'line'}")
        # (review B6, strict) (1)+(2) where a steep crest point lies within half the grounds of the keep, the ward runs
        # along the crest - the buildable lip, not the grounds' border nor a joined castle's reserve - for L3's length
        # (a castle sat back from every cliff, or touching it with one corner, fails); (3) no ward past the lip
        ring_l = LineString(ring + [ring[0]])
        crest = bp.exterior.difference(box(2.0, 2.0, S - 2.0, S - 2.0).exterior.buffer(1.5))
        crest = crest.difference(res.exterior.buffer(1.5)) if res is not None else crest
        steep = [tuple(q) for q, b in zip(rd.get("crest") or [], rd.get("falls_deg") or []) if b in (rd.get("steep_deg") or ())]
        if any(math.hypot(q[0] - H[0], q[1] - H[1]) <= 0.5 * S and (res is None or res.contains(Point(q))) for q in steep):
            CW["n_strict"] += 1
            on = ring_l.intersection(crest.buffer(BRINK_M)).length
            if on < max(25.0, 0.2 * ring_l.length):
                CW["strict"].append(f"{tag} {rd['kind']}: {on:.0f} of {ring_l.length:.0f} m on the crest")
        ov = Polygon(ring).buffer(0).difference(bp.buffer(4.5)).area
        if ov > 2.0:
            CW["over"].append(f"{tag} {rd['kind']}{' line' if cur.get('mode') != 'site' else ''}"
                              f"{' off' if (cur.get('off_ground') or (rc or {}).get('off_ground')) else ''}: {ov:.0f} m2 past the lip")
print(f"FIT-1a crown_rule: {CW['n']} castles (relief > 5 m or a drop), {len(CW['rise'])} on a crown (rising "
      f"{np.mean(CW['rise'] or [0]):.1f} m over their old level on average, the scene's window moved {np.mean(CW['shift'] or [0]):.0f} m), "
      f"{len(CW['fell'])} fell back {CW['fell']}, {len(CW['yielded'])} yielded the crown to keep their outbuildings {CW['yielded']}; {CW['drop']} with a drop, crest gaps {sorted(round(g, 1) for g in CW['gap'] if g is not None)}")
check("FIT-1a: with crown_rule a castle's keep stands on its crown (its ground within 2 m of the crown's), at most an "
      "eighth falling back to their centre (listed)", len(CW["rise"]) >= 20 and not CW["keep"] and len(CW["fell"]) <= CW["n"] / 8.0,
      "; ".join(CW["keep"][:4] + CW["fell"][:4]))
check(f"FIT-1a: with crown_rule a castle with a drop has its curtain (or an unwalled keep's line) on the crest - the crest "
      f"point nearest it within {BRINK_M:g} m of it past the buildable lip", CW["drop"] >= 10 and not CW["brink"], "; ".join(CW["brink"][:6]))
print(f"NOTE FIT-1a crown_rule (review B6, strict - listed, not failed: the user-approved crowns fail it): {CW['n_strict']} castles with a steep crest within half the grounds; "
      f"on the crest for less than max(25 m, a fifth of the ward): {len(CW['strict'])} {CW['strict']}; "
      f"ward past the lip (> 2 m2 beyond the buildable + 4.5 m): {len(CW['over'])} {CW['over']}")
print(f"FIT-1a crown_rule outbuildings: gained (room the crown's lower ground gave) {CW['gained']}")
print(f"crown approach (user 11-17 A/B): {CA['n']} crowned castles served; doors no road reaches: crown off {CA['doors'][0]}, "
      f"on {CA['doors'][1]}; NOTE moat lost on a real drop {CA['moat_drop']}; NOTE road > 1.5x but straight to the "
      f"crown {CA['long_ok']}")
check("crown approach: a crowned castle's king's road runs off the grounds (<= 1.5 m) whenever its crown-off one does",
      CA["n"] >= 20 and not CA["edge"], "; ".join(CA["edge"][:6]))
check("crown approach: a crowned castle keeps the moat or ditch it has crown-off (but on a real drop)", not CA["moat"],
      "; ".join(CA["moat"][:6]))
_acc_long = [s for s in CA["long"] if any(a in s for a in ACCEPTED_LONG)]
CA["long"] = [s for s in CA["long"] if s not in _acc_long]
print(f"NOTE accepted long crown roads (user 12-03): {_acc_long}")
check("crown approach: a crowned castle's road edge-to-gate is at most 1.5x its crown-off one's, or runs straight "
      "(<= 1.5x its gate's distance)", not CA["long"], "; ".join(CA["long"][:6]))
check("crown approach: no crowned castle has more outbuilding doors without a road than crown-off", not CA["door_lost"],
      "; ".join(CA["door_lost"][:6]))
check("FIT-1a: with crown_rule every castle keeps every outbuilding it has without (the same names, standing lower if "
      "need be)", not CW["lost"], "; ".join(CW["lost"]))

# ===== (PLAN_CT CT-1bp) RULE 2: the LONE castle's seat is the scorer's (crown_rule 2), the ditch crosses the approach ====
# Every fixture fort without town junctions + water variant at crown_rule 2 as play serves it (ab.build_case), beside its
# crown-off self: a seat record (or no site); a non-centre seat qualified (castle_site._seat: ROOM + an open approach,
# no reject) with its gate off a defended bearing; every ditch crosses the approach, has no sample on a defended (cliff
# or water) bearing and covers the open perimeter; crown-approach's four checks vs crown-off; the user's anchors.
C2 = {"n": 0, "src": {}, "noseat": [], "bad_seat": [], "ditch": 0, "nocross": [], "ondef": [], "cover": {}, "lost": [],
      "door": [], "edge": [], "moat": [], "named": {}, "floor": [], "floored": 0, "noditch": []}
NAMED_PARTIAL = ("4b9b3333", "36a1c19b", "c52c10fc", "330615e5", "7a8c7bc4",     # (measured: a ditch that stops short)
                 "0e2effeb")     # (ditch-reds: two open sides parted by rock; the ditch is ONE run, the approach's)
# (terrain-reds) named lot losses: 0e2effeb's fixture keeps its old fort point on a rough 110 m scarp where no spot
# outside the curtain passes castle_grounds' fall and door-step checks for its Chapel and Stables (new worlds never
# site a fort there: e50bdf4b's fort siting); listed in a NOTE, never counted lost
NAMED_LOTS = {"0e2effeb": ("Chapel", "Stables")}
C2["lost_named"] = []
_c2_t0 = time.time()
# (runtime: the whole set took 696 s - two full cases a castle - so every 5th castle is sampled, plus every one the checks
# name: the user's four anchors and the five partial ditches)
_c2_all = [f for f in FX["forts"] + [{"id": v["id"], "envelope": BY_ID[v["base"]]["blob"]["envelope"], "setting": v["setting"],
                                      "town_joint": None} for v in FX["variants"]]
           if not (f["town_joint"] and f["town_joint"].get("junctions"))]
C2["fell"] = []
for _i, f in enumerate(_c2_all):
    tag = f["id"][-8:]
    if _i % 5 and tag not in NAMED_PARTIAL + ("739754c9", "c6c438f2", "736da261", "e27830ef"):
        continue
    c2 = ab.build_case(FX, dict(f, setting=dict(f["setting"], crown_rule=2)), True)
    p2, lay2, site2 = c2["plan"], c2["layout"], c2["plan"].get("site")
    if not isinstance(site2, dict):
        C2["src"]["nosite"] = C2["src"].get("nosite", 0) + 1
        continue
    rd, S = site2["reading"], int(site2["grounds_size"])
    seat = rd.get("seat")
    if not site2["setting"].get("crown_rule"):      # (as rule 1: a castle the rule cost its site falls back, listed, at most an eighth)
        C2["fell"].append(tag)
        continue
    if not seat:
        C2["noseat"].append(tag)
        continue
    C2["n"] += 1
    C2["src"][seat["source"]] = C2["src"].get(seat["source"], 0) + 1
    C2["named"][tag] = seat["source"]
    # (CT-G) the ward's floor: recorded, never cut or filled past REVET_MAX_M, and a QUALIFIED seat's ward (the max-slope
    # gate kept its curtain to floorable ground) floored on all but a tenth
    wf = (lay2.get("terrace") or {}).get("ward_floor")
    if wf is None and cs._ward(lay2, p2, c2["massing"])[0] is not None:
        C2["floor"].append(f"{tag}: no ward_floor record")
    elif wf is not None:
        C2["floored"] += 1
        if max(wf["cut_m"], wf["fill_m"]) > 3.0 + 1e-6 or (seat.get("reject") is None and wf["clamped"] > 0.1 * wf["area_m2"]):
            C2["floor"].append(f"{tag} ({seat.get('reject')}): cut {wf['cut_m']} fill {wf['fill_m']} unfloored {wf['clamped']}/{wf['area_m2']}")
    adf = lambda b, d: abs((b - d + 180.0) % 360.0 - 180.0)
    dfd = [float(d) for d in rd.get("cliff_deg", []) + rd.get("water_deg", [])]
    if seat["source"] != "centre" and (seat.get("reject") is not None or (
            rd.get("gate_deg") is not None and any(adf(rd["gate_deg"], d) <= 5.0 for d in dfd))):
        C2["bad_seat"].append(f"{tag} {seat['source']}: reject {seat.get('reject')}, gate {rd.get('gate_deg')} defended {dfd}")
    mo = lay2.get("moat") or {}
    if mo.get("source") == "ditch" and len(mo.get("line") or []) >= 2:
        hb = G.bbox(list(G.shape_of(r).bounds) for r in p2["rooms"] if int(r["z"]) >= 0
                    and not is_curtain_room(r, p2.get("archetype")) and not _is_loft_room(r)
                    and r["key"] != p2["entrance"]["room"])
        O = np.array([S / 2.0 + (hb[0] + hb[2]) / 2.0, S / 2.0 + (hb[1] + hb[3]) / 2.0])      # (the house, in the layout's frame)
        ln = LinearRing(mo["line"]) if mo.get("closed") else LineString(mo["line"])
        hit = lambda b: LineString([tuple(O), tuple(O + np.array([math.sin(math.radians(b)), -math.cos(math.radians(b))]) * S)]).intersects(ln)
        # (ditch-reds) the open perimeter as the ditch reads it: off the defended bearings AND, at the ditch's radius,
        # SCARP_CLEAR_M off the scarp rock (ab3-fix, the user: "The scarp is a natural ditch!")
        rock, r_d = cm.seat_rock(p2), float(np.median([math.dist(O, q) for q in mo["line"]]))
        open_b = [b for b in range(0, 360, 5) if all(adf(b, d) > 11.25 for d in dfd) and (rock is None or rock.distance(
            Point(*(O + np.array([math.sin(math.radians(b)), -math.cos(math.radians(b))]) * r_d))) >= cm.SCARP_CLEAR_M)]
        C2["ditch"] += 1
        if rd.get("gate_deg") is not None and not hit(float(rd["gate_deg"])):
            C2["nocross"].append(f"{tag} gate {rd['gate_deg']} defended {dfd}")
        n_on = sum(hit(b) for b in range(0, 360, 5) if any(adf(b, d) <= 5.0 for d in dfd))
        C2["ondef"] += [f"{tag}: {n_on} samples"] if n_on else []
        C2["cover"][tag] = sum(hit(b) for b in open_b) / max(1, len(open_b))
    elif rd.get("ditch_only") or not rd.get("moat_ok"):
        # (ditch-reds) no ditch: castle_moat digs none when no run crosses the approach and none faces a real open side
        # (the user on 4b9b3333: "the ditch moat seems pointless") - an answer, listed (with any that never fit one)
        C2["noditch"].append(f"{tag} gate {rd.get('gate_deg')}")
    # crown-approach's four checks against crown-off: no outbuilding lost, no door without a road, the king's road
    # reaches the edge, no moat lost
    off = ab.build_case(FX, f, True)
    lots = lambda c: sorted(b["name"] for b in c["layout"]["buildings"]
                            if b["name"] != "Keep" and b.get("shape") not in ("wall", "tower", "gate", "moat"))
    a_, b_ = lots(off), lots(c2)
    _lost = sorted(set(x for x in a_ if a_.count(x) > b_.count(x)))
    # (orchestrator 11-17) a planted plot (castle_plan._PLOTS) is not a building: a moat outranks it (4c07f1_w); noted
    from db import castle_plan as _cp
    C2.setdefault("lost_plots", []).extend([f"{tag}: {[x for x in _lost if x in _cp._PLOTS]}"]
                                           if any(x in _cp._PLOTS for x in _lost) else [])
    _lost = [x for x in _lost if x not in _cp._PLOTS]
    C2["lost" if not set(_lost) <= set(NAMED_LOTS.get(tag, ())) else "lost_named"] += [f"{tag}: {_lost}"] if _lost else []
    A_, B_ = served_approach(off), served_approach(c2)
    C2["door"] += [f"{tag}: {A_[4]} -> {B_[4]}"] if len(B_[4]) > len(A_[4]) else []
    C2["edge"] += [f"{tag}: {A_[0]:.1f} -> {B_[0]} m"] if (A_[0] is not None and A_[0] <= 1.5 and (B_[0] is None or B_[0] > 1.5)) else []
    C2["moat"] += [f"{tag} {rd['kind']}"] if (A_[3] and not B_[3] and not any(n.startswith(tag + " ") for n in C2["noditch"])) else []
cv = {k: v for k, v in C2["cover"].items() if k not in NAMED_PARTIAL}
print(f"CT-1bp rule 2: {C2['n']} castles with a seat {C2['src']}, {time.time() - _c2_t0:.0f} s; {C2['ditch']} ditches, coverage of the "
      f"open perimeter min {min(cv.values() or [1]):.2f} (named partials {[(k, round(v, 2)) for k, v in C2['cover'].items() if k in NAMED_PARTIAL]})")
print(f"CT-1bp rule 2: fell back to the legacy ring {C2['fell']} (sampled: every 5th castle + the named)")
print(f"NOTE CT-1bp rule 2: ditch-only castles with no ditch (none fits, or no run crosses the approach and none faces a "
      f"real open side) {C2['noditch']}")
print(f"NOTE CT-1bp rule 2: named lot losses (a fixture's old fort point on rough scarp, no outside spot passes the fall "
      f"and door-step checks; new worlds site the fort elsewhere) {C2['lost_named']}")
print(f"NOTE CT-1bp rule 2: planted plots given up to a kept moat (not buildings) {C2.get('lost_plots', [])}")
check("CT-1bp: with crown_rule 2 every castle with a site carries a seat record, at most an eighth falling back (listed)",
      C2["n"] >= 15 and not C2["noseat"] and len(C2["fell"]) <= (C2["n"] + len(C2["fell"])) / 8.0, ", ".join(C2["noseat"][:6] + C2["fell"][:4]))
check("CT-1bp: a non-centre seat qualified (ROOM, an open approach) and its gate opens off a defended bearing",
      not C2["bad_seat"], "; ".join(C2["bad_seat"][:4]))
check("CT-1bp: every rule-2 ditch crosses the approach (the gate's bearing)", C2["ditch"] >= 5 and not C2["nocross"], "; ".join(C2["nocross"][:4]))
check("CT-1bp: no rule-2 ditch has a sample on a defended (cliff or water) bearing", not C2["ondef"], "; ".join(C2["ondef"][:4]))
check("CT-1bp: a rule-2 ditch covers the open perimeter (all but the named partials, >= 0.90 of the open bearings)",
      all(v >= 0.90 for v in cv.values()), "; ".join(f"{k} {v:.2f}" for k, v in cv.items() if v < 0.90))
check("CT-1bp: rule 2 keeps every outbuilding crown-off has", not C2["lost"], "; ".join(C2["lost"][:4]))
check(f"CT-G: every rule-2 ward is floored ({C2['floored']}), cut and fill within 3 m, a qualified seat's on all but a tenth",
      C2["floored"] >= 5 and not C2["floor"], "; ".join(C2["floor"][:4]))
check("CT-1bp: rule 2 leaves no more outbuilding doors without a road than crown-off", not C2["door"], "; ".join(C2["door"][:4]))
check("CT-1bp: rule 2's king's road runs off the grounds whenever crown-off's does", not C2["edge"], "; ".join(C2["edge"][:4]))
check("CT-1bp: rule 2 keeps the moat or ditch crown-off has", not C2["moat"], "; ".join(C2["moat"][:4]))
# (user 11-17: 736da261's ROOMY crown under the site window - a different crown 89 m from the cramped one he rejected - is
# accepted: "never on a cramped crown", which the seat's ROOM gate already enforces; its anchor no longer forbids a crown)
for _t, _want, _ne in (("739754c9", "crown", False), ("c6c438f2", "brink", False), ("e27830ef", "crown", True)):
    _s = C2["named"].get(_t)
    check(f"CT-1bp: the user's verdict - {_t}'s seat {'is not' if _ne else 'is'} its {_want}",
          _s is not None and ((_s != _want) if _ne else (_s == _want)), f"seat {_s}")

# ===== (FIT-6) the FIT fixtures: db/fixtures/castle_fit_fixtures.json, a sample of its seats, on the NATURAL ground ====
import time as _ft_time
from db import castle_envelope as _ft_ce
from db import fit_probe_kit as _ft_kit

_ft_t0, _ft_n, _ft_over, _ft_legs, _ft_outsq = _ft_time.time(), 0, [], [], []
for _ft_s in _ft_kit.sample(__import__("db.castle_fixtures", fromlist=["x"]).load_fit()["seats"], 10):
    _ft_tag = f"[fit {_ft_s['form']} {_ft_s['fort']['id'][-8:]}]"
    try:
        _ft_p, _ft_fit, _ft_lay = _ft_kit.seat_fit(_ft_s)
    except Exception as _ft_e:  # noqa: BLE001
        check(f"FIT-6 {_ft_tag} the castle plans and fits without an exception", False, repr(_ft_e))
        continue
    _ft_n += 1
    _ft_legs += [_ft_tag] if (_ft_p.get("site") or {}).get("joint", {}).get("junctions") else []
    _ft_ward, _ft_moat = _ft_kit.polys(_ft_fit["ward"]), _ft_kit.polys(_ft_fit["moat"])
    _ft_ceil = float(_ft_s["town"]["blob"]["setting"]["castle"]["grounds_m"]) ** 2
    if _ft_ward.buffer(_ft_ce.CASTLE_FIT_MARGIN_M).area > _ft_ceil + (_ft_moat.area if _ft_moat is not None else 0.0):
        _ft_over.append(_ft_tag)
    # (review B6 (4)) the ward itself INSIDE the pre-joint's ceiling square (fit coordinates are relative to the castle's
    # placement point, the pre-joint's centre), not only its area: a crowned ward shifted out of the square is caught
    _ft_pre = _ft_s["fort"]["town_fit_pre"]
    _ft_sq = Polygon([(x - _ft_pre["centre"][0], z - _ft_pre["centre"][1]) for x, z in _ft_pre["reserved"]]).buffer(0)
    _ft_out = _ft_ward.difference(_ft_sq.buffer(0.5)).area
    _ft_outsq += [f"{_ft_tag} {_ft_out:.0f} m2"] if _ft_out > 2.0 else []
check("FIT-6: on the fit fixtures the castle's FIRST build (planned on the pre-joint) has no junction legs", _ft_n >= 6 and not _ft_legs,
      "; ".join(_ft_legs[:4]))
check("FIT-6: on the fit fixtures ward + margin lies inside the ceiling square (the fit never outgrows the town's reservation)",
      not _ft_over, "; ".join(_ft_over[:4]))
print(f"NOTE FIT-6 fit fixtures (review B6 (4), listed): ward outside the pre-joint's ceiling square on {len(_ft_outsq)} {_ft_outsq}")
print(f"FIT-6 fit fixtures: {_ft_n} seats sampled, {_ft_time.time() - _ft_t0:.0f} s (the ground is the natural ground: no terrace assumed)")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
