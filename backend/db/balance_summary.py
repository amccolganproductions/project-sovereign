"""
balance_summary.py - read balance_sim.py run directories, write a summary.json
into each and a compare.json of variant-vs-base, paired per title.

    python backend/db/balance_summary.py <run dir> [<run dir> ...]
        [--base <run dir>] [--noise <second base run dir>] [--out compare.json]

  * every run dir gets summary.json (NPC Count titles only; player rows are
    read but never counted - their paths are player-only).
  * with --base, every other run is compared against it: the same title, the
    same world, the same keyed rolls, so (variant - base) per title is close to
    causal. Reported per group (the variant's arms, from meta.json) with mean,
    median, sd, n, a paired t, and the share of titles that moved the same way;
    and as a contrast between arms (e.g. stw18 minus stw3: a difference of the
    per-title differences).
  * --noise names a SECOND base run: (noise - base) per title is the floor the
    effect must beat. The ratio |mean effect| / noise-sd is printed.
  * two cuts are reported: all paired titles, and `stable` - titles whose
    holder is the same at the end of both runs (a succession on one side only
    is a different ruler, not the lever).

Standard library only. Read-only on the run dirs apart from summary.json.
"""
import argparse
import csv
import json
import math
import os
import statistics as st
import sys


def num(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except ValueError:
        return None


def load_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_run(d):
    meta = {}
    p = os.path.join(d, "meta.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            meta = json.load(f)
    events = []
    p = os.path.join(d, "events.jsonl")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        pass
    return {
        "dir": d, "meta": meta, "events": events,
        "monthly": load_csv(os.path.join(d, "monthly.csv")),
        "world": load_csv(os.path.join(d, "world_monthly.csv")),
        "flows": load_csv(os.path.join(d, "money_flows.csv")),
        "prices": load_csv(os.path.join(d, "prices.csv")),
    }


def pct(vals, p):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def dist(vals):
    vals = [x for x in vals if x is not None]
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "mean": round(st.mean(vals), 2),
            "median": round(st.median(vals), 2), "p10": round(pct(vals, 0.1), 2),
            "p90": round(pct(vals, 0.9), 2), "min": min(vals), "max": max(vals)}


def months_of(run):
    ms = []
    for r in run["monthly"]:
        if r["month"] not in ms:
            ms.append(r["month"])
    return ms


def npc_counts(run):
    return [r for r in run["monthly"]
            if r["tier"] == "Count" and r["is_player"] == "0"]


def per_title(run):
    """{title_id: metrics} over the run, NPC Count titles."""
    by = {}
    for r in npc_counts(run):
        by.setdefault(r["title_id"], []).append(r)
    out = {}
    for tid, rs in by.items():
        gold = [num(r["gold"]) for r in rs]
        real = [r for r in rs if r["month"] != "start"]
        forg = [num(r["solvency_forgiven"]) or 0 for r in real]
        coin = [num(r["render_coin_net"]) for r in real if num(r["render_coin_net"]) is not None]
        dues = [num(r["dues"]) for r in real if num(r["dues"]) is not None]
        trib = [num(r["tribute_paid"]) for r in real if num(r["tribute_paid"]) is not None]
        unrest = [num(r["unrest"]) for r in real if num(r["unrest"]) is not None]
        first, last = rs[0], rs[-1]
        out[tid] = {
            "name": first["title_name"], "group": first["group"],
            "holder_start": first["holder_cid"], "holder_end": last["holder_cid"],
            "gold_start": gold[0], "gold_end": gold[-1],
            "net_change": gold[-1] - gold[0],
            "forgiven_total": sum(forg),
            "income_plus_forgiven": gold[-1] - gold[0] + sum(forg),
            "months_forgiven": sum(1 for x in forg if x > 0),
            "months_at_zero": sum(1 for g in gold if g is not None and g <= 0),
            "min_gold": min(g for g in gold if g is not None),
            "mean_render_coin_net": round(st.mean(coin), 2) if coin else None,
            "mean_dues": round(st.mean(dues), 2) if dues else None,
            "mean_tribute": round(st.mean(trib), 2) if trib else None,
            "mean_unrest": round(st.mean(unrest), 2) if unrest else None,
            "months_not_enough": sum(1 for r in real if r["food_band"] not in ("enough", "plenty", "")),
            "holder_changes": sum(1 for a, b in zip(rs, rs[1:]) if a["holder_cid"] != b["holder_cid"]),
        }
    return out


def gini(vals):
    v = sorted(max(0.0, x) for x in vals)
    n, s = len(v), sum(v)
    if not n or not s:
        return 0.0
    return (2.0 * sum((i + 1) * x for i, x in enumerate(v))) / (n * s) - (n + 1.0) / n


def summarize(run):
    pt = per_title(run)
    ms = [m for m in months_of(run)]
    series = []
    for m in ms:
        rs = [r for r in npc_counts(run) if r["month"] == m]
        gold = [num(r["gold"]) for r in rs]
        forg = [num(r["solvency_forgiven"]) or 0 for r in rs]
        series.append({
            "month": m, "n": len(rs), "gold": dist(gold),
            "gini": round(gini(gold), 4),
            "at_zero": sum(1 for g in gold if g <= 0),
            "forgiven_titles": sum(1 for f in forg if f > 0),
            "forgiven_pence": sum(forg),
            "render_coin_net": sum(num(r["render_coin_net"]) or 0 for r in rs),
            "dues": sum(num(r["dues"]) or 0 for r in rs),
            "tribute_paid": sum(num(r["tribute_paid"]) or 0 for r in rs),
            "unrest_mean": round(st.mean([num(r["unrest"]) or 0 for r in rs]), 2) if rs else None,
            "food_not_enough": sum(1 for r in rs if r["food_band"] not in ("enough", "plenty", "")),
        })
    groups = {}
    for tid, m in pt.items():
        groups.setdefault(m["group"] or "(none)", []).append(m)
    gsum = {}
    for g, ms_ in sorted(groups.items()):
        gsum[g] = {
            "n": len(ms_),
            "gold_end": dist([x["gold_end"] for x in ms_]),
            "net_change": dist([x["net_change"] for x in ms_]),
            "income_plus_forgiven": dist([x["income_plus_forgiven"] for x in ms_]),
            "titles_ever_forgiven": sum(1 for x in ms_ if x["months_forgiven"] > 0),
            "forgiven_total": sum(x["forgiven_total"] for x in ms_),
            "mean_render_coin_net": round(st.mean([x["mean_render_coin_net"] for x in ms_
                                                   if x["mean_render_coin_net"] is not None] or [0]), 2),
            "mean_dues": round(st.mean([x["mean_dues"] for x in ms_
                                        if x["mean_dues"] is not None] or [0]), 2),
        }
    ev = {}
    for e in run["events"]:
        ev[e["kind"]] = ev.get(e["kind"], 0) + 1
    flows = {}
    for r in run["flows"]:
        f = flows.setdefault(r["why"], {"minted_d": 0, "burned_d": 0, "n": 0})
        f["minted_d"] += int(r["minted_d"] or 0)
        f["burned_d"] += int(r["burned_d"] or 0)
        f["n"] += int(r["n"] or 0)
    price = {}
    for r in run["prices"]:
        price.setdefault(r["good"], {}).setdefault(r["month"], []).append(num(r["price_d"]))
    price_s = {}
    pm = months_of(run) if run["prices"] else []
    for g, bym in price.items():
        order = [m for m in bym]
        price_s[g] = {"first": {"month": order[0], "median_d": st.median(bym[order[0]])},
                      "last": {"month": order[-1], "median_d": st.median(bym[order[-1]])}}
    finals = pt.values()
    summ = {
        "run": os.path.basename(os.path.normpath(run["dir"])),
        "variant": run["meta"].get("variant"),
        "complete": bool(run["meta"].get("final")),
        "start": run["meta"].get("start"), "end": run["meta"].get("end"),
        "s_per_game_day": run["meta"].get("s_per_game_day"),
        "n_npc_counts": len(pt),
        "months": ms,
        "series": series,
        "bankrupt_ever": sum(1 for m in finals if m["months_forgiven"] > 0),
        "ended_at_zero": sum(1 for m in finals if m["gold_end"] <= 0),
        "forgiven_total": sum(m["forgiven_total"] for m in finals),
        "recovered": sum(1 for m in finals if m["months_at_zero"] > 0 and m["gold_end"] > 0),
        "gold_start": dist([m["gold_start"] for m in finals]),
        "gold_end": dist([m["gold_end"] for m in finals]),
        "net_change": dist([m["net_change"] for m in finals]),
        "gini_start": series[0]["gini"] if series else None,
        "gini_end": series[-1]["gini"] if series else None,
        "groups": gsum,
        "events": ev,
        "money_flows": flows,
        "prices_median": price_s,
        "world_first": run["world"][0] if run["world"] else None,
        "world_last": run["world"][-1] if run["world"] else None,
        "wrapper_fires": run["meta"].get("wrapper_fires"),
        "variant_check_last": (list((run["meta"].get("variant_check") or {}).items()) or [None])[-1],
        "variant_drift": run["meta"].get("variant_drift"),
        "engine_passes_skipped": run["meta"].get("engine_passes_skipped"),
        "per_title": pt,
    }
    return summ


METRICS = ("gold_end", "net_change", "income_plus_forgiven", "forgiven_total",
           "mean_render_coin_net", "mean_dues", "mean_unrest")


def paired(a, b):
    """a, b = per_title maps. {tid: {metric: a - b}} for titles in both."""
    out = {}
    for tid in a.keys() & b.keys():
        d = {}
        for m in METRICS:
            x, y = a[tid].get(m), b[tid].get(m)
            d[m] = None if x is None or y is None else x - y
        d["group"] = a[tid]["group"]
        d["stable"] = (a[tid]["holder_end"] == b[tid]["holder_end"]
                       and a[tid]["holder_changes"] == 0 and b[tid]["holder_changes"] == 0)
        out[tid] = d
    return out


def stats(vals):
    v = [x for x in vals if x is not None]
    n = len(v)
    if n == 0:
        return {"n": 0}
    mean = st.mean(v)
    sd = st.pstdev(v) if n < 2 else st.stdev(v)
    t = mean / (sd / math.sqrt(n)) if sd > 0 and n > 1 else None
    sign = sum(1 for x in v if x > 0) / n
    return {"n": n, "mean": round(mean, 2), "median": round(st.median(v), 2),
            "sd": round(sd, 2), "t": None if t is None else round(t, 2),
            "share_positive": round(sign, 3)}


def contrast(diffs, metric, stable_only):
    """Difference of the per-title differences between the two largest arms:
    mean(arm1) - mean(arm2), Welch t."""
    arms = {}
    for tid, d in diffs.items():
        if stable_only and not d["stable"]:
            continue
        if d[metric] is None or not d["group"]:
            continue
        arms.setdefault(d["group"], []).append(d[metric])
    names = sorted(arms)
    out = {}
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = arms[names[i]], arms[names[j]]
            if len(a) < 2 or len(b) < 2:
                continue
            ma, mb = st.mean(a), st.mean(b)
            se = math.sqrt(st.variance(a) / len(a) + st.variance(b) / len(b))
            out[f"{names[i]} - {names[j]}"] = {
                "mean_diff": round(ma - mb, 2), "n": [len(a), len(b)],
                "t": round((ma - mb) / se, 2) if se > 0 else None}
    return out


def compare(var, base, noise=None):
    pv, pb = per_title(var), per_title(base)
    diffs = paired(pv, pb)
    res = {"variant": var["meta"].get("variant"), "base": os.path.basename(os.path.normpath(base["dir"])),
           "paired_titles": len(diffs),
           "stable_titles": sum(1 for d in diffs.values() if d["stable"]),
           "metrics": {}}
    nd = paired(per_title(noise), pb) if noise else None
    for m in METRICS:
        entry = {"all": {}, "stable": {}}
        for cut, only in (("all", False), ("stable", True)):
            ds = {t: d for t, d in diffs.items() if (d["stable"] or not only)}
            by_group = {}
            for t, d in ds.items():
                by_group.setdefault(d["group"] or "(none)", []).append(d[m])
            entry[cut]["overall"] = stats([d[m] for d in ds.values()])
            entry[cut]["by_group"] = {g: stats(v) for g, v in sorted(by_group.items())}
            entry[cut]["contrast"] = contrast(diffs, m, only)
        if nd:
            nsd = stats([d[m] for d in nd.values()]).get("sd")
            entry["noise_floor_sd"] = nsd
            ov = entry["all"]["overall"].get("mean")
            entry["effect_over_noise"] = (round(abs(ov) / nsd, 2)
                                          if nsd and ov is not None else None)
        res["metrics"][m] = entry
    res["titles"] = {t: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items()}
                     for t, d in sorted(diffs.items())}
    # world-level: same months, the variant's series minus base's
    wv = {r["month"]: r for r in var["world"]}
    wb = {r["month"]: r for r in base["world"]}
    res["world_diff"] = []
    for m in [m for m in wb if m in wv][-1:]:
        res["world_diff"].append({k: (num(wv[m][k]) - num(wb[m][k]))
                                  if num(wv[m][k]) is not None and num(wb[m][k]) is not None else None
                                  for k in wv[m] if k != "month"} | {"month": m})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--base")
    ap.add_argument("--noise")
    ap.add_argument("--out")
    a = ap.parse_args()
    runs = {d: load_run(d) for d in a.runs}
    for d, r in runs.items():
        if not r["monthly"]:
            print(f"{d}: no monthly.csv rows, skipped")
            continue
        s = summarize(r)
        with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(s, f, indent=1, default=str)
        print(f"{s['run']}: variant={s['variant']} complete={s['complete']} npc_counts={s['n_npc_counts']} "
              f"months={len(s['months'])} bankrupt_ever={s['bankrupt_ever']} "
              f"ended_at_zero={s['ended_at_zero']} median_gold {s['gold_start'].get('median')} -> "
              f"{s['gold_end'].get('median')} gini {s['gini_start']} -> {s['gini_end']}")
    if a.base:
        base = runs.get(a.base) or load_run(a.base)
        noise = load_run(a.noise) if a.noise else None
        out = {"base": a.base, "comparisons": []}
        for d, r in runs.items():
            if os.path.normpath(d) == os.path.normpath(a.base) or not r["monthly"]:
                continue
            c = compare(r, base, noise)
            out["comparisons"].append(c)
            ng = c["metrics"]["income_plus_forgiven"]["all"]
            print(f"{c['variant']} vs base: {c['paired_titles']} titles "
                  f"({c['stable_titles']} stable); income_plus_forgiven "
                  f"all={ng['overall']} contrast={ng['contrast']}")
        path = a.out or os.path.join(os.path.dirname(os.path.normpath(a.base)), "compare.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, default=str)
        print("wrote", path)


if __name__ == "__main__":
    main()
