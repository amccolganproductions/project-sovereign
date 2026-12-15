"""THE CASTLE'S SITE (P4c C2, PLAN_P4C): a castle's own ground, from its forge setting.

`site(fort_id, setting, grounds_size, joint=None)` -> {hf, reading, joint, ...} or None.

Pure: no database, no disk. The ground is NOT a second terrain generator: a town_plan `_Plan` is
made for the fort (its map radius rescaled to this grounds_size: PLAN_P4C A5) and town_plan's
own stages run on it (A2: site/road entries, coast and river facts, water, landform, terrain,
each with its own `_crc(seed, stage)` rng). town_plan.py is not edited, so every town is laid
exactly as before. `hf` is that plan's `heightfield()` in METRES on the grounds square
(side = round(grounds_size), x east, z south, 1 m samples: the grid the client renders).

`reading` (all in the grounds' metres, bearings compass degrees; JSON-safe):
  kind        flat | river | scarp | ridge | spur | coast (a drop outranks water: by a drop the
              drop is the defence and the water is recorded beside it, U2)
  crest       the brink points where the ground leaves the castle's level (scarp/ridge/spur)
  fall_deg    a scarp's downhill way; neck_deg a spur's approach (its ditch goes across it)
  river       {side_deg, dist_m (centre to the water), along_deg, width_m, in_grounds, level_m (the
              river's water surface, metres, at that nearest water: where a river moat's channel meets it)}
  coast       {side_deg, dist_m, kind, in_grounds}
  moat_ok     a wet moat may be dug: flat ground, a river, or a low shore, with relief_m at most
              MOAT_RELIEF_M (U2, A8); ditch_only on a scarp, ridge or spur
  buildable   [exterior, *holes]: dry ground BANK_MARGIN_M back from water, no cliff, the plateau
              inside the crest, the castle's own bank, within a joined castle's reserved square
  axis_deg    the castle's long axis (along the crest, the river, the shore, the spur's line)
  gate_deg    toward the seat town (joint), else the best road, turned off a steep fall (gate_from; a crowned
              one off a cliff_deg only)
  crown       (FIT-1a, a crown_rule fort only) the keep's seat [x, z] and crown_m its ground: the reading
              above is then taken from there (the water's side_deg/dist_m still from the centre)
  cliff_deg   (a crowned reading only) its real drops: steep bearings with cliff rock within CROWN_CLIFF_SHARE R
  seat        (CT-1b, crown_rule >= 2 only) {source: centre | crown | brink | water, score, reject}: `crown` is then
              castle_spot's seat (none for the centre) and cliff_deg / water_deg its defended bearings, every reading
`window` (site-window, a rule-2 castle with no town joint): {m, origin, ratio} - the seat was sought over an m-square of
              ground and the grounds square cut from it at `origin`, centred on the seat (SITE_WINDOW_M)
`joint` (a seat castle, P4a's town_joint moved into the grounds' frame by one shift): facing_deg,
gate, junctions (hard vertices of the curtain, A9) and reserved (the castle's bound, U1).

A setting of None (an old world's fort) gives None: the castle stays today's flat one.
"""
import copy
import functools
import json
import math

import numpy as np
import shapely
from scipy import ndimage
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from db import town_plan as tp

SITE_VERSION = 1
N_RAYS = 16               # compass rays read from the castle's centre
FALL_DROP_M = 6.0         # a ray FALLS when the land along it drops this far below the castle's ground
FALL_GRADE = 0.30         # a falling ray is STEEP where it grows steeper than this somewhere
PLATEAU_DROP_M = 3.0      # the plateau (the buildable top) stays within this of the castle's ground
SPUR_MIN_RAYS = 10        # falls on this many of the 16 rays (three sides): a spur, the widest gap its neck
WATER_REACH_M = 60.0      # a river or sea this near the grounds' edge is the castle's (PLAN_P4C C3)
MOAT_RELIEF_M = 5.0       # a wet moat needs near-level ground: at most this relief round the castle (A8)
JOINT_REACH_M = 20.0      # a joined castle reads its ground this far past its reserved square
BANK_MARGIN_M = 8.0       # the buildable ground keeps this far back from any water (Q4)
FOOT_CLEAR_M = 2.0        # (CT-G) a rule-2 ward's edge keeps this much more off steep ground and rock: a wall's footing
FLOOR_SEAT_SHARE = 0.8    # (CT-G) the max-slope gate holds where it leaves a seat this much of its own ground (`_floorable`)
# (FIT-1a, user 11-16: "the keep itself would have been built high as possible") a fort forged with
# crown_rule seats its keep on the CROWN: the highest dry, rock-free ground within CROWN_REACH of the
# grounds' half-size of its map position, read 12 m smoothed (a knife-edge reads lower than a broad top),
# with CROWN_ROOM_SHARE of the ~20 m round it within PLATEAU_DROP_M of it (room for the ward); crowns within
# CROWN_TIE_M the roomier, then the nearer. Less than CROWN_RISE_M above the centre: the castle stays.
CROWN_REACH = 0.6
CROWN_ROOM_SHARE = 0.4
CROWN_TIE_M = 1.0
CROWN_RISE_M = 2.0
CROWN_CLIFF_SHARE = 0.5   # (crown fix G1) a crowned keep's real drop: cliff rock within this share of R of it on the bearing
# (a castle is drawn from the Town kind's landform sizes: the crest, bench and valley widths of
# a town, which suit a castle's 100..330 m grounds better than a village's or a city's)
_KIND = "Town"


def _plan(fort_id, setting, grounds_size, estate=False):
    """The fort's ground as a town_plan plan, run through the terrain stages only. (PLAN_ESTATES E1) `estate`: the
    lone fort's estate (db/estate.ground), seeded as every pass over it is (_crc("townplan", fort)), its plan flagged so
    _castle_water / _castle_feature seed its moated sites and spurs."""
    st = dict(setting)
    st["map_radius"] = float(grounds_size) * tp.WORLD_PER_M / 2.0     # (A5: this castle's square)
    st["seat"] = False
    st.pop("castle", None)        # (a seat town's castle record is the town's, never the fort's)
    P = tp._Plan(fort_id, _KIND, st, [], tp._crc("townplan" if estate else "castle_site", fort_id))
    P.estate = bool(estate)
    P.site()                      # the road entries (bearings, classes)
    P.coast_facts()
    P.river_facts()
    # no town archetype is dealt: a castle on a crowned hill takes the crag (the spur landform,
    # never round B's lumpy hill); anywhere else choose_landform reads the ground as for a town
    hills = P.on_hills or P.relief8 >= 2.2
    steep = P.slope >= 0.13
    crag = (P.hilltop and (hills or steep)) or (hills and (P.relief8 >= 3.0
                                                        or bool(P.mtn and P.mtn[0] < 22.0)))
    P.arch = "crag_town" if crag else "castle_site"
    P.arch_fits, P.arch_why = [P.arch], "castle site"
    P.build_water()
    P.entry_points()
    # the castle stands at the centre of its grounds (the keep at (c, c): A6)
    P.N = P.C.copy()
    P.castle, P.crag, P.crossing_site, P.crossing_sites = None, None, None, []
    P.build_terrain()
    return P


# (site-window, user 11-17: "With a bigger plot, there may be a bit more variation, like flatter sections, a selection
# of crowns to choose from") a rule-2 LONE castle (crown_rule >= 2 and no town joint: a joined castle's scene is its
# town's ground) seeks its seat over a WINDOW of ground round its map position, and its grounds square is cut from that
# window centred on the seat: the scene's ground IS the window's (no seam), and the window is one hill whatever size the
# grounds settle at. A tier's window holds its largest grounds (GROUNDS_FACTOR x its longest house: 198 m at tier 2,
# 220 m at 3, 264 m at 4-5) with ~60 m of search round them, never under 320 m (castle_spot's 160 m PROMINENCE ring then
# fits round the centre); on the plan's 4 m grid
SITE_WINDOW_M = {1: 320, 2: 320, 3: 340, 4: 384, 5: 384}
SHELF_MAX = 6             # (site-window) the widest flat shelves offered as seats beside the crowns, brinks and water


def windowed(setting, joint=None):
    return (isinstance(setting, dict) and int(setting.get("crown_rule") or 0) >= 2
            and not (isinstance(joint, dict) and joint.get("centre")))


@functools.lru_cache(maxsize=8)
def _window_plan(fort_id, st_json):
    st = json.loads(st_json)
    P = _plan(fort_id, st, SITE_WINDOW_M[max(1, min(5, int(st.get("tier") or 1)))])
    P.hf_m = (P.heightfield() * tp.HEIGHT_SCALE).astype(np.float32)
    return P


def _wplan(fort_id, setting):
    return _window_plan(str(fort_id), json.dumps({k: v for k, v in setting.items() if k != "crown_reach"}, sort_keys=True))


def window_seat(fort_id, setting, S, foot=None, at=None):
    """(site-window) -> (window plan, the grounds square's origin [ox, oz] in it, kc (window frame) or None, row), or None
    where a grounds square this big leaves the window no room to search (it is read on its own square, as before). The
    seat search reaches as far as keeps the square inside the window (the setting's crown_reach scales it, as rule 1's
    nearer reaches); `at`: an origin already chosen (the plan's), no search."""
    PW = _wplan(fort_id, setting)
    S, W, c = int(round(float(S))), PW.size, PW.c
    lim = (W - S) / 2.0 - c
    if lim < 2.0 * c:
        return None
    if at is not None:
        return PW, [float(at[0]), float(at[1])], None, None
    rr = lim * float(setting.get("crown_reach", CROWN_REACH)) / CROWN_REACH
    kc, row = _seat(PW, None, rr / PW.R, foot, int(setting.get("tier") or 1), str(fort_id), shelves=True)
    K = PW.C if kc is None else kc[0]
    top = math.floor((W - S) / c) * c
    o = [float(np.clip(round((K[i] - S / 2.0) / c) * c, 0.0, top)) for i in (0, 1)]
    return PW, o, kc, dict(row, window_ratio=round(CROWN_REACH * float(np.hypot(*(K - PW.C))) / lim, 3))


def _view(PW, o, S):
    """(site-window) The window plan's square [o, o + S] as a plan of its own: its grids cut, its shapes moved."""
    V, (ox, oz), c = copy.copy(PW), o, PW.c
    a, b, n = int(round(oz / c)), int(round(ox / c)), int(math.ceil(S / c)) + 1
    mv = lambda q: [float(q[0]) - ox, float(q[1]) - oz]  # noqa: E731
    for k, v in vars(PW).items():
        if isinstance(v, np.ndarray) and v.shape == (PW.n, PW.n):
            setattr(V, k, v[a:a + n, b:b + n])
        elif isinstance(v, BaseGeometry):
            setattr(V, k, affinity.translate(v, -ox, -oz))
    V.X, V.Z, V.n, V.size, V.map_radius = PW.X[:n, :n], PW.Z[:n, :n], n, S, S * tp.WORLD_PER_M / 2.0
    V.C, V.R, V.N = np.array([S / 2.0, S / 2.0]), S / 2.0, PW.N - np.array([ox, oz])
    V.mapbox, V.inner_box = box(0.0, 0.0, float(S), float(S)), box(3.0, 3.0, S - 3.0, S - 3.0)
    V.notes = list(PW.notes)
    if getattr(PW, "coast_pts", None) is not None:
        V.coast_pts = PW.coast_pts - np.array([ox, oz])
    V.river = dict(PW.river, line=[mv(q) for q in PW.river["line"]]) if PW.river else PW.river
    V.tribs = [dict(t, line=[mv(q) for q in t["line"]]) for t in PW.tribs or []]
    V.entries = [dict(e, pt=mv(e["pt"])) if e.get("pt") is not None else dict(e) for e in PW.entries]
    return V


def window_ground(fort_id, setting, S, origin, shift=(0.0, 0.0)):
    """(site-window) The scene's natural ground: the window's own round the seat (origin), moved by the site's shift."""
    X, Z = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
    return ndimage.map_coordinates(_wplan(fort_id, setting).hf_m, [Z + origin[1] - shift[1], X + origin[0] - shift[0]],
                                   order=1, mode="nearest").astype(np.float32)


def _r1(x):
    return round(float(x), 1)


def _pts(g):
    return [[_r1(x), _r1(z)] for x, z in g]


def _samp(P, A, pts):
    pts = np.asarray(pts, dtype=float).reshape(-1, 2)
    return ndimage.map_coordinates(A, [pts[:, 1] / P.c, pts[:, 0] / P.c], order=1, mode="nearest")


def _rays(P, h0, bound=None, C=None):
    """Each compass ray from the centre (`C`: a crowned keep's seat) to the grounds' edge (or out of `bound`, a joined castle's
    reserved ground + JOINT_REACH_M: a drop beyond it is not the castle's): (bearing, falls,
    steep, brink). A ray FALLS when the land along it drops FALL_DROP_M below the castle's
    ground, and is STEEP when it also grows steeper than FALL_GRADE somewhere (a cliff or a
    scarp face, never a long gentle hillside). The brink is where the ground first leaves the
    castle's level (the crest's edge)."""
    crowned = C is not None and C is not P.C
    C = P.C if C is None else np.asarray(C, dtype=float)
    out = []
    for k in range(N_RAYS):
        b = 360.0 * k / N_RAYS
        u = tp._u(b)
        rmax = min(((P.size - 2.0 - C[i]) if u[i] > 0 else (C[i] - 2.0)) / abs(u[i]) for i in (0, 1) if abs(u[i]) > 1e-9)
        if crowned:
            # (review B7) a crown may be a ~10 m knoll: its rays start 6 m out, not 0.15 R (20-25 m: past a narrow
            # crown's cliff face), and stop at the grid's edge (a crown stands >= 0.4 R in from it: CROWN_REACH)
            r0 = min(6.0, 0.15 * P.R)
            rs = np.arange(r0, max(rmax, r0 + 2.0), 2.0)
        else:
            rs = np.arange(0.15 * P.R, max(rmax, 0.15 * P.R + 4.0), 2.0)
        pts = C + np.outer(rs, u)
        if bound is not None:
            inb = shapely.contains_xy(bound, pts[:, 0], pts[:, 1])
            pts = pts[:max(2, int(np.argmin(inb)) if not inb.all() else len(pts))]
        hh, gg = _samp(P, P.h_land, pts), _samp(P, P.grade_land, pts)
        falls = bool(h0 - float(hh.min()) >= FALL_DROP_M)
        steep = falls and bool(float(gg.max()) >= FALL_GRADE)
        brink = None
        if falls:
            i = int(np.argmax(hh < h0 - PLATEAU_DROP_M))
            brink = pts[max(0, i - 1)]
        out.append((b, falls, steep, brink))
    return out


def _runs(flags, want):
    """Circular runs of `want` in flags: [(start index, length)]."""
    n = len(flags)
    if all(f == want for f in flags):
        return [(0, n)]
    s0 = next(i for i in range(n) if flags[i] != want)      # start just after a break
    runs, i = [], 0
    while i < n:
        j = (s0 + i) % n
        if flags[j] == want:
            L = 0
            while L < n and flags[(j + L) % n] == want:
                L += 1
            runs.append((j, L))
            i += L
        else:
            i += 1
    return runs


def _mid(run):
    return (360.0 / N_RAYS) * (run[0] + (run[1] - 1) / 2.0) % 360.0


def _relief(rays):
    """(kind, long-axis bearing, fall bearing, neck bearing) from the rays: no steep ray is flat
    ground (however it rolls); else the falls, steep or gentle, give the form - three sides (the
    gap its neck) a spur, two opposite sides a ridge (its crest along the gaps), one a scarp."""
    f = [r[1] for r in rays]
    n = sum(f)
    if not any(r[2] for r in rays):
        return "flat", None, None, None
    arcs = sorted(_runs(f, True), key=lambda a: -a[1])
    gaps = sorted(_runs(f, False), key=lambda a: -a[1]) if n < N_RAYS else []
    if n >= SPUR_MIN_RAYS or not gaps:
        neck = _mid(gaps[0]) if gaps else None
        return "spur", (neck % 180.0 if neck is not None else None), None, neck
    if len(arcs) >= 2 and arcs[1][1] >= 2 and tp._adiff(_mid(arcs[0]), _mid(arcs[1])) >= 120.0:
        return "ridge", _mid(gaps[0]) % 180.0, None, None
    fall = _mid(arcs[0])
    return "scarp", (fall + 90.0) % 180.0, fall, None


# ---- THE FRAME (PLAN_CT D5, CT-2): the grounds' frame against the town's. The castle's centre K in the town is the
# grounds' centre C; the frame may be TURNED by turn_deg (the compass bearing its -z faces): town = K + Rot(turn) .
# (grounds - C), a grounds bearing b is compass b + turn. frame_turn is the ONE place a turn enters (the joint's
# turn_deg: nothing stamps one yet, so every frame is unturned); an unturned frame keeps each caller's own
# translation byte for byte (the legacy and rule-1 plans).
def frame_turn(joint):
    return float((joint or {}).get("turn_deg") or 0.0) % 360.0


def _rot(v, deg):
    """v (x east, z south) turned clockwise on the compass by deg (bearing b -> b + deg)."""
    a = math.radians(deg)
    return np.array([math.cos(a) * v[0] - math.sin(a) * v[1], math.sin(a) * v[0] + math.cos(a) * v[1]])


def to_local_deg(b, turn):
    return float(b) if not turn else (float(b) - turn) % 360.0


def to_compass_deg(b, turn):
    return float(b) if not turn else (float(b) + turn) % 360.0


def to_grounds(K, turn, p, C):
    """A town point p -> the grounds' (reading) frame."""
    return np.asarray(C, dtype=float) + _rot(np.asarray(p, dtype=float) - np.asarray(K, dtype=float), -turn)


def to_town(K, turn, q, C):
    """A grounds point q -> the town's frame."""
    return np.asarray(K, dtype=float) + _rot(np.asarray(q, dtype=float) - np.asarray(C, dtype=float), turn)


def _town_grid(K, turn, dx, dz):
    """Grids of grounds offsets from the centre (dx, dz) -> the town's (x, z)."""
    a = math.radians(turn)
    return (K[0] + math.cos(a) * dx - math.sin(a) * dz, K[1] + math.sin(a) * dx + math.cos(a) * dz)


def _geom_to(g, K, turn, C):
    if g is None:
        return None
    g = affinity.translate(g, -float(K[0]), -float(K[1]))
    if turn:
        g = affinity.rotate(g, -turn, origin=(0.0, 0.0))
    return affinity.translate(g, float(C[0]), float(C[1]))


# ---- THE GROUND PACKET (PLAN_CT D5, CT-2): a castle in a town (rule 2, a stamped spot) is read on the TOWN's natural
# ground (town_plan.castle_ground), never on a hill of its own: castle_plan.site_source hands the packet (lazily) to
# every solve, it is kept beside the plan (`<fort>_ground.pkl`), and natural_ground reads it for every caller (S4)
_PACKETS = {}


def _packet_path(fort_id):
    from db import castle_plan
    return castle_plan._plan_path(str(fort_id))[:-len("_plan.json")] + "_ground.pkl"


def save_packet(fort_id, pk):
    import os
    import pickle
    path = _packet_path(fort_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        pickle.dump(pk, fh, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, path)
    _PACKETS[path] = pk


def load_packet(fort_id):
    import os
    import pickle
    path = _packet_path(fort_id)
    if path not in _PACKETS and os.path.exists(path):
        with open(path, "rb") as fh:
            _PACKETS[path] = pickle.load(fh)
    return _PACKETS.get(path)


def _packet_plan(pk, S, K, turn):
    """The packet as a bare tp._Plan on the S x S grounds square centred on K (town metres), turned by `turn`: rasters
    resampled onto the town's own cell size (the masks nearest, the measures bilinear), the water, rock and the river's
    line moved into the frame (not clipped: the reading looks past the square for water), no entries but one toward
    the town - so _reading, _rays, _buildable, _mask_poly and bank_side run unchanged."""
    P = tp._Plan.__new__(tp._Plan)
    c = float(pk["c"])
    n = int(math.ceil(S / c)) + 1
    P.size, P.c, P.n = int(S), c, n
    P.X, P.Z = np.meshgrid(np.arange(n) * c, np.arange(n) * c)
    P.C, P.R = np.array([S / 2.0, S / 2.0]), S / 2.0
    P.mapbox, P.inner_box = box(0.0, 0.0, float(S), float(S)), box(3.0, 3.0, S - 3.0, S - 3.0)
    P.notes, P.landform, P.coast, P.packet = [], pk.get("landform"), {"kind": pk.get("coast_kind")}, True
    P.entries = [{"bearing": to_local_deg(pk["toward_deg"], turn), "cls": "street", "invented": True, "bank": 0}]
    if pk.get("estate"):         # (PLAN_ESTATES E1) an estate castle's way in is its real road's: its gate faces it
        P.entries[0].update(cls="local", invented=False)
    tx, tz = _town_grid(K, turn, P.X - P.C[0], P.Z - P.C[1])
    gi, gj = (tz - pk["g_origin"][1]) / c, (tx - pk["g_origin"][0]) / c
    for k, v in pk["rasters"].items():
        a = ndimage.map_coordinates(np.asarray(v, dtype=np.float64), [gi, gj], order=0 if v.dtype == bool else 1,
                                    mode="nearest")
        setattr(P, k, a > 0.5 if v.dtype == bool else a)
    for k in ("water_all", "river_poly", "sea", "scarp_poly", "streams"):
        setattr(P, k, _geom_to(pk.get(k), K, turn, P.C))
    P.river = (dict(pk["river"], line=[[float(v) for v in to_grounds(K, turn, q, P.C)] for q in pk["river"]["line"]])
               if pk.get("river") else None)
    return P


def packet_hf(pk, S, K, turn, shift=(0.0, 0.0)):
    """The packet's natural ground (metres) on the S x S scene grid (1 m), the reading's frame moved by the shift."""
    X, Z = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
    tx, tz = _town_grid(K, turn, X - S / 2.0 - float(shift[0]), Z - S / 2.0 - float(shift[1]))
    return ndimage.map_coordinates(pk["hf"], [tz - pk["origin"][1], tx - pk["origin"][0]], order=1,
                                   mode="nearest").astype(np.float32)


def _spot_row(spot, turn):
    """The stamped spot as the reading's seat row (the window's centre IS the seat: nothing sought), its defended
    bearings in the frame's."""
    return {"source": spot.get("source") or "town", "score": spot.get("score"), "reject": None,
            "cliff_deg": [_r1(to_local_deg(b, turn)) for b in spot.get("cliff_deg") or []],
            "water_deg": [_r1(to_local_deg(b, turn)) for b in spot.get("water_deg") or []]}


def _local_joint(joint, C):
    """The seat town's joint record (town_plan.town_joint, the town's metres) in the grounds'
    frame: the castle's centre in the town is the grounds' centre (c, c). (CT-2) Through the frame: a
    turned joint's points rotate about the centre and its facing turns with them; a v 2 pre-joint's
    `reserved` ring (castle_fit.forge_stamp) is RELATIVE to the centre."""
    if not isinstance(joint, dict) or not joint.get("centre"):
        return None
    sh = np.asarray(C, dtype=float) - np.asarray(joint["centre"], dtype=float)
    t = frame_turn(joint)

    def loc(p):
        if t:
            q = to_grounds(joint["centre"], t, p, C)
            return [_r1(q[0]), _r1(q[1])]
        return [_r1(p[0] + sh[0]), _r1(p[1] + sh[1])]

    def rel(q):
        v = _rot(q, -t) if t else q
        return [_r1(C[0] + float(v[0])), _r1(C[1] + float(v[1]))]
    res = (joint.get("fit") and joint.get("site_reserved")) or joint.get("reserved") or []
    fc = joint.get("facing_deg")
    out = {"form": joint.get("form"), "facing_deg": _r1(to_local_deg(fc, t)) if t and fc is not None else fc,
            "z_m": joint.get("z_m"), "seat_town_id": joint.get("seat_town_id"),
            "gate": loc(joint["gate"]) if joint.get("gate") else None,
            "junctions": [loc(q) for q in joint.get("junctions") or []],
            "reserved": [rel(q) if joint.get("v") == 2 and res is joint.get("reserved") else loc(q) for q in res]}
    if joint.get("fit"):             # (FIT-2b) only a fitted joint carries it: an old joint's plan is byte-identical
        out["fit"] = True
        # (review B1, B5) the first build's crown as castle_fit.ensure kept it (None: it took none) and the town's
        # real gate mouth (town_plan), so a rebuild stands where the first build stood and its gate meets the street
        if "crown" in joint:
            out["crown"] = loc(joint["crown"]) if joint["crown"] else None
        if joint.get("gate_mouth"):
            out["gate_mouth"] = loc(joint["gate_mouth"])
        if joint.get("gate_way"):    # (PLAN_CT CT-7, S6) a rule-2 seat's gate street, the castle scene's king's road
            out["gate_way"] = [loc(q) for q in joint["gate_way"]]
    return out


def _cone(h, c, k=None, src=None):
    """(CT-G) The lowest surface above and the highest below the ground `h` (its cells `src`, default all) that are no
    steeper than WARD_GRADE (1:8) anywhere, each reaching k cells (default: until they settle) - castle_spot.floor's
    cone, run one way each. Their mean is the 1:8 floor that cuts and fills least; half their gap, that cut or fill."""
    from db.castle_spot import WARD_GRADE
    st = -WARD_GRADE * float(c) * np.array([[2 ** 0.5, 1.0, 2 ** 0.5], [1.0, 0.0, 1.0], [2 ** 0.5, 1.0, 2 ** 0.5]])
    lo = np.where(src, h, 1e6) if src is not None else np.array(h, dtype=np.float64)
    hi = np.where(src, h, -1e6) if src is not None else np.array(h, dtype=np.float64)
    for _ in range(k or 100000):
        lo2, hi2 = ndimage.grey_erosion(lo, structure=st, mode="nearest"), ndimage.grey_dilation(hi, structure=st, mode="nearest")
        if k is None and np.array_equal(lo2, lo) and np.array_equal(hi2, hi):
            break
        lo, hi = lo2, hi2
    return lo, hi


def _floorable(P, C, r):
    """(CT-G, PLAN_CT D6: the max-slope gate) The cells a qualified rule-2 seat's ward may hold: castle_spot's FLOORABLE
    (no bump or hollow its 1:8 cone cannot floor within REVET_MAX_M) and no slope a 1:8 floor reaching REVET_MAX_M /
    WARD_GRADE round it must cut or fill past REVET_MAX_M (`_cone`: a steady slope past ~1:4 too, which the cone's
    opening passes). Where that refuses a fifth of the seat's own ground (a disc of radius `r` round C: its house and
    the curtain's clearance) the cone's mask alone: the ward's floor then clamps at REVET_MAX_M (ward_floor)."""
    from db import castle_spot as sp
    ok = sp.floor(P.h_land, P.c)[1]
    lo, hi = _cone(P.h_land, P.c, k=max(1, int(round(sp.REVET_MAX_M / sp.WARD_GRADE / float(P.c)))))
    strict = ok & ((hi - lo) / 2.0 <= sp.REVET_MAX_M)
    disc = (np.hypot(P.X - C[0], P.Z - C[1]) <= r) & ~P.wet
    return strict if disc.any() and float(strict[disc].mean()) >= FLOOR_SEAT_SHARE else ok


def _buildable(P, kind, h0, jt, C=None, floor=None, foot=0.0):
    """The ground a curtain may stand on (Q4): dry, BANK_MARGIN_M back from any water, not a
    cliff nor steeper than FALL_GRADE, inside the grounds; on a scarp, ridge or spur only the
    plateau inside the crest; by a river only the castle's own bank; within the seat town's
    reserved ground when joined (U1). The part holding (or nearest) the castle's centre.
    (CT-G) `floor`: a qualified rule-2 seat's `_floorable` mask, also required; `foot` (a rule-2 seat's FOOT_CLEAR_M):
    the steep ground and the rock kept that much further off (the user: "the walls are seriously clipping": no wall's
    foot on a lip)."""
    ok = ~P.wet & ~P.stream_cells & ~P.scarp
    ok &= P.grade_land <= FALL_GRADE
    if floor is not None:
        ok &= floor
    if kind in ("scarp", "ridge", "spur"):
        ok &= P.h_land >= h0 - PLATEAU_DROP_M
    ok = ndimage.binary_opening(ok, iterations=1)
    lab, k = ndimage.label(ok)
    if not k:
        return None
    C = P.C if C is None else C           # (FIT-1a: the part holding a crowned keep's seat)
    i0, j0 = int(round(C[1] / P.c)), int(round(C[0] / P.c))
    keep = lab[i0, j0]
    if not keep:
        d = np.where(ok, np.hypot(P.X - C[0], P.Z - C[1]), np.inf)
        keep = lab.flat[int(np.argmin(d))]
    g = P._mask_poly(lab == keep)
    if g is None:
        return None
    S = float(P.size)
    g = g.intersection(box(2.0, 2.0, S - 2.0, S - 2.0))
    # (fix round) the smoothed mask polygon spills a little past its cells: never onto a cell
    # steeper than FALL_GRADE (a coast moved under a scarp read 0.48 inside the buildable)
    c, steep = P.c, P.grade_land > FALL_GRADE
    fc = float(foot)
    fs = fc if floor is not None else 0.0       # (steep cells shred a fall-back seat's hillside: its lots' ground too)
    cut = [box((j - 0.5) * c - fs, (i - 0.5) * c - fs, (j + 0.5) * c + fs, (i + 0.5) * c + fs) for i, j in zip(*np.nonzero(steep))]
    if cut:
        g = g.difference(unary_union(cut))
    if P.water_all is not None:
        g = g.difference(P.water_all.buffer(BANK_MARGIN_M))
    if P.scarp_poly is not None:
        g = g.difference(P.scarp_poly.buffer(0.5 + fc))       # (clear of the rock past rounding)
    if P.river is not None and kind == "river":
        side = P.bank_side(C)
        g = unary_union([q for q in tp._polys_of(g) if P.bank_side(q.representative_point().coords[0]) == side]
                        or [g])
    if jt and len(jt["reserved"]) >= 3:
        g = g.intersection(Polygon(jt["reserved"]).buffer(0))
    parts = [q for q in tp._polys_of(g) if q.area >= 25.0]
    if not parts:
        return None
    return min(parts, key=lambda q: (not q.contains(Point(C)), q.distance(Point(C)), -q.area))


def _dry_patch(P, jt, C=None):
    """The fallback buildable ground (D-h): dry ground within half the grounds' reach of the
    centre, BANK_MARGIN_M off any water, clear of rock, within a joined castle's reserved square;
    failing even that, a disc round the centre."""
    S, cp = float(P.size), Point(P.C if C is None else C)
    g = cp.buffer(0.5 * P.R).intersection(box(2.0, 2.0, S - 2.0, S - 2.0))
    for cut in (P.water_all.buffer(BANK_MARGIN_M) if P.water_all is not None else None,
                P.scarp_poly.buffer(0.5) if P.scarp_poly is not None else None):
        if cut is not None and not g.difference(cut).is_empty:
            g = g.difference(cut)
    if jt and len(jt["reserved"]) >= 3:
        rs = g.intersection(Polygon(jt["reserved"]).buffer(0))
        g = rs if not rs.is_empty else g
    parts = [q for q in tp._polys_of(g) if q.area >= 1.0]
    return max(parts, key=lambda q: q.area) if parts else cp.buffer(0.3 * P.R)


def _crown(P, jt, reach=CROWN_REACH):
    """(FIT-1a) The keep's seat on a crown_rule fort: (point, height) of the crown (see CROWN_*), or None
    where nothing in reach stands CROWN_RISE_M above the centre. Within a joined castle's reserved square."""
    ok = ~P.wet & ~P.stream_cells & ~P.scarp
    if jt and len(jt["reserved"]) >= 3:
        ok &= shapely.contains_xy(Polygon(jt["reserved"]).buffer(0), P.X, P.Z)
    if P.water_all is not None:     # (review B2) BANK_MARGIN_M off the water, as the buildable ground keeps
        ok &= ~shapely.contains_xy(P.water_all.buffer(BANK_MARGIN_M), P.X, P.Z)
    if P.river is not None:         # (and on the castle's own bank: the river parts the ground, a part's bank is one)
        lab, _n = ndimage.label(ok)
        side = P.bank_side(P.C)
        for l_, sl in enumerate(ndimage.find_objects(lab), 1):
            ii, jj = np.nonzero(lab[sl] == l_)
            if P.bank_side((float(P.X[sl][ii[0], jj[0]]), float(P.Z[sl][ii[0], jj[0]]))) != side:
                ok &= lab != l_
    ok = ndimage.binary_erosion(ok, iterations=1)          # (a cell's width off rock, water and the reserve)
    hs = ndimage.uniform_filter(P.h_land, 3, mode="nearest")
    k = max(1, int(round(10.0 / P.c)))
    near, n = np.zeros(hs.shape), hs.shape[0]
    pad, okp = np.pad(P.h_land, k, mode="edge"), np.pad(ok, k)
    for di in range(-k, k + 1):
        for dj in range(-k, k + 1):
            win = (slice(k + di, k + di + n), slice(k + dj, k + dj + n))
            near += okp[win] & (pad[win] >= hs - PLATEAU_DROP_M)
    room = near / (2 * k + 1) ** 2
    cand = ok & (P.grade_land <= FALL_GRADE) & (np.hypot(P.X - P.C[0], P.Z - P.C[1]) <= reach * P.R) & (room >= CROWN_ROOM_SHARE)
    if not cand.any():
        return None
    top = float(hs[cand].max())
    i0, j0 = int(round(P.C[1] / P.c)), int(round(P.C[0] / P.c))
    if top - float(hs[i0, j0]) < CROWN_RISE_M:
        return None
    ii, jj = np.nonzero(cand & (hs >= top - CROWN_TIE_M))
    b = min(range(len(ii)), key=lambda t: (-round(float(room[ii[t], jj[t]]), 3),
                                           float(np.hypot(P.X[ii[t], jj[t]] - P.C[0], P.Z[ii[t], jj[t]] - P.C[1])),
                                           int(ii[t]), int(jj[t])))
    return np.array([float(P.X[ii[b], jj[b]]), float(P.Z[ii[b], jj[b]])]), float(hs[ii[b], jj[b]])


def _rock_on(P, C, b, dist):
    """(crown fix G1) Cliff rock (town_plan's scarp cells) on bearing `b` within `dist` of C, inside the grounds."""
    pts = np.asarray(C, dtype=float) + np.outer(np.arange(0.0, dist, P.c), tp._u(b))
    pts = pts[(pts >= 0.0).all(axis=1) & (pts <= P.size - 1.0).all(axis=1)]
    return bool(len(pts)) and bool(_samp(P, P.scarp.astype(float), pts).max() > 0.5)


MILL_SEAT_GAP_M = 40.0     # (E7b) the castle's ring, lots and moat band stand this far (+ the house's reach) off an estate mill's works


def _mill_keep(P):
    """(PLAN_ESTATES E7b) An estate's forge mill (setting['estate_mill']) as the ground the seat search keeps clear of:
    the wheel's disc of reach_m and the head race and tail race buffered 8 m, plan metres; None for any other plan."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    rec = P.st.get("estate_mill") if getattr(P, "estate", False) else None
    if not isinstance(rec, dict):
        return None
    cx, cz = float(P.C[0]), float(P.C[1])
    parts = [Point(cx + rec["dx_m"], cz + rec["dy_m"]).buffer(float(rec.get("reach_m") or 45.0))]
    for k in ("leat", "tail"):
        pts = [(cx + a, cz + b) for a, b in rec.get(k) or []]
        if len(pts) > 1:
            parts.append(LineString(pts).buffer(8.0))
    return unary_union(parts)


def _seat(P, jt, reach, foot, tier, fort_id, shelves=False):
    """(PLAN_CT D3, CT-1b; crown_rule >= 2) The keep's seat by castle_spot's scorer, in place of `_crown`: the plain
    centre, the crowns, brinks and water sites within reach (on the centre's bank, in a joined castle's reserved
    square), each QUALIFYING only with an open approach toward the best road in, DEFENSIBLE (castle_spot's gate) and
    ROOM for the solved house (`foot` (w, l), turn 0: it never turns; None, the tier's smallest) + ROOM_MARGIN_M on
    floorable ground. The best score wins (ties the nearer); none qualifying, the centre. -> (kc or None, row)."""
    from db import castle_spot as sp
    est = bool(getattr(P, "estate", False))
    if est and getattr(P, "_ground_view", None) is None:
        P._ground_view = sp.Ground(P)          # (an estate's one plan is searched once per house: its view read once)
    G, C = (P._ground_view if est else sp.Ground(P)), np.asarray(P.C, dtype=float)
    e = max(P.entries, key=lambda e: tp.CLASS_RANK.get(e["cls"], 0))
    way = C + tp._u(float(e["bearing"])) * (P.size / 2.0)     # (where the road comes in: the approach's way)
    w, l_ = foot if foot else min((sp.ARCH_ROOM[a] for a in sp.pool(tier)), key=lambda q: q[0] * q[1])
    m, r_f = sp.margin(G.c), 0.5 * math.sqrt(float(w) * float(l_)) + sp.margin(G.c)
    near = np.hypot(G.X - C[0], G.Z - C[1]) <= reach * P.R
    banks, extra = None, []
    if est:
        # (PLAN_ESTATES E1, user 11-19: "the whole estate is fine") the seat is sought over the whole estate inside its
        # edge margin (estate.margin_m: the castle's widest grounds and its lots' spread stay on the estate), with the
        # sites its plan seeded for it; a seat may stand on any bank a road comes in by, its approach toward that road
        from db import estate as es
        lim = P.R - es.margin_m(tier)
        near = (np.abs(G.X - C[0]) <= lim) & (np.abs(G.Z - C[1]) <= lim)
        banks = {P.bank_side(P.C)} | {q.get("bank", 0) for q in P.entries}
        cw, cf = getattr(P, "castle_water", None), getattr(P, "castle_feature", None)
        extra = ([cw["site"]] if cw else []) + ([(cf["source"], cf["site"])] if cf else [])
        mill = _mill_keep(P)       # (E7b) the estate mill's works are taken ground: no seat within its keep-out
        # (PLAN_ESTATES E2b) each island the water rings (or a bend's neck would) roomy enough for the house: its pole
        extra += [("island", q["pole"]) for q in sp.island_view(P)["list"].values() if q["r_in"] >= r_f]

    def way_of(K):
        if not est or P.river is None:
            return way
        own = [q for q in P.entries if q.get("bank", 0) == P.bank_side(K)] or P.entries
        q = max(own, key=lambda q: (tp.CLASS_RANK.get(q["cls"], 0), -float(q["bearing"])))
        return C + tp._u(float(q["bearing"])) * (P.size / 2.0)
    hreg = np.sort(G.h[near & ~G.anyw]) if (near & ~G.anyw).any() else np.sort(G.h.ravel())
    res = Polygon(jt["reserved"]).buffer(0) if jt and len(jt.get("reserved") or []) >= 3 else None
    # (lone-seat tune 11-17) a LONE castle's ROOM: the house and the curtain's clearance (SITE_CLEAR; not the town
    # grid's extra cell and metre) on ground dry, off water, rock-free, inside EDGE_M and FLOORABLE - the max-slope gate
    # (D6: CT-G floors the ward within REVET_MAX_M) - with _room's pad and ward-plane tests. No cell gate at FALL_GRADE:
    # a hillside a 3 m revetment floors refused every seat on 739754c9, the crown the user approved. His two cramped
    # crowns (736da261, e27830ef) stay refused: their houses' ground is 0-7% floorable
    lone_ok = (~G.anyw & ~G.rock & G.floorable & (G.d_any >= sp.BANK_MARGIN_M) & (G.X >= sp.EDGE_M)
               & (G.X <= G.size - sp.EDGE_M) & (G.Z >= sp.EDGE_M) & (G.Z <= G.size - sp.EDGE_M))     # (G.ok less its grade)
    rows = []
    # (FIT-1a's own crown offered too: castle_spot's crowns are tops of an 80 m window kept 40 m off the map's edge,
    # which on a 110 m lone grounds leaves only its middle 30 m. And its crowns within the nearer reaches rule 1 falls
    # back to (castle_plan.CROWN_REACH_STEPS): "the highest part of the map that is actually flat enough", the user)
    from db.castle_plan import CROWN_REACH_STEPS
    crowns = []
    for r_ in [] if est else [reach] + [s for s in CROWN_REACH_STEPS if s < reach]:   # (an estate: castle_spot's crowns)
        kc_ = _crown(P, jt, r_)
        if kc_ is not None and all(math.dist(kc_[0], q) > 0.5 for _s, q in crowns):
            crowns.append(("crown", kc_[0]))
    if shelves:
        # (site-window) the FLAT SHELVES, "flatter sections" (the user): the centres of the widest clear discs of ROOM
        # ground in reach, one per castle_spot.BIN_M square, the widest first
        dt = ndimage.distance_transform_edt(lone_ok) * G.c
        top = near & (dt >= 0.5 * min(float(w), float(l_))) & (dt >= ndimage.maximum_filter(dt, 3, mode="nearest"))
        if top.any():
            crowns += [("shelf", q) for q in sp._thin(np.stack([G.X[top], G.Z[top]], 1), dt[top])[:SHELF_MAX]]
    for src, K in [("centre", C)] + crowns + sp.named(G, C, (lim * math.sqrt(2.0)) if est else reach * P.R, tier, extra):
        if est and not (abs(float(K[0]) - C[0]) <= lim and abs(float(K[1]) - C[1]) <= lim):
            continue
        near_mill = bool(est and mill is not None and mill.distance(Point(K)) < r_f + MILL_SEAT_GAP_M)
        if near_mill and src != "centre":
            continue
        if src != "centre" and ((P.river is not None and (P.bank_side(K) not in banks if est else P.bank_side(K) != P.bank_side(P.C)))
                                or (res is not None and not res.contains(Point(K)))):
            continue
        row = sp.measure(G, K, way_of(K), r_f, estate=est)
        # (measure, made for a town's wide grid, closes a ray that leaves the grid: on a lone castle's own grounds
        # nearly every ray does - there the road runs on off the map. Open: no rock, deep water or slope over
        # FALL_GRADE on the grounds within the footprint's reach + APPROACH_REACH_M)
        B = [360.0 * j / N_RAYS for j in range(N_RAYS)] + [tp._brg(*(way_of(K) - K))]
        rs = np.arange(2.0, r_f + sp.APPROACH_REACH_M, 2.0)
        i, j, inn = G.idx(np.asarray(K, dtype=float)[None, None, :] + rs[None, :, None] * np.array([tp._u(b) for b in B])[:, None, :])
        # (orchestrator 11-17) open = no cliff, rock or deep water: a hill castle is reached up a slope by a climbing road
        # (the paths ease it; castle_terrain_probe's approach checks hold it); FALL_GRADE barred every crown
        opn = [b for b, bad in zip(B, ((G.rock[i, j] | G.deep[i, j] | (G.grade[i, j] >= tp.SCARP_GRADE)) & inn).any(1)) if not bad]
        b0 = min(opn, key=lambda b: (tp._adiff(b, B[-1]), b)) if opn else None
        row["approach_deg"] = round(b0, 1) if b0 is not None and tp._adiff(b0, B[-1]) <= sp.APPROACH_MAX_DEG else None
        row["source"] = src
        # (E2b) on an island - the house's disc on it, off its neck (review B4) - with water all round: a natural one, or
        # a bend whose neck a FLOWING cut closes (review: a neck no water can fill is scored as the rays read it)
        iq = sp.island_at(P, K, 0.5 * math.hypot(float(w), float(l_)) + m) if est else None
        if iq is not None and (iq["kind"] == "natural" or iq["cut"]):     # (its way in over a stream's bridge)
            row.update(island=iq["kind"], defended=N_RAYS)
            if row["approach_deg"] is None:
                row["approach_deg"] = round(float(B[-1]), 1)
        sp.score(G, row, C, 0.0, fort_id, hreg, water=est)
        # (orchestrator 11-17) a LONE castle has no town to fall back on: ROOM is its gate ("the highest part of the map
        # that is actually flat enough", the user) and defence a score term (castle_spot.score's DEFENDED) - the town
        # scorer's DEFENSIBLE gate, its rays clipped at a 110 m grounds' edge, read 246 crowns undefended and left 111
        # of 114 lone castles at their centre, losing the crown the user approved (739754c9)
        row["reject"] = ("too near estate mill" if near_mill else
                         "no open approach" if row["approach_deg"] is None else
                         None if sp._room(G, K, 0.0, float(w), float(l_), sp.SITE_CLEAR, lone_ok, over=False) else "no room")
        if row["reject"] is None:
            # (P2, PLAN_CT2 2b.7: _room's overlook, read apart for the fall-back below) the curtain not overlooked
            row["overlook_m"] = sp.overlook(G, K, 0.0, float(w), float(l_), sp.SITE_CLEAR)
            row["reject"] = "overlooked" if row["overlook_m"] > 0.0 else None
        rows.append(row)
    order = lambda r: (-r["score"], r["dist_m"], r["k"])  # noqa: E731
    ok = sorted((r for r in rows if r["reject"] is None), key=order)
    if not ok:
        # (P2) no seat clear of overlook: the one with room overlooked LEAST (then the best), never blindly the centre;
        # it is a qualified seat (its ward floored by _floorable), its excess recorded
        ok = sorted((r for r in rows if r["reject"] == "overlooked"), key=lambda r: (r["overlook_m"],) + order(r))[:1]
        for r in ok:
            r.update(reject=None, overlook_fallback=True)
    row = ok[0] if ok else rows[0]
    if est:              # (PLAN_ESTATES E1: the candidates and why each was refused, for the measuring and the A/B)
        tally = {}
        for r in rows:
            tally[r["reject"] or "qualified"] = tally.get(r["reject"] or "qualified", 0) + 1
        row = dict(row, candidates=tally)
    if row["source"] == "centre":
        return None, row
    K = np.asarray(row["k"], dtype=float)
    return (K, float(_samp(P, ndimage.uniform_filter(P.h_land, 3, mode="nearest"), K)[0])), row


def _reading(P, jt, crown=False, reach=CROWN_REACH, seat=None, fixed=None):
    C, R = P.C, P.R
    row = None
    # (FIT-1a) a crown_rule fort's castle is read from its crown: its level, rays, drops and buildable
    # ground round the keep's seat; the water stays measured from the grounds' centre (castle_moat reads it so)
    if fixed is not None:
        # (site-window: the window's seat; CT-2: a packet castle's spot, its window's centre, on every build of it)
        kc, row = fixed
    elif crown and jt and jt.get("fit") and "crown" in jt:
        # (review B1) a fitted castle rebuilt: the crown its first build took (castle_fit.ensure kept it), never
        # sought again on the fitted joint - its junctions and bound would seat it elsewhere
        kc = (np.asarray(jt["crown"], dtype=float), float(_samp(P, ndimage.uniform_filter(P.h_land, 3, mode="nearest"),
                                                                jt["crown"])[0])) if jt["crown"] else None
    elif seat is not None and not (jt and jt.get("junctions")):
        # (CT-1b) crown_rule >= 2: the scorer's seat (a crown, a brink, a water site or the centre), written as `crown`
        # so every reader of the crown (assemble, curtain, castle_plan, castle_fit.first_build, castle_moat) is unchanged
        kc, row = _seat(P, jt, reach, **seat)
    else:
        kc = _crown(P, jt, reach) if crown and not (jt and jt.get("junctions")) else None
    if kc is not None:
        C = kc[0]
    core = (np.hypot(P.X - C[0], P.Z - C[1]) <= 0.25 * R) & ~P.wet
    h0 = float(np.median(P.h_land[core])) if core.any() else float(_samp(P, P.h_land, C)[0])
    bound = (Polygon(jt["reserved"]).buffer(JOINT_REACH_M)
             if jt and len(jt["reserved"]) >= 3 else None)
    rays = _rays(P, h0, bound, C)
    kind, axis, fall, neck = _relief(rays)
    rd = {"kind": kind, "level_m": _r1(h0), "falls_deg": [_r1(r[0]) for r in rays if r[1]],
          "steep_deg": [_r1(r[0]) for r in rays if r[2]]}
    if kc is not None:
        # (crown fix G1, user 11-17) a crown falls on every side - that is what a crown is: a crowned keep's REAL
        # drops are its steep bearings with cliff rock near it (the gate turns off them, its ditch is open on them)
        rd["cliff_deg"] = [_r1(r[0]) for r in rays if r[2] and _rock_on(P, C, r[0], CROWN_CLIFF_SHARE * R)]
    if row is not None:
        # (CT-1b) every rule-2 reading: the seat's source and score, and its defended bearings as the scorer read them
        # from the seat (cliff rock or water near the footprint): the gate turns off them, the ditch is open on them
        rd["seat"] = {"source": row["source"], "score": row["score"], "reject": row["reject"]}
        rd["cliff_deg"], rd["water_deg"] = list(row["cliff_deg"]), list(row["water_deg"])
    if fall is not None:
        rd["fall_deg"] = _r1(fall)
    if neck is not None:
        rd["neck_deg"] = _r1(neck)
    if kind != "flat":
        rd["crest"] = _pts([r[3] for r in rays if r[1]])
    cp = Point(P.C)
    if P.river_poly is not None:
        q = np.array(nearest_points(cp, P.river_poly)[1].coords[0])
        ln = LineString(P.river["line"])
        s = ln.project(Point(q))
        t = np.array(ln.interpolate(min(ln.length, s + 10.0)).coords[0]) - np.array(
            ln.interpolate(max(0.0, s - 10.0)).coords[0])
        rd["river"] = {"side_deg": _r1(tp._brg(*(q - P.C))), "dist_m": _r1(cp.distance(P.river_poly)),
                       "along_deg": _r1(tp._brg(*t) % 180.0), "width_m": _r1(P.river["W"]),
                       "in_grounds": bool(P.river_poly.intersects(P.mapbox))}
        if "levels" in P.river and "cum" in P.river:
            # (river moat, user 11-16) the water surface there: town_plan's levels along the course, read
            # as its own _water_out reads them (metres, as hf; the bed lies below, the banks above)
            rd["river"]["level_m"] = round(float(np.interp(s, P.river["cum"], P.river["levels"])), 2)
    if P.sea is not None:
        q = np.array(nearest_points(cp, P.sea)[1].coords[0])
        rd["coast"] = {"side_deg": _r1(tp._brg(*(q - P.C))), "dist_m": _r1(cp.distance(P.sea)),
                       "kind": P.coast["kind"], "in_grounds": bool(P.sea.intersects(P.mapbox))}
    # the water reads only on ground that is otherwise flat: by a drop, the drop is the defence
    # (U2) and the river or sea is recorded beside it
    if kind == "flat":
        if "river" in rd and rd["river"]["dist_m"] <= R + WATER_REACH_M:
            kind, axis = "river", rd["river"]["along_deg"]
        elif "coast" in rd and rd["coast"]["dist_m"] <= R + WATER_REACH_M:
            kind, axis = "coast", (rd["coast"]["side_deg"] + 90.0) % 180.0
    rd["kind"] = kind
    # U2: a wet moat only on flat ground or by a river (or on a low shore: flat ground by the sea);
    # a scarp, ridge or spur at most a rock-cut ditch across its neck
    disk = np.hypot(P.X - C[0], P.Z - C[1]) <= 0.6 * R
    rd["relief_m"] = _r1(np.percentile(P.h_land[disk], 95) - np.percentile(P.h_land[disk], 5))
    # (user 11-16: a moat by a river fills from it, its water at the river's level - castle_moat.river_level -
    # so the site's relief does not bar it: the ring is dug down to the river whatever the ground does)
    rd["moat_ok"] = bool(kind == "river"
                         or ((kind == "flat" or (kind == "coast" and rd["coast"]["kind"] != "cliff"))
                             and rd["relief_m"] <= MOAT_RELIEF_M))
    if row is not None and row.get("feed") is not None:
        # (PLAN_ESTATES E1 review B1) an estate seat's moat is wet only where water can be led to it (castle_spot.
        # measure's feed): else the dry ditch, never a puddle dug on dry ground or down at a river under a bluff
        rd["moat_ok"] = rd["moat_ok"] and bool(row["feed"])
    rd["ditch_only"] = kind in ("scarp", "ridge", "spur")
    # the gate: toward the seat town (P4a's facing); else toward the best road in, turned off any
    # drop onto the nearest approachable side (on a spur that is its neck)
    if jt and jt.get("facing_deg") is not None:
        gate, src = float(jt["facing_deg"]) % 360.0, "town"
    else:
        e = max(P.entries, key=lambda e: tp.CLASS_RANK.get(e["cls"], 0))
        gate, src = float(e["bearing"]) % 360.0, ("road" if not e.get("invented") else "none")
        rd["road_deg"] = _r1(gate)
        fl = [r[2] for r in rays]
        k = int(round(gate / (360.0 / N_RAYS))) % N_RAYS
        if row is None and fl[k] and not all(fl) and (kc is None or _r1(360.0 * k / N_RAYS) in rd["cliff_deg"]):
            # (crown fix G1, user 11-17: "the keep itself would have been built high as possible") a crowned keep's
            # gate keeps facing its road in, which climbs the hillside to it, unless that side is a real drop
            if neck is not None:
                gate = neck
            else:
                k2 = min((j for j in range(N_RAYS) if not fl[j]),
                         key=lambda j: tp._adiff(360.0 * j / N_RAYS, gate))
                gate = 360.0 * k2 / N_RAYS
            src += "_turned"
    if row is not None:
        # (CT-1b) a rule-2 gate - toward its town or its road - faces it unless that side is defended: then the nearest
        # side neither defended nor steep (else not defended) - never the spur's neck for its own sake (v12). Defended:
        # cliff or water as the scorer read them, or (ditch-reds: 0e2effeb's town gate faced scarp rock 5 m off the
        # keep that the scorer's rays missed - the rock the ab3-fix ditch keeps off) cliff rock on the bearing within
        # CROWN_CLIFF_SHARE of R, a crowned keep's real drop (G1)
        fl = [r[2] for r in rays]
        k = int(round(gate / (360.0 / N_RAYS))) % N_RAYS
        dfd = rd["cliff_deg"] + rd["water_deg"]
        dfd = dfd + [_r1(360.0 * j / N_RAYS) for j in range(N_RAYS) if _r1(360.0 * j / N_RAYS) not in dfd
                     and _rock_on(P, C, 360.0 * j / N_RAYS, CROWN_CLIFF_SHARE * R)]
        free = [j for j in range(N_RAYS) if _r1(360.0 * j / N_RAYS) not in dfd]
        # (a town's facing yields only to open ground neither defended nor steep: 6a9fdb40's one such side was steep and
        # its turn lost the Smithy; rock on every bearing, e27830ef's, turns nothing)
        to = [j for j in free if not fl[j]] or ([] if src == "town" else free)
        if _r1(360.0 * k / N_RAYS) in dfd and to:
            gate = 360.0 / N_RAYS * min(to, key=lambda j: tp._adiff(360.0 * j / N_RAYS, gate))
            src += "_turned"
    rd["gate_deg"], rd["gate_from"] = _r1(gate), src
    rd["axis_deg"] = _r1(axis if axis is not None else gate % 180.0)
    flr = None
    if row is not None and row["reject"] is None:
        # (CT-G: the max-slope gate) a QUALIFIED seat's ward holds only ground its floor reaches. The scorer's fall-back
        # centre (no seat qualified: its own house's ground could not be floored) keeps its ground - gated, 330615e5's
        # buildable fell from 3019 to 60 m2 and its curtain to the crown-off ring - and its floor clamps (ward_floor)
        from db import castle_spot as sp
        w_, l_ = seat.get("foot") or min((sp.ARCH_ROOM[a] for a in sp.pool(seat["tier"])), key=lambda q: q[0] * q[1])
        flr = _floorable(P, C, 0.5 * math.sqrt(float(w_) * float(l_)) + sp.SITE_CLEAR)
    bp = _buildable(P, kind, h0, jt, C, flr, FOOT_CLEAR_M if seat is not None else 0.0)
    if bp is None:
        # (P4c C3, D-h) never empty: the largest dry patch round the centre, off water and rock
        bp = _dry_patch(P, jt, C)
        P.notes.append("castle site: no buildable ground by the strict reading; the dry patch "
                       "round the centre taken")
    rd["buildable"] = [_pts(bp.exterior.coords)] + [_pts(r.coords) for r in bp.interiors]
    rd["buildable_m2"] = _r1(bp.area)
    if row is not None:
        # (ab3-fix, user 11-17 "Buildings disappeared?", "where is the church this time?") a rule-2 seat's LAST-RESORT
        # lot ground: every dry, rock-free part of the grounds off the water (and on the castle's bank), at any grade -
        # castle_grounds._site_lots tries it only for a lot no spot on the gentle ground holds, each lot still held to
        # its fall (LOT_MAX_FALL_M) and its door's path. Rule 1's crown left the centre's plateau to its lots; a rule-2
        # keep that stays on the plateau leaves them none
        dry = P._mask_poly(ndimage.binary_opening(~P.wet & ~P.stream_cells & ~P.scarp, iterations=1))
        if dry is not None:
            dry = dry.intersection(box(2.0, 2.0, float(P.size) - 2.0, float(P.size) - 2.0))
            for cut in (P.water_all.buffer(BANK_MARGIN_M) if P.water_all is not None else None,
                        P.scarp_poly.buffer(0.5) if P.scarp_poly is not None else None):
                dry = dry.difference(cut) if cut is not None else dry
            if jt and len(jt.get("reserved") or []) >= 3:
                dry = dry.intersection(Polygon(jt["reserved"]).buffer(0))
            side = P.bank_side(C) if P.river is not None else None
            rd["lot_dry"] = [[_pts(q.exterior.coords)] + [_pts(r.coords) for r in q.interiors] for q in tp._polys_of(dry)
                             if q.area >= 25.0 and (side is None or P.bank_side(q.representative_point().coords[0]) == side)]
        if P.scarp_poly is not None and not P.scarp_poly.is_empty:     # (ab3-fix: the rock a seat's ditch keeps off)
            rd["scarp"] = [[_pts(q.exterior.coords)] + [_pts(r.coords) for r in q.interiors]
                           for q in tp._polys_of(P.scarp_poly.simplify(0.5))]
    if kc is not None or (fixed is not None and getattr(P, "packet", False)):
        if kc is not None:       # (CT-2: a packet castle's seat is its centre - no crown, its lots' ground all the same)
            rd["crown"], rd["crown_m"] = [_r1(C[0]), _r1(C[1])], _r1(kc[1])
        # (FIT-1a fix) the keep's buildable is its crown's plateau, but its outbuildings may stand lower: on the
        # ground the castle read from its centre (where they stood before the keep climbed) and down the slopes,
        # the dry, gentle, rock-free ground joined to the crown at any level (the river's bank still its own).
        # castle_grounds._site_lots holds each lot to its fall and its door's path.
        notes = list(P.notes)
        lg = unary_union([Polygon(q[0], q[1:]).buffer(0) for q in (_reading(P, jt)["buildable"],)] + [
            g for g in (_buildable(P, "flat" if kind in ("scarp", "ridge", "spur") else kind, h0, jt, C),) if g is not None])
        P.notes[:] = notes
        rd["lot_ground"] = [[_pts(q.exterior.coords)] + [_pts(r.coords) for r in q.interiors]
                            for q in tp._polys_of(lg) if q.area >= 25.0]     # (its parts: a steep flank may part them)
    return rd


BENCH_APRON_M = 3.0       # a bench blends into the real ground over this (PLAN_T R2)
DOOR_GRADE = 1.0 / 6.0    # a door's apron falls no steeper than this (AM2)
DOOR_FEATHER_MAX_M = 36.0  # (the door-side feather's longest reach)


def _cells(geom, n):
    """The grid cells (centres at x=j, z=i) inside geom; never none (a small drum: its nearest)."""
    X, Z = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float))
    m = shapely.contains_xy(geom, X, Z)
    if not m.any():
        m = shapely.contains_xy(geom.buffer(0.75), X, Z)
    if not m.any():
        c = geom.representative_point()
        m[min(n - 1, max(0, int(round(c.y)))), min(n - 1, max(0, int(round(c.x))))] = True
    return m


def feather_reach(hf, fm, z, apron=BENCH_APRON_M):
    """(AM2) How far a door's (or gate's) feather `fm` (cells) at level z runs out over the untouched `hf`
    at no steeper than DOOR_GRADE: the reach where the ramp lands, read again at that reach."""
    L, dg = 6.0, ndimage.distance_transform_edt(~fm)
    for _ in range(3):
        ring = (dg >= L - 0.5) & (dg <= L + 0.5)
        dz = float(np.abs(hf[ring] - z).max()) if ring.any() else 0.0
        L = float(np.clip(1.25 * dz / DOOR_GRADE, apron, DOOR_FEATHER_MAX_M))
    return L


def bench(hf, footprints, apron=BENCH_APRON_M, natural=None):
    """(PLAN_T R2, AM1, AM2) Each footprint levelled on its OWN bench, the rest the real ground.
    `footprints` [{key, foot, lock?, feather?, z?}] in priority order (the house and its towers first:
    where locks touch, the earlier keeps the cell): `foot` (grid-frame polygon) gives the level,
    the median natural ground under it (or `z`, a level fixed elsewhere: G1's gate), and its fall (max - min); `lock` (default foot: the foot
    with its door stand) is held at that level; `feather` [polygon] are the parts whose apron runs
    out at no steeper than DOOR_GRADE (a door's stand, a gate's passage). Every bench is read from
    the untouched `hf` and the aprons blend together by inverse-distance weight; `natural` cells
    (the curtain's built runs) keep the real ground. -> (ground, benches)."""
    n = hf.shape[0]
    X, Z = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float))
    out = hf.astype(np.float64).copy()
    lock = np.full(hf.shape, np.nan)
    num, den, W = np.zeros(hf.shape), np.zeros(hf.shape), np.zeros(hf.shape)
    rows = []
    for fp in footprints:
        m = _cells(fp["foot"], n)
        z = float(fp["z"]) if fp.get("z") is not None else float(np.median(hf[m]))     # (G1: the gate's level)
        rows.append({"key": fp["key"], "z_m": round(z, 2), "fall_m": round(float(np.ptp(hf[m])), 2)})
        lm = _cells(fp.get("lock") or fp["foot"], n)
        lock[lm & np.isnan(lock)] = z
        srcs = [(lm, False, apron)]
        for g in fp.get("feather") or []:
            fm = _cells(g, n)
            srcs.append((fm, True, feather_reach(hf, fm, z, apron)))
        for sm, linear, L in srcs:
            d = ndimage.distance_transform_edt(~sm)
            a = np.clip(1.0 - d / L, 0.0, 1.0) if linear else 1.0 - tp._smooth01(0.0, L, d)
            wgt = a / np.maximum(d, 0.5) ** 2
            num += wgt * z
            den += wgt
            W = np.maximum(W, a)
    near = den > 0.0
    out[near] += (num[near] / den[near] - out[near]) * W[near]
    if natural is not None:
        out[natural] = hf[natural]
    held = ~np.isnan(lock)
    out[held] = lock[held]
    return out.astype(np.float32), rows


REVET_RECORD_M = 1.0      # (CT-G) fill deeper than this at an open ward's edge is recorded as a revetment (PLAN_WILD W6)


def _ward(layout, plan, massing):
    """(CT-G) The ward a rule-2 castle floors, in the grounds frame, and whether it is walled: the curtain's enclosure
    (walls included, as castle_grounds._site_lots reads it), else an unwalled keep's reserved line (or the ring built
    on it, castle_moat's reading); None for a castle with neither (a ring house: its lots stand on their own benches)."""
    from db import castle_moat as cm
    keep = next((b for b in layout.get("buildings") or [] if b.get("name") == "Keep"), None)
    walled = bool((plan or {}).get("curtain")) and any(m.get("kind") == "wall" for m in massing or [])
    if keep is None:
        return None, walled
    if walled:
        w = cm._enclosure(cm.massing_parts(keep, massing))
    else:
        got = cm._built_ring(layout, plan) or cm._reserved(layout)
        w = got[0] if got else None
    w = max(getattr(w, "geoms", [w]), key=lambda q: q.area) if w is not None and not w.is_empty else None
    return (w if w is not None and w.geom_type == "Polygon" else None), walled


def ward_floor(hf, ward, open_edge=False, apron=BENCH_APRON_M):
    """(CT-G, PLAN_CT D6; the user: "you need a max slope gate", "fill in the ground somewhat") The ward's FLOOR: the
    surface no steeper than WARD_GRADE (1:8) anywhere between the two 1:8 envelopes of the ground inside `ward`
    (`_cone`: ground already gentler than 1:8 is left as it lies, a hillside is terraced to 1:8; leaning to fill, below),
    never cut or filled past REVET_MAX_M (ground the gate refused stays a slope, never
    a pit or a mound). The ward is moved to it and blended into the real ground over `apron` outside: every house,
    well and lot then stands on one court, not on its own median. `open_edge` (an unwalled keep's line; a curtain's
    foot takes its own): fill deeper than REVET_RECORD_M along the edge is recorded as revetments [{line, top_m,
    foot_m}] for the client to draw (PLAN_WILD W6; until then an earth bank). -> (ground, record)."""
    from db.castle_spot import REVET_MAX_M
    n = hf.shape[0]
    h = np.asarray(hf, dtype=np.float64)
    m = _cells(ward, n)
    ii, jj = np.nonzero(m)
    pad = int(math.ceil(apron)) + 2
    sl = (slice(max(0, ii.min() - pad), min(n, ii.max() + pad + 1)), slice(max(0, jj.min() - pad), min(n, jj.max() + pad + 1)))
    hs, ms = h[sl], m[sl]
    lo, hi = _cone(hs, 1.0, src=ms)
    # (the user: "the castle is more dug into the ground", "the tower cuts into a hill", "fill in the ground somewhat")
    # the floor leans to FILL: of the 1:8 surfaces between the cut-only and the fill-only envelope, the most filling
    # one that leaves (past REVET_MAX_M) at most a tenth of the ward more unfloored than the best of them does
    got = []
    for t in (1.0, 0.75, 0.5, 0.25, 0.0):
        f_ = lo + t * (hi - lo)
        got.append((int((np.abs(f_ - hs)[ms] > REVET_MAX_M + 1e-6).sum()), f_))
    least = min(n_ for n_, _f in got)
    mid = next(f_ for n_, f_ in got if n_ <= least + 0.1 * float(ms.sum()))
    fl = np.clip(mid, hs - REVET_MAX_M, hs + REVET_MAX_M)
    w = 1.0 - tp._smooth01(0.0, apron, ndimage.distance_transform_edt(~ms))
    out, FL = h.copy(), h.copy()
    out[sl], FL[sl] = hs + (fl - hs) * w, fl
    d = (fl - hs)[ms]
    rec = {"cut_m": round(float(max(0.0, -d.min())), 2), "fill_m": round(float(max(0.0, d.max())), 2),
           "area_m2": int(ms.sum()), "clamped": int((np.abs(mid - hs)[ms] > REVET_MAX_M + 1e-6).sum())}
    revs = []
    if open_edge:
        ring, inner = ward.exterior, ward.buffer(-0.5)
        pts = [ring.interpolate(t) for t in np.arange(0.0, ring.length, 1.0)]
        pin = pts if inner.is_empty else [inner.exterior.interpolate(inner.exterior.project(q)) for q in pts]
        top = ndimage.map_coordinates(FL, [[q.y for q in pin], [q.x for q in pin]], order=1, mode="nearest")
        foot = ndimage.map_coordinates(h, [[q.y for q in pts], [q.x for q in pts]], order=1, mode="nearest")
        on = list(top - foot > REVET_RECORD_M)
        idx = ([(on.index(False) + k) % len(on) for k in range(len(on))] if (on and not all(on))  # (a run never splits
               else list(range(len(on))) + ([0] if on else []))                                   # at the ring's seam)
        cur = []
        for k in idx + [None]:
            if k is not None and on[k]:
                cur.append(k)
                continue
            if len(cur) >= 2:
                revs.append({"line": [[_r1(pts[j].x), _r1(pts[j].y)] for j in cur],
                             "top_m": [round(float(top[j]), 2) for j in cur], "foot_m": [round(float(foot[j]), 2) for j in cur]})
            cur = []
    return out.astype(np.float32), dict(rec, revetments=revs)


def served_massing(plan, keep=None):
    """(fix round S2) The Keep's massing as the client is served it and draws it (keep_dims.serve_keep: grown
    faces, derived ranges and stairs), which world_api hands build_moat: the benches and the moat's ring read
    it, never the plan's raw blocks. The lot's (else the plan's) own when there is no shell, or (as world_api)
    when the lot's blocks are not the plan's."""
    try:
        from db.keep_dims import same_footprints, serve_keep
        own = (keep or {}).get("massing")
        sv = (serve_keep(plan) if isinstance(plan, dict) and plan.get("massing")
              and (own is None or same_footprints(own, plan["massing"])) else None)
        if sv and sv.get("massing"):
            return sv["massing"]
    except Exception as exc:
        print(f"[castle_site] no served massing ({type(exc).__name__}: {exc})")
    return (keep or {}).get("massing") or (plan or {}).get("massing") or []


def _footprints(layout, S, gate=None, massing=None):
    """(AT1) The castle's benches, in priority order, as `bench` takes them, and the cells that
    keep the real ground: the Keep's house core (keep, ranges, house towers, an attached gate or
    porch) one bench with its door's stand; each curtain gatehouse (its gate block and the drums
    touching it) one; every other tower its own; every outbuilding its own with its door's stand
    (gardens are not benched); a `door` (its stand's far end x, z and outward ux, uz) for the
    checks. The curtain's built runs stay natural (R4: the client steps the
    wall). The reserved line is natural ground but not held: a door's apron outranks it (AM2; the
    line stands DOOR_STAND + a wall off the keep's door, and holding it left a 0.7 m step there).
    (castle-ditch G1) `gate` (F, d, z: the town's gate face and way in the grid frame, and the GATE LEVEL)
    for a castle joined to its town: a gate block between drums on the curtain is that curtain's gatehouse,
    not the house's porch (the curtain's runs stop at the drums: the citadel's gate went into the Keep's
    bench, 2.3 m over the street); the gatehouse at the town's gate takes z, and where none stands there
    the gate passage itself (gate_passage_points' ground) is benched at z: the town's street meets it.
    (fix round S1) On EVERY castle a gate block touching a curtain drum - or touching such a block (a diagonal
    gate's staircase of boxes) - is that curtain's gatehouse, one bench with its drums, and the keep's door at
    it is the gate's (lone castles had it in the Keep's bench, the drums on their own); a curtain built later
    (a `gate` lot) is a gatehouse with its plinth and turrets. `massing`: the Keep's served massing (S2)."""
    from db import castle_grounds as cg
    from db import castle_moat as cm
    blds = layout.get("buildings") or []
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    fps, nat, seen = [], [], {}

    def key(k):
        seen[k] = seen.get(k, 0) + 1
        return k if seen[k] == 1 else f"{k} {seen[k]}"
    if keep is not None:
        massing = (massing if massing is not None else keep.get("massing")) or []
        lay = lambda s: cm._to_layout(s, keep)
        runs = [s for s in (cm._run_shape(a, b, T) for a, b, T, _h in
                            cm.wall_runs([m for m in massing if m.get("kind") == "wall"])) if s is not None]
        ru = unary_union(runs).buffer(0.5) if runs else None
        nat += [lay(s) for s in runs]
        house, gates, towers, loose = [], [], [], []
        for m in massing:
            s = cm._block_shape(m)
            if m.get("kind") == "wall" or s is None or s.is_empty:
                continue
            on_wall = ru is not None and s.intersects(ru)
            if m.get("kind") == "gate" and on_wall:
                gates.append(s)
            elif m.get("kind") == "tower" and on_wall and s.area <= 120.0:      # (cg._house_geom's drum)
                towers.append(s)
            elif m.get("kind") == "gate":
                loose.append(s)
            else:
                house.append(s)
        # (G1; S1 every castle: the curtain's runs stop at its gate's drums) a gate between two curtain drums, or
        # touching one and clear of the house, is the curtain's, and so is one touching such a gate (a diagonal
        # gate's boxes); the rest the house's porch (one beside a house tower on the wall: 3 fixture keeps)
        hs = unary_union(house).buffer(0.5) if house else None
        cur = [s for s in loose if (n_ := sum(t.intersects(s.buffer(1.0)) for t in towers)) >= 2
               or (n_ == 1 and (hs is None or not s.intersects(hs)))]
        while True:
            more = [s for s in loose if not any(s is c for c in cur) and any(c.intersects(s.buffer(0.5)) for c in cur)]
            if not more:
                break
            cur += more
        house += [s for s in loose if not any(s is c for c in cur)]
        gates += cur
        hu = unary_union([lay(s) for s in house]) if house else cm._lot_rect(keep)
        lock, feather, door = hu, [], None
        ent = keep.get("entrance")
        off = (cg.keep_exterior_door((float(ent[0]), float(ent[1])), massing)
               if massing and isinstance(ent, (list, tuple)) and len(ent) == 2 else None)
        if off is not None:
            th = math.radians(float(keep.get("angle", 0.0) or 0.0))
            dr = Point(keep["x"] + off[0] * math.cos(th) - off[1] * math.sin(th),
                       keep["z"] + off[0] * math.sin(th) + off[1] * math.cos(th))
            if any(lay(g).distance(dr) < 3.0 for g in gates):
                off = None      # (G1, S1: the keep's way out is the curtain's gate: its passage is the door)
        if off is not None:
            ed = min(getattr(hu.boundary, "geoms", [hu.boundary]), key=dr.distance)
            q = ed.interpolate(ed.project(dr))
            v = np.array([dr.x - q.x, dr.y - q.y])
            if np.hypot(*v) < 0.2:          # (the door on the wall's line: out along the face's normal)
                a_, b_ = (ed.interpolate(ed.project(q) + e) for e in (-0.5, 0.5))
                v = np.array([b_.y - a_.y, a_.x - b_.x])
                if hu.contains(Point(q.x + 0.3 * v[0], q.y + 0.3 * v[1])):
                    v = -v
            v = v / (np.hypot(*v) or 1.0)
            st = LineString([(q.x, q.y), (q.x + v[0] * cg.DOOR_STAND, q.y + v[1] * cg.DOOR_STAND)]).buffer(1.2)
            lock, feather = unary_union([hu, st]), [st]
            door = (q.x + v[0] * cg.DOOR_STAND, q.y + v[1] * cg.DOOR_STAND, v[0], v[1])
        fps.append({"key": "Keep", "foot": hu, "lock": lock, "feather": feather, "door": door})
        groups = []         # (S1) the gate blocks that touch are one gatehouse (indices into gates)
        for i, g in enumerate(gates):
            hit = [q for q in groups if any(gates[j].intersects(g.buffer(0.5)) for j in q)]
            groups = [q for q in groups if not any(q is h for h in hit)] + [sum(hit, []) + [i]]
        for q in sorted(groups, key=min):
            q = [gates[j] for j in q]
            drums = [t for t in towers if any(t.intersects(g.buffer(1.0)) for g in q)]
            towers = [t for t in towers if not any(t is d for d in drums)]
            gu = lay(unary_union(q + drums))
            fps.append({"key": key("Gatehouse"), "foot": gu, "feather": [gu]})
        fps += [{"key": key("Tower"), "foot": lay(t)} for t in towers]
    for b in blds:          # (S1) a curtain built later: its gatehouse with its plinth and outer turrets
        if b.get("shape") == "gate":
            gu = unary_union(cm._template_parts({"walls": [], "towers": [], "gate": b}, float(layout.get("size") or S)))
            fps.append({"key": key("Gatehouse"), "foot": gu, "feather": [gu]})
    if gate is not None:
        F, d, z = gate
        gh = [fp for fp in fps if fp["key"].startswith("Gatehouse") and fp["foot"].distance(Point(*F)) < 12.0]
        if gh:
            min(gh, key=lambda fp: fp["foot"].distance(Point(*F)))["z"] = z
        else:
            pas = MultiPoint([tuple(p) for p in tp.gate_passage_points(F, d)]).convex_hull.buffer(0.5)
            fps.append({"key": key("Gate"), "foot": pas, "feather": [pas], "z": z})
    for b in blds:
        sp = b.get("shape")
        if b is keep or sp in ("garden", "gate"):
            continue
        foot = cm._lot_rect(b)
        if sp == "wall":
            nat.append(foot)
        elif sp == "rect":
            t = math.radians(float(b.get("angle", 0.0) or 0.0))
            u, hl = (math.sin(t), -math.cos(t)), float(b["l"]) / 2.0
            st = LineString([(b["x"] + u[0] * hl, b["z"] + u[1] * hl),
                             (b["x"] + u[0] * (hl + cg.DOOR_STAND), b["z"] + u[1] * (hl + cg.DOOR_STAND))]).buffer(1.0)
            fps.append({"key": key(b.get("name") or "Lot"), "foot": foot, "lock": unary_union([foot, st]),
                        "feather": [st], "door": (b["x"] + u[0] * (hl + cg.DOOR_STAND),
                                                  b["z"] + u[1] * (hl + cg.DOOR_STAND), u[0], u[1])})
        else:
            fps.append({"key": key(b.get("name") or sp or "Lot"), "foot": foot})
    if not nat:
        return fps, None
    X, Z = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
    return fps, shapely.contains_xy(unary_union(nat), X, Z)


def natural_ground(fort_id, setting, plan, S, joint=None, town_hf=None):
    """(PLAN_T T3, AT2) The castle's NATURAL ground in metres on its S x S grounds grid (x east = column,
    z south = row), before any bench: a castle joined to its seat town the TOWN's ground (`town_hf`,
    metres) cropped round it in the joint's frame, moved by the site's shift, so castle and town agree;
    one standing apart its own site's ground. -> (hf, source, z_m) or None.
    (CT-2, S4) A plan read on a ground packet (site["ground"]) gets the PACKET's natural ground through its frame for
    EVERY caller, joint or none, town_hf or none: its lots, paths, fit and scene stand on the very ground it was read on."""
    st = (plan or {}).get("site") or {}
    sh = st.get("shift") or [0.0, 0.0]
    pk = load_packet(fort_id) if st.get("ground") else None
    if (st.get("ground") or {}).get("estate") and (pk is None or not pk.get("estate")
                                                    or [round(float(v), 1) for v in pk["k"]]
                                                    != [round(float(v), 1) for v in st["ground"]["k"]]):
        # (PLAN_ESTATES E1) an estate castle's packet (none kept, or one cut round another house's seat) is cut again
        # from its estate round the plan's own seat (one plan, one seed: the same ground)
        from db import estate as es
        pk = es.packet(str(fort_id), setting, at=st["ground"]["k"]) if es.marked(setting) else None
    if st.get("ground") and pk is None:
        print(f"[castle_site] {fort_id}: the plan's ground packet is missing; its ground read as before")
    if pk is not None:
        g = st["ground"]
        hf = packet_hf(pk, S, g["k"], float(g.get("turn_deg") or 0.0), sh)
        zj = joint.get("z_m") if isinstance(joint, dict) else None
        src, z_m = "town", float(zj) if zj is not None else float(np.median(hf))
    elif isinstance(joint, dict) and joint.get("centre") and town_hf is not None and joint.get("z_m") is not None:
        jx, jz = (float(v) for v in joint["centre"])
        X, Z = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
        hf = ndimage.map_coordinates(np.asarray(town_hf, dtype=np.float32),
                                     [Z + jz - S / 2.0 - sh[1], X + jx - S / 2.0 - sh[0]],
                                     order=1, mode="nearest").astype(np.float32)
        src, z_m = "town", float(joint["z_m"])
    elif st.get("window"):
        # (site-window) the window's own ground round the seat, moved by the shift: no seam, nothing past a read square
        hf = window_ground(fort_id, setting, S, st["window"]["origin"], sh)
        src, z_m = "site", float(np.median(hf))
    else:
        got = site(fort_id, setting, S, window=False)     # (a plan read on its own square keeps it)
        if got is None:
            return None
        hf = got["hf"]
        if max(abs(float(v)) for v in sh) > 3.0:
            # (P4c look fix L3) a castle walked onto its brink: the scene is the reading's ground moved
            # by the site's shift (scene = reading + shift); past the read square the edge's ground runs
            # on, smoothed (no streaks of the edge's noise)
            X, Z = np.meshgrid(np.arange(hf.shape[1], dtype=float), np.arange(hf.shape[0], dtype=float))
            hf = ndimage.map_coordinates(hf, [Z - sh[1], X - sh[0]], order=1, mode="nearest").astype(np.float32)
            past = np.maximum.reduce([np.zeros_like(X), sh[0] - X, X - sh[0] - (hf.shape[1] - 1),
                                      sh[1] - Z, Z - sh[1] - (hf.shape[0] - 1)])
            w = np.clip(past / 12.0, 0.0, 1.0)
            hf = (hf * (1.0 - w) + ndimage.gaussian_filter(hf, 8.0) * w).astype(np.float32)
        src, z_m = "site", float(np.median(hf))
    return hf, src, z_m


PATH_GRADE = 0.14           # (T3c) a laid path is eased to this, under castle_paths_probe's cart grade 0.15
PATH_EASE_STEP_M = 3.0      # (AM3) its grade read every 3 m, as the probe reads it
PATH_FEATHER_M = 1.5        # (AM3) a cut feathered this far sideways past the path's own width
PATH_CUT_MAX_M = 1.5        # a shallow cut: where only a deeper one would ease it, the ground forbids it
PATH_HALF_W = {"kings_road": 2.7, "track": 1.0}
PATH_XFEATHER_M = 3.0       # (CT-G) a graded way's cut and fill banks run out over this (and PATH_BANK)
PATH_CURVE_M = 4.0          # (paths-landscape) a graded way's vertical curves: its design profile smoothed over this
PATH_BANK = 1.5             # (paths-landscape) a bank runs out this much farther per metre of its cut or fill
PATH_PIN_M = 1.5            # (paths-landscape) a graded way meets a bench or an earlier way this near it at its level


def ease_paths(hf, roads, held, step=PATH_EASE_STEP_M, grade=PATH_GRADE, across=False):
    """(PLAN_T R5, AM3) Where a laid path is steeper than a cart could climb (read every `step` m), a
    shallow easing cut along its own width, feathered PATH_FEATHER_M sideways, never inside a bench
    (`held` cells): its profile lowered to its cut-only envelope held to `grade`, no deeper than
    PATH_CUT_MAX_M (a climb only a deeper cut would ease the ground forbids). Never a fill. -> ground.
    (CT-G, paths-landscape; `across`: a rule-2 castle) its ways are GRADED as built roads instead (`_grade_paths`)."""
    if across:
        return _grade_paths(hf, roads, held, grade)
    n = hf.shape[0]
    out = hf.astype(np.float64).copy()
    dh = ndimage.distance_transform_edt(~held) if held is not None and held.any() else None
    for r in roads or []:
        a, b = np.array([r["x1"], r["z1"]], float), np.array([r["x2"], r["z2"]], float)
        L = float(np.hypot(*(b - a)))
        if L < 1.0:
            continue
        s_ = np.linspace(0.0, L, max(1, int(L / step)) * 6 + 1)
        P = a + (b - a) * (s_ / L)[:, None]
        z0 = ndimage.map_coordinates(out, [P[:, 1], P[:, 0]], order=1, mode="nearest")
        hw = PATH_HALF_W.get(r.get("type"), 1.0)
        u = (b - a) / L
        if not (np.abs(np.diff(z0[::6])) > (grade + 0.005) * np.diff(s_[::6])).any():
            continue
        e = np.maximum(np.min(z0[None, :] + grade * np.abs(s_[:, None] - s_[None, :]), axis=1), z0 - PATH_CUT_MAX_M)
        fe = PATH_FEATHER_M
        lo = np.floor(np.minimum(a, b) - hw - fe - 1.0).astype(int).clip(0, n - 1)
        hi = np.ceil(np.maximum(a, b) + hw + fe + 1.0).astype(int).clip(0, n - 1)
        J, I = np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1))
        t = np.clip((J - a[0]) * u[0] + (I - a[1]) * u[1], 0.0, L)
        w = np.clip(1.0 - (np.hypot(J - (a[0] + u[0] * t), I - (a[1] + u[1] * t)) - hw) / fe, 0.0, 1.0)
        cut = np.interp(t, s_, z0 - e) * w
        if dh is not None:      # (none inside a bench, and run out over its apron: no step at a door's stand)
            cut *= np.clip(dh[I, J] / BENCH_APRON_M, 0.0, 1.0)
        out[I, J] = np.maximum(out[I, J] - cut, hf[I, J] - PATH_CUT_MAX_M)     # (runs that meet: one shallow cut)
    return out.astype(np.float32)


def _path_chains(roads):
    """(paths-landscape) The laid ways as runs between their forks and ends (a change of type is a fork), the king's
    road's first, longest first: [(points, half-width per piece)]. A forecourt's side strips (`apron`) are no runs of
    their own: the bed of the road they flank (its `bed`, a half-width) is the forecourt's."""
    segs = [r for r in roads or [] if not r.get("apron") and math.hypot(r["x2"] - r["x1"], r["z2"] - r["z1"]) > 0.05]
    ends = [((round(r["x1"], 1), round(r["z1"], 1)), (round(r["x2"], 1), round(r["z2"], 1))) for r in segs]
    at = {}
    for i, e in enumerate(ends):
        for k in e:
            at.setdefault(k, []).append(i)
    stop = {k for k, v in at.items() if len(v) != 2 or segs[v[0]]["type"] != segs[v[1]]["type"]}
    used, out = set(), []

    def walk(k, i):
        r = segs[i]
        pts, hws, typ = [(r["x1"], r["z1"]) if ends[i][0] == k else (r["x2"], r["z2"])], [], r["type"]
        while True:
            used.add(i)
            r, fw = segs[i], ends[i][0] == k
            pts.append((r["x2"], r["z2"]) if fw else (r["x1"], r["z1"]))
            hws.append(float(r.get("bed") or PATH_HALF_W.get(r["type"], 1.0)))
            k = ends[i][1] if fw else ends[i][0]
            nx = [j for j in at[k] if j not in used]
            if k in stop or not nx:
                return typ, pts, hws
            i = nx[0]
    for k in sorted(stop):
        for i in at[k]:
            if i not in used:
                out.append(walk(k, i))
    for i in range(len(segs)):      # (a closed loop with no fork)
        if i not in used:
            out.append(walk(ends[i][0], i))
    out.sort(key=lambda t: (t[0] != "kings_road", -sum(math.dist(p, q) for p, q in zip(t[1], t[1][1:]))))
    return [(p, h) for _t, p, h in out]


def _grade_paths(hf, roads, held, grade=PATH_GRADE):
    """(paths-landscape; the user 11-17: "They would have landscaped for paths I bet", "This path goes over some
    seriously steep terrain") A rule-2 castle's ways GRADED into the ground as built roads. Each run (`_path_chains`)
    gets one design profile: its ground smoothed over PATH_CURVE_M, held to `grade` as the mean of its cut-only and
    fill-only envelopes (cut and fill balanced), smoothed again (vertical curves, no saw-tooth), met exactly wherever it
    crosses a bench (`held`: a door's stand, a gate) or a run graded before it, and never more than REVET_MAX_M off the
    ground (past that the router bent the way: castle_grounds._site_roads). Its bed is benched level across at that
    profile over its half-width (a forecourt: its `bed`); its banks run back to the ground over PATH_XFEATHER_M and
    PATH_BANK per metre of cut or fill; a bench is never touched. -> ground."""
    from scipy.spatial import cKDTree

    from db.castle_spot import REVET_MAX_M
    n = hf.shape[0]
    ref = hf.astype(np.float64)
    out = ref.copy()
    held = np.zeros(hf.shape, dtype=bool) if held is None else held
    laid = np.zeros(hf.shape, dtype=bool)
    chains = _path_chains(roads)
    while chains:
        # (a run that meets a bench or a graded run first, so each is laid from the levels it must meet: a door's
        # forecourt from the door's stand out, the road on from the forecourt; a run within PIN_M of either meets it)
        dh, ix = (ndimage.distance_transform_edt(~(held | laid), return_indices=True) if (held | laid).any()
                  else (np.full(hf.shape, np.inf), np.zeros((2,) + hf.shape, dtype=int)))
        cl = lambda q: (min(n - 1, max(0, int(round(q[1])))), min(n - 1, max(0, int(round(q[0])))))  # noqa: E731
        pts, hws = chains.pop(min(range(len(chains)), key=lambda i: (min(dh[cl(chains[i][0][0])], dh[cl(chains[i][0][-1])]) > PATH_PIN_M, i)))
        P = np.asarray(pts, dtype=float)
        s_ = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        L = float(s_[-1])
        if L < 1.0:
            continue
        ss = np.linspace(0.0, L, int(L / 0.5) + 2)
        ds = float(ss[1] - ss[0])
        Q = np.stack([np.interp(ss, s_, P[:, 0]), np.interp(ss, s_, P[:, 1])], axis=1)
        hw = np.asarray(hws)[np.clip(np.searchsorted(s_, ss, side="right") - 1, 0, len(hws) - 1)]
        z0 = ndimage.map_coordinates(out, [Q[:, 1], Q[:, 0]], order=1, mode="nearest")
        zr = ndimage.map_coordinates(ref, [Q[:, 1], Q[:, 0]], order=1, mode="nearest")
        ci = np.clip(np.rint(Q).astype(int), 0, n - 1)
        pin = dh[ci[:, 1], ci[:, 0]] <= PATH_PIN_M
        z0 = np.where(pin, out[ix[0][ci[:, 1], ci[:, 0]], ix[1][ci[:, 1], ci[:, 0]]], z0)     # (the level it meets)
        G = grade * np.abs(ss[:, None] - ss[None, :])
        zs = ndimage.gaussian_filter1d(z0, PATH_CURVE_M / ds, mode="nearest")
        d = ndimage.gaussian_filter1d(0.5 * ((zs[None, :] + G).min(axis=1) + (zs[None, :] - G).max(axis=1)),
                                      PATH_CURVE_M / ds, mode="nearest")
        if pin.any():       # (met exactly at a bench or an earlier run: the closest profile to the design that does)
            lo, hi = (z0[pin][None, :] - G[:, pin]).max(axis=1), (z0[pin][None, :] + G[:, pin]).min(axis=1)
            d = np.where(lo <= hi, np.clip(d, lo, hi), 0.5 * (lo + hi))
        d = np.clip(d, zr - REVET_MAX_M, zr + REVET_MAX_M)
        R = float(hw.max()) + PATH_XFEATHER_M + PATH_BANK * REVET_MAX_M + 1.0
        lo_ = np.floor(Q.min(axis=0) - R).astype(int).clip(0, n - 1)
        hi_ = np.ceil(Q.max(axis=0) + R).astype(int).clip(0, n - 1)
        J, I = np.meshgrid(np.arange(lo_[0], hi_[0] + 1), np.arange(lo_[1], hi_[1] + 1))
        dist, k = cKDTree(Q).query(np.stack([J.ravel(), I.ravel()], axis=1).astype(float))
        dist, k = dist.reshape(J.shape), k.reshape(J.shape)
        zt, cur = d[k], out[I, J]
        w = np.clip(1.0 - (dist - hw[k]) / (PATH_XFEATHER_M + PATH_BANK * np.abs(zt - cur)), 0.0, 1.0)
        w = w * w * (3.0 - 2.0 * w)         # (the bank's crest and toe rounded)
        w[held[I, J] | laid[I, J]] = 0.0
        out[I, J] = np.clip(cur + (zt - cur) * w, ref[I, J] - REVET_MAX_M, ref[I, J] + REVET_MAX_M)
        laid[I, J] |= dist <= hw[k]
    return out.astype(np.float32)


def town_gate(joint, plan, S, town_hf):
    """(castle-ditch G1) A joined castle's town gate in its grounds' frame: (F the gate face, d the way out to
    the town, z the GATE LEVEL) - z the joint's gate_z_m (town_plan's reading of its natural ground under the
    gate passage), else read the same way (gate_passage_points) off the town's ground the castle is given
    (`town_hf`, the joint's frame: an old world's joint). None without the joint's facing."""
    if not isinstance(joint, dict) or joint.get("facing_deg") is None or not joint.get("grounds_m"):
        return None
    th, half = math.radians(float(joint["facing_deg"])), float(joint["grounds_m"]) / 2.0
    d = np.array([math.sin(th), -math.cos(th)])
    sh = ((plan or {}).get("site") or {}).get("shift") or [0.0, 0.0]
    gz = joint.get("gate_z_m")
    # (review B5) a fitted joint names its gate mouth: the real gatehouse, which a crowned or fitted castle's
    # grounds_m/2 along the facing misses by 15-100 m (an old joint has none: as before, byte for byte)
    gm = np.array([float(v) for v in joint["gate_mouth"]]) if joint.get("gate_mouth") else None
    pk = load_packet(((plan or {}).get("site") or {}).get("fort_id")) if ((plan or {}).get("site") or {}).get("ground") else None
    if gz is None:
        P = tp.gate_passage_points(gm if gm is not None else np.array([float(v) for v in joint["centre"]]) + d * half, d)
        hsrc, o = (town_hf, (0, 0)) if town_hf is not None or pk is None else (pk["hf"], pk["origin"])   # (CT-2)
        gz = float(np.median(ndimage.map_coordinates(np.asarray(hsrc, dtype=np.float32), [P[:, 1] - o[1], P[:, 0] - o[0]],
                                                     order=1, mode="nearest")))
    g = plan["site"]["ground"] if pk is not None else {"k": joint["centre"], "turn_deg": frame_turn(joint)}
    t = float(g.get("turn_deg") or 0.0)
    if pk is not None or t:
        # (CT-2) through the frame: the packet's centre (the plan was read there), a turned joint's way turned with it
        F = gm if gm is not None else np.array([float(v) for v in joint["centre"]]) + d * half
        return (to_grounds(g["k"], t, F, (S / 2.0, S / 2.0)) + np.asarray(sh, dtype=float), _rot(d, -t), float(gz))
    if gm is not None:
        return (np.array([S / 2.0 + float(sh[0]), S / 2.0 + float(sh[1])])
                + gm - np.array([float(v) for v in joint["centre"]]), d, float(gz))
    return np.array([S / 2.0 + float(sh[0]), S / 2.0 + float(sh[1])]) + d * half, d, float(gz)


def scene_ground(fort_id, setting, plan, layout, joint=None, town_hf=None, natural=None):
    """(P4c C4; PLAN_T T2) The castle scene's ground in METRES on its grounds grid, and its terrace
    record {benches: [{key, z_m, fall_m}], source, z_m (the Keep's bench: old readers)}. The castle
    stands on its REAL ground (user 11-16: "we were building this to utilise the terrain, not
    flatten it"): only what must be level is levelled, each building on its own bench (`bench`),
    and (T3c) a laid path a cart could not climb eased by a shallow cut (`ease_paths`). The natural
    ground is `natural_ground`'s. A wet moat's grade still reads z_m (T4 sets the water's own level).
    (G1) A joined castle's gatehouse at its town's gate - else that gate's passage - stands at the town's
    gate level (`town_gate`), where the town's street ramps up to it: no step at the gate.
    `natural`: natural_ground's triple when the caller has it (fix round S5: read once). The benches are the
    Keep's SERVED massing's (S2: the blocks the client draws on them)."""
    S = int(round(float(layout["size"])))
    got = (natural if (natural is not None and np.shape(natural[0]) == (S, S))
           else natural_ground(fort_id, setting, plan, S, joint, town_hf))
    if got is None:
        return None, None
    hf, src, z_m = got
    gate = town_gate(joint, plan, S, town_hf) if src == "town" else None
    keep = next((b for b in layout.get("buildings") or [] if b.get("name") == "Keep"), None)
    massing = served_massing(plan, keep) if keep is not None else None
    # (CT-G) a rule-2 plan's ward is floored first (`ward_floor`): its benches then stand on the court, the gate
    # passage and the eased paths are its ramps. A plan without the floor rule (a cached ward) keeps its ground
    fr = bool(((plan or {}).get("site") or {}).get("floor_rule")) and keep is not None
    ward, walled = _ward(layout, plan, massing) if fr else (None, False)
    floor = None
    if ward is not None:
        hf, floor = ward_floor(hf, ward, open_edge=not walled)
    fps, nat = _footprints(layout, S, gate, massing)
    if fps:
        hf, rows = bench(hf, fps, natural=nat)
        held = np.zeros(hf.shape, dtype=bool) if nat is None else nat.copy()
        for fp in fps:
            held |= _cells(fp.get("lock") or fp["foot"], S)
        hf = ease_paths(hf, layout.get("roads"), held, across=fr)
    else:
        rows = []
    z_m = next((r["z_m"] for r in rows if r["key"] == "Keep"), z_m)
    ter = {"benches": rows, "source": src, "z_m": round(float(z_m), 2)}
    if floor is not None:
        ter["revetments"] = floor.pop("revetments")
        ter["ward_floor"] = floor
    return hf, ter


def site(fort_id, setting, grounds_size, joint=None, foot=None, window=True, at=None, ground=None):
    """The castle's site (see the module docstring). joint: the fort blob's `town_joint` (P4a). foot: (CT-1b, a
    crown_rule >= 2 fort) the solved house's bbox (w, l), the room the scorer's seat must hold (assemble passes it).
    window / at: (site-window) False reads a rule-2 lone castle on its own square; `at` its plan's window origin.
    ground: (CT-2) a rule-2 seat's ground packet (town_plan.castle_ground), or a callable giving it (site_source's)."""
    got = build(fort_id, setting, grounds_size, joint, foot, window, at, ground)
    return got[1] if got else None


def build(fort_id, setting, grounds_size, joint=None, foot=None, window=True, at=None, ground=None):
    """(the plan, the site): the plan object too, for castle_site_probe's checks (a windowed castle's: its square's view).
    (CT-2) With a ground packet and a joint, the castle is read on the TOWN's natural ground round the joint's centre
    (the spot) in the joint's frame: no hill of its own, no seat sought (the spot's), the site records `ground`."""
    if not isinstance(setting, dict) or not grounds_size:
        return None
    pk = ground() if callable(ground) else ground
    est = None
    if not (isinstance(joint, dict) and joint.get("centre")):
        # (PLAN_ESTATES E1: the lone-packet branch) an estate fort's castle is read on its estate's ground: the packet
        # given (estate True), else cut round its seat for this house (`foot`; `at` a seat already chosen, its k)
        from db import estate as es
        est = pk if isinstance(pk, dict) and pk.get("estate") else (
            es.packet(str(fort_id), setting, foot, at) if es.marked(setting, joint) else None)
    pk = pk if isinstance(pk, dict) and isinstance(joint, dict) and joint.get("centre") else est
    win = (window_seat(str(fort_id), setting, grounds_size, foot, at)
           if window and pk is None and windowed(setting, joint) else None)
    fixed = None
    if pk is not None:
        S, K, t = (int(round(float(grounds_size))), [float(v) for v in (pk["k"] if est else joint["centre"])],
                   0.0 if est else frame_turn(joint))
        P, hf = _packet_plan(pk, S, K, t), packet_hf(pk, S, K, t)
        fixed = (None, _spot_row(pk.get("spot") or {}, t))
        if est:          # (E1 review) an estate's seat keeps its reject (a fall-back centre is not floored) and its feed
            fixed[1].update(reject=pk["spot"].get("reject"), feed=pk["spot"].get("feed"))
        _PACKETS[_packet_path(fort_id)] = pk       # (natural_ground reads the packet this plan was read on)
    elif win:
        # (site-window) the grounds square cut from the window round its seat: the reading is the square's, as before
        PW, o, kc, row = win
        S = int(round(float(grounds_size)))
        P, hf = _view(PW, o, S), window_ground(str(fort_id), setting, S, o)
        if row is not None:
            mv = np.array(o)
            fixed = (None if kc is None else (kc[0] - mv, kc[1]), dict(row, k=[_r1(row["k"][0] - o[0]), _r1(row["k"][1] - o[1])]))
    else:
        P = _plan(str(fort_id), setting, grounds_size)
        hf = (P.heightfield() * tp.HEIGHT_SCALE).astype(np.float32)
    jt = _local_joint(joint, P.C)
    seat = (dict(foot=foot, tier=int(setting.get("tier") or 1), fort_id=str(fort_id))
            if int(setting.get("crown_rule") or 0) >= 2 or pk is not None else None)
    out = {"v": SITE_VERSION, "fort_id": str(fort_id), "grounds_size": int(P.size),
           "hf": hf, "reading": _reading(P, jt, bool(setting.get("crown_rule")),
                                         float(setting.get("crown_reach", CROWN_REACH)), seat, fixed), "joint": jt, "landform": P.landform,
           "setting": setting,     # (T3, AT2: castle_grounds' lots and paths read the natural ground from it)
           "notes": list(P.notes)}
    if seat is not None:
        out["floor_rule"] = 1       # (CT-G, PLAN_CT D6: the ward is floored, scene_ground; none on an older plan)
    if win:
        out["window"] = {"m": int(PW.size), "origin": [float(o[0]), float(o[1])],
                         "ratio": (row or {}).get("window_ratio")}
    if pk is not None:
        out["ground"] = {"v": 1, "town_id": pk.get("town_id"), "k": K, "turn_deg": t}
        if est:          # (+ the packet's extent on the estate: assemble bounds the scene window's shift by it)
            x0, z0 = pk["origin"]
            out["ground"].update(estate=True, box=[x0, z0, x0 + pk["hf"].shape[1] - 1, z0 + pk["hf"].shape[0] - 1])
    return P, out
