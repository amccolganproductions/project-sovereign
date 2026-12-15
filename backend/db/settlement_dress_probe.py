"""SETTLEMENT DRESS / CASTLE SURROUND probe (PLAN_WILD W2s, 2026-11-17; db/settlement_dress.py).

  S  synthetic square: the surround keeps every served sample EXACTLY inside the square, is finite, has no step
     at the square's edge (the first sample outside is within a cell's slope of the last inside), and runs on
     to the far plane at the surround's rim; deterministic twice
  P  a castle's payload carries `dress` (biome, cover = wild_map's COVER row, silhouettes, far) and its
     `surround` frame; the route's file is side*side float32, its square inside is the served heightmap
  H  the cached plan, layout and grounds heightmap are byte-identical before and after the payload and the
     surround request (and a second request); the surround file is the same twice
  R  (PLAN_CT2 R1) a river across the square: run to both rims, a level per vertex, the square untouched, a channel
     past it, deterministic and the same from the cached record
  K  (PLAN_CT2 R4) the king's road routed past the square: from its edge end to the rim, bending, never back in;
     (R7) the fields' shrubs dotted (bushes, clumps, brambles, field trees), a few short fragments by the road at most
  W  (PLAN_CT2 R2) the woods beyond: stands off the square, the king's road and the river; the setting's woods thicken
     them; deterministic; none for a town castle
  Q  no query beyond a single-node read in the route: the node's type and blob (read from source)

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe settlement_dress_probe
"""
import hashlib
import inspect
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


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import numpy as np  # noqa: E402
import main  # noqa: E402  - boots the world copy
import world_api  # noqa: E402
from db import settlement_dress as sd  # noqa: E402
from db import wild_map  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import castle_plan  # noqa: E402
from db import probe_harness as ph  # noqa: E402

conn = main.conn
world_api._conn = conn

# --- S: synthetic ---------------------------------------------------------------------------------------
S = 200
I, J = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
hf = (20.0 + 0.05 * I - 0.03 * J + 3.0 * np.sin(I / 17.0) * np.cos(J / 23.0)).astype(np.float32)
sur = sd.surround(hf)
ox, n = sd.surround_frame(S)
check("S1 surround is n x n finite float32", sur.shape == (n, n) and sur.dtype == np.float32 and np.isfinite(sur).all())
ii = ((np.arange(S) - ox) / sd.SURROUND_CELL)
keep = np.where((ii >= 0) & (ii < n) & (ii == np.round(ii)))[0]
sub = sur[np.ix_(ii[keep].astype(int), ii[keep].astype(int))]
check("S2 inside the square every served sample is kept exactly",
      len(keep) > 90 and np.array_equal(sub, hf[np.ix_(keep, keep)]))
row = sur[n // 2]
edge_i = int(round((S - 1 - ox) / sd.SURROUND_CELL))
step = abs(float(row[edge_i + 1]) - float(row[edge_i]))
check("S3 no seam at the square's edge", step < 0.5, f"step {step:.3f} m")
y0, gx, gz = sd.far_plane(hf)
rim = sur[n // 2, -1]
x_rim = ox + sd.SURROUND_CELL * (n - 1)
check("S4 the rim lies on the far plane", abs(float(rim) - (y0 + gx * x_rim + gz * (ox + n // 2 * sd.SURROUND_CELL))) < 1e-3)
check("S5 deterministic twice", np.array_equal(sur, sd.surround(hf)))

# --- R: (PLAN_CT2 R1) a river across the synthetic square, carved into the surround past it ---------------------
rv = {"line": [[x, 60.0 + 0.15 * x] for x in range(-20, 230, 5)],
      "width": 12.0, "levels": [17.0 - 0.01 * x for x in range(-20, 230, 5)], "flow": [1.0, 0.0]}
car, run, lev = sd.carve_river(sur, S, rv)
check("R1 the run reaches both rims, a level per vertex",
      len(run) == len(lev) and run[:, 0].min() < ox + 8 and run[:, 0].max() > ox + sd.SURROUND_SIDE - 8)
check("R2 the square inside is untouched", np.array_equal(car[np.ix_(ii[keep].astype(int), ii[keep].astype(int))], sub))
out_ = (run[:, 0] < -20) | (run[:, 0] > S + 20)
g_ = car[np.clip(((run[out_, 1] - ox) / 2).round().astype(int), 0, n - 1), np.clip(((run[out_, 0] - ox) / 2).round().astype(int), 0, n - 1)]
check("R3 past the square the water stands in a channel (its bed under the level)", float((lev[out_] - g_).min()) > 1.0,
      f"min depth {float((lev[out_] - g_).min()):.2f} m")
check("R4 the land is raised (to a bank's lip only) by under 3 m", float((car - sur).max()) < 3.0)
check("R5 deterministic, and the cached record carves the same", np.array_equal(
    car, sd.carve_river(sur, S, {"line": run.tolist(), "levels": lev.tolist(), "width": 12.0}, run=False)[0]))

# --- W: (PLAN_CT2 R2) the woods beyond the square: off it, off the king's road (run on past it) and the river -----
kr = [{"x1": 100.0, "z1": 120.0, "x2": 100.0, "z2": float(S), "type": "kings_road"}]
rv_run = {"line": run.tolist(), "width": 12.0}
st0 = {"woods": {"density": 0.0, "by_octant": [0.0] * 8}}
st1 = {"woods": {"density": 0.8, "by_octant": [0.9] * 8}}
ws = sd.castle_stands("loc_probe", st0, S, kr, rv_run, "Plains")
ws1 = sd.castle_stands("loc_probe", st1, S, kr, rv_run, "Plains")


def _clear(s):
    sq = max(-s["x"], -s["z"], s["x"] - S, s["z"] - S) - s["r"]
    road = abs(s["x"] - 100.0) - s["r"] if s["z"] > 120.0 else 1e9
    riv = sd._seg_dist(s["x"], s["z"], [(*rv_run["line"][i], *rv_run["line"][i + 1]) for i in range(len(run) - 1)]) - s["r"]
    return sq, road, riv


cl = [_clear(s) for s in ws + ws1]
cov = [sum(s["r"] ** 2 * s["density"] for s in w_) for w_ in (ws, ws1)]
check("W1 an unwooded lordship still has copses and woods; the setting's woods thicken them (stands' r^2 x density)",
      10 <= len(wd := [s for s in ws if s["r"] > 4]) <= sd.WOOD_MAX and len([s for s in ws1 if s["r"] > 4]) <= sd.WOOD_MAX
      and cov[1] > 1.2 * cov[0], f"{len(ws)} -> {len(ws1)}, {cov}")
# --- K + W4: (PLAN_CT2 R4) the king's road ROUTED past the square; the fields' hedges as bending lines -------------
_cr = lambda a, B: a[0] * B[:, 1] - a[1] * B[:, 0]  # noqa: E731  (a 2-d cross: numpy 2 wants 3-d)
runs = sd.kings_run("loc_probe", S, kr, car, rv_run)
pts_k = np.array(runs[0]["pts"]) if runs else np.zeros((0, 2))
chord = (pts_k[-1] - pts_k[0]) if len(pts_k) else np.zeros(2)
dev = (np.abs(_cr(chord, pts_k - pts_k[0])) / (np.hypot(*chord) or 1.0)).max() if len(pts_k) else 0.0
check("K1 the king's road's end on the edge is routed from that end to within 8 m of the surround's rim",
      len(runs) == 1 and runs[0]["from"] == [100.0, float(S)] and runs[0]["pts"][0] == [100.0, float(S)]
      and min(pts_k[-1][0] - ox, pts_k[-1][1] - ox, x_rim - pts_k[-1][0], x_rim - pts_k[-1][1]) < 8.0
      and pts_k[-1][1] > S, str(runs)[:200])
check("K2 not ruled straight (it bends off its chord), never back into the square, deterministic",
      dev > 3.0 and all(max(-x, -z, x - S, z - S) > -0.01 for x, z in pts_k)
      and runs == sd.kings_run("loc_probe", S, kr, car, rv_run), f"dev {dev:.1f} m")
hl = []
wsh = sd.castle_stands("loc_probe", st0, S, kr, rv_run, "Plains", None, runs, hl)
rsegs_k = [(*a, *b) for a, b in zip(runs[0]["pts"][:-1], runs[0]["pts"][1:])] if runs else []
hv = [(x, z, w) for h in hl for (x, z), w in zip(h["pts"], h["w"])]
# (R7, the user 11-18: "The lines of shrubs still seem a little odd. Maybe just dot them around." R4's W4 asserted
# bending hedge LINES and "no dotted thorn"; the shrubs are now dotted, a few short fragments by the road at most)
dots = [h for h in hl if len(h["pts"]) == 1]
frs = [float(np.hypot(*np.diff(np.array(h["pts"]), axis=0).T).sum()) for h in hl if len(h["pts"]) > 1]
check("W4 the fields' shrubs DOTTED: lone bushes, clumps of 3-8 and bramble patches, at most HEDGE_FRAGS short fragments "
      "(<= 32 m), lone field trees (oak, lime, birch), no bush stand",
      len(dots) >= 25 and any(h["n"] == 1 for h in dots) and any(3 <= h["n"] <= 8 and h["k"] == "bush" for h in dots)
      and any(h["k"] == "bramble" for h in dots) and len(frs) <= sd.HEDGE_FRAGS and max(frs, default=0.0) <= 32.0
      and sum(s["r"] == 3.5 and s["species"] in ("oak", "lime", "birch") for s in wsh) >= 5
      and not any(s["species"] == "bush" for s in wsh),
      f"{len(dots)} dots ({sum(h['n'] for h in dots)} bushes), fragments {[round(f) for f in frs]} m, "
      f"{sum(s['r'] == 3.5 for s in wsh)} field trees")
cl_h = [(max(-x, -z, x - S, z - S), sd._seg_dist(x, z, rsegs_k), sd._seg_dist(x, z, [(*rv_run["line"][i], *rv_run["line"][i + 1]) for i in range(len(run) - 1)]))
        for x, z, _w in hv] + [(max(-s["x"], -s["z"], s["x"] - S, s["z"] - S) - s["r"], sd._seg_dist(s["x"], s["z"], rsegs_k) - s["r"], 1e9) for s in wsh]
check("W5 every hedge vertex and stand keeps 20 m off the square, 5.7 m off the ROUTED road, 12 m off the river",
      all(a >= 19.9 and b >= 5.6 and c >= 11.9 for a, b, c in cl_h), str(min(cl_h, default=None)))
check("W2 every stand keeps 20 m off the square, 5.7 m off the king's road (past the square too), 12 m off the river",
      all(a >= 19.9 and b >= 5.6 and c >= 11.9 for a, b, c in cl), str(min(cl, default=None)))
check("W3 deterministic; species from wild_map's table; a town castle has none",
      ws == sd.castle_stands("loc_probe", st0, S, kr, rv_run, "Plains") and ws != sd.castle_stands("loc_other", st0, S, kr, rv_run, "Plains")
      and {s["species"] for s in ws} <= {n for n, _w in wild_map.SPECIES["Plains"]}
      and sd.castle_stands("loc_probe", st0, S, kr, rv_run, "Plains", {"centre": [1.0, 1.0]}) == [])

# --- T: (PLAN_CT2 T5b) a town's lordship on its own 800 m map: outside the built area, off its ways and river -----
TS = 800.0
tl = {"size": TS, "buildings": [{"x": 400.0 + 9 * (i % 9) - 36, "z": 400.0 + 9 * (i // 9) - 36, "w": 6.0, "l": 8.0} for i in range(81)],
      "plots": [{"poly": [[350.0, 350.0], [450.0, 350.0], [450.0, 450.0], [350.0, 450.0]], "state": "built"}],
      "greens": [], "roads": [{"x1": 0.0, "z1": 400.0, "x2": 800.0, "z2": 400.0, "type": "kings_road", "width": 5.4},
                              {"x1": 400.0, "z1": 400.0, "x2": 400.0, "z2": 800.0, "type": "track", "width": 3.0}],
      "water": {"river": {"line": [[0.0, 600.0], [800.0, 640.0]], "width": 20.0}, "streams": [], "coast": None}}
th = []
ts0 = sd.town_stands("loc_town", st0, tl, "Plains", None, th)
ts1 = sd.town_stands("loc_town", st1, tl, "Hills")
woods_t = [s for s in ts0 if s["r"] > 4]


def _tclear(s):
    built = math.hypot(max(0.0, abs(s["x"] - 400.0) - 50.0), max(0.0, abs(s["z"] - 400.0) - 50.0))   # (R4: Euclidean off the box, as d_built measures)
    road = min(abs(s["z"] - 400.0), abs(s["x"] - 400.0) if s["z"] > 400.0 else 1e9)
    riv = sd._seg_dist(s["x"], s["z"], [(0.0, 600.0, 800.0, 640.0)]) - 10.0
    return built, road, riv


tc = [_tclear(s) for s in ts0 + ts1]
check("T1 a town has copses, woods and hedges outside its built area, its woods to a budget of trees",
      len(woods_t) >= 10 and len(th) >= 5 and sum(s["r"] == 3.5 for s in ts0) >= 10
      # (R7: a wooded setting's budget grows with its woods' density, so its woods reach the map's rim)
      and all(sum(sd._trees_in(s) for s in w_ if s["r"] > 4) <= sd.TOWN_TREES * (1.0 + 0.5 * st_["woods"]["density"])
              for w_, st_ in ((ts0, st0), (ts1, st1))), f"{len(woods_t)} woods, {len(ts0)}")
_ts1n = sd.town_stands("loc_town", {"woods": {"density": 0.0, "by_octant": [0.9] * 8}}, tl, "Hills")
_rim = [sum(sd._trees_in(s) for s in w_ if s["r"] > 4 and min(s["x"], s["z"], TS - s["x"], TS - s["z"]) < 60.0) for w_ in (_ts1n, ts1)]
check("T4 (R7) a wooded setting's woods run on to its map's rim: the rim's (60 m) trees past the same octants' with no "
      "woods density", _rim[1] > 1.15 * _rim[0] > 0, str([round(r_) for r_ in _rim]))
check("T2 every stand's centre is past the open ground (25 m off the plots), off the ways and 6 m past the river's bank",
      all(a >= sd.TOWN_OPEN_M - sd.TOWN_CELL and b >= 4.0 and c >= 6.0 - sd.TOWN_CELL for a, b, c in tc), str(min(tc, default=None)))
check("T3 deterministic, seeded by the place, inside the map",
      ts0 == sd.town_stands("loc_town", st0, tl, "Plains") and ts0 != sd.town_stands("loc_town2", st0, tl, "Plains")
      and all(0.0 <= s["x"] <= TS and 0.0 <= s["z"] <= TS for s in ts0 + ts1))

# --- P / H: a real castle on the world copy ---------------------------------------------------------------
forts = [r[0] for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
fort, payload = None, None
for fid in forts[:6]:
    p = world_api.world_settlement(fid)
    if (p.get("layout") or {}).get("kind") == "castle_grounds":
        fort = fid
        if not p.get("terrain"):
            # this testbed's castles carry no site ground: lay a synthetic one on the COPY (its own file)
            gs = 260
            gi, gj = np.meshgrid(np.arange(gs, dtype=float), np.arange(gs, dtype=float))
            (12.0 + 0.04 * gi + 0.02 * gj + 2.0 * np.sin(gi / 19.0)).astype(np.float32).tofile(
                os.path.join(god.ASSETS_TIER3_DIR, fid + "_heightmap.bin"))
        break
check("P0 a castle with a grounds heightmap exists on the copy", fort is not None, f"{len(forts)} forts")
if fort:
    t3 = god.ASSETS_TIER3_DIR
    files = {k: os.path.join(t3, fort + suf) for k, suf in
             (("layout", "_layout.json"), ("plan", "_plan.json"), ("ground", "_heightmap.bin"))}

    def digest():
        return {k: (hashlib.sha1(open(p, "rb").read()).hexdigest() if os.path.exists(p) else None)
                for k, p in files.items()}

    before = digest()
    check("H0 the plan, layout and ground are cached", all(before.values()), str(before))
    p1 = world_api.world_settlement(fort)
    d = p1.get("dress") or {}
    check("P1 dress carries biome, COVER row, silhouettes and far",
          d.get("cover") == wild_map.COVER.get(d.get("biome")) and isinstance(d.get("silhouettes"), list)
          and len(d.get("far", {}).get("grad", [])) == 2, str(d)[:200])
    check("P5 (R2) the castle's dress carries its stands (a list; none for a town castle)", isinstance(d.get("stands"), list),
          str(type(d.get("stands"))))
    check("P7 (R4) the castle's dress carries its routed king's road and its hedges (lists)",
          isinstance(d.get("kings_run"), list) and isinstance(d.get("hedges"), list), str({k: type(d.get(k)) for k in ("kings_run", "hedges")}))
    sv = d.get("surround") or {}
    check("P2 surround frame", sv.get("side") == n_ if (n_ := sd.surround_frame(p1["terrain"]["side"])[1]) else False)
    resp = world_api.world_terrain_tier3(fort, "surround")
    raw = np.fromfile(resp.path, dtype=np.float32)
    side = sv.get("side", 0)
    check("P3 the route's file is side x side float32", raw.size == side * side and np.isfinite(raw).all())
    g = np.fromfile(files["ground"], dtype=np.float32)
    Sg = p1["terrain"]["side"]
    g = g.reshape(Sg, Sg)
    sx = sd.surround_frame(Sg)[0]
    k = [i for i in range(Sg) if 0 <= (i - sx) / 2.0 < side and (i - sx) % 2 == 0]
    sq = raw.reshape(side, side)
    ks = [(i - sx) // 2 for i in k]
    check("P4 the square inside the served file is the served ground", np.array_equal(sq[np.ix_(ks, ks)], g[np.ix_(k, k)]))
    h1 = hashlib.sha1(raw.tobytes()).hexdigest()
    resp2 = world_api.world_terrain_tier3(fort, "surround")
    check("H1 the surround is the same twice", hashlib.sha1(np.fromfile(resp2.path, dtype=np.float32).tobytes()).hexdigest() == h1)
    check("H2 the cached plan, layout and grounds heightmap are byte-identical", digest() == before, f"{before} -> {digest()}")
    check("H3 the plan file is the plan the castle code reads", os.path.exists(castle_plan._plan_path(fort)) == bool(before["plan"]))

vil = ph.rows(conn, "MATCH (v:LocationNode) WHERE v.type = 'Village' RETURN v.id ORDER BY v.id LIMIT 1")
if vil:
    pv = world_api.world_settlement(vil[0][0])
    dv = pv.get("dress") or {}
    check("P6 (T5b) a village's dress carries its lordship's stands", not pv.get("terrain") or len(dv.get("stands") or []) > 10,
          f"{len(dv.get('stands') or [])} stands, terrain {bool(pv.get('terrain'))}")

src = inspect.getsource(world_api.world_terrain_tier3)
check("Q1 the surround route reads one node and writes no node",
      src.count("MATCH") == 1 and "SET " not in src and "CREATE" not in src)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
