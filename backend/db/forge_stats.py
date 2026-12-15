"""In-memory world-forge statistics report (Package P1, Phase B).

Builds N small-to-medium worlds in memory through MapGenerator, export_terrain_data
and POIGenerator (matching siting_probe's end-to-end tier; no Kuzu database) and
prints plain tables per world and pooled across all worlds. Optionally writes the
identical output to `--out`.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\forge_stats.py
    backend\\.venv\\Scripts\\python.exe backend\\db\\forge_stats.py --seeds 11 7 23 --size medium --out stats.txt
"""
import argparse
import collections
import contextlib
import io
import json
import math
import os
import shutil
import statistics
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from shapely.geometry import Polygon  # noqa: E402

from db import sites, siting  # noqa: E402
from db.export_terrain import export_terrain_data  # noqa: E402
from db.map_generator import MapGenerator  # noqa: E402
from db.poi_generator import BIOME_LOCATIONS as _BIOME_LOCATIONS, POIGenerator  # noqa: E402

DEFAULT_SEEDS = (11, 7, 23)
DEFAULT_SIZE = "medium"
MAP_WIDTH = 1600
MAP_HEIGHT = 900
SIZE_PRESETS = {
    "tiny": 25,
    "small": 40,
    "medium": 60,
    "large": 100,
    "full": 100,
}
INN_TYPE = "Traveler's Inn"
TOWN_RADIUS_RANGE = (5.25, 7.5)
CITY_RADIUS_MIN = 9.0
EPS = 1e-6

WILD_BIOME_TYPES = frozenset(k for k in _BIOME_LOCATIONS if k != "Highland Pass")

ECON_LANDMARK_KINDS = sites.ECON_KINDS
KNOWN_MINE_ORES = ("Iron", "Copper", "Silver", "Gold", "Gemstone")
SEAT_FORMS_ORDER = ("joined", "citadel", "separate")


def _parse_seeds(pos_seeds, opt_seeds):
    raw = []
    if opt_seeds:
        for group in opt_seeds:
            for item in group:
                raw.extend(tok.strip() for tok in item.split(",") if tok.strip())
    if pos_seeds:
        for item in pos_seeds:
            raw.extend(tok.strip() for tok in item.split(",") if tok.strip())
    if not raw:
        return list(DEFAULT_SEEDS)
    out = []
    for tok in raw:
        try:
            out.append(int(tok))
        except ValueError as exc:
            raise SystemExit(f"Invalid seed {tok!r}: expected an integer") from exc
    return out


def _parse_size(size_arg):
    key = str(size_arg).strip().lower()
    if key in SIZE_PRESETS:
        return SIZE_PRESETS[key], key
    try:
        n = int(key)
    except ValueError as exc:
        valid = ", ".join(sorted(SIZE_PRESETS))
        raise SystemExit(f"Invalid --size {size_arg!r}: expected an integer or one of ({valid})") from exc
    if n < 2:
        raise SystemExit(f"Invalid --size {size_arg!r}: county count must be >= 2")
    return n, f"c{n}"


def _spearman(xs, ys):
    """Order-invariant Spearman rank correlation with average midranks for ties."""
    def _ranks(vs):
        idx = sorted(range(len(vs)), key=lambda i: vs[i])
        out = [0.0] * len(vs)
        i = 0
        while i < len(vs):
            j = i + 1
            while j < len(vs) and vs[idx[j]] == vs[idx[i]]:
                j += 1
            avg = 0.5 * (i + j - 1) + 1.0
            for k in range(i, j):
                out[idx[k]] = avg
            i = j
        return out

    if len(xs) < 2 or len(xs) != len(ys):
        return float("nan")
    rx, ry = _ranks(xs), _ranks(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx <= 0.0 or dy <= 0.0:
        return float("nan")
    return num / (dx * dy)


def _fmt_corr(val):
    if math.isnan(val):
        return "n/a"
    return f"{val:+.3f}"


def _percentile(sorted_vals, q):
    if not sorted_vals:
        return float("nan")
    n = len(sorted_vals)
    idx = min(n - 1, max(0, int(math.ceil(q * n)) - 1))
    return float(sorted_vals[idx])


def _format_table(headers, rows):
    str_headers = [str(h) for h in headers]
    str_rows = [[str(c) for c in r] for r in rows]
    widths = [len(h) for h in str_headers]
    for r in str_rows:
        for i, cell in enumerate(r):
            if len(cell) > widths[i]:
                widths[i] = len(cell)
    sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    hdr = "| " + " | ".join(h.ljust(widths[i]) for i, h in enumerate(str_headers)) + " |"
    lines = [sep, hdr, sep]
    for r in str_rows:
        lines.append("| " + " | ".join(r[i].ljust(widths[i]) for i in range(len(widths))) + " |")
    lines.append(sep)
    return "\n".join(lines)


def _forge_world_in_memory(seed, n_counties, terrain_dir):
    """Build one world in memory identically to siting_probe's end-to-end tier."""
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(
            width=MAP_WIDTH,
            height=MAP_HEIGHT,
            num_counties=n_counties,
            num_duchies=max(2, n_counties // 10),
            num_kingdoms=1,
            seed=seed,
        )
        nodes, edges = mg.generate()
        hf = export_terrain_data(mg, nodes, out_dir=terrain_dir)
        node_by_id = {n["id"]: n for n in nodes}
        seen_duchy = set()
        for e in edges:
            if (
                e["type"] == "CONTAINS"
                and node_by_id[e["from"]]["type"] == "Duchy"
                and node_by_id[e["to"]]["type"] == "County"
                and e["from"] not in seen_duchy
            ):
                seen_duchy.add(e["from"])
                cap_flag = "is_kingdom_capital" if len(seen_duchy) == 1 else "is_duchy_capital"
                node_by_id[e["to"]][cap_flag] = True
        poi_nodes, poi_edges = POIGenerator(nodes, edges, active_counties=set(), heightfield=hf).generate()
    return nodes, edges, poi_nodes, poi_edges


def _collect_world_stats(seed, n_counties, nodes, poi_nodes, poi_edges, edges=()):
    by_id = {n["id"]: n for n in nodes}
    for n in poi_nodes:
        by_id[n["id"]] = n

    counties = {n["id"]: n for n in nodes if n["type"] == "County"}
    river_county_ids = {
        ep
        for e in edges
        if e.get("type") == "HAS_RIVER"
        for ep in (e.get("from"), e.get("to"))
        if ep in counties
    }
    county_of = {}
    parent_of = {}
    for e in poi_edges:
        if e["type"] == "CONTAINS":
            parent_of[e["to"]] = e["from"]
            if e["from"] in counties:
                county_of[e["to"]] = e["from"]
    for child_id, par_id in sorted(parent_of.items()):
        if child_id not in county_of and par_id in county_of:
            county_of[child_id] = county_of[par_id]

    raw_areas = {}
    for cid in sorted(counties):
        c = counties[cid]
        poly_str = c.get("polygon")
        if poly_str:
            poly = Polygon(json.loads(poly_str)[0])
            raw_areas[cid] = float(siting._one_polygon(poly).area)
        else:
            raw_areas[cid] = 0.0

    pos_areas = sorted(a for a in raw_areas.values() if a > 0.0)
    median_area = float(statistics.median(pos_areas)) if pos_areas else 1.0

    per_county = {}
    for cid in sorted(counties):
        c_area = raw_areas[cid]
        rel_area = (c_area / median_area) if (c_area > 0.0 and median_area > 0.0) else 1.0
        per_county[cid] = {
            "cid": cid,
            "name": counties[cid].get("name", cid),
            "area": c_area,
            "rel_area": rel_area,
            "has_river": cid in river_county_ids or bool(counties[cid].get("has_river")),
            "wild": 0,
            "wild_river": 0,
            "wild_coast": 0,
            "wild_mountain": 0,
            "wild_other": 0,
            "landmarks": 0,
            "mines": 0,
            "iron_bogs": 0,
            "iron_bogs_vis": 0,
            "iron_bogs_hid": 0,
            "vein_mines": 0,
            "vein_mines_vis": 0,
            "vein_mines_hid": 0,
            "inns": 0,
            "settlements": 0,
            "villages": 0,
            "vis_econ_sites": 0,
            "landmark_kinds": collections.Counter(),
            "landmark_vis": collections.Counter(),
            "landmark_hid": collections.Counter(),
            "mine_ores": collections.Counter(),
            "mine_vis": collections.Counter(),
            "mine_hid": collections.Counter(),
        }

    fort_by_cid = {}
    settlements = []
    for n in poi_nodes:
        cid = county_of.get(n["id"])
        if cid not in per_county:
            continue
        rec = per_county[cid]
        ntype = n["type"]
        blob = n.get("blob") if isinstance(n.get("blob"), dict) else {}
        if ntype in WILD_BIOME_TYPES:
            rec["wild"] += 1
            if ntype in siting.RIVER_BIOMES:
                rec["wild_river"] += 1
            elif ntype in siting.COAST_BIOMES:
                rec["wild_coast"] += 1
            elif ntype in siting.MOUNTAIN_BIOMES:
                rec["wild_mountain"] += 1
            else:
                rec["wild_other"] += 1
        elif ntype == "Structure":
            par_id = parent_of.get(n["id"])
            par_type = by_id.get(par_id, {}).get("type")
            if par_type in WILD_BIOME_TYPES:
                rec["landmarks"] += 1
                kind = blob.get("kind") or "(unknown)"
                vis = sites.is_visible(blob, n["id"])
                rec["landmark_kinds"][kind] += 1
                if vis:
                    rec["landmark_vis"][kind] += 1
                else:
                    rec["landmark_hid"][kind] += 1
                if kind == "Iron Bog":
                    rec["iron_bogs"] += 1
                    if vis:
                        rec["iron_bogs_vis"] += 1
                    else:
                        rec["iron_bogs_hid"] += 1
                if kind in ECON_LANDMARK_KINDS and vis:
                    rec["vis_econ_sites"] += 1
        elif ntype == "Mine":
            rec["mines"] += 1
            ore = blob.get("ore") or "(unknown)"
            vis = sites.is_visible(blob, n["id"])
            rec["mine_ores"][ore] += 1
            if vis:
                rec["mine_vis"][ore] += 1
                rec["vis_econ_sites"] += 1
            else:
                rec["mine_hid"][ore] += 1
            if bool(blob.get("vein")):
                rec["vein_mines"] += 1
                if vis:
                    rec["vein_mines_vis"] += 1
                else:
                    rec["vein_mines_hid"] += 1
        elif ntype == INN_TYPE:
            rec["inns"] += 1
        elif ntype == "Settlement":
            rec["settlements"] += 1
            settlements.append((cid, n))
        elif ntype == "Village":
            rec["villages"] += 1
        elif ntype == "Fortification":
            fort_by_cid[cid] = n

    seat_rows = []
    town_records = []
    for cid, n in settlements:
        blob = n.get("blob") if isinstance(n.get("blob"), dict) else {}
        kind = blob.get("kind") or "Town"
        stg = blob.get("setting") if isinstance(blob.get("setting"), dict) else {}
        mr = stg.get("map_radius")
        mr_f = float(mr) if mr is not None else None
        if kind == "Town":
            town_records.append({
                "name": n.get("name", n["id"]),
                "seat": bool(blob.get("seat")),
                "map_radius": mr_f,
            })
        if bool(blob.get("seat")):
            form = blob.get("seat_form") or "separate"
            s_dist = blob.get("seat_dist")
            if s_dist is None and cid in fort_by_cid:
                f = fort_by_cid[cid]
                s_dist = math.hypot(n["x"] - f["x"], n["y"] - f["y"])
            s_dist_f = float(s_dist) if s_dist is not None else None
            ratio = (s_dist_f / mr_f) if (s_dist_f is not None and mr_f is not None and mr_f > 0.0) else None
            seat_rows.append({
                "cid": cid,
                "kind": kind,
                "seat_form": form,
                "seat_dist": s_dist_f,
                "map_radius": mr_f,
                "dist_over_radius": ratio,
            })

    return {
        "seed": seed,
        "target_counties": n_counties,
        "counties": [per_county[cid] for cid in sorted(per_county)],
        "seats": seat_rows,
        "towns": town_records,
    }


def _render_section(title, county_rows, seat_rows, town_rows):
    out = [title, "=" * len(title)]
    n_c = len(county_rows)
    if n_c == 0:
        out.append("No counties generated.\n")
        return "\n".join(out)

    areas = sorted(c["area"] for c in county_rows)
    a_min = areas[0]
    a_med = float(statistics.median(areas))
    a_max = areas[-1]
    out.append("\n1. County count and area (map units^2)")
    out.append(_format_table(
        ["counties", "area_min", "area_median", "area_max", "max/min", "max/median"],
        [[
            n_c,
            f"{a_min:.2f}",
            f"{a_med:.2f}",
            f"{a_max:.2f}",
            f"{(a_max / a_min) if a_min > 0 else float('nan'):.2f}",
            f"{(a_max / a_med) if a_med > 0 else float('nan'):.2f}",
        ]],
    ))

    out.append("\n2. Per-county POI counts and Spearman rank correlation with area")
    area_vec = [c["area"] for c in county_rows]
    rel_area_vec = [c["rel_area"] for c in county_rows]
    metric_specs = (
        ("wild", "wilderness_points"),
        ("landmarks", "landmark_structures"),
        ("mines", "mines"),
        ("iron_bogs", "iron_bogs"),
        ("vein_mines", "vein_mines"),
        ("inns", "inns"),
        ("settlements", "settlements"),
        ("villages", "villages"),
    )
    m_rows = []
    for key, label in metric_specs:
        vals = [c[key] for c in county_rows]
        s_vals = sorted(vals)
        m_rows.append([
            label,
            sum(vals),
            s_vals[0],
            f"{float(statistics.median(s_vals)):.1f}",
            s_vals[-1],
            _fmt_corr(_spearman(area_vec, vals)),
            _fmt_corr(_spearman(rel_area_vec, vals)),
        ])
    out.append(_format_table(
        ["metric", "total", "min", "median", "max", "spearman_area", "spearman_rel_area"],
        m_rows,
    ))

    tot_wild = sum(c["wild"] for c in county_rows)
    out.append("\n2b. Wilderness points by biome family")
    bf_rows = []
    for fam_key, fam_label in (
        ("wild_river", "river"),
        ("wild_coast", "coast"),
        ("wild_mountain", "mountain"),
        ("wild_other", "other"),
    ):
        fam_tot = sum(c[fam_key] for c in county_rows)
        fam_c = sum(1 for c in county_rows if c[fam_key] > 0)
        bf_rows.append([
            fam_label,
            fam_tot,
            f"{(100.0 * fam_tot / tot_wild):.1f}%" if tot_wild else "0.0%",
            fam_c,
            f"{100.0 * fam_c / n_c:.1f}%",
        ])
    bf_rows.append([
        "total",
        tot_wild,
        "100.0%" if tot_wild else "0.0%",
        sum(1 for c in county_rows if c["wild"] > 0),
        f"{100.0 * sum(1 for c in county_rows if c['wild'] > 0) / n_c:.1f}%",
    ])
    out.append(_format_table(
        ["biome_family", "points", "point_share", "counties_>=1", "county_share"],
        bf_rows,
    ))

    landmark_totals = collections.Counter()
    landmark_vis_totals = collections.Counter()
    landmark_hid_totals = collections.Counter()
    for c in county_rows:
        landmark_totals.update(c["landmark_kinds"])
        landmark_vis_totals.update(c["landmark_vis"])
        landmark_hid_totals.update(c["landmark_hid"])
    out.append("\n3a. Totals per landmark structure kind")
    lk_rows = []
    for kind, tot in sorted(landmark_totals.items(), key=lambda kv: (-kv[1], kv[0])):
        c_has = sum(1 for c in county_rows if c["landmark_kinds"][kind] > 0)
        lk_rows.append([
            kind,
            tot,
            landmark_vis_totals[kind],
            landmark_hid_totals[kind],
            c_has,
            f"{100.0 * c_has / n_c:.1f}%",
        ])
    if not lk_rows:
        lk_rows.append(["(none)", 0, 0, 0, 0, "0.0%"])
    out.append(_format_table(["landmark_kind", "total", "visible", "hidden", "counties_>=1", "county_share"], lk_rows))

    ore_totals = collections.Counter()
    ore_vis_totals = collections.Counter()
    ore_hid_totals = collections.Counter()
    for c in county_rows:
        ore_totals.update(c["mine_ores"])
        ore_vis_totals.update(c["mine_vis"])
        ore_hid_totals.update(c["mine_hid"])
    all_ores = list(KNOWN_MINE_ORES) + sorted(k for k in ore_totals if k not in KNOWN_MINE_ORES)
    out.append("\n3b. Totals per mine ore")
    ore_rows = []
    for ore in all_ores:
        tot = ore_totals[ore]
        c_has = sum(1 for c in county_rows if c["mine_ores"][ore] > 0)
        ore_rows.append([ore, tot, ore_vis_totals[ore], ore_hid_totals[ore], c_has, f"{100.0 * c_has / n_c:.1f}%"])
    vein_tot = sum(c["vein_mines"] for c in county_rows)
    vein_vis = sum(c["vein_mines_vis"] for c in county_rows)
    vein_hid = sum(c["vein_mines_hid"] for c in county_rows)
    vein_c_has = sum(1 for c in county_rows if c["vein_mines"] > 0)
    ore_rows.append(["Iron (vein)", vein_tot, vein_vis, vein_hid, vein_c_has, f"{100.0 * vein_c_has / n_c:.1f}%"])
    out.append(_format_table(["mine_ore", "total", "visible", "hidden", "counties_>=1", "county_share"], ore_rows))

    out.append("\n4. Counties holding >= 1 of each economically meaningful kind")
    econ_rows = []
    for kind in ECON_LANDMARK_KINDS:
        tot = landmark_totals[kind]
        c_has = sum(1 for c in county_rows if c["landmark_kinds"][kind] > 0)
        econ_rows.append([
            kind,
            "landmark",
            tot,
            landmark_vis_totals[kind],
            landmark_hid_totals[kind],
            c_has,
            f"{100.0 * c_has / n_c:.1f}%",
        ])
    for ore in all_ores:
        tot = ore_totals[ore]
        c_has = sum(1 for c in county_rows if c["mine_ores"][ore] > 0)
        econ_rows.append([
            f"{ore} Mine",
            "mine_ore",
            tot,
            ore_vis_totals[ore],
            ore_hid_totals[ore],
            c_has,
            f"{100.0 * c_has / n_c:.1f}%",
        ])
    econ_rows.append([
        "Iron Vein Mine",
        "vein_mine",
        vein_tot,
        vein_vis,
        vein_hid,
        vein_c_has,
        f"{100.0 * vein_c_has / n_c:.1f}%",
    ])
    out.append(_format_table(
        ["kind", "category", "total", "visible", "hidden", "counties_>=1", "county_share"],
        econ_rows,
    ))

    out.append("\n5. Seat forms (counts and shares, by Town and City)")
    sf_rows = []
    for charter_filter in ("Town", "City", "All"):
        sub = seat_rows if charter_filter == "All" else [s for s in seat_rows if s["kind"] == charter_filter]
        n_s = len(sub)
        counts = collections.Counter(s["seat_form"] for s in sub)
        j_c = counts["joined"]
        c_c = counts["citadel"]
        s_c = counts["separate"]
        sf_rows.append([
            charter_filter,
            n_s,
            j_c,
            f"{(100.0 * j_c / n_s):.1f}%" if n_s else "0.0%",
            c_c,
            f"{(100.0 * c_c / n_s):.1f}%" if n_s else "0.0%",
            s_c,
            f"{(100.0 * s_c / n_s):.1f}%" if n_s else "0.0%",
        ])
    out.append(_format_table(
        ["charter", "seats", "joined", "joined_%", "citadel", "citadel_%", "separate", "separate_%"],
        sf_rows,
    ))

    out.append("\n6. Distribution of seat_dist / map_radius per seat form")
    dist_rows = []
    extra_forms = sorted({s["seat_form"] for s in seat_rows if s["seat_form"] not in SEAT_FORMS_ORDER})
    for form in list(SEAT_FORMS_ORDER) + extra_forms + ["all"]:
        vals = sorted(
            s["dist_over_radius"]
            for s in seat_rows
            if s["dist_over_radius"] is not None and (form == "all" or s["seat_form"] == form)
        )
        if vals:
            dist_rows.append([
                form,
                len(vals),
                f"{vals[0]:.3f}",
                f"{_percentile(vals, 0.10):.3f}",
                f"{float(statistics.median(vals)):.3f}",
                f"{_percentile(vals, 0.90):.3f}",
                f"{vals[-1]:.3f}",
            ])
        else:
            dist_rows.append([form, 0, "n/a", "n/a", "n/a", "n/a", "n/a"])
    out.append(_format_table(["seat_form", "n", "min", "p10", "median", "p90", "max"], dist_rows))

    out.append("\n7. Town map_radius check and economic-site coverage")
    n_towns = len(town_rows)
    city_sized_towns = sum(
        1 for t in town_rows if t["map_radius"] is not None and t["map_radius"] >= CITY_RADIUS_MIN - EPS
    )
    out_of_band_towns = sum(
        1
        for t in town_rows
        if t["map_radius"] is None
        or not (TOWN_RADIUS_RANGE[0] - EPS <= t["map_radius"] <= TOWN_RADIUS_RANGE[1] + EPS)
    )
    no_econ_counties = sum(
        1
        for c in county_rows
        if c["mines"] == 0 and sum(c["landmark_kinds"][k] for k in ECON_LANDMARK_KINDS) == 0
    )
    no_vis_econ_counties = sum(1 for c in county_rows if c["vis_econ_sites"] == 0)
    no_econ_landmarks = sum(
        1 for c in county_rows if sum(c["landmark_kinds"][k] for k in ECON_LANDMARK_KINDS) == 0
    )
    no_mines = sum(1 for c in county_rows if c["mines"] == 0)
    n_river_counties = sum(1 for c in county_rows if c["has_river"])
    river_no_pt = sum(1 for c in county_rows if c["has_river"] and c["wild_river"] == 0)
    out.append(_format_table(
        ["check", "count", "denominator", "share"],
        [
            [
                f"Towns with city-sized map_radius (>= {CITY_RADIUS_MIN:.1f})",
                city_sized_towns,
                n_towns,
                f"{(100.0 * city_sized_towns / n_towns):.1f}%" if n_towns else "0.0%",
            ],
            [
                f"Towns outside Town map_radius band ({TOWN_RADIUS_RANGE[0]:.2f}-{TOWN_RADIUS_RANGE[1]:.2f})",
                out_of_band_towns,
                n_towns,
                f"{(100.0 * out_of_band_towns / n_towns):.1f}%" if n_towns else "0.0%",
            ],
            [
                "Counties with no economic site at all (0 econ landmarks & 0 mines)",
                no_econ_counties,
                n_c,
                f"{100.0 * no_econ_counties / n_c:.1f}%",
            ],
            [
                "Counties with no visible economic site",
                no_vis_econ_counties,
                n_c,
                f"{100.0 * no_vis_econ_counties / n_c:.1f}%",
            ],
            [
                "Counties with 0 economic landmark structures",
                no_econ_landmarks,
                n_c,
                f"{100.0 * no_econ_landmarks / n_c:.1f}%",
            ],
            [
                "Counties with 0 mines",
                no_mines,
                n_c,
                f"{100.0 * no_mines / n_c:.1f}%",
            ],
            [
                "Counties with a river that have no river point",
                river_no_pt,
                n_river_counties,
                f"{(100.0 * river_no_pt / n_river_counties):.1f}%" if n_river_counties else "0.0%",
            ],
        ],
    ))
    out.append("")
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description="In-memory world forge statistics (Package P1).")
    parser.add_argument("pos_seeds", nargs="*", help="Optional integer world seeds.")
    parser.add_argument(
        "--seeds",
        "--seed",
        dest="opt_seeds",
        nargs="+",
        action="append",
        help="World seeds (space- or comma-separated integers; default: 11 7 23).",
    )
    parser.add_argument(
        "--size",
        "--counties",
        dest="size",
        default=DEFAULT_SIZE,
        help="World size preset (tiny=25, small=40, medium=60, large=100) or integer county count.",
    )
    parser.add_argument("--out", default=None, help="Optional path to write the plain-text tables.")
    args = parser.parse_args(argv)

    seeds = _parse_seeds(args.pos_seeds, args.opt_seeds)
    n_counties, size_label = _parse_size(args.size)

    base_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work_dir = tempfile.mkdtemp(prefix="forge_stats_", dir=base_work if (base_work and os.path.isdir(base_work)) else None)
    try:
        worlds = []
        for idx, seed in enumerate(seeds):
            t_dir = os.path.join(work_dir, f"terrain_{idx}_s{seed}_c{n_counties}")
            nodes, edges, poi_nodes, poi_edges = _forge_world_in_memory(seed, n_counties, t_dir)
            shutil.rmtree(t_dir, ignore_errors=True)
            worlds.append(_collect_world_stats(seed, n_counties, nodes, poi_nodes, poi_edges, edges=edges))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    sections = [
        f"FORGE STATISTICS -- seeds={seeds}, size={size_label} (target_counties={n_counties}, map={MAP_WIDTH}x{MAP_HEIGHT})",
        "",
    ]
    for idx, w in enumerate(worlds, start=1):
        sections.append(_render_section(
            f"WORLD {idx}/{len(worlds)} -- seed={w['seed']}, size={size_label} (target_counties={w['target_counties']})",
            w["counties"],
            w["seats"],
            w["towns"],
        ))

    pooled_counties = [c for w in worlds for c in w["counties"]]
    pooled_seats = [s for w in worlds for s in w["seats"]]
    pooled_towns = [t for w in worlds for t in w["towns"]]
    sections.append(_render_section(
        f"POOLED -- {len(worlds)} world(s), seeds={seeds}, size={size_label} (target_counties={n_counties})",
        pooled_counties,
        pooled_seats,
        pooled_towns,
    ))

    report = "\n".join(sections).rstrip() + "\n"
    sys.stdout.write(report)
    if args.out:
        out_abs = os.path.abspath(args.out)
        out_parent = os.path.dirname(out_abs)
        if out_parent:
            os.makedirs(out_parent, exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            fh.write(report)


if __name__ == "__main__":
    main()
