"""Town layout v2 bench (town-layout epic, phase B1): real places of a real world, drawn as plans.

    backend/.venv/Scripts/python.exe backend/db/town_plan_bench.py <settings.json> <out_dir> [--all-png]

<settings.json>: a list of places as logs/townlay/settings_greyrockgard.json holds them
({id, name, type, kind, seat, flags, setting}). Picks a spread (>= 6 villages, >= 8 towns, every
city) covering river / coast / hills / woods / mountains / seat / road counts, writes one PNG each
and index.json (the facts that drove each plan, timing, counts, unplaced items, notes). Then
generates EVERY place (no PNG), prints the archetype histogram and the timing by kind, and exits
non-zero when any layout breaks an invariant (town_plan.validate_layout).

No world DB, no Kuzu: the settings file is the only input. Writes only under <out_dir>.
"""
import json
import os
import statistics
import sys
import time
from collections import Counter

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import town_plan as tp  # noqa: E402
from db.town_plan_render import render_plan  # noqa: E402


def tags_of(p):
    s = p["setting"]
    R = s["map_radius"]
    t = set()
    rv = s.get("river")
    if rv and rv.get("through"):
        t.add("river")
    co = s.get("coast")
    if co and co.get("dist") is not None and co["dist"] < 0.8 * R:
        t.add("coast")
    if s.get("on_hills"):
        t.add("hills")
    if (s.get("woods") or {}).get("density", 0) > 0.3:
        t.add("woods")
    mt = s.get("mountains")
    if mt and mt.get("dist") is not None and mt["dist"] < 20:
        t.add("mountains")
    if p.get("seat"):
        t.add("seat")
    if s.get("kings_road") == "through":
        t.add("kings")
    n = len(s.get("roads") or [])
    t.add("roads1" if n <= 1 else "roads2" if n == 2 else "roads3-4" if n <= 4 else "roads5+")
    if not (t & {"river", "coast", "hills", "woods", "mountains"}):
        t.add("plain")
    return t


WANT = {
    "Village": ["river", "coast", "hills", "woods", "mountains", "plain", "roads1", "roads2",
                "roads5+", "kings"],
    "Town": ["river", "coast", "hills", "woods", "mountains", "seat", "plain", "roads2",
             "roads5+", "kings", "roads3-4"],
}


def pick(places):
    out = []
    for kind, want in WANT.items():
        pool = sorted([p for p in places if p["kind"] == kind], key=lambda p: p["id"])
        chosen = []
        covered = Counter()
        for tag in want:
            if covered[tag]:
                continue
            best = None
            for p in pool:
                if p in chosen:
                    continue
                tg = tags_of(p)
                if tag not in tg:
                    continue
                gain = len([x for x in tg if x in want and not covered[x]])
                if best is None or gain > best[0]:
                    best = (gain, p)
            if best:
                chosen.append(best[1])
                for x in tags_of(best[1]):
                    covered[x] += 1
        # a second of the interesting sites, then make up the minimum count
        for tag in (("river", "seat", "coast", "hills") if kind == "Town" else ("river", "plain", "woods")):
            for p in pool:
                if p not in chosen and tag in tags_of(p):
                    chosen.append(p)
                    break
        need = {"Village": 7, "Town": 10}[kind]
        for p in pool[::7]:
            if len(chosen) >= need:
                break
            if p not in chosen:
                chosen.append(p)
        out.extend(chosen)
    out.extend(sorted([p for p in places if p["kind"] == "City"], key=lambda p: p["id"]))
    return out


def facts(p):
    s = p["setting"]
    rv = s.get("river") or None
    co = s.get("coast") or None
    return {
        "map_radius": s.get("map_radius"),
        "seat": p.get("seat"),
        "site": s.get("site"),
        "roads": [[r["bearing_deg"], r["class"]] for r in s.get("roads") or []],
        "kings_road": s.get("kings_road"),
        "river": ({"through": rv.get("through"), "dist": rv.get("dist"), "width_world": rv.get("width"),
                   "width_m": round(min(60.0, max(6.0, tp.RIVER_W_M[0] + tp.RIVER_W_M[1] * (float(rv.get("width") or 1.5) - tp.RIVER_W_M[2])), ), 1),
                   "flow": rv.get("flow_bearing_deg"),
                   "crossings": [c["bearing_deg"] for c in rv.get("crossings") or []]} if rv else None),
        "coast": ({"dist": co.get("dist"), "bearing": co.get("bearing_deg"), "kind": co.get("kind"),
                   "lake": co.get("lake")} if co else None),
        "relief": s.get("relief"),
        "on_hills": s.get("on_hills"),
        "woods": (s.get("woods") or {}).get("density"),
        "woods_by_octant": (s.get("woods") or {}).get("by_octant"),
        "mountains": s.get("mountains"),
        "tags": sorted(tags_of(p)),
    }


def counts(lay):
    b = lay["buildings"]
    out = {
        "buildings_built": sum(1 for x in b if x["plot_state"] == "built"),
        "buildings_spare": sum(1 for x in b if x["plot_state"] == "spare"),
        "row_touching": sum(1 for x in b if x["row_touch"]["left"] or x["row_touch"]["right"]),
        "plots": len(lay["plots"]),
        "road_segments": len(lay["roads"]),
        "road_types": dict(Counter(r["type"] for r in lay["roads"])),
        "crossings": [c["kind"] for c in lay["crossings"]],
        "gates": len((lay.get("walls") or {}).get("gates") or []),
        "walls": ((lay.get("walls") or {}).get("kind") if (lay.get("walls") or {}).get("built", True) else None),
        "walls_dormant": bool((lay.get("walls") or {}).get("built", True) is False),   # (P4b: the unbuilt line)
        "greens": len(lay["greens"]),
    }
    # the v2.1 contract keys, counted when the layout carries them (an older generator emits none)
    form = (lay.get("walls") or {}).get("form")
    if form:
        out["walls_form"] = form
    if lay.get("landform"):
        out["landform"] = lay["landform"]
    # (fix round C: a loop is the river_loop feature the layout carries; there is no `loops` key)
    nl = sum(1 for f in lay.get("features") or [] if f.get("kind") == "river_loop")
    if nl:
        out["loops"] = nl
    return out


def setting_of(p):
    st = dict(p["setting"])
    st["seat"] = p.get("seat")
    return st


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    src, out = argv[1], argv[2]
    all_png = "--all-png" in argv
    os.makedirs(out, exist_ok=True)
    places = json.load(open(src, encoding="utf-8"))
    sample = places if all_png else pick(places)
    # one drawn place for every archetype the world produces (the picks may miss a rare one)
    if not all_png:
        seen = set()
        for p in places:
            st = setting_of(p)
            P = tp._Plan(p["id"], p["kind"], st, [], None)
            P._seat_flag = bool(st.get("seat"))
            P.force_arch = p.get("archetype")
            P.site()
            P.coast_facts()
            P.river_facts()
            P.choose_archetype()
            a = P.arch
            if a == "river_loop":
                a = "river_loop?"        # may fall back to a bridge town when the loop will not fit
            p["_arch"] = a
        have = set()
        for p in sample:
            have.add(p.get("_arch"))
        for p in sorted(places, key=lambda q: q["id"]):
            if p["_arch"] not in have:
                have.add(p["_arch"])
                sample.append(p)
    index = []
    breaches = {}
    print("bench: %d places drawn, %d generated" % (len(sample), len(places)))
    for p in sample:
        st = setting_of(p)
        roster = tp.charter_roster(p["id"], p["kind"], st)
        t0 = time.perf_counter()
        try:
            lay = tp.generate_town_layout(p["id"], p["kind"], st, roster, archetype=p.get("archetype"))
            t1 = time.perf_counter()
            lay2, hf = tp.generate_town_layout(p["id"], p["kind"], st, roster, heightfield=True,
                                               archetype=p.get("archetype"))
            t2 = time.perf_counter()
        except Exception as ex:
            import traceback
            breaches[p["name"]] = ["CRASH %r" % ex] + traceback.format_exc().splitlines()[-6:]
            print("  %-28s CRASH %r" % (p["name"], ex))
            continue
        errs = tp.validate_layout(lay, st, roster)
        if json.dumps(lay, sort_keys=True) != json.dumps(lay2, sort_keys=True):
            errs.append("not deterministic (two runs differ)")
        if errs:
            breaches[p["name"]] = errs
        fn = os.path.join(out, "%s_%s.png" % (p["kind"].lower(), p["name"].replace(" ", "_")))
        sub = "%s | %s | %s | %d roads%s" % (p["kind"], lay["archetype"], lay["archetype_why"],
                                             len(st.get("roads") or []),
                                             " | KING'S ROAD through" if st.get("kings_road") == "through" else "")
        render_plan(lay, fn, hf, title=p["name"], subtitle=sub)
        entry = {"label": p["label"]} if p.get("label") else {}
        if p.get("archetype"):
            entry["asked_archetype"] = p["archetype"]
        index.append({**entry, "id": p["id"], "name": p["name"], "kind": p["kind"], "archetype": lay["archetype"],
                      "archetype_fits": lay["archetype_fits"], "why": lay["archetype_why"],
                      "facts": facts(p), "ms_layout": round((t1 - t0) * 1000, 1),
                      "ms_with_heightfield": round((t2 - t1) * 1000, 1), "counts": counts(lay),
                      "unplaced": lay["unplaced"], "notes": lay["notes"], "breaches": errs,
                      "png": os.path.abspath(fn)})
        print("  %-28s %-7s %-18s %6.0f ms  %3d bldgs  %s" % (p["name"], p["kind"], lay["archetype"],
                                                            (t1 - t0) * 1000, len(lay["buildings"]),
                                                            ("BREACH x%d" % len(errs)) if errs else "ok"))
    # every place, no picture
    hist = Counter()
    wform, landf, nloops = Counter(), Counter(), 0
    hist_kind = {"Village": Counter(), "Town": Counter(), "City": Counter()}
    times = {"Village": [], "Town": [], "City": []}
    for p in places:
        st = setting_of(p)
        roster = tp.charter_roster(p["id"], p["kind"], st)
        t0 = time.perf_counter()
        try:
            lay = tp.generate_town_layout(p["id"], p["kind"], st, roster, archetype=p.get("archetype"))
        except Exception as ex:  # a crash is a breach, reported with the rest
            import traceback
            breaches[p["name"]] = ["CRASH %r" % ex] + traceback.format_exc().splitlines()[-6:]
            continue
        dt = (time.perf_counter() - t0) * 1000
        times[p["kind"]].append(dt)
        hist[lay["archetype"]] += 1
        if (lay.get("walls") or {}).get("form"):
            wform[lay["walls"]["form"]] += 1
        if lay.get("landform"):
            landf[lay["landform"]] += 1
        nloops += sum(1 for f in lay.get("features") or [] if f.get("kind") == "river_loop")
        hist_kind[p["kind"]][lay["archetype"]] += 1
        errs = tp.validate_layout(lay, st, roster)
        if errs:
            breaches.setdefault(p["name"], errs)
    print("\narchetypes over all %d places:" % len(places))
    for k in ("Village", "Town", "City"):
        print("  %-8s %s" % (k, ", ".join("%s %d" % kv for kv in hist_kind[k].most_common())))
    print("timing (layout only, ms):")
    tim = {}
    for k, v in times.items():
        if v:
            v = sorted(v)
            tim[k] = {"n": len(v), "median": round(statistics.median(v), 1),
                      "p90": round(v[int(0.9 * (len(v) - 1))], 1), "max": round(v[-1], 1)}
            print("  %-8s n=%d median %.0f  p90 %.0f  max %.0f" % (k, len(v), tim[k]["median"], tim[k]["p90"], tim[k]["max"]))
    summary = {"histogram": dict(hist), "histogram_by_kind": {k: dict(v) for k, v in hist_kind.items()},
               "timing_ms": tim, "breaches": breaches}
    if wform:
        summary["walls_form"] = dict(wform)
    if landf:
        summary["landform"] = dict(landf)
    if nloops:
        summary["loops"] = nloops
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"places": index, "all": summary}, f, indent=1)
    print("index:", os.path.abspath(os.path.join(out, "index.json")))
    if breaches:
        print("\nINVARIANT BREACHES in %d places:" % len(breaches))
        for name, errs in sorted(breaches.items()):
            print("  %s:" % name)
            for e in errs[:8]:
                print("     ", e)
        return 1
    print("\nno invariant breaches")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
