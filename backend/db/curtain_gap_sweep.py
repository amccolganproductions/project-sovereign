"""curtain_gap_sweep.py — does every curtain run meet what it runs to?

NOT a probe (run_probes never picks it up): no world, no conn, no Kuzu. Like
castle_windows_sweep it reads cached layouts and plans (plain JSON,
read-only) and solves plans in memory, and measures, for every end of every
curtain run, the GAP between that end and the nearest drum, gatehouse or other
run — a gap anyone can walk through (the user, 2026-09-25, of Far Mere Keep:
"in the top left corner tower I don't think the walls currently connect,
leaving a gap for invaders to enter!").

Two curtain sources, as the client draws them:

  template   the grounds template's ring (castle_grounds): the "Curtain Wall"
             lots' ends against the "Tower" drums (radius (w + l) / 4) and the
             gatehouse's rect — AS SERVED (castle_grounds.serve_grounds_layout
             mends a cached ring at serve time), or as cached with --raw;
  massing    a walled plan's own curtain: its `wall` blocks read back into
             runs (castle_moat.wall_runs, settlementBuildings.wallRuns
             verbatim) against the SERVED massing (db/keep_dims.serve_keep):
             every other block's outline as drawn (a polygon tower at its
             served radius, a drum, a turned or plain box) and every other run.

A run's end is its centreline's end, where the data puts it (the client draws
a massing run 0.1 m further into each end; the template's not at all). Its gap
is the distance from that point to the nearest solid, 0 when it lies on or in
one. Gaps over --tol (0.05 m) are printed, one line each.

Also: with --moat, every moated castle's served moat (castle_moat) is checked
— no curtain part inside the water (the drums' feet inside the inner lip), no
road but the king's road in the water, every lot out of it.

Run from backend/ with the MAIN checkout's venv:

    ../backend/.venv/Scripts/python.exe -m db.curtain_gap_sweep --n 6
        [--dir <a world name, world dir or tier3 dir>] ... [--raw] [--old-template]
        [--no-solve] [--only long_house,h_plan] [--moat]

--old-template rebuilds the solved plans' template rings with the formula
before 2026-09-25 (runs scaled with k), to show what the mend closed.
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import math
import os
import sys
from collections import Counter

if __package__ in (None, ""):  # script mode
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TOL = 0.05


def _old_template(layout):
    """The ring as castle_grounds laid it before the mend: runs scaled with k."""
    k = float(layout["size"]) / 100.0
    c = float(layout["size"]) / 2.0
    old = {0: (32.75 * k, 17 * k, 24.5 * k), 1: (67.25 * k, 17 * k, 24.5 * k),
           2: (c, 83 * k, 59 * k), 3: (17 * k, c, 59 * k), 4: (83 * k, c, 59 * k)}
    out = dict(layout)
    blds = [dict(b) for b in layout["buildings"]]
    n = 0
    for b in blds:
        if b.get("shape") == "wall" and b.get("name") == "Curtain Wall":
            x, z, ln = old[n]
            b["x"], b["z"], b["w"] = x, z, ln
            n += 1
    out["buildings"] = blds
    return out


def template_gaps(layout):
    """[(label, gap)] for every end of every template run."""
    from shapely.geometry import Point

    from db.castle_grounds import _run_axis
    from db.castle_moat import _lot_rect

    blds = layout.get("buildings") or []
    walls = [b for b in blds if b.get("shape") == "wall" and b.get("name") == "Curtain Wall"]
    if not walls:
        return None
    solids = []
    for b in blds:
        if b.get("shape") == "tower" and b.get("name") == "Tower":
            solids.append(("tower", Point(float(b["x"]), float(b["z"])).buffer((float(b["w"]) + float(b["l"])) / 4.0, quad_segs=64)))
        elif b.get("shape") == "gate":
            solids.append(("gate", _lot_rect(b)))
    for i, w in enumerate(walls):
        solids.append((f"wall{i}", _lot_rect(w)))
    out = []
    size = float(layout.get("size") or 100.0)
    for i, w in enumerate(walls):
        (ux, uz), ln, _T = _run_axis(w)
        for s in (-1, 1):
            ex, ez = float(w["x"]) + s * ux * ln / 2.0, float(w["z"]) + s * uz * ln / 2.0
            p = Point(ex, ez)
            best = min((g.distance(p), nm) for nm, g in solids if nm != f"wall{i}")
            corner = ("N" if ez > size / 2.0 else "S") + ("E" if ex > size / 2.0 else "W")
            out.append((f"run {i} ({corner} end {'+' if s > 0 else '-'}) to {best[1]}", best[0]))
    return out


def massing_gaps(plan):
    """[(label, gap)] for every end of every run of a walled plan's curtain,
    against the SERVED massing: the runs as settlementBuildings.wallRuns reads
    them back from the plan's boxes (castle_moat.wall_runs), each measured to
    where the data ends it (the client draws a run 0.1 m further into each
    end: this is the stricter reading)."""
    from db import keep_dims as kd
    from db.castle_moat import _block_shape, wall_runs

    massing = plan.get("massing") or []
    if not any(m.get("kind") == "wall" for m in massing):
        return None
    with contextlib.redirect_stdout(io.StringIO()):
        sv = kd.serve_keep(plan)
    served = sv["massing"] if sv else massing
    walls = [m for m in served if m.get("kind") == "wall"]
    solids = []
    for m in served:
        g = _block_shape(m, foot=False)
        if g is not None and not g.is_empty:
            solids.append((m.get("kind"), g))
    runs = wall_runs(walls)
    bodies = []
    for a, b, T, _h in runs:
        # the run's own body, with no extension at its ends
        from shapely.geometry import LineString
        bodies.append(LineString([a, b]).buffer(T / 2.0, cap_style="flat") if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6 else None)
    out = []
    from db.castle_moat import end_chunk
    for i, (a, b, T, _h) in enumerate(runs):
        for s, (ex, ey) in ((-1, a), (1, b)):
            # the run's last stretch (its end face and a thickness behind it):
            # an end that runs on through another run (a sharp corner read
            # from a staircase crosses its neighbour) meets it all the same
            chunk = end_chunk(a, b, T, s > 0)
            if chunk is None:
                continue
            cands = [(g.distance(chunk), nm) for nm, g in solids]
            cands += [(g.distance(chunk), f"run{j}") for j, g in enumerate(bodies) if j != i and g is not None]
            if not cands:
                continue
            best = min(cands)
            corner = ("N" if ey > 0 else "S") + ("E" if ex > 0 else "W")
            out.append((f"run {i} ({corner} end {'+' if s > 0 else '-'}) to {best[1]}", best[0]))
    return out


def moat_faults(layout, plan):
    """[fault] for a moated castle's served moat (serve_grounds_layout)."""
    from shapely.geometry import Point

    from db.castle_grounds import keep_exterior_door, serve_grounds_layout
    from db.castle_moat import _lot_rect, _seg, massing_parts, template_curtain, _template_parts, water_shape

    if not (plan and (plan.get("style") or {}).get("moat")):
        return None
    from db import keep_dims as kd
    with contextlib.redirect_stdout(io.StringIO()):
        sv = kd.serve_keep(plan) if plan.get("massing") else None
    keep = next((b for b in layout["buildings"] if b.get("name") == "Keep"), None)
    km = sv["massing"] if sv else (keep or {}).get("massing")
    door = None
    if keep and isinstance(keep.get("entrance"), (list, tuple)):
        o = keep_exterior_door(keep["entrance"], km)
        if o:
            door = (float(keep["x"]) + o[0], float(keep["z"]) + o[1])
    served = serve_grounds_layout(layout, plan, km, door)
    m = served.get("moat")
    if m is None:
        return ["no moat served"]
    water = water_shape(m)
    faults = []
    tc = template_curtain(served["buildings"])
    parts = _template_parts(tc, float(layout["size"])) if tc else massing_parts(keep, km)
    for g in parts:
        if g.intersects(water):
            faults.append(f"curtain foot in the water ({g.intersection(water).area:.2f} m2)")
            break
    for b in served["buildings"]:
        if b.get("shape") in ("wall", "tower", "gate", "moat") or b.get("name") == "Keep":
            continue
        if _lot_rect(b).intersects(water):
            faults.append(f"lot {b.get('name')} in the water")
    for r in served["roads"]:
        if r.get("type") == "kings_road":
            continue
        if _seg(r).intersects(water):
            faults.append(f"a {r.get('type')} runs into the water")
    kings = [r for r in served["roads"] if r.get("type") == "kings_road"]
    if kings and not m["bridges"]:
        faults.append("the king's road has no bridge")
    for r in kings:
        seg = _seg(r)
        wet = seg.intersection(water)
        if wet.is_empty:
            continue
        covered = any(Point(pt).distance(_seg({"x1": b["x1"], "z1": b["z1"], "x2": b["x2"], "z2": b["z2"]})) < 0.3
                      for b in m["bridges"] for pt in (wet.coords[0], wet.coords[-1])) \
            if hasattr(wet, "coords") else True
        if not covered:
            faults.append("the king's road crosses water with no bridge over it")
    return faults


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=6, help="solved plans per archetype and tier")
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--dir", action="append", default=[], help="a world name, world dir or tier3 dir (repeatable)")
    ap.add_argument("--only", default=None, help="comma list of archetype names")
    ap.add_argument("--no-solve", action="store_true", help="only the cached layouts and plans")
    ap.add_argument("--raw", action="store_true",
                    help="measure cached template rings as stored (no serve-time mend)")
    ap.add_argument("--old-template", action="store_true", help="solved plans' rings by the pre-mend formula")
    ap.add_argument("--moat", action="store_true", help="also check every moated castle's served moat")
    ap.add_argument("--tol", type=float, default=TOL)
    a = ap.parse_args(argv)

    from db.castle_grounds import build_castle_grounds_layout, serve_grounds_layout

    cases = []   # (label, layout or None, plan or None)
    only = set(a.only.split(",")) if a.only else None
    for d in a.dir:
        from db.castle_grammar.sketch import resolve_plan_dir
        root = resolve_plan_dir(d)
        for lp in sorted(glob.glob(os.path.join(root, "*_layout.json"))):
            fid = os.path.basename(lp)[:-len("_layout.json")]
            try:
                with open(lp, "r", encoding="utf-8") as f:
                    layout = json.load(f)
            except (OSError, ValueError):
                continue
            if layout.get("kind") != "castle_grounds":
                continue
            plan = None
            pp = os.path.join(root, fid + "_plan.json")
            if os.path.exists(pp):
                with open(pp, "r", encoding="utf-8") as f:
                    plan = json.load(f)
            if only and (plan or {}).get("archetype") not in only:
                continue
            cases.append((f"cached {os.path.basename(root.rstrip(os.sep + '/'))[:10]}/{fid[:12]} "
                          f"{(plan or {}).get('archetype')}", layout, plan, True))
    if not a.no_solve:
        from db.castle_grammar import assemble
        from db.keep_dims_sweep import solve_forced
        from db.test_castle_plan import fake_manifest
        for tier in sorted(assemble.REGISTRY):
            for name, _w, fn in assemble.archetypes_for(tier):
                if only and name not in only:
                    continue
                for kk in range(a.n):
                    seed = a.seed0 + kk
                    fid = f"sweep_{tier}_{name}_{seed}"
                    with contextlib.redirect_stdout(io.StringIO()):
                        p = solve_forced(tier, fn, fid, fake_manifest(tier, seed))
                        layout = build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p) if p is not None else None
                    if p is None:
                        continue
                    if a.old_template and layout is not None:
                        layout = _old_template(layout)
                    cases.append((f"solved T{tier} {name} {seed}", layout, p, False))

    tally = Counter()
    worst = Counter()
    open_ends = 0
    measured = 0
    moat_n = 0
    moat_bad = 0
    for label, layout, plan, cached in cases:
        if layout is not None:
            lay = layout if (a.raw and cached) or a.old_template else serve_grounds_layout(layout, plan)
            g = template_gaps(lay)
            if g is not None:
                tally["template castles"] += 1
                for what, gap in g:
                    measured += 1
                    tally["template ends"] += 1
                    if gap > a.tol:
                        open_ends += 1
                        tally["template open"] += 1
                        worst["template"] = max(worst["template"], round(gap * 1000))
                        print(f"GAP {gap:6.3f} m  template  {label}: {what}")
        if plan is not None and plan.get("curtain"):
            g = massing_gaps(plan)
            if g is not None:
                tally["walled plans"] += 1
                for what, gap in g:
                    measured += 1
                    tally["massing ends"] += 1
                    if gap > a.tol:
                        open_ends += 1
                        tally["massing open"] += 1
                        worst["massing"] = max(worst["massing"], round(gap * 1000))
                        print(f"GAP {gap:6.3f} m  massing   {label}: {what}")
        if a.moat and layout is not None and plan is not None and (plan.get("style") or {}).get("moat"):
            moat_n += 1
            faults = moat_faults(layout, plan)
            if faults:
                moat_bad += 1
                for f in faults:
                    print(f"MOAT {label}: {f}")
    print(f"\n{len(cases)} castles; {tally['template castles']} template rings "
          f"({tally['template ends']} run ends, {tally['template open']} open > {a.tol} m, worst "
          f"{worst['template'] / 1000:.3f} m); {tally['walled plans']} walled plans "
          f"({tally['massing ends']} run ends, {tally['massing open']} open, worst {worst['massing'] / 1000:.3f} m)"
          + (" [cached rings as stored]" if a.raw else "")
          + (" [solved rings by the OLD formula]" if a.old_template else ""))
    if a.moat:
        print(f"moats: {moat_n} moated castles, {moat_bad} with a fault")
    return 1 if open_ends or moat_bad else 0


if __name__ == "__main__":
    sys.exit(main())
