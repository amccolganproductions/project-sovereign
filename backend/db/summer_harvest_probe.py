"""Commodities Waves 2-5 — Phase A3 probe (db/summer_harvest_probe.py).

Verifies:
1. weather.summer_wetness_at(x, y, harvest_year) and weather.summer_factor(w):
   - Wetness in [0.0, 1.0] and factor in [0.93, 1.07] with mean ~1.00 over a lattice.
   - Drought (w=0) and drowned summer (w=1) both yield 0.93; balanced summer (w=0.5) yields 1.07.
2. Spatial correlation:
   - Neighbouring points (and BORDERS-adjacent counties) correlate more strongly
     and have smaller wetness differences than distant ones (>= 2 * SUMMER_CELL).
3. finance_engine.harvest_mult(county_id, d, xy=None):
   - Unchanged when xy is None; scaled by summer_factor(summer_wetness_at(...)) when xy is given.
   - Stays within 0.65..1.34 across counties and years.
   - September harvest year boundary: Aug 31 uses year-1, Sep 1 uses year.
4. Summer fronts in June-August:
   - Front spawner leans toward rain kinds in wet summers and fair (overcast) in dry summers,
     staying within the 1,440-byte state budget.
5. Determinism across repeated calls.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe summer_harvest_probe
"""
import datetime
import math
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print(
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import finance_engine as fe  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import weather  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else "")
    )


def _pearson(xs, ys) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = sum((x - mx) ** 2 for x in xs)
    den_y = sum((y - my) ** 2 for y in ys)
    if den_x <= 1e-12 or den_y <= 1e-12:
        return 0.0
    return num / math.sqrt(den_x * den_y)


def run(conn):
    # ------------------------------------------------------------------
    # 1. Factor range and mean over a lattice
    # ------------------------------------------------------------------
    check("1a SUMMER_CELL is 300 map units", weather.SUMMER_CELL == 300, f"got {weather.SUMMER_CELL}")
    check(
        "1b summer_factor extremes: 0.93 at w=0 and w=1, 1.07 at w=0.5",
        abs(weather.summer_factor(0.0) - 0.93) < 1e-9
        and abs(weather.summer_factor(1.0) - 0.93) < 1e-9
        and abs(weather.summer_factor(0.5) - 1.07) < 1e-9,
        f"f(0)={weather.summer_factor(0.0)} f(0.5)={weather.summer_factor(0.5)} f(1)={weather.summer_factor(1.0)}",
    )

    lattice_w = []
    lattice_f = []
    for hy in range(1066, 1071):
        for i in range(-10, 15):
            for j in range(-10, 15):
                x = i * weather.SUMMER_CELL
                y = j * weather.SUMMER_CELL
                w = weather.summer_wetness_at(x, y, hy)
                f = weather.summer_factor(w)
                lattice_w.append(w)
                lattice_f.append(f)

    subgrid_w = []
    subgrid_f = []
    for hy in (1066, 1067, 1068):
        for x in range(0, 3001, 75):
            for y in range(0, 3001, 75):
                w = weather.summer_wetness_at(x, y, hy)
                f = weather.summer_factor(w)
                subgrid_w.append(w)
                subgrid_f.append(f)

    all_w = lattice_w + subgrid_w
    all_f = lattice_f + subgrid_f
    mean_lattice_f = sum(lattice_f) / len(lattice_f)
    mean_subgrid_f = sum(subgrid_f) / len(subgrid_f)

    check(
        "1c summer_wetness_at stays in [0.0, 1.0] across lattice and subgrid",
        all(0.0 <= w <= 1.0 for w in all_w),
        f"min={min(all_w):.4f} max={max(all_w):.4f}",
    )
    check(
        "1d summer_factor stays in [0.93, 1.07] with mean ~1.00 over the lattice",
        all(0.93 - 1e-9 <= f <= 1.07 + 1e-9 for f in all_f)
        and 0.99 <= mean_lattice_f <= 1.01
        and 0.99 <= mean_subgrid_f <= 1.03,
        f"min={min(all_f):.4f} max={max(all_f):.4f} mean_lattice={mean_lattice_f:.4f} mean_subgrid={mean_subgrid_f:.4f}",
    )

    # ------------------------------------------------------------------
    # 2. Spatial correlation: neighbouring points correlate more than distant ones
    # ------------------------------------------------------------------
    base_pts = []
    near_pts = []
    far_pts = []
    for hy in range(1066, 1074):
        for x in range(50, 2450, 120):
            for y in range(50, 2450, 120):
                base_pts.append(weather.summer_wetness_at(x, y, hy))
                near_pts.append(weather.summer_wetness_at(x + 40, y + 30, hy))
                far_pts.append(weather.summer_wetness_at(x + 650, y + 650, hy))

    r_near = _pearson(base_pts, near_pts)
    r_far = _pearson(base_pts, far_pts)
    diff_near = sum(abs(a - b) for a, b in zip(base_pts, near_pts)) / len(base_pts)
    diff_far = sum(abs(a - b) for a, b in zip(base_pts, far_pts)) / len(base_pts)

    check(
        "2a neighbouring grid points correlate strongly and much more than distant points",
        r_near > 0.75 and abs(r_far) < 0.15 and r_near > r_far and diff_near < diff_far * 0.4,
        f"r_near={r_near:.3f} r_far={r_far:.3f} diff_near={diff_near:.3f} diff_far={diff_far:.3f}",
    )

    clim = weather.climate_table(conn)
    counties = clim["counties"]
    cids = sorted(counties)
    nbr_diffs = []
    distant_diffs = []
    for hy in range(1066, 1072):
        w_by_c = {
            cid: weather.summer_wetness_at(counties[cid]["x"], counties[cid]["y"], hy)
            for cid in cids
        }
        for cid in cids:
            c = counties[cid]
            for nb in c["neighbours"]:
                if cid < nb:
                    nbr_diffs.append(abs(w_by_c[cid] - w_by_c[nb]))
            for ocid in cids:
                if cid < ocid:
                    dist = math.hypot(c["x"] - counties[ocid]["x"], c["y"] - counties[ocid]["y"])
                    if dist >= 2.0 * weather.SUMMER_CELL:
                        distant_diffs.append(abs(w_by_c[cid] - w_by_c[ocid]))

    if nbr_diffs and distant_diffs:
        mean_nbr_diff = sum(nbr_diffs) / len(nbr_diffs)
        mean_dist_diff = sum(distant_diffs) / len(distant_diffs)
        check(
            "2b bordering counties share closer summer wetness than distant counties",
            mean_nbr_diff < mean_dist_diff,
            f"mean_nbr_diff={mean_nbr_diff:.3f} mean_dist_diff={mean_dist_diff:.3f}",
        )

    # ------------------------------------------------------------------
    # 3. harvest_mult range (0.65..1.34), xy=None compatibility, September turn
    # ------------------------------------------------------------------
    sample_cid = cids[0] if cids else "c_test"
    sample_xy = (
        [counties[sample_cid]["x"], counties[sample_cid]["y"]]
        if cids
        else [420.0, 510.0]
    )

    h_none = fe.harvest_mult(sample_cid, (1067, 10), xy=None)
    h_omit = fe.harvest_mult(sample_cid, (1067, 10))
    h_expected_base = fm.HARVEST_BASE + fe.h01(f"harvest|{sample_cid}|1067") * fm.HARVEST_SPAN
    check(
        "3a harvest_mult with xy=None (or omitted) matches legacy formula",
        abs(h_none - h_expected_base) < 1e-12 and abs(h_omit - h_expected_base) < 1e-12,
        f"h_none={h_none} h_omit={h_omit} expected={h_expected_base}",
    )

    h_with_xy = fe.harvest_mult(sample_cid, (1067, 10), xy=sample_xy)
    expected_xy = h_expected_base * weather.summer_factor(
        weather.summer_wetness_at(sample_xy[0], sample_xy[1], 1067)
    ) * weather.drought_factor(sample_xy[0], sample_xy[1], 1067)
    check(
        "3b harvest_mult with xy scales base by summer_factor(summer_wetness_at(...)) and the drought factor",
        abs(h_with_xy - expected_xy) < 1e-12,
        f"got={h_with_xy} expected={expected_xy}",
    )

    all_harvests = []
    for hy in range(1060, 1085):
        for cid in (cids or ["c1", "c2", "c3"]):
            cx = counties[cid]["x"] if cid in counties else 350.0
            cy = counties[cid]["y"] if cid in counties else 620.0
            all_harvests.append(fe.harvest_mult(cid, hy, xy=[cx, cy]))

    # A regional drought year multiplies by 0.75 (scarcity v2.1): 0.70 x 0.93 x 0.75 = 0.49 floor.
    check(
        "3c harvest_mult(c, d, xy) stays within 0.48..1.34 across counties and years",
        all(0.48 <= h <= 1.34 for h in all_harvests),
        f"min={min(all_harvests):.4f} max={max(all_harvests):.4f}",
    )

    # September boundary: Aug 31, 1067 belongs to harvest_year 1066; Sep 1, 1067 to 1067
    h_aug_1067 = fe.harvest_mult(sample_cid, datetime.date(1067, 8, 31), xy=sample_xy)
    h_sep_1066 = fe.harvest_mult(sample_cid, datetime.date(1066, 9, 1), xy=sample_xy)
    h_yr_1066 = fe.harvest_mult(sample_cid, 1066, xy=sample_xy)
    h_tup_aug = fe.harvest_mult(sample_cid, (1067, 8), xy=sample_xy)

    h_sep_1067 = fe.harvest_mult(sample_cid, datetime.date(1067, 9, 1), xy=sample_xy)
    h_aug_1068 = fe.harvest_mult(sample_cid, datetime.date(1068, 8, 31), xy=sample_xy)
    h_yr_1067 = fe.harvest_mult(sample_cid, 1067, xy=sample_xy)
    h_tup_sep = fe.harvest_mult(sample_cid, (1067, 9), xy=sample_xy)

    check(
        "3d September harvest year boundary turns on September 1",
        h_aug_1067 == h_sep_1066 == h_yr_1066 == h_tup_aug
        and h_sep_1067 == h_aug_1068 == h_yr_1067 == h_tup_sep
        and h_aug_1067 != h_sep_1067,
        f"aug_1067={h_aug_1067} sep_1067={h_sep_1067}",
    )

    _tot, _coin, _kind, rm_h_xy = fe._render_month(
        "t_probe",
        {"county": sample_cid, "blob": "{}", "Settlement": 1, "Village": 2},
        1067,
        10,
        "customary",
        8,
        xy=sample_xy,
    )
    check(
        "3e _render_month forwards xy to harvest_mult",
        abs(rm_h_xy - h_with_xy) < 1e-12,
        f"rm_h_xy={rm_h_xy} h_with_xy={h_with_xy}",
    )

    # ------------------------------------------------------------------
    # 4. Summer fronts lean with summer wetness and respect state budget
    # ------------------------------------------------------------------
    wet_rain = 0
    dry_rain = 0
    wet_fair = 0
    dry_fair = 0
    for idx in range(300):
        skey = f"probe_summer_front|{idx}"
        k_wet = weather._pick_front_kind(skey, 18.0, 7, wetness=0.95)
        k_dry = weather._pick_front_kind(skey, 18.0, 7, wetness=0.05)
        if k_wet in weather.PRECIP_KINDS:
            wet_rain += 1
        elif k_wet == "overcast":
            wet_fair += 1
        if k_dry in weather.PRECIP_KINDS:
            dry_rain += 1
        elif k_dry == "overcast":
            dry_fair += 1

    check(
        "4a summer front spawner chooses more rain kinds in wet summers and more fair in dry summers",
        wet_rain > dry_rain and dry_fair > wet_fair,
        f"wet_rain={wet_rain} dry_rain={dry_rain} wet_fair={wet_fair} dry_fair={dry_fair}",
    )

    weather.ensure_schema(conn)
    jul_ord = datetime.date(1067, 7, 10).toordinal()
    weather.daily_pass(conn, jul_ord, [])
    res = conn.execute("MATCH (g:GameState) RETURN g.weather_state ORDER BY g.id LIMIT 1")
    raw_st = str(res.get_next()[0] or "") if res.has_next() else ""
    check(
        "4b summer weather_state stays within the 1,440-byte budget",
        0 < len(raw_st.encode("utf-8")) <= weather.MAX_STATE_BYTES,
        f"bytes={len(raw_st.encode('utf-8'))}",
    )

    # ------------------------------------------------------------------
    # 4c. Regional drought runs (scarcity v2.1): keyed, regional, ~12% a year, can repeat
    # ------------------------------------------------------------------
    cell = weather.DROUGHT_CELL
    years = range(1000, 1400)
    cells = [(i, j) for i in range(0, 6) for j in range(0, 6)]
    dry = {(i, j, y): weather.drought_at(i * cell + 5.0, j * cell + 5.0, y)
           for (i, j) in cells for y in years}
    rate = sum(dry.values()) / float(len(dry))
    check("4c drought hits ~12% of region-years (9-16%)", 0.09 <= rate <= 0.16, f"rate={rate:.3f}")
    after_dry = [dry[(i, j, y)] for (i, j) in cells for y in years if y > 1000 and dry[(i, j, y - 1)]]
    repeat_rate = sum(after_dry) / float(max(1, len(after_dry)))
    check("4c a dry year repeats the next at ~35-55% (the 35% repeat plus a fresh 9%)",
          0.30 <= repeat_rate <= 0.60 and len(after_dry) > 100, f"repeat={repeat_rate:.3f} n={len(after_dry)}")
    x0, y0 = 5.0, 5.0
    same_cell = [weather.drought_at(x0 + dx, y0 + dy, y) for dx in (0.0, 100.0, 400.0)
                 for dy in (0.0, 100.0, 400.0) for y in range(1000, 1060)]
    ref = [weather.drought_at(x0, y0, y) for _ in range(9) for y in range(1000, 1060)]
    check("4c drought is regional: every point of one cell shares the year's verdict",
          same_cell == ref)
    far_diff = sum(1 for y in years for (i, j) in cells[:6]
                   if dry[(i, j, y)] != dry[(i + 1 if i < 5 else i - 1, j, y)])
    check("4c neighbouring cells go dry independently (they differ in some years)", far_diff > 20, f"{far_diff}")
    dry_y = next(y for y in years if weather.drought_at(5.0, 5.0, y))
    wet_y = next(y for y in years if not weather.drought_at(5.0, 5.0, y))
    h_dry = fe.harvest_mult("c_drought_probe", dry_y, xy=[5.0, 5.0])
    h_dry_none = fe.harvest_mult("c_drought_probe", dry_y, xy=None)
    check("4c a dry year takes the county's harvest down to 0.75 x; no xy means no drought",
          abs(h_dry - h_dry_none * weather.summer_factor(weather.summer_wetness_at(5.0, 5.0, dry_y))
              * weather.DROUGHT_MULT) < 1e-12
          and weather.drought_factor(5.0, 5.0, wet_y) == 1.0 and weather.DROUGHT_MULT == 0.75)
    check("4c drought is deterministic",
          weather.drought_at(1234.5, 678.9, 1066) == weather.drought_at(1234.5, 678.9, 1066))

    # ------------------------------------------------------------------
    # 5. Determinism
    # ------------------------------------------------------------------
    w1 = weather.summer_wetness_at(712.5, 488.2, 1067)
    w2 = weather.summer_wetness_at(712.5, 488.2, 1067)
    hm1 = fe.harvest_mult(sample_cid, datetime.date(1067, 10, 15), xy=sample_xy)
    hm2 = fe.harvest_mult(sample_cid, datetime.date(1067, 10, 15), xy=sample_xy)
    check(
        "5a summer_wetness_at and harvest_mult are deterministic",
        w1 == w2 and hm1 == hm2,
        f"w1={w1} w2={w2} hm1={hm1} hm2={hm2}",
    )


def main():
    work = tempfile.mkdtemp(
        prefix="summer_harvest_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "summer_harvest_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
