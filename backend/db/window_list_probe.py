"""
Window list probe — ONE window list for a plan keep's two views (Phase W;
logs/unify/PLAN_W.md W9 and REVIEW 1 DECISIONS RW3, RW7, RW8).

THE CONTRACT THIS PINS
----------------------
keep_dims.serve_keep(plan, style=...)["windows"] (db/window_list.py) is the
list the settlement tier, the roof view and the storey views all draw: the
outside draws every window with a face, the storey views every non-blind one
by its `id`, at its room edge.

  L1  every served window has a unique `id` ('p<i>': compute_windows' i-th,
      'f<j>': the fill's j-th) and `seq` that i or j; served twice (the memo
      cleared) -> the same list, field for field.
  L2  every plan window is served or dropped (with a reason), never both,
      never neither; the fill likewise.
  L3  every window drawn outside (not interior_only) stands on a served
      face: a solid block, a face index, an `off` OUT from its room edge,
      never backwards onto an abutting block (FW2: off >= -OUTER_FACE, only a
      room standing past its own drum drawn back on it), at most WINDOW_REACH.
  L4  interior_only only where the room has no block (keep_dims `unhoused`:
      oriels, galleries) or where its stone would meet another block's
      (`outside_why` 'stone': it opens on the air, kept inside, THE BAR).
  L5  no two windows drawn outside share stone (castleWindows
      fitWindowSpacing's rectangles, at the served widths, heights
      overlapping), a group's own members apart (RW8).
  L6  a blind fill window carries no room, no light class, no rx / ry; one
      with a room wall behind it (FW3) is that room's, rx / ry on that wall
      within the face's growth + BACK_REACH, with its light class; every
      plan window carries rx, ry = its room-edge point (RW3).
  BAR (FIXES_W) a room's window leaves the storey views only as buried in
      masonry the outside draws ('deep' in its block, 'buried' by another
      block, the curtain or a roof, 'head' over the wall head) — reported by
      reason and room kind; 75% at least stay, a faceless one is rare.
  L7  `plan_rows` (the storey views' rows, world_api _plan_window_rows) are
      the non-blind windows, id for id in order, each at its served (fitted)
      width with its opening quad that wide (RW3, RW8).
  L8  a served group: two or more members, one block, one storey, group_i
      0..n-1, group_n n, a group_room; no slit or square in one (RW4).
  L9  the castle's style keys the memo: window_arch 'pointed' is served its
      own list (RW1).

Pure plan path (solve_plan, no database). With WINDOW_LIST_PLANS set to a
directory of cached `*_plan.json` the same checks run on every plan in it.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe window_list_probe
"""
import collections
import contextlib
import glob
import io
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import castle_plan as cp  # noqa: E402
from db import castle_windows as cw  # noqa: E402
from db import keep_dims as kd  # noqa: E402
from db import window_list as wl  # noqa: E402
from db.castle_grammar import geometry as geo  # noqa: E402
from db.test_castle_plan import fake_manifest  # noqa: E402

PASSED, FAILED = [], []
_fail_counts = collections.Counter()
seen = collections.Counter()
BAR = collections.Counter()     # (why, room kind) of each room window the storey views lose


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        _fail_counts[name.split(" ")[0]] += 1
        if _fail_counts[name.split(" ")[0]] <= 12:
            print("FAIL " + name + (f" — {detail}" if detail else ""))


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def serve(plan, style=None):
    kd._SERVED.clear()
    return quiet(kd.serve_keep, plan, None, style)


STYLES = ({"window_arch": "round", "tower_form": "smooth", "group_round": "arcade"},
          {"window_arch": "pointed", "tower_form": "faceted", "group_round": "frame"})
CASES = [(tier, seed) for tier in (1, 2, 3, 4, 5) for seed in (1, 2, 3)]


def probe_plan(tag, plan, style):
    sv = serve(plan, style)
    if sv is None:
        return
    seen["plans"] += 1
    wins, fill, out, rows = sv["plan_windows"], sv["fill"], sv["windows"], sv["plan_rows"]
    massing = sv["massing"]
    info = quiet(kd.shell, plan, sv["dims"])[1]
    arch = wl.style_of(style)[0]
    # L1
    ids = [w["id"] for w in out]
    check(f"L1 {tag} ids unique", len(ids) == len(set(ids)), str(len(ids) - len(set(ids))))
    for w in out:
        check(f"L1 {tag} {w['id']} seq", w["id"] == ("f" if w["fill"] else "p") + str(w["seq"]))
    again = serve(plan, style)
    check(f"L1 {tag} served twice identical",
          json.dumps(again["windows"], sort_keys=True) == json.dumps(out, sort_keys=True))
    # L2
    dropped = {d["id"]: d["why"] for d in sv["dropped"]}
    for i in range(len(wins)):
        k = f"p{i}"
        check(f"L2 {tag} {k} served xor dropped", (k in ids) != (k in dropped))
    for j in range(len(fill)):
        k = f"f{j}"
        check(f"L2 {tag} {k} served xor dropped", (k in ids) != (k in dropped))
    rkind = {r.get("key"): r.get("kind") for r in plan.get("rooms") or []}
    for k, why in dropped.items():
        check(f"L2 {tag} {k} dropped with a reason", why in ("no_face", "deep", "head", "buried", "stone", "opening", "narrow"),
              str(why))
        seen["dropped " + why] += 1
        if k.startswith("p"):
            # THE BAR (FIXES_W): a room's window leaves the storey views only
            # when its room is buried in masonry as the outside draws it
            check(f"BAR {tag} {k} interior drop only where buried", why in ("deep", "buried", "head", "no_face", "opening"),
                  f"{why} {rkind.get(wins[int(k[1:])]['room'])}")
            BAR[(why, rkind.get(wins[int(k[1:])]["room"]))] += 1
    BAR["plan windows"] += len(wins)
    # (G3) a window another room or a court stands in front of is buried:
    # dropped from both views, never kept inside as 'deep'
    for i, s in enumerate(sv["served_plan"]):
        if s.get("cull") in ("buried", "deep"):
            seen["G3 " + s["cull"]] += 1
            check(f"G3 {tag} p{i} {s['cull']} where its ray says",
                  dropped.get(f"p{i}") == "buried" if s["cull"] == "buried"
                  else any(w["id"] == f"p{i}" and w.get("outside_why") == "deep" for w in out))
    rb = info["room_block"] if info else {}
    drawn = []
    for w in out:
        seen["fill" if w["fill"] else "plan"] += 1
        if w["snapped"]:
            seen["snapped"] += 1
        # L3 / L4
        if w["interior_only"]:
            seen["interior only"] += 1
            seen["interior only " + (w.get("outside_why") or "unhoused")] += 1
            # (11-21: a room deep inside a massing deeper than its storey's rooms keeps its
            # window inside too, 'deep' — inner stairs and passages must not go dark)
            check(f"L4 {tag} {w['id']} interior_only is unhoused, or its stone or depth kept it in",
                  rb.get(w["room"]) is None or w.get("outside_why") in ("stone", "deep"), str(w["room"]))
            continue
        b = massing[w["block"]] if w.get("block") is not None and w["block"] < len(massing) else None
        check(f"L3 {tag} {w['id']} on a solid block", b is not None and b.get("kind") != "wall")
        check(f"L3 {tag} {w['id']} has a face and off", w.get("face") is not None and w.get("off") is not None)
        if not w["fill"] and w.get("off") is not None:
            # (FW2) signed: never snapped backwards onto an abutting block
            # (only a room standing out past its OWN drum is drawn back on it)
            own_drum = rb.get(w["room"]) == w["block"] and b is not None and b.get("shape") == "cyl"
            check(f"L3 {tag} {w['id']} face out from its room edge",
                  (w["off"] >= -kd.OUTER_FACE - 0.05 or own_drum) and w["off"] <= kd.WINDOW_REACH + 0.05, str(w["off"]))
            # (G4) snapped only through its own block's masonry; a drum's carries its radial normal
            if w["snapped"]:
                check(f"G4 {tag} {w['id']} snapped on its own block", rb.get(w["room"]) == w["block"],
                      f"{rb.get(w['room'])} {w['block']}")
            if b is not None and b.get("shape") == "cyl" and not b.get("sides"):     # (a drum, not its rooms' polygon)
                check(f"G4 {tag} {w['id']} on a drum with its radial normal", w.get("fnx") is not None)
        drawn.append(w)
        seen["drawn outside"] += 1
    # L5
    # (G4) at the point and normal each is DRAWN at (a drum's radial normal)
    K = wl._Keep(massing, wl.style_of(style), wl.door_of(plan, massing))
    lays = []
    for w in drawn:
        kind, lights, ww, sill, head = wl._resolve(w)
        half, top = cw.window_stone_arch(kind, ww, sill, head, lights, arch)
        _blk, px, pz, nx, nz = K.face_point(w)
        lays.append((px, pz, nx, nz, half, top, w))
    for i, (ax, ay, anx, any_, ha, ta, a) in enumerate(lays):
        for bx, by, bnx, bny, hb, tb, b in lays[i + 1:]:
            if a.get("group") and a.get("group") == b.get("group"):
                continue
            if math.hypot(bx - ax, by - ay) > ha + hb + 1.5:
                continue
            fa, fb = a.get("fy") or 0.0, b.get("fy") or 0.0
            if fa + ta <= fb + b["sill"] - cw.CW_SILL_H or fb + tb <= fa + a["sill"] - cw.CW_SILL_H:
                continue
            meet = cw._rects_meet(cw.stone_rect(ax, ay, anx, any_, ha - 1e-3), cw.stone_rect(bx, by, bnx, bny, hb - 1e-3))
            check(f"L5 {tag} {a['id']} and {b['id']} share no stone", not meet)
    # L6
    for w in out:
        if w["fill"] and w["blind"]:
            check(f"L6 {tag} {w['id']} blind fill has no room", w.get("room") is None and w["rx"] is None
                  and "light_cls" not in w)
        elif w["fill"]:
            # (FW3) a fill light with a room wall behind it is that room's window
            seen["fill on a room wall"] += 1
            check(f"L6 {tag} {w['id']} room-backed fill", w.get("room") in rkind and w["rx"] is not None
                  and "light_cls" in w and w.get("fill_why") in wl.BACK_WHYS
                  and math.hypot(w["rx"] - w["x"], w["ry"] - w["y"]) <= kd.OUTER_FACE + wl.BACK_REACH + 0.05)
            # (G2) only on a room that takes windows, clear of that wall's
            # corners, and of every other window the room's storey views cut there
            rm = next(r for r in plan["rooms"] if r.get("key") == w["room"])
            check(f"G2 {tag} {w['id']} room takes windows", cw.room_rule(rm) is not None, str(rm.get("kind")))
            ring = list(geo.shape_of(rm).exterior.coords)
            wall = None
            for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                ln = math.hypot(bx - ax, by - ay)
                if ln < 1e-6 or abs((w["rx"] - ax) * (by - ay) - (w["ry"] - ay) * (bx - ax)) / ln > 1e-3:
                    continue
                ux, uy = (bx - ax) / ln, (by - ay) / ln
                t = (w["rx"] - ax) * ux + (w["ry"] - ay) * uy
                c = max(cw.CORNER_CLEAR, w["w"] / 2 + cw.JAMB_MIN) - 1e-3
                if c <= t <= ln - c:
                    wall = (ax, ay, ux, uy, t)
            check(f"G2 {tag} {w['id']} clear of its wall's corners", wall is not None)
            for o in out if wall else ():
                if o is w or o["blind"] or o.get("room") != w["room"] or o["z"] != w["z"] or o["rx"] is None:
                    continue
                ax, ay, ux, uy, t = wall
                if abs((o["rx"] - ax) * -uy + (o["ry"] - ay) * ux) > 0.1:
                    continue        # (on another wall of the room)
                gap = abs((o["rx"] - ax) * ux + (o["ry"] - ay) * uy - t)
                check(f"G2 {tag} {w['id']} and {o['id']} not one opening",
                      gap >= (w["w"] + o["w"]) / 2 + cw.JAMB_MIN - 1e-3, f"{gap:.2f}")
        else:
            src = wins[w["seq"]]
            check(f"L6 {tag} {w['id']} plan window not blind, rx/ry its room edge",
                  not w["blind"] and abs(w["rx"] - src["x"]) < 1e-3 and abs(w["ry"] - src["y"]) < 1e-3)
    # L7
    want = [w for w in out if not w["blind"]]
    check(f"L7 {tag} rows are the non-blind windows", [r["id"] for r in rows] == [w["id"] for w in want])
    for r, w in zip(rows, want):
        span = (r["rect"][2] - r["rect"][0], r["rect"][3] - r["rect"][1]) if r.get("rect") else None
        wide = max(span) if span else max(math.dist(r["quad"][0], r["quad"][1]), math.dist(r["quad"][1], r["quad"][2]))
        check(f"L7 {tag} {w['id']} row at the served width", abs(r["w"] - w["w"]) < 1e-6 and abs(wide - w["w"]) < 1e-3,
              f"{r['w']} {wide} {w['w']}")
    # L8
    groups = collections.defaultdict(list)
    for w in out:
        if w.get("group"):
            groups[w["group"]].append(w)
    for g, ms in groups.items():
        seen["groups"] += 1
        ms.sort(key=lambda m: m["group_i"])
        check(f"L8 {tag} group {g} has two or more", len(ms) >= 2, str(len(ms)))
        check(f"L8 {tag} group {g} one block, one storey",
              len({m["block"] for m in ms}) == 1 and len({m["z"] for m in ms}) == 1)
        check(f"L8 {tag} group {g} numbered", [m["group_i"] for m in ms] == list(range(len(ms)))
              and all(m["group_n"] == len(ms) for m in ms) and all(m.get("group_room") for m in ms))
        check(f"L8 {tag} group {g} no slit or square", all(cw.normalize_kind(m["kind"]) not in ("slit", "square")
                                                         for m in ms))


for n, (tier, seed) in enumerate(CASES):
    plan = quiet(cp.solve_plan, f"wl_{tier}_{seed}", fake_manifest(tier, seed), {})
    probe_plan(f"T{tier}s{seed}", plan, STYLES[n % 2])

# L9: the style keys the memo
plan = quiet(cp.solve_plan, "wl_3_1", fake_manifest(3, 1), {})
kd._SERVED.clear()
a = quiet(kd.serve_keep, plan, None, STYLES[0])
b = quiet(kd.serve_keep, plan, None, STYLES[1])
c = quiet(kd.serve_keep, plan, None, STYLES[0])
check("L9 a pointed castle is served its own list", a is not b and a is c)

plans_dir = os.environ.get("WINDOW_LIST_PLANS")
if plans_dir:
    for fn in sorted(glob.glob(os.path.join(plans_dir, "*_plan.json"))):
        with open(fn, "r", encoding="utf-8") as f:
            probe_plan(os.path.basename(fn)[:12], json.load(f), STYLES[0])

print("  seen: " + ", ".join(f"{k} {v}" for k, v in sorted(seen.items())))
# THE BAR: what the storey views lose, by reason and room kind
lost = sum(v for k, v in BAR.items() if isinstance(k, tuple))
print(f"  THE BAR: {lost} of {BAR['plan windows']} room windows left out of the storey views")
by_why = collections.Counter()
for k, v in BAR.items():
    if isinstance(k, tuple):
        by_why[k[0]] += v
for why, v in by_why.most_common():
    kinds = sorted(((k[1], n) for k, n in BAR.items() if isinstance(k, tuple) and k[0] == why), key=lambda t: -t[1])
    print(f"    {why} {v}: " + ", ".join(f"{k} {n}" for k, n in kinds[:8]))
check("BAR at least 75% of the room windows stay in the storey views", lost <= 0.25 * BAR["plan windows"],
      f"{lost} of {BAR['plan windows']}")
check("BAR no room window lost for want of a face its ray could find", by_why["no_face"] <= 0.005 * BAR["plan windows"],
      str(by_why["no_face"]))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if not seen["plans"] or not seen["plan"] or not seen["groups"]:
    print("FAIL the cases saw no plan, window or group — the probe checked too little")
    sys.exit(1)
sys.exit(1 if FAILED else 0)
