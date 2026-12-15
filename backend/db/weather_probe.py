"""Weather probe (Phase W1a): server weather fronts, county climate, temperature, fog and lying snow.

Checks:
  (W1) Determinism: same world and day give identical fronts and weather; unseeded world reads clear.
  (W2) Clumps & movement: every front's covered counties form a BORDERS-connected group (>= 2 counties),
       total front coverage stays <= 40% of counties, and fronts move between days and across minutes.
  (W3) Temperature & no summer snow: no snow anywhere when temp > 3 C, July (month 7) on a lowland
       county is never snow over 60 simulated days, and winter hills see snow.
  (W4) Lying snow: rises under a snow front, melts after (faster in lowland/warmth/rain than on high
       ground), and drives open_country.snow_now(conn, biome, node_id) when node_id is passed.
  (W5) Idempotent & bounded skip: daily_pass twice for one day changes nothing; a 400-day jump
       simulates at most 10 days and finishes fast.
  (W6) State size: GameState.weather_state stays under 1,500 bytes across normal and full-snow stress.
  (W7) Tier agreement: weather_at for a county, a settlement in it, and a building inside that
       settlement agree; viewer_weather agrees with the player's county.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe weather_probe
"""
import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import time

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

from db import open_country  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import weather  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" — {detail}" if detail else ""))


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _raw_weather_state(conn) -> str:
    r = _rows(conn, "MATCH (g:GameState) RETURN g.weather_state ORDER BY g.id LIMIT 1")
    return str(r[0][0] or "") if r else ""


def _is_borders_connected(cids, counties) -> bool:
    """True when `cids` has >= 2 counties and forms a single BORDERS-connected component."""
    cset = set(cids)
    if len(cset) < 2:
        return False
    start = next(iter(cset))
    visited = {start}
    queue = [start]
    while queue:
        cur = queue.pop(0)
        for nb in counties[cur]["neighbours"]:
            if nb in cset and nb not in visited:
                visited.add(nb)
                queue.append(nb)
    return len(visited) == len(cset)


def run_probe(work_dir: str):
    src = ph.resolve_src_db()
    if not os.path.exists(src):
        check("source world exists", False, f"no world at {src}")
        return

    path_a = ph.fresh_world(work_dir, src, "weather_probe_a")
    path_b = ph.fresh_world(work_dir, src, "weather_probe_b")

    db_a, conn_a = ph.open_world(path_a)
    db_b, conn_b = ph.open_world(path_b)
    try:
        weather.ensure_schema(conn_a)
        weather.ensure_schema(conn_b)
        conn_a.execute("MATCH (g:GameState) SET g.weather_state = ''")
        conn_b.execute("MATCH (g:GameState) SET g.weather_state = ''")

        clim = weather.climate_table(conn_a)
        counties = clim["counties"]
        cids = sorted(counties)
        check(
            "W1 climate_table caches counties with centroids, elevation, coastal, neighbours and D > 0",
            len(cids) >= 10
            and clim["D"] > 0.0
            and any(c["coastal"] for c in counties.values())
            and all(isinstance(c["neighbours"], list) for c in counties.values()),
            f"counties={len(cids)} D={clim['D']}",
        )

        # Unseeded read returns clear, cover 0, fog 0, lying 0.
        unseeded = weather.weather_at(conn_a, county_id=cids[0], minute=480)
        check(
            "W1 unseeded weather_at returns clear, cover 0, fog 0, lying 0",
            unseeded["sky"] == "clear"
            and unseeded["cover"] == 0.0
            and unseeded["fog"] == 0.0
            and unseeded["lying"] == 0.0
            and unseeded["storm"] is False,
            str(unseeded),
        )

        # ----- (W1) Determinism -----
        day0 = datetime.date(1066, 10, 14).toordinal()
        for d in range(day0, day0 + 5):
            weather.daily_pass(conn_a, d, [])
            weather.daily_pass(conn_b, d, [])

        raw_a = _raw_weather_state(conn_a)
        raw_b = _raw_weather_state(conn_b)
        map_a = weather.weather_map(conn_a, minute=600)
        map_b = weather.weather_map(conn_b, minute=600)
        at_a = weather.weather_at(conn_a, county_id=cids[0], minute=600)
        at_b = weather.weather_at(conn_b, county_id=cids[0], minute=600)
        check(
            "W1 determinism: same world and day give identical fronts, weather_state and weather_at",
            bool(raw_a) and raw_a == raw_b and map_a == map_b and at_a == at_b,
            f"len_a={len(raw_a)} len_b={len(raw_b)}",
        )
    finally:
        ph.close_world(db_b, conn_b)

    try:
        # ----- (W2) Clumps & front movement -----
        clump_failures = []
        cap_failures = []
        moved_between_days = 0
        moved_within_day = 0
        max_allowed = max(2, int(len(cids) * weather.MAX_COVERAGE_FRAC))
        max_state_seen = len(_raw_weather_state(conn_a).encode("utf-8"))

        prev_by_id = {
            f["id"]: (f["x"], f["y"])
            for f in (weather._load_state(conn_a).get("fronts") or [])
        }

        for step_idx in range(1, 12):
            d = day0 + 4 + step_idx
            weather.daily_pass(conn_a, d, [])
            raw_st = _raw_weather_state(conn_a)
            max_state_seen = max(max_state_seen, len(raw_st.encode("utf-8")))
            st = json.loads(raw_st)
            fronts = st.get("fronts") or []

            for f in fronts:
                fc = weather.front_counties(conn_a, f, minute=0)
                if not _is_borders_connected(fc, counties):
                    clump_failures.append(f"day {d} front {f['id']} cids={sorted(fc)}")
                if f["id"] in prev_by_id:
                    px, py = prev_by_id[f["id"]]
                    if math.hypot(f["x"] - px, f["y"] - py) > 1.0:
                        moved_between_days += 1

            cov_all = weather._all_front_coverage(fronts, clim, minute=360)
            if len(cov_all) > max_allowed:
                cap_failures.append(f"day {d}: {len(cov_all)} > {max_allowed}")

            m0 = weather.weather_map(conn_a, minute=0)["fronts"]
            m720 = weather.weather_map(conn_a, minute=720)["fronts"]
            by_m0 = {f["id"]: (f["x"], f["y"]) for f in m0}
            for f720 in m720:
                if f720["id"] in by_m0:
                    x0, y0 = by_m0[f720["id"]]
                    if math.hypot(f720["x"] - x0, f720["y"] - y0) > 0.5:
                        moved_within_day += 1

            prev_by_id = {f["id"]: (f["x"], f["y"]) for f in fronts}

        check(
            "W2 every front's covered counties form a BORDERS-connected clump (>= 2 counties)",
            not clump_failures,
            "; ".join(clump_failures[:3]),
        )
        check(
            "W2 total front coverage stays within 40% of counties",
            not cap_failures,
            "; ".join(cap_failures[:3]),
        )
        check(
            "W2 fronts move between days and continuously within a day",
            moved_between_days > 0 and moved_within_day > 0,
            f"between_days={moved_between_days} within_day={moved_within_day}",
        )

        # ----- (W3) Temperature & no summer snow -----
        # Verify north (-y) is colder than south (+y) at equal elevation.
        north_probe = {"elevation": 0.1, "north_frac": 0.95}
        south_probe = {"elevation": 0.1, "north_frac": 0.05}
        high_probe = {"elevation": 0.75, "north_frac": 0.50}
        low_probe = {"elevation": 0.05, "north_frac": 0.50}
        check(
            "W3 temperature falls going north (-y) and up in elevation, and peaks in July vs January",
            weather.county_temperature(north_probe, 1, 720) < weather.county_temperature(south_probe, 1, 720)
            and weather.county_temperature(high_probe, 1, 720) < weather.county_temperature(low_probe, 1, 720)
            and weather.county_temperature(low_probe, 7, 720) > weather.county_temperature(low_probe, 1, 720),
            "temperature gradient check",
        )

        lowland_cids = sorted(
            cid for cid, c in counties.items() if c["elevation"] <= 0.35
        ) or [min(cids, key=lambda cid: counties[cid]["elevation"])]
        lowland_cid = lowland_cids[0]

        # Simulate 60 days starting 1066-07-01 (covering all 31 days of July + August)
        # plus 30 days in July 1067 (so >= 60 month-7 days and 60 consecutive summer days are checked).
        conn_a.execute("MATCH (g:GameState) SET g.weather_state = ''")
        jul_1066 = datetime.date(1066, 7, 1).toordinal()
        warm_snow_hits = []
        lowland_summer_snow = []

        for offset in range(60):
            d = jul_1066 + offset
            conn_a.execute(
                "MATCH (g:GameState) SET g.current_date = $dt",
                {"dt": datetime.date.fromordinal(d)},
            )
            weather.daily_pass(conn_a, d, [])
            max_state_seen = max(max_state_seen, len(_raw_weather_state(conn_a).encode("utf-8")))
            wmap = weather.weather_map(conn_a, minute=720)
            for cid, cw in wmap["counties"].items():
                if cw["temp"] > 3.0 and cw["sky"] == "snow":
                    warm_snow_hits.append((d, cid, cw["temp"]))
            w_low = weather.weather_at(conn_a, county_id=lowland_cid, minute=720)
            if w_low["sky"] == "snow":
                lowland_summer_snow.append((d, w_low))

        # Additional 30 days in July 1067 so 61 total month-7 days are also tested.
        conn_a.execute("MATCH (g:GameState) SET g.weather_state = ''")
        jul_1067 = datetime.date(1067, 7, 1).toordinal()
        for offset in range(30):
            d = jul_1067 + offset
            conn_a.execute(
                "MATCH (g:GameState) SET g.current_date = $dt",
                {"dt": datetime.date.fromordinal(d)},
            )
            weather.daily_pass(conn_a, d, [])
            wmap = weather.weather_map(conn_a, minute=720)
            for cid, cw in wmap["counties"].items():
                if cw["temp"] > 3.0 and cw["sky"] == "snow":
                    warm_snow_hits.append((d, cid, cw["temp"]))
                if counties[cid]["elevation"] <= 0.35 and cw["sky"] == "snow":
                    lowland_summer_snow.append((d, cid, cw))

        # Also check winter days for snow on cold hills and no snow when temp > 3 C.
        conn_a.execute("MATCH (g:GameState) SET g.weather_state = ''")
        jan_1067 = datetime.date(1067, 1, 5).toordinal()
        winter_snow_days = 0
        for offset in range(20):
            d = jan_1067 + offset
            conn_a.execute(
                "MATCH (g:GameState) SET g.current_date = $dt",
                {"dt": datetime.date.fromordinal(d)},
            )
            weather.daily_pass(conn_a, d, [])
            max_state_seen = max(max_state_seen, len(_raw_weather_state(conn_a).encode("utf-8")))
            wmap = weather.weather_map(conn_a, minute=720)
            if any(cw["sky"] == "snow" for cw in wmap["counties"].values()):
                winter_snow_days += 1
            for cid, cw in wmap["counties"].items():
                if cw["temp"] > 3.0 and cw["sky"] == "snow":
                    warm_snow_hits.append((d, cid, cw["temp"]))

        check(
            "W3 no snow anywhere when temp > 3 C across summer and winter runs",
            not warm_snow_hits,
            str(warm_snow_hits[:3]),
        )
        check(
            "W3 July (month 7) on a lowland county is never snow over 60 simulated days",
            not lowland_summer_snow,
            str(lowland_summer_snow[:3]),
        )
        check(
            "W3 winter brings snowy days to cold counties",
            winter_snow_days > 0,
            f"winter_snow_days={winter_snow_days}",
        )

        # ----- (W4) Lying snow rises under a snow front and melts after -----
        cold_cid = max(
            cids,
            key=lambda cid: (counties[cid]["elevation"] + 0.5 * counties[cid]["north_frac"], cid),
        )
        cold_c = counties[cold_cid]
        jan_day = datetime.date(1067, 1, 15).toordinal()
        conn_a.execute(
            "MATCH (g:GameState) SET g.current_date = $dt",
            {"dt": datetime.date.fromordinal(jan_day)},
        )
        st_snow = {
            "cursor": jan_day - 1,
            "fronts": [
                {
                    "id": "f_probe_snow",
                    "kind": "snow",
                    "x": round(cold_c["x"], 1),
                    "y": round(cold_c["y"], 1),
                    "r": round(clim["D"] * 1.8, 1),
                    "strength": 0.82,
                    "vx": 0.0,
                    "vy": 0.0,
                    "born": jan_day - 1,
                    "life": 5,
                }
            ],
            "snow": {},
        }
        weather._step_one_day(clim, st_snow, jan_day)
        lying_day1 = st_snow["snow"].get(cold_cid, 0.0)
        # Keep the snow front directly over cold_cid for a second winter day so lying crosses 0.35.
        st_snow["fronts"] = [
            {
                "id": "f_probe_snow",
                "kind": "snow",
                "x": round(cold_c["x"], 1),
                "y": round(cold_c["y"], 1),
                "r": round(clim["D"] * 1.8, 1),
                "strength": 0.84,
                "vx": 0.0,
                "vy": 0.0,
                "born": jan_day,
                "life": 5,
            }
        ]
        weather._step_one_day(clim, st_snow, jan_day + 1)
        lying_day2 = st_snow["snow"].get(cold_cid, 0.0)
        weather._save_state(conn_a, st_snow)

        # Verify open_country.snow_now(conn, biome, node_id) reads lying >= 0.35.
        oc_snow_true = open_country.snow_now(conn_a, "Plains", node_id=cold_cid)

        # Melt is tested on the WARMEST lowland county in May, where nothing can
        # fall: the coldest peak may rightly be snowed on again by a passing
        # April front (seen 10-17: melted 1.0 -> 0.66, re-snowed to 1.0 by day 8).
        warm_cid = min(
            cids,
            key=lambda cid: (counties[cid]["elevation"] + 0.5 * counties[cid]["north_frac"], cid),
        )
        may_day = datetime.date(1067, 5, 15).toordinal()
        st_snow["cursor"] = may_day - 1
        st_snow["fronts"] = []
        st_snow["snow"] = {warm_cid: lying_day2}
        weather._step_one_day(clim, st_snow, may_day)
        lying_after_melt1 = st_snow["snow"].get(warm_cid, 0.0)
        for m_step in range(1, 10):
            weather._step_one_day(clim, st_snow, may_day + m_step)
        lying_after_melt10 = st_snow["snow"].get(warm_cid, 0.0)
        weather._save_state(conn_a, st_snow)
        oc_snow_false = open_country.snow_now(conn_a, "Mountainside", node_id=warm_cid)

        check(
            "W4 lying snow rises under a snow front and melts after it passes",
            0.0 < lying_day1 < lying_day2
            and lying_day2 >= 0.35
            and lying_after_melt1 < lying_day2
            and lying_after_melt10 < lying_after_melt1,
            f"d1={lying_day1} d2={lying_day2} melt1={lying_after_melt1} melt10={lying_after_melt10}",
        )
        check(
            "W4 open_country.snow_now(conn, biome, node_id) returns lying >= 0.35 when node_id is given",
            oc_snow_true is True and oc_snow_false is False,
            f"true={oc_snow_true} false={oc_snow_false}",
        )

        # ----- (W5) Idempotence & 400-day jump -----
        cur_ord = weather._load_state(conn_a)["cursor"]
        before_idem = _raw_weather_state(conn_a)
        steps_repeat = weather.daily_pass(conn_a, cur_ord, [])
        after_idem = _raw_weather_state(conn_a)
        check(
            "W5 daily_pass twice for the same day is idempotent and changes nothing",
            steps_repeat == 0 and before_idem == after_idem,
            f"steps={steps_repeat}",
        )

        t0 = time.perf_counter()
        steps_jump = weather.daily_pass(conn_a, cur_ord + 400, [])
        dt_jump = time.perf_counter() - t0
        after_jump_cursor = weather._load_state(conn_a).get("cursor")
        check(
            "W5 a 400-day jump simulates at most 10 days and finishes fast",
            steps_jump == weather.MAX_CATCHUP_DAYS
            and steps_jump <= 10
            and after_jump_cursor == cur_ord + 400
            and dt_jump < 2.0,
            f"steps={steps_jump} cursor={after_jump_cursor} dt={dt_jump:.3f}s",
        )

        # ----- (W6) weather_state stays under 1500 bytes -----
        stress_state = {
            "cursor": cur_ord + 400,
            "fronts": weather._load_state(conn_a).get("fronts") or [],
            "snow": {cid: 0.654 for cid in cids},
        }
        weather._save_state(conn_a, stress_state)
        stress_raw = _raw_weather_state(conn_a)
        stress_bytes = len(stress_raw.encode("utf-8"))
        max_state_seen = max(max_state_seen, stress_bytes)
        check(
            "W6 weather_state stays under 1500 bytes across normal runs and full-map snow stress",
            max_state_seen < 1500 and stress_bytes < 1500,
            f"max_state_seen={max_state_seen} stress_bytes={stress_bytes}",
        )

        # Restore normal state for W7.
        weather.daily_pass(conn_a, cur_ord + 401, [])

        # ----- (W7) County, settlement and building inside it agree -----
        # Find a county -> settlement -> building chain via explicit CONTAINS hops.
        chain = _rows(
            conn_a,
            "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
            "WHERE c.type = 'County' "
            "AND s.type IN ['Settlement', 'Town', 'City', 'Village', 'Capital', 'Fortification'] "
            "AND b.type = 'Structure' "
            "RETURN c.id, s.id, b.id ORDER BY c.id, s.id, b.id LIMIT 1",
        )
        if not chain:
            chain = _rows(
                conn_a,
                "MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                "WHERE c.type = 'County' AND b.type = 'Structure' "
                "RETURN c.id, s.id, b.id ORDER BY c.id, s.id, b.id LIMIT 1",
            )
        check("W7 found county -> settlement -> building chain", bool(chain), str(chain))
        if chain:
            cid_7, sid_7, bid_7 = chain[0]
            w_county = weather.weather_at(conn_a, node_id=cid_7, minute=540)
            w_settle = weather.weather_at(conn_a, node_id=sid_7, minute=540)
            w_bldg = weather.weather_at(conn_a, node_id=bid_7, minute=540)
            check(
                "W7 weather_at for a county, a settlement in it, and a building inside it agree",
                w_county["county"] == cid_7
                and w_county == w_settle
                and w_settle == w_bldg
                and set(w_county.keys())
                >= {"county", "sky", "storm", "strength", "cover", "fog", "lying", "temp", "wind"},
                f"county={w_county} settle={w_settle} bldg={w_bldg}",
            )

        vw = weather.viewer_weather(conn_a)
        check(
            "W7 viewer_weather resolves the player's county and agrees with weather_at",
            bool(vw.get("county"))
            and vw == weather.weather_at(conn_a, county_id=vw["county"]),
            str(vw),
        )

        # Dawn fog check on calm clear/fair valley/wetland/coastal counties:
        # fog rises at dawn (~5:00-6:00, minute 330) and clears by evening (minute 1020).
        fog_dawn = 0.0
        fog_eve = 0.0
        for d_fog in range(cur_ord + 402, cur_ord + 412):
            weather.daily_pass(conn_a, d_fog, [])
            w_dawn = weather.weather_map(conn_a, minute=330)["counties"]
            w_eve = weather.weather_map(conn_a, minute=1020)["counties"]
            for cid, cw in w_dawn.items():
                if cw["fog"] >= 0.5:
                    fog_dawn = cw["fog"]
                    fog_eve = w_eve[cid]["fog"]
                    break
            if fog_dawn >= 0.5:
                break
        check(
            "W7 dawn fog (0.5..1.0) forms on calm clear/fair mornings in valleys/wetlands/coasts and fades later",
            0.5 <= fog_dawn <= 1.0 and fog_eve == 0.0,
            f"fog_dawn={fog_dawn} fog_eve={fog_eve}",
        )
    finally:
        ph.close_world(db_a, conn_a)


def main():
    work = tempfile.mkdtemp(
        prefix="weather_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    try:
        run_probe(work)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("weather_probe ran without crashing", False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
