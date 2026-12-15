"""CASTLE SPOT probe (PLAN_CT CT-1p, D1/D11): castle_spot's scorer on the 64 fit seats lifted to rule 2 in memory.

Each seat is planned (town_layout.plan_v2) with setting.castle fit_rule 2; the plan's _castle_spot is wrapped to keep the
_Plan, its timing and the candidate table. Checks: every seat gets a spot; a non-town spot is DEFENSIBLE by this probe's
own ray count and its `fits` re-check on a fresh ground view, its door within 60 deg of the approach; flat dry seats
fall to by_town (inside / on_wall, never apart); no spot across the main water or more than OVERLOOK_M below the town;
the pick has the top score among the qualifying rows; a stamped spot is reproduced; the search is under ~1 s; and
without the marker the 64 seats plan byte-identically to the plan before CT-1 (a hash taken on 12e44ea1).
Pure python (no kuzu world, no LLM):  backend\\.venv\\Scripts\\python.exe backend\\db\\castle_spot_probe.py
"""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_WORLD_DIR", tempfile.mkdtemp(prefix="castle_spot_probe_"))

import numpy as np  # noqa: E402
from shapely.geometry import LineString  # noqa: E402

from db import castle_fixtures as cfx  # noqa: E402
from db import castle_spot as csp  # noqa: E402
from db import fit_probe_kit as kit  # noqa: E402
from db import town_layout  # noqa: E402
from db import town_plan as tp  # noqa: E402

PASSED, FAILED = [], []
MAX_SPOT_S = 1.0
# sha1 of the 64 seats' no-marker plan hashes in fort-id order (sha1 of the plan's json), taken on 12e44ea1, before CT-1
SQUARE_HASH = "2175e4d6912bf6e59957e71d27b09384983a9018"
STAMP_EVERY = 4        # every 4th seat is planned twice, then once more with its spot stamped


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


cap = {}
_orig = tp._Plan._castle_spot


def _timed(self, *a, **k):
    t = time.perf_counter()
    got = _orig(self, *a, **k)
    cap.update(t=time.perf_counter() - t, P=self)
    return got


tp._Plan._castle_spot = _timed
WATER = {}            # (CT-Tw, the water section below) per town id, the last plan's seeded water and its spot
_spot_t = tp._Plan._castle_spot


def _water_rec(self, *a, **k):
    got = _spot_t(self, *a, **k)
    if isinstance(a[1].get("spot"), dict):
        return got            # (a stamped spot's replan searches nothing: the searched plan's record stands)
    cw = getattr(self, "castle_water", None)
    ch = [LineString(t["line"]).buffer(t["W"] / 2.0) for t in self.tribs if t.get("castle")]
    site = [r for r in getattr(self, "castle_spot_rows", None) or [] if cw and r["source"] == "water"
            and abs(r["k"][0] - cw["site"][0]) < 0.2 and abs(r["k"][1] - cw["site"][1]) < 0.2]
    WATER[self.sid] = {"cls": relief_class(self), "cw": cw, "chan": tp.unary_union(ch) if ch else None,
                       "spot": got[1] if got else None, "N": [float(v) for v in self.N], "wm": self.water_main,
                       "site": site[0] if site else None, "moved": sum(1 for x in self.notes if "lay in the water" in x)}
    return got


tp._Plan._castle_spot = _water_rec
LAND, LF = {}, {}     # (CT-T, the land section below) per town id: the first searched plan's land feature; its landform field
_spot_w, _lf_orig, _cf_orig = tp._Plan._castle_spot, tp._Plan._landform_field, tp._Plan._castle_feature


def _lf_rec(self, rx, rz):
    F = _lf_orig(self, rx, rz)
    LF.setdefault(self.sid, hashlib.sha1(np.ascontiguousarray(F, dtype=float).tobytes()).hexdigest())
    return F


def _cf_rec(self, rx, rz, h):
    F = _cf_orig(self, rx, rz, h)
    self._ct_f = None
    if F is not None:          # (its highest, its lowest, its highest on or within 8 m of water)
        wa = self.water_all
        near = (tp.shapely.contains_xy(wa.buffer(8.0), self.X.ravel(), self.Z.ravel()).reshape(F.shape)
                if wa is not None else np.zeros(F.shape, dtype=bool))
        self._ct_f = (float(F.max()), float(F.min()), float(F[near].max()) if near.any() else 0.0)
    return F


def _land_rec(self, *a, **k):
    got = _spot_w(self, *a, **k)
    if isinstance(a[1].get("spot"), dict) or self.sid in LAND:
        return got            # (the first searched plan's record stands)
    cf = getattr(self, "castle_feature", None)
    rec = {"cls": relief_class(self), "lf": self.landform, "arch": self.arch, "cw": getattr(self, "castle_water", None),
           "cf": cf, "f": getattr(self, "_ct_f", None), "spot": got[1] if got else None, "r8": float(self.relief8),
           "hills": bool(self.on_hills), "near": bool(self.mtn and self.mtn[0] < 22.0), "N": [float(v) for v in a[0]],
           "wm": self.water_main, "rp": self.river_poly}
    if cf:
        rec["row"] = next((r for r in self.castle_spot_rows if r.get("seeded") and r["source"] == cf["source"]), None)
        G, tier, K = csp.Ground(self, self._ground_measures(self._h_natural)), int(a[1].get("tier") or 2), np.asarray(cf["site"])
        rec["m"] = m = csp.measure(G, K, np.asarray(a[0], dtype=float), csp.radius(tier, G.c))
        rec["fits"] = (csp.fits(G, K, tier, m["approach_deg"], m["axis_deg"], m["cliff_deg"] + m["water_deg"])
                       if m["approach_deg"] is not None else {})
    LAND[self.sid] = rec
    return got


tp._Plan._castle_spot, tp._Plan._landform_field, tp._Plan._castle_feature = _land_rec, _lf_rec, _cf_rec


def plan(s, blob=None):
    blob = blob or s["town"]["blob"]
    cap.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        lay = town_layout.plan_v2(s["town"]["id"], town_layout.kind_for(s["town"]["type"], blob, s["town"].get("name", "")), blob)
    return lay, cap.get("P"), cap.get("t")


def spot_of(lay):
    return next(f for f in lay["features"] if f.get("kind") == "castle").get("spot")


def relief_class(P):
    r8, mtn = float(P.relief8), P.mtn
    if (mtn and mtn[0] < 22.0) or r8 >= 3.0:
        return "mountains"
    return "hills" if (P.on_hills or r8 >= 2.2) else ("rolling" if r8 >= 1.0 else "flat")


R, bad, t_start = [], defaultdict(list), time.time()
for s in kit.seats(2):
    fid = s["fort"]["id"][:12]
    lay, P, t = plan(s)
    sp, rows = spot_of(lay), getattr(P, "castle_spot_rows", None)
    if not sp or not rows:
        bad["nospot"].append(fid)
        continue
    tier = int(s["town"]["blob"]["setting"]["castle"].get("tier") or 2)
    N, K = np.asarray(P.N, dtype=float), np.asarray(sp["k"], dtype=float)
    G = csp.Ground(P, P._ground_measures(P._h_natural))
    R.append({"sp": sp, "relief": relief_class(P), "t": t, "src": sp["source"]})
    non = [r for r in rows if r["source"] != "town"]
    defended = sp["cliff_deg"] + sp["water_deg"]
    if sp["source"] != "town":
        m = csp.measure(G, K, N, csp.radius(tier, G.c))
        if not (m["defended"] >= csp.DEFENDED_MIN or m["falls"] >= csp.FALLS_MIN or m["moat"]):
            bad["undefended"].append((fid, m["defended"], m["falls"], m["moat"]))
        fits = csp.fits(G, K, tier, sp["approach_deg"], sp["axis_deg"], defended)
        if not fits or set(fits) != set(sp["fits"]):
            bad["fits"].append((fid, sorted(fits), sorted(sp["fits"])))
        if any(v["door_off"] > csp.DOOR_OFF_MAX or tp._adiff(v["turn_deg"], sp["approach_deg"]) > csp.DOOR_OFF_MAX
               for v in sp["fits"].values()):
            bad["door"].append(fid)
        if any(tp._adiff(v["turn_deg"], b) < 180.0 / csp.N_RAYS for v in sp["fits"].values() for b in defended):
            bad["door_on_defended"].append(fid)
        if sp["source"] != "water" and sp["rise_m"] < -csp.OVERLOOK_M:
            bad["overlooked"].append((fid, sp["rise_m"]))
        # the pick has the top score among the rows that still qualify (a higher row lost to the town's own tests)
        # (CT-Tw) a qualifying site seeded for the castle is its place: the top among those first
        qual = [r for r in non if r["reject"] is None]
        top = max((r["score"] for r in ([r for r in qual if r.get("seeded")] or qual)), default=None)
        if top is None or sp["score"] < top - 1e-9:
            bad["not_top"].append((fid, sp["score"], top))
        if (relief_class(P) == "flat" and P.water_main is None and not getattr(P, "tribs", None)
                and sp["source"] in ("crown", "brink")):
            bad["flat_dry_not_town"].append((fid, sp["source"]))
    else:
        if sp["stand"] == "apart":
            bad["town_apart"].append(fid)
        if any(r["reject"] is None for r in non):
            bad["town_with_qualifier"].append(fid)
    if P.water_main is not None and LineString([tuple(N), tuple(K)]).intersects(P.water_main):
        bad["across_water"].append(fid)
    if len(R) % STAMP_EVERY == 1:          # drawn twice the same; a stamped spot is reproduced, not searched again
        if json.dumps(spot_of(plan(s)[0]), sort_keys=True) != json.dumps(sp, sort_keys=True):
            bad["drawn_twice"].append(fid)
        b3 = json.loads(json.dumps(s["town"]["blob"]))
        b3["setting"]["castle"]["spot"] = json.loads(json.dumps(sp))
        if (spot_of(plan(s, b3)[0]) or {}).get("k") != sp["k"]:
            bad["stamp"].append(fid)

n = len(R)
check("every seat is seated with a spot and a candidate table", not bad["nospot"] and n == 64, "%s n=%d" % (bad["nospot"][:5], n))
check("a non-town spot is defensible by the probe's own ray count", not bad["undefended"], str(bad["undefended"][:4]))
check("each spot's fits re-check on a fresh ground (ROOM and FLOORABLE included)", not bad["fits"], str(bad["fits"][:3]))
check("every admitted door within 60 deg of the approach, never on a defended bearing",
      not bad["door"] and not bad["door_on_defended"], str(bad["door"][:3] + bad["door_on_defended"][:3]))
check("a by-the-town spot stands inside or on the wall, never apart", not bad["town_apart"], str(bad["town_apart"][:4]))
check("a flat seat with no water never takes a crown or brink (falls to by_town)", not bad["flat_dry_not_town"], str(bad["flat_dry_not_town"][:4]))
check("no spot across the main water from its town", not bad["across_water"], str(bad["across_water"][:4]))
check("no spot below the town by more than OVERLOOK_M", not bad["overlooked"], str(bad["overlooked"][:4]))
check("the pick is the top-scoring qualifying candidate", not bad["not_top"], str(bad["not_top"][:4]))
check("by_town only when no named candidate qualifies", not bad["town_with_qualifier"], str(bad["town_with_qualifier"][:4]))
check("a plan drawn twice has the same spot", not bad["drawn_twice"], str(bad["drawn_twice"][:4]))
check("a stamped spot is reproduced", not bad["stamp"], str(bad["stamp"][:4]))
ts = sorted(r["t"] for r in R)
check("the spot search is under %.1f s a seat" % MAX_SPOT_S, bool(ts) and ts[-1] <= MAX_SPOT_S, "max %.3f s" % (ts[-1] if ts else -1))
print("NOTE spot search time: median %.3f s, max %.3f s over %d seats" % (ts[len(ts) // 2], ts[-1], n))

# without the marker: the 64 seats at their stamped rule 1, no fit, plan as 12e44ea1 did
seats0 = cfx.load_fit()["seats"]
byid = {s["fort"]["id"]: hashlib.sha1(json.dumps(kit.town(s, None), sort_keys=True, default=str).encode()).hexdigest() for s in seats0}
got = hashlib.sha1("".join(byid[i] for i in sorted(byid)).encode()).hexdigest()
check("without the marker the 64 seats plan byte-identically to the pre-CT-1 plan", got == SQUARE_HASH, got)

print("\nNOTE relief class | n | crown | brink | water | by_town | mean dist m | mean rise m")
by = defaultdict(list)
for r in R:
    by[r["relief"]].append(r)
for k in ("flat", "rolling", "hills", "mountains"):
    g = by.get(k, [])
    if g:
        c = Counter(r["src"] for r in g)
        print("NOTE %s | %d | %d | %d | %d | %d | %.0f | %.1f" % (
            k, len(g), c["crown"], c["brink"], c["water"], c["town"],
            sum(r["sp"]["dist_m"] for r in g) / len(g), sum(r["sp"]["rise_m"] for r in g) / len(g)))
print("NOTE by ground kind:", dict(Counter(r["sp"]["kind"] for r in R)))
print("NOTE by stand:", dict(Counter(r["sp"]["stand"] for r in R)))
print("NOTE runtime %.0f s" % (time.time() - t_start))

# ---- CT-Tw (PLAN_CT D2): water seeded on FLAT rule-2 seats (town_plan._castle_water), on the 64 seats above and on
# flat dry seats given a river, a low coast or fen ground in memory (the 64 carry none: no seat had main water to
# cross, so "across the water" could not fire before)
from shapely.geometry import Point  # noqa: E402

W_SYN = 6             # flat dry seats given each synthetic water


def _on_water(rec):
    """The spot stands on the seeded water: a fed moat site or water on >= 3 bearings, within moat reach of it."""
    sp, ch = rec["spot"], rec["chan"]
    return bool(sp and ch is not None and (sp["moat"] or len(sp["water_deg"]) >= 3)
                and ch.distance(Point(sp["k"])) <= csp.radius(2, 4.0) + csp.MOAT_WATER_M + 8.0)


ids = [s["town"]["id"] for s in kit.seats(2)]
flat_recs = [WATER[i] for i in ids if i in WATER and WATER[i]["cls"] == "flat"]
seeded = [r for r in flat_recs if r["cw"]]
nf = len(flat_recs)
share = len(seeded) / max(1, nf)
tol = 2.5 * (tp.CASTLE_WATER_ODDS * (1 - tp.CASTLE_WATER_ODDS) / max(1, nf)) ** 0.5
check("water: the share of flat seats seeded is near CASTLE_WATER_ODDS (%.2f +- %.2f)" % (tp.CASTLE_WATER_ODDS, tol),
      nf > 0 and abs(share - tp.CASTLE_WATER_ODDS) <= tol, "%d of %d = %.2f" % (len(seeded), nf, share))
check("water: no seat off flat ground is seeded", all(not WATER[i]["cw"] for i in ids if i in WATER and WATER[i]["cls"] != "flat"))
check("water: every seeded site is defensible by water (a fed moat site, or water on >= 3 bearings)",
      all(r["site"] and r["site"]["reject"] != "undefended" and (r["site"]["moat"] or len(r["site"]["water_deg"]) >= 3)
          for r in seeded), str([(r["cw"]["site"], (r["site"] or {}).get("reject")) for r in seeded
                                 if not (r["site"] and (r["site"]["moat"] or len(r["site"]["water_deg"]) >= 3))][:4]))
check("water: a seeded seat's castle stands on its water", all(_on_water(r) for r in seeded),
      str([r["spot"] and r["spot"]["k"] for r in seeded if not _on_water(r)][:4]))
win = sum(1 for r in seeded if r["spot"] and r["site"] and r["spot"]["k"] == r["site"]["k"])
dsite = sorted(float(np.hypot(r["spot"]["k"][0] - r["cw"]["site"][0], r["spot"]["k"][1] - r["cw"]["site"][1])) for r in seeded)
print("NOTE water: %d of %d flat seats seeded (%s); the seeded centre itself won %d; spot from the centre median %.0f m, max %.0f m"
      % (len(seeded), nf, dict(Counter(r["cw"]["kind"] for r in seeded)), win, dsite[len(dsite) // 2] if dsite else -1,
         dsite[-1] if dsite else -1))
print("NOTE water: stands of the seeded seats:", dict(Counter(r["spot"]["stand"] for r in seeded if r["spot"])))

syn, bad_w = Counter(), defaultdict(list)
dry = [s for s in kit.seats(2) if WATER.get(s["town"]["id"], {}).get("cls") == "flat"
       and not s["town"]["blob"]["setting"].get("river") and not s["town"]["blob"]["setting"].get("coast")][:W_SYN]
for s in dry:
    b0 = float(s["town"]["blob"]["setting"]["castle"]["bearing_deg"])
    for v, want in (("river", "island"), ("coast", "spit"), ("fen", "fen")):
        b2 = json.loads(json.dumps(s["town"]["blob"]))
        st = b2["setting"]
        if v == "river":
            st["river"] = {"width_m": 22.0, "dist": 330 * tp.WORLD_PER_M, "through": False, "bearing_deg": (b0 + 15) % 360,
                           "flow_bearing_deg": (b0 + 105) % 360, "crossings": []}
        elif v == "coast":
            st["coast"] = {"dist": 330 * tp.WORLD_PER_M, "bearing_deg": (b0 - 15) % 360, "kind": "shore"}
        else:
            st["wetland"] = True
        lay = plan(s, b2)[0]
        rec = dict(WATER[s["town"]["id"]])
        odds, tp.CASTLE_WATER_ODDS = tp.CASTLE_WATER_ODDS, 0.0
        try:
            lay0 = plan(s, b2)[0]
        finally:
            tp.CASTLE_WATER_ODDS = odds
        moved0 = WATER[s["town"]["id"]]["moved"]
        w1, w0 = lay["water"], lay0["water"]
        if json.dumps([w1["river"], w1["coast"]], sort_keys=True) != json.dumps([w0["river"], w0["coast"]], sort_keys=True):
            bad_w["moved_water"].append((v, s["fort"]["id"][:12]))
        cw, sp = rec["cw"], rec["spot"]
        syn[(v, cw["kind"] if cw else None)] += 1
        if rec["moved"] > moved0:
            syn[(v, "entry moved")] += 1
        if cw and not _on_water(rec):
            bad_w["off_water"].append((v, s["fort"]["id"][:12], sp and sp["kind"]))
        if cw and not (rec["site"] and (rec["site"]["moat"] or len(rec["site"]["water_deg"]) >= 3)):
            bad_w["site_undefended"].append((v, s["fort"]["id"][:12]))
        if sp and rec["wm"] is not None and LineString([tuple(rec["N"]), tuple(sp["k"])]).intersects(rec["wm"]):
            bad_w["across"].append((v, s["fort"]["id"][:12]))
        syn[("across checked", v)] += int(rec["wm"] is not None and sp is not None)
check("water: the river's line and the coastline are identical with and without the seeded water",
      not bad_w["moved_water"], str(bad_w["moved_water"][:4]))
check("water: an island, a spit and a fen island each built (no dead variant)",
      all(syn[(v, k)] >= 1 for v, k in (("river", "island"), ("coast", "spit"), ("fen", "fen"))), str(dict(syn)))
check("water: a synthetic seeded site is defensible by water", not bad_w["site_undefended"], str(bad_w["site_undefended"][:4]))
check("water: a synthetic seeded seat's castle stands on its water", not bad_w["off_water"], str(bad_w["off_water"][:4]))
check("water: no castle spot across the main water from its town (river and coast in play: %d checked)"
      % (syn[("across checked", "river")] + syn[("across checked", "coast")]),
      not bad_w["across"] and syn[("across checked", "river")] > 0 and syn[("across checked", "coast")] > 0,
      str(bad_w["across"][:4]))
print("NOTE water variants (synthetic, %d flat dry seats): %s" % (len(dry), dict(syn)))
print("NOTE runtime with the water section %.0f s" % (time.time() - t_start))

# ---- CT-T (PLAN_CT D2): defensible LAND features seeded on rule-2 seats off flat ground (town_plan._castle_feature),
# on the 64 seats above and on their scarp benches given a river beside them in memory (a river bluff)
LF_HASH = "e4b73e14f539258007d8bcfc26cccfc959b1c078"   # the 64 seats' landform fields (sha1 by town id), as before the spur's maths were lifted (eeb440b0)


def _cap(r):
    """The probe's own height cap: 6 m + 5 x relief8 (+ 6 on hills, + 10 by mountains), 40 m; 8 m on rolling ground."""
    c_ = min(6.0 + 5.0 * r["r8"] + (6.0 if r["hills"] else 0.0) + (10.0 if r["near"] else 0.0), 40.0)
    return min(c_, 8.0) if r["cls"] == "rolling" else c_


def _defensible(r):
    return bool(r.get("row") and r["fits"] and (r["m"]["defended"] >= csp.DEFENDED_MIN or r["m"]["falls"] >= csp.FALLS_MIN))


def _on_feature(r):
    return bool(r["spot"] and r["spot"]["k"] == r["cf"]["site"])


land = [LAND[i] for i in ids if i in LAND]
elig = [r for r in land if r["cls"] != "flat" and r["lf"] not in ("spur", "incised_loop") and not r["cw"]
        and r["arch"] not in ("river_loop", "loop_city")]
feats = [r for r in land if r["cf"]]
exp = sum(tp.CASTLE_FEATURE_ODDS[r["cls"]] for r in elig)
sd = sum(tp.CASTLE_FEATURE_ODDS[r["cls"]] * (1 - tp.CASTLE_FEATURE_ODDS[r["cls"]]) for r in elig) ** 0.5
check("land: the seats seeded with a feature are near the odds by relief (%.1f +- %.1f of %d eligible)" % (exp, 2.5 * sd, len(elig)),
      bool(elig) and abs(len(feats) - exp) <= 2.5 * sd, "%d seeded" % len(feats))
check("land: no flat seat, spur or loop, nor a seat with seeded water, takes a land feature",
      all(any(r is e for e in elig) for r in feats), str([(r["cls"], r["lf"], bool(r["cw"])) for r in feats if not any(r is e for e in elig)][:4]))
check("land: each feature stands within its county's height cap, never below the ground, nothing raised within 8 m of water",
      all(r["f"] and r["f"][0] <= _cap(r) + 1e-6 and r["cf"]["height_m"] <= _cap(r) + 0.05 and r["f"][1] >= -1e-9
          and r["f"][2] <= 1e-6 for r in feats), str([(r["f"], round(_cap(r), 1)) for r in feats][:4]))
check("land: every seeded site is offered, DEFENSIBLE by the probe's own rays and has room for one of the tier's pool",
      all(_defensible(r) for r in feats), str([(r["cf"]["kind"], (r.get("row") or {}).get("reject"), r["m"]["defended"],
                                               r["m"]["falls"], sorted(r["fits"])) for r in feats if not _defensible(r)][:4]))
won = [r for r in feats if _on_feature(r)]
check("land: the castle stands on its seeded feature in >= 80% of the seats with one", len(won) >= 0.8 * len(feats),
      "%d of %d" % (len(won), len(feats)))
print("NOTE land: %d of %d eligible seats seeded (%s); the seeded site won %d; heights %s m" % (
    len(feats), len(elig), dict(Counter((r["cls"], r["cf"]["kind"]) for r in feats)), len(won),
    sorted(r["cf"]["height_m"] for r in feats)))
print("NOTE land: stands of the seeded seats:", dict(Counter(r["spot"]["stand"] for r in feats if r["spot"])),
      "; lost:", [(r["cf"]["kind"], (r.get("row") or {}).get("reject")) for r in feats if not _on_feature(r)])
lfh = hashlib.sha1("".join("%s:%s" % (i, LF.get(i, "-")) for i in sorted(ids)).encode()).hexdigest()
check("land: the landform fields are unchanged by the lift of the spur's maths to _spur_shape (hash)", lfh == LF_HASH, lfh)

byid, bad_l, syn_l = {s["town"]["id"]: s for s in kit.seats(2)}, defaultdict(list), Counter()
odds_l = tp.CASTLE_FEATURE_ODDS


def _no_feature(s, blob=None):
    tp.CASTLE_FEATURE_ODDS = {k: 0.0 for k in odds_l}
    try:
        return plan(s, blob)[0]
    finally:
        tp.CASTLE_FEATURE_ODDS = odds_l


for i in [i for i in ids if LAND.get(i, {}).get("cf")]:
    w1, w0 = plan(byid[i])[0]["water"], _no_feature(byid[i])["water"]
    if json.dumps(w1, sort_keys=True, default=str) != json.dumps(w0, sort_keys=True, default=str):
        bad_l["water"].append(i[:12])
check("land: every water (river, coast, streams) is identical with and without the seeded feature", not bad_l["water"],
      str(bad_l["water"][:4]))
for i in [i for i in ids if (LAND.get(i, {}).get("cf") or {}).get("kind") == "bench"]:
    s, cf = byid[i], LAND[i]["cf"]
    S0 = float(s["town"]["blob"]["setting"].get("map_radius") or 6.0) / tp.WORLD_PER_M
    K0 = np.asarray(cf["site"])
    d0, b0 = float(np.hypot(*(K0 - S0))), tp._brg(*(K0 - S0))
    b2 = json.loads(json.dumps(s["town"]["blob"]))
    b2["setting"]["river"] = {"width_m": 20.0, "dist": (d0 + max(cf["crest_m"]) / 2.0 + 75.0) * tp.WORLD_PER_M,
                              "through": False, "bearing_deg": b0, "flow_bearing_deg": (b0 + 90.0) % 360.0, "crossings": []}
    LAND.pop(i, None)
    lay = plan(s, b2)[0]
    rec = LAND.get(i) or {}
    cf2 = rec.get("cf") or {}
    syn_l[cf2.get("kind")] += 1
    if json.dumps(lay["water"]["river"], sort_keys=True) != json.dumps(_no_feature(s, b2)["water"]["river"], sort_keys=True):
        bad_l["moved"].append(i[:12])
    if cf2.get("kind") == "bluff":
        q = tp.shapely.ops.nearest_points(Point(cf2["site"]), rec["rp"])[1]
        if tp._adiff(cf2["cliff_deg"], tp._brg(q.x - cf2["site"][0], q.y - cf2["site"][1])) > 90.0:
            bad_l["cliff_off_river"].append(i[:12])
        if not _defensible(rec):
            bad_l["bluff_undefended"].append((i[:12], (rec.get("row") or {}).get("reject")))
    sp = rec.get("spot")
    if sp and rec["wm"] is not None and LineString([tuple(rec["N"]), tuple(sp["k"])]).intersects(rec["wm"]):
        bad_l["across"].append(i[:12])
check("land: a scarp bench by a river is laid as a river bluff, its scarp toward the water (%s)" % dict(syn_l),
      syn_l["bluff"] >= 1 and not bad_l["cliff_off_river"], str(bad_l["cliff_off_river"][:4]))
check("land: a bluff's seeded site is defensible; the river's line identical with and without it; no spot across it",
      not bad_l["bluff_undefended"] and not bad_l["moved"] and not bad_l["across"],
      str((bad_l["bluff_undefended"] + bad_l["moved"] + bad_l["across"])[:4]))
print("NOTE runtime with the land section %.0f s" % (time.time() - t_start))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
