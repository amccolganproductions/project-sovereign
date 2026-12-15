"""HOUSE FORMS PROBE (P8b, 2026-11-15): the town houses' forms (db/town_house_plan.py: the cot, the hall and chamber,
the two-up house; the jettied townhouse, the hall house, the house round a yard, the double pile; the longhouse, the
laithe, the farm round its yard), chosen by the house's real lot, its arrangement keyed on the building.

The user (11-14): "they all have the same layout. I would like to see more procedural generation, so the buildings
don't look the same every time you visit the same type in a different city!"; "Yes, houses will need an update too".

H1  every form of every kind on its small, median and large lot (the v2 town plan's real range), free-standing,
    mid-row and on a corner (either hand): the plan validates, every room reachable, the ground floor TILES the lot, the
    upper floor stays inside it, the street door is the town's own (0, -l/2) and opens into the form's entry room at
    least 1.2 m from its side walls; the two stair rects are one; the household's day room is a HALL (never a passage);
    a bedroom stands. Every lot of the kind's real range, every tier, has a form (no house lot falls to the old kit);
    a lot out of range, or a kind that is no planned house, has none.
H2  emitted (the very nodes the game stores): every door of each storey reached on foot (from the street door below,
    from the stair above) round the furniture; the hall's fire, its board and every bed reached; no floor piece in a
    doorway's keep-out; no two pieces overlap; nothing essential missed; every room lit, by the house's means (no
    rushlight in a house that is not poor, no candle stand in a poor one, a farm's only when it is rich); beds only in
    a bedroom (or a cottage's or a farm's hall), each backed on a wall; no window in a row neighbour's party wall, in an
    upper room's void side or in an open yard; every fire on an outer wall (a party wall's stack allowed); every name a
    catalogue name; the beds laid are the beds dealt.
H3  each building its own, measured honestly (the FORM and the ORDER of the ground floor's rooms, unmirrored -- never
    the hand, a fire's wall or a jitter): the same kind's lot in twelve towns takes more than one form where more than
    one fits, and most pairs of towns differ; two lots of one town differ.
H4  determinism: the same inputs give the same plan and the same emitted pieces, whatever the structure's id.
H5  the lot: house_means steps a big lot up and a small one down by at most one tier; a corner plot's feature side (the
    stair, the wing) is on its open side; generate_on_demand reads a v2 house slot's lot and the town's tier for a house.
H6  the household by role (presence_seed._house_room_for on real `emit` room blobs): by day in the HALL, by night in
    the bed; never in the passage the street door opens into.
H7  on a world COPY: a town's house lots raised (materialize_single_lot): every room `house_plan` 1 with one
    `house_form`; the street door opens into the entry room; every resident has a bed room in the house; by day the
    household stands in the house's rooms; the stored interior is never regenerated; the pure plan for the same inputs
    names the rooms stored; a HOLLOW copy of the same lot filled by ensure_structure_interior gets the same rooms (the
    lazy fill, the raise and the forge make one interior).

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe house_forms_probe
"""
import datetime
import itertools
import json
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import landmark_zones as lz  # noqa: E402
from db import room_catalog as rc  # noqa: E402
from db import town_hall_plan as th  # noqa: E402
from db import town_house_plan as hp  # noqa: E402
from db import town_shop_probe as tsp  # noqa: E402  (its emission at the origin and its doorway boxes)
from db.sleep_assign import BED_CAPACITY  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


CTX = {"free": {}, "row": {"touch_left": True, "touch_right": True, "yard": 0.0},
       "cornerL": {"touch_left": False, "touch_right": True, "yard": 6.0},
       "cornerR": {"touch_left": True, "touch_right": False, "yard": 0.0}}
SIZES = ("small", "median", "large")
# the v2 town plan's real lots (measured on ten places of a real world, 11-15: 5th, 50th and 95th centile)
LOTS = {"Small House": {"small": (4.0, 7.2), "median": (6.7, 9.5), "large": (9.4, 12.0)},
        "Big House": {"small": (8.3, 10.0), "median": (11.0, 18.0), "large": (13.4, 21.8)},
        "Large Farm House": {"small": (10.5, 15.0), "median": (12.8, 21.2), "large": (17.8, 27.6)}}
RANGE = {"Small House": ((3.8, 9.6), (7.0, 12.0)), "Big House": ((7.1, 13.6), (8.3, 21.9)),
         "Large Farm House": ((10.4, 17.9), (14.8, 27.7))}
_ALIAS = {"Cottage": "Small House", "Longhouse": "Large Farm House", "Farmhouse": "Large Farm House"}                  # P8c: the older slot names, on their kind's lots
for _a, _b in _ALIAS.items():
    LOTS[_a], RANGE[_a] = LOTS[_b], RANGE[_b]
TOWN = "loc_probe_houses_town"
KNOWN = set(lp.MAPPED_NAMES) | set(lz.NEW_PROPS) | set(rc.FOOTPRINT) | set(lz.NEW_SIZE) | set(lp.SIZE)
PASSAGES = ("screens", "cross", "lobby", "landing")
TOWNS_N = 12                     # H3's towns (every pair of them compared)


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _mk(w, l):
    return th.lot_key(10.0 + w, 20.0 + l)


_CACHE = {}


def _plan(sub, w, l, cn, tier, form):
    k = (sub, w, l, cn, tier, form)
    if k not in _CACHE:
        _CACHE[k] = hp.plan_town_house(sub, "probe", w, l, mirror_key=_mk(w, l), town_key=TOWN, wealth=tier,
                                       lot=CTX[cn], form=form)
    return _CACHE[k]


def _plans(sizes=SIZES, ctxs=tuple(CTX), tier="middling"):
    """(sub, size, (w, l), ctx name, form, plan) for every form each lot fits (each planned once per run)."""
    for sub in hp.HOUSE_KINDS:
        kind = hp.HOUSE_KINDS[sub]
        for size in sizes:
            w, l = LOTS[sub][size]
            for form in hp.forms_for(kind, w, l, tier):
                for cn in ctxs:
                    yield sub, size, (w, l), cn, form, _plan(sub, w, l, cn, tier, form)


def h1():
    bad, missing, refused, total, seen = [], [], [], 0, {}
    for sub, size, (w, l), cn, form, plan in _plans():
        total += 1
        tag = f"{sub} {size} {w}x{l} {cn} {form}"
        if plan is None:
            refused.append(tag)
            continue
        seen.setdefault(sub, set()).add(plan["form"])
        if plan["form"] != form:
            bad.append(f"{tag}: the forced form came back {plan['form']}")
        issues = lp.validate_plan(plan)
        if issues or plan.get("unreachable"):
            bad.append(f"{tag}: {issues} {plan.get('unreachable')}")
        rs0 = [r for r in plan["rooms"] if r["z"] == 0]
        if abs(sum(_area(r["rect"]) for r in rs0) - w * l) > 1e-3:
            bad.append(f"{tag}: the ground floor covers {sum(_area(r['rect']) for r in rs0):.2f} of {w * l}")
        for r in plan["rooms"]:
            x1, y1, x2, y2 = r["rect"]
            if x1 < -w / 2 - 1e-6 or x2 > w / 2 + 1e-6 or y1 < -l / 2 - 1e-6 or y2 > l / 2 + 1e-6:
                bad.append(f"{tag}: {r['key']} outside the lot")
        ent = plan["entrance"]
        er = next(r for r in plan["rooms"] if r["key"] == ent["room"])
        if abs(ent["x"]) > 1e-6 or abs(ent["y"] + l / 2.0) > 1e-6 or er["z"] != 0:
            bad.append(f"{tag}: the street door {ent}")
        if not (er["rect"][0] + 1.2 <= 0.0 <= er["rect"][2] - 1.2):
            bad.append(f"{tag}: the street door is too near the side wall of {er['key']} {er['rect']}")
        day = [r for r in plan["rooms"] if r.get("role") == "hall"]
        if len(day) != 1 or day[0]["what"] not in ("hall", "hall_up"):
            bad.append(f"{tag}: the day room {[(r['key'], r['what']) for r in day]}")
        what = {r["what"] for r in plan["rooms"]}
        if not (what & set(hp._BEDROOMS)) or "stairs" not in what:
            missing.append(f"{tag}: {sorted(what)}")
        stairs = [r for r in plan["rooms"] if r["what"] == "stairs"]
        if len(stairs) != 2 or stairs[0]["rect"] != stairs[1]["rect"]:
            bad.append(f"{tag}: the stairs {[s['rect'] for s in stairs]}")
        if plan["capacity"] < 1:
            bad.append(f"{tag}: no bed")
    check(f"H1 every form of every kind on its small, median and large lot, free, mid-row and corner ({total} cases, "
          f"{total - len(refused)} planned): validates, tiles the lot, street door (0, -l/2) into the entry room, the "
          f"day room a hall", not bad, "; ".join(bad[:4]))
    print(f"     ({len(refused)} of {total} forced cases refused by the fit -- that form is never dealt on that lot: "
          f"{refused[:6]})")
    check("H1 the fit refuses at most a quarter of the cases the lot's size would allow", len(refused) <= total // 4,
          f"{len(refused)} of {total}")
    check("H1 a bedroom and the stairs stand in every form", not missing, "; ".join(missing[:4]))
    check("H1 every kind takes at least three forms on its lots",
          all(len(f) >= 3 for f in seen.values()) and len(seen) == len(hp.HOUSE_KINDS), str({k: sorted(v) for k, v in seen.items()}))
    none, faulted, n = [], [], 0
    for sub, ((w0, w1), (l0, l1)) in RANGE.items():
        for i in range(4):
            w = round(w0 + (w1 - w0) * i / 3.0, 2)
            for j in range(4):
                l = round(l0 + (l1 - l0) * j / 3.0, 2)
                for tier in th.WEALTH_TIERS:
                    n += 1
                    p = hp.plan_town_house(sub, "p", w, l, mirror_key=th.lot_key(w, l), town_key=TOWN, wealth=tier)
                    if p is None:
                        none.append(f"{sub} {w}x{l} {tier}")
                    elif p["missed"]:
                        faulted.append(f"{sub} {w}x{l} {tier} {p['form']}: {p['missed'][:2]}")
    check(f"H1 every lot of each kind's real range, every tier, has a form ({n} lots; no house lot falls to the old kit)",
          not none, "; ".join(none[:5]))
    check("H1 ... and every one of them is furnished clean (no fault the fit could not shed)", not faulted,
          "; ".join(faulted[:3]))
    check("H1 a lot out of range, or a kind that is no planned house, has none (the old kit keeps it)",
          hp.plan_town_house("Small House", "p", 3.0, 7.0) is None
          and hp.plan_town_house("Small House", "p", 12.0, 18.0) is None
          and hp.plan_town_house("Farmstead", "p", 12.0, 20.0) is None
          and hp.plan_town_house("Cottage", "p", 12.0, 18.0) is None
          and hp.plan_town_house("Bakery", "p", 8.0, 12.0) is None)


def _seed(w, l):
    return f"{TOWN}|{_mk(w, l)}"


def h2():
    issues = {k: [] for k in ("walk", "reach", "door", "overlap", "ess", "dark", "light", "names", "beds", "backed",
                              "party", "void", "yard", "fire", "dealt")}
    n = short = 0
    for tier in th.WEALTH_TIERS:
        sizes = SIZES if tier == "middling" else ("median", "small")
        ctxs = tuple(CTX) if tier == "middling" else ("row", "cornerL")
        for sub, size, (w, l), cn, form, plan in _plans(sizes, ctxs, tier=tier):
            if plan is None:
                continue
            n += 1
            kind = hp.HOUSE_KINDS[sub]
            tag = f"{sub} {size} {cn} {form} {tier}"
            seed = _seed(w, l)
            out, made = tsp._emitted(plan, tier, seed=seed)
            if made["essential"]:
                issues["ess"].append(f"{tag}: {made['essential']}")
            beds = 0
            all_names = []
            for r in plan["rooms"]:
                ps = out[r["key"]]
                names = [p[0] for p in ps]
                all_names += names
                for nm in set(names) - KNOWN:
                    issues["names"].append(f"{tag}: {nm}")
                if not any(lp._LIGHTABLE.search(nm) for nm in names):
                    issues["dark"].append(f"{tag} {r['key']}")
                shapes = [lz.foot(nm, x, y, f) for nm, x, y, f, hung in ps
                          if not hung and nm not in lz.WALL_FLAT and nm not in ("Banner", "Tapestry")
                          and nm not in rc._WALL_HUNG]
                for i, s in enumerate(shapes):
                    for t in shapes[i + 1:]:
                        if rc.penetration(s, t) > rc.overlap_allowance(s.name, t.name) + 1e-6:
                            issues["overlap"].append(f"{tag} {r['key']}: {s.name} x {t.name}")
                    for k in tsp._door_boxes(plan, r):
                        if rc.door_blocks(s, k):
                            issues["door"].append(f"{tag} {r['key']}: {s.name} in a doorway")
                cap = sum(BED_CAPACITY.get(nm, 0) for nm in names)
                beds += cap
                if cap and r["what"] not in hp._BEDROOMS and not (r["what"] == "hall" and kind != "big"):
                    issues["beds"].append(f"{tag}: a bed in the {r['what']}")
                room = lz._Room(r, plan["rooms"], plan["entrance"], [], "x")
                for s in shapes:
                    if s.name in BED_CAPACITY:
                        gap = room.backed_gap(s)
                        if gap is None or gap > rc.WALL_CLEAR + 0.1:
                            issues["backed"].append(f"{tag} {r['key']}: a {s.name} {gap} off its wall")
                    if s.name in lz.FIRES:
                        side = room._side_of(s.cx, s.cy)
                        c = s.cx if side in ("S", "N") else s.cy
                        kinds = {k for a, b, k in room.segs[side] if a - 1e-6 <= c <= b + 1e-6}
                        if not kinds <= {"exterior", "party"}:
                            issues["fire"].append(f"{tag} {r['key']}: the {s.name} on a {kinds} wall")
            # the lights by the house's means
            if tier == "poor" and "Candle Stand" in all_names:
                issues["light"].append(f"{tag}: a candle stand in a poor house")
            if tier != "poor" and "Rushlight Holder" in all_names:
                issues["light"].append(f"{tag}: a rushlight in a house that is not poor")
            if kind == "farm" and tier != "rich" and "Candle Stand" in all_names:
                issues["light"].append(f"{tag}: a candle stand in a farm that is not rich")
            dealt = sum(plan["beds"].values()) + (plan["capacity"] - sum(plan["beds"].values()))
            if beds != dealt:
                issues["dealt"].append(f"{tag}: {beds} beds laid, {dealt} dealt")
            if beds < plan["berths"]:
                short += 1
            for z in (0, 1):
                lost, seen, grid = hp.walk(plan, out, z)
                issues["walk"] += [f"{tag} z{z}: {a}-{b}" for a, b in lost]
                if seen is None:
                    continue
                for r in plan["rooms"]:
                    if r["z"] != z:
                        continue
                    for nm, x, y, f, hung in out[r["key"]]:
                        if not hung and nm in hp._REACH and not hp.reached(nm, x, y, f, seen, grid, hp._REACH[nm]):
                            issues["reach"].append(f"{tag} {r['key']}: the {nm}")
            # no window in a party wall, a void side, or an open yard
            nodes, edges = [], []
            lp.emit_landmark_interior(plan, nodes, edges, "sid", 0.0, 0.0, 0.0, 0.0, "town", occupant=None,
                                      wealth=tier, seed_key=seed)
            for wnd in (nd for nd in nodes if nd["type"] == "Window"):
                wx, wy = wnd["local_x"], wnd["local_y"]
                for r in plan["rooms"]:
                    if r["z"] != wnd["z_level"]:
                        continue
                    x1, y1, x2, y2 = r["rect"]
                    on = {"E": abs(wx - x2) < 0.2 and y1 <= wy <= y2, "W": abs(wx - x1) < 0.2 and y1 <= wy <= y2,
                          "S": abs(wy - y1) < 0.2 and x1 <= wx <= x2, "N": abs(wy - y2) < 0.2 and x1 <= wx <= x2}
                    for sd in (r.get("party") or ()):
                        if on.get(sd):
                            issues["party"].append(f"{tag} {r['key']}: a window in its {sd} party wall")
                    for sd in (r.get("void") or ()):
                        if on.get(sd):
                            issues["void"].append(f"{tag} {r['key']}: a window in its {sd} void side")
                    if r["what"] == "yard" and (any(on.values()) or (x1 < wx < x2 and y1 < wy < y2)):
                        issues["yard"].append(f"{tag} {r['key']}: a window in the open yard")
    labels = {"walk": "every door of each storey is reached on foot (street door below, the stair above)",
              "reach": "the hall's fire, its board and every bed are reached on foot",
              "door": "no floor piece stands in a doorway's keep-out", "overlap": "no two pieces overlap",
              "ess": "nothing essential is missed (a fire, a table, a bed)", "dark": "every room has a light",
              "light": "the lights by the house's means (no rushlight unless poor, no candle stand if poor or a "
                       "farm not rich)",
              "names": "every piece is a catalogue name",
              "beds": "beds only in a bedroom (or a cottage's or a farm's hall)", "backed": "every bed is backed on a wall",
              "party": "no window in a row neighbour's party wall", "void": "no window in an upper room's void side",
              "yard": "no window in an open yard", "fire": "every fire on an outer wall (a party wall's stack allowed)",
              "dealt": "the beds laid are the beds the plan dealt"}
    for k, lab in labels.items():
        check(f"H2 {lab} ({n} emitted)", not issues[k], "; ".join(issues[k][:3]))
    print(f"     ({short} of {n} houses lay fewer beds than the household they are built for; the rest of that "
          f"household is bedded on bedrolls at the first visit, generate_on_demand.ensure_enough_beds)")
    check("H2 at most a third of the houses lay fewer beds than their household", short * 3 <= n, f"{short} of {n}")


def signature(plan):
    """What a visitor sees differ: the form and the ground floor's rooms in their order from the street (by the
    unmirrored centre, rounded to the half metre), never the hand."""
    rooms = []
    for r in plan["rooms"]:
        if r["z"] != 0:
            continue
        x1, y1, x2, y2 = r["rect"]
        if plan["mirrored"]:
            x1, x2 = -x2, -x1
        rooms.append((round((y1 + y2) / 2.0 * 2) / 2, round((x1 + x2) / 2.0 * 2) / 2, r["what"]))
    order = tuple(wh for _y, _x, wh in sorted(rooms))
    return plan["form"], order


def h3():
    lines, low, mono_forms = [], [], []
    tot_pairs = tot_diff = tot_form = 0
    for sub in hp.HOUSE_KINDS:
        kind = hp.HOUSE_KINDS[sub]
        for size in SIZES:
            w, l = LOTS[sub][size]
            for cn in ("free", "row"):
                sigs = []
                for t in range(TOWNS_N):
                    p = hp.plan_town_house(sub, "p", w, l, mirror_key=th.lot_key(37.0, 81.0), town_key=f"town_{t:02d}",
                                           wealth="middling", lot=CTX[cn])
                    sigs.append(signature(p))
                pairs = list(itertools.combinations(sigs, 2))
                diff = sum(1 for a, b in pairs if a != b)
                fdiff = sum(1 for a, b in pairs if a[0] != b[0])
                tot_pairs += len(pairs)
                tot_diff += diff
                tot_form += fdiff
                forms = {s[0] for s in sigs}
                lines.append(f"{sub} {size} {cn}: {len(forms)} forms {sorted(forms)}, {len({s for s in sigs})} "
                             f"arrangements; {100 * diff // len(pairs)}% of town pairs differ "
                             f"({100 * fdiff // len(pairs)}% in form)")
                if len(hp._sub_fits(sub, hp.forms_for(kind, w, l, "middling"), "middling")) > 1 and len(forms) < 2:
                    mono_forms.append(f"{sub} {size} {cn}")
                if diff * 100 < 60 * len(pairs) and len(hp._sub_fits(sub, hp.forms_for(kind, w, l, "middling"), "middling")) > 1:
                    low.append(lines[-1])
    for ln in lines:
        print("     " + ln)
    print(f"     (overall: {100 * tot_diff // tot_pairs}% of town pairs differ in form or room order; "
          f"{100 * tot_form // tot_pairs}% in form)")
    check("H3 the same kind's lot in twelve towns takes more than one form wherever more than one fits",
          not mono_forms, "; ".join(mono_forms[:4]))
    check("H3 at least 60% of the town pairs of every kind, size and row place where more than one form fits differ "
          "in form or room order (not the "
          "hand, not a fire's wall)", not low, "; ".join(low[:3]))
    tiny = [hp.plan_town_house("Small House", "p", 4.0, 8.6, mirror_key=th.lot_key(37.0, 81.0), town_key=f"town_{t:02d}")
            for t in range(TOWNS_N)]
    check("H3 a narrow cottage lot (4 x 8.6 m, only the cot fits) still takes three arrangements in twelve towns",
          len({signature(p) for p in tiny if p}) >= 3, str({signature(p) for p in tiny if p}))
    check("H3 at least 75% of all the town pairs differ in form or room order", tot_diff * 100 >= 75 * tot_pairs,
          f"{100 * tot_diff // tot_pairs}%")
    a = hp.plan_town_house("Small House", "a", 6.7, 9.5, mirror_key=th.lot_key(10.0, 20.0), town_key=TOWN)
    b = hp.plan_town_house("Small House", "b", 6.7, 9.5, mirror_key=th.lot_key(30.0, 20.0), town_key=TOWN)
    c = hp.plan_town_house("Small House", "c", 6.7, 9.5, mirror_key=th.lot_key(50.0, 20.0), town_key=TOWN)
    check("H3 three neighbouring lots of one town are not all one arrangement",
          len({signature(a), signature(b), signature(c)}) >= 2)


def h4():
    bad = []
    for sub in hp.HOUSE_KINDS:
        w, l = LOTS[sub]["median"]
        n1, e1, n2, e2 = [], [], [], []
        m1 = hp.emit(n1, e1, "loc_probe_house_1", sub, 100.0, 200.0, w, l, 30.0, 0.0, TOWN, wealth="middling",
                     lot=CTX["row"])
        m2 = hp.emit(n2, e2, "loc_probe_house_2", sub, 100.0, 200.0, w, l, 30.0, 0.0, TOWN, wealth="middling",
                     lot=CTX["row"])

        def sig(ns, sid):
            return sorted((nd["type"], nd["name"], nd["id"][len(sid):], round(nd["local_x"], 6), round(nd["local_y"], 6))
                          for nd in ns if nd["type"] in ("Room", "AssetPoint", "Window"))
        if not m1 or not m2 or sig(n1, "loc_probe_house_1") != sig(n2, "loc_probe_house_2"):
            bad.append(sub)
    check("H4 the same inputs give the same plan and the same emitted pieces, whatever the structure's id", not bad,
          str(bad))


def h5():
    from db import generate_on_demand as gd
    from db import town_shop_plan as ts
    steps = []
    for sub, kind in hp.HOUSE_KINDS.items():
        for tier in th.WEALTH_TIERS:
            for k in range(12):
                w, l = LOTS[sub]["small" if k % 2 else "large"]
                got = hp.house_means(kind, tier, w, l, f"k{k}")
                steps.append(abs(th.WEALTH_TIERS.index(got) - th.WEALTH_TIERS.index(tier)))
    check("H5 house_means steps a lot by at most one tier (and does step some)", max(steps) <= 1 and 1 in steps)
    # the corner plot's feature side on its open side: the stair (two-up), the wing (courtyard) to the open hand
    wrong = []
    for sub, form, (w, l) in (("Small House", "two_up", (6.7, 9.5)), ("Big House", "courtyard", (12.0, 17.0)),
                              ("Big House", "jettied", (11.0, 18.0))):
        for cn, open_side in (("cornerL", "E"), ("cornerR", "W")):
            # touch_left is the lot's +x (E), touch_right its -x (W); the open side is the other
            p = hp.plan_town_house(sub, "p", w, l, mirror_key=_mk(w, l), town_key=TOWN, lot=CTX[cn], form=form)
            if p is None:
                wrong.append(f"{sub} {form} {cn}: no plan")
                continue
            st = next(r for r in p["rooms"] if r["what"] == "stairs")
            side = "E" if (st["rect"][0] + st["rect"][2]) > 0 else "W"
            if side != open_side:
                wrong.append(f"{sub} {form} {cn}: the stair on the {side}")
    check("H5 a corner plot's feature side (the stair, the wing) is on its open side", not wrong, "; ".join(wrong))
    lay = {"version": 2, "plots": [{"poly": [[90, 190], [110, 190], [110, 215], [90, 215]]}], "buildings": []}
    slot = {"name": "Small House", "x": 100.0, "z": 200.0, "w": 6.0, "l": 9.0, "angle": 0.0, "plot": 0,
            "row_touch": {"left": True, "right": False}}
    try:
        from db import town_layout
        v2 = town_layout.is_v2_layout(lay)
    except Exception:
        v2 = False
    got = gd._shop_lot(slot, lay, "Small House")
    if v2:
        check("H5 a v2 house slot's lot is read for its interior (the row, the yard behind)",
              isinstance(got, dict) and got.get("touch_left") is True and got.get("touch_right") is False
              and abs(got.get("yard", 0) - 10.5) < 0.05, str(got))
    else:
        check("H5 a v2 house slot's lot is read for its interior (a v2 layout is recognised)",
              got == ts.lot_context(slot, lay) or got is None, str(got))
    check("H5 a v1 lot knows no row (None), a kind that is neither a shop nor a planned house none",
          gd._shop_lot(slot, {"buildings": []}, "Small House") is None and gd._shop_lot(slot, lay, "Church") is None)


def h6():
    from db import presence_seed as ps
    import world_clock
    bad = []
    for sub in hp.HOUSE_KINDS:
        for form in hp.KIND_FORMS[hp.HOUSE_KINDS[sub]]:
            w, l = {"Small House": (7.4, 10.8), "Big House": (12.0, 17.0), "Large Farm House": (14.0, 22.0)}[_ALIAS.get(sub, sub)]
            p = hp.plan_town_house(sub, "p", w, l, mirror_key=_mk(w, l), town_key=TOWN, form=form)
            if p is None:
                continue
            nodes, edges = [], []
            lp.emit_landmark_interior(p, nodes, edges, "loc_h6", 0.0, 0.0, 0.0, 0.0, "town", occupant=None,
                                      wealth="middling", seed_key=_seed(w, l))
            meta = sorted([(nd["id"], nd["z_level"], json.dumps(nd["blob"])) for nd in nodes if nd["type"] == "Room"],
                          key=lambda t: (t[1], t[0]))
            what = {f"loc_h6_{r['key']}": r["what"] for r in p["rooms"]}
            bed = next(f"loc_h6_{r['key']}" for r in p["rooms"] if r["what"] in hp._BEDROOMS)
            day_ok = night_ok = True
            for d in range(8):
                dk = f"1066-03-{d + 1:02d}"
                where = ps._house_room_for(f"ch_probe_{d}", 11, dk, meta, bed)
                if where != bed and what.get(where) not in ("hall", "hall_up"):
                    day_ok = False
                night_h = next((h for h in (23, 0, 1, 2) if world_clock.household_night_hour(dk, h)), 23)
                if ps._house_room_for(f"ch_probe_{d}", night_h, dk, meta, bed) != bed:
                    night_ok = False
            if not day_ok or not night_ok:
                bad.append(f"{sub} {form}: day {day_ok} night {night_ok}")
    check("H6 by day the household keeps the HALL (now and then its own room), never the passage the door opens "
          "into; by night its bed", not bad, "; ".join(bad[:4]))


def h7(conn):
    from db import generate_on_demand as gd
    from db import presence_seed as ps
    from db import sleep_assign
    from db import town_layout
    import move_engine
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id")
    picks, v2 = [], {}
    want = set(hp.HOUSE_KINDS)
    for (pid,) in places:
        if not want:
            break
        try:
            lay, _ = gd.ensure_layout_geometry(conn, pid)
        except Exception:
            continue
        if not lay:
            continue
        for i, b in enumerate(lay.get("buildings") or []):
            if b.get("name") in want and not b.get("structure_id") and town_layout.has_door(b):
                picks.append((pid, i, b["name"]))
                v2[pid] = town_layout.is_v2_layout(lay)
                want.discard(b["name"])
                break
    check("H7 unraised house lots found on the world copy", len(picks) >= 2, str(picks))
    move_engine.configure(conn, lambda: {})
    g_orig = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    try:
        for sett, idx, sub in picks:
            hid, made = gd.materialize_single_lot(conn, sett, idx)
            check(f"H7 the {sub} lot is raised", bool(hid) and made)
            rms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                       "RETURN r.id, r.name, r.z_level, r.blob, r.polygon ORDER BY r.id", {"b": hid})
            blobs = [json.loads(b or "{}") for _r, _n, _z, b, _p in rms]
            forms = {b.get("house_form") for b in blobs}
            check(f"H7 the {sub} is built by the forms (every room house_plan 1, one house_form)",
                  rms and all(b.get("house_plan") == hp.HOUSE_PLAN_VERSION for b in blobs) and len(forms) == 1
                  and next(iter(forms)) in hp.FORMS, str(forms))
            sblob = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob, b.local_x, b.local_y, b.width, b.height",
                         {"b": hid})[0]
            sb = json.loads(sblob[0] or "{}")
            tier = gd._hall_wealth(conn, sett, (sub,))
            lot = sb.get("shop_lot") if isinstance(sb.get("shop_lot"), dict) else None
            if v2.get(sett):
                check(f"H7 the {sub}'s Structure blob carries its lot", isinstance(lot, dict), str(sb.get("shop_lot")))
            mk = th.lot_key(sblob[1], sblob[2])
            vkey = f"{sett}|{mk}"
            kind = hp.HOUSE_KINDS[sub]
            if lot is not None:
                tier = hp.house_means(kind, tier or hp.default_tier(kind), float(sblob[3]), float(sblob[4]), vkey)
            p = hp.plan_town_house(sub, hid, sblob[3], sblob[4], mirror_key=mk, town_key=sett, wealth=tier, lot=lot)
            entry_name = next((r["name"] for r in p["rooms"] if r["key"] == p["entrance"]["room"]), None) if p else None
            try:
                er = move_engine.entrance_room_of(hid)
            except Exception as exc:
                er = f"error {exc}"
            check(f"H7 the {sub}'s street door opens into its entry room",
                  bool(p) and er == f"{hid}_{p['entrance']['room']}", f"{er} vs {entry_name}")
            check(f"H7 the pure plan for the {sub}'s inputs names the very rooms stored (one interior per lot)",
                  p is not None and sorted(r["name"] for r in p["rooms"]) == sorted(n for _r, n, _z, _b, _p in rms),
                  f"{sorted(r['name'] for r in p['rooms']) if p else None} vs {sorted(n for _r, n, _z, _b, _p in rms)}")
            res = [r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) RETURN c.id "
                                      "ORDER BY c.id", {"b": hid})]
            by_bed = sleep_assign.ensure_sleep_assignments(conn, hid)
            bed_of = {cid: rid for rid, cids in by_bed.items() for cid in cids}
            room_ids = {r for r, _n, _z, _b, _p in rms}
            check(f"H7 every resident of the {sub} ({len(res)}) has a bed room in it",
                  bool(res) and all(bed_of.get(c) in room_ids for c in res), f"{res} {bed_of}")
            gd.ensure_enough_beds(conn, hid)
            cap = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                       "WHERE a.type = 'AssetPoint' RETURN a.name", {"b": hid})
            n_cap = sum(BED_CAPACITY.get(a, 0) for (a,) in cap)
            # (the first visit's bedroll top-up lays what the walls allow; a big family in a small house may still
            # share: sleep_assign deals every soul a ROOM either way, checked above)
            print(f"     ({sub}: {n_cap} sleeping places for {len(res)} after the first visit's top-up)")
            check(f"H7 the {sub} lays at least the beds its plan dealt ({n_cap} for {p['capacity'] if p else '?'})",
                  bool(p) and n_cap >= min(len(res), p["capacity"]))
            if g_orig:
                conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                             {"d": datetime.date(1066, 3, 2), "t": 11 * 60})
            locs = {}
            ps.seed_structure_presence(conn, hid, locs, player_id="ch_probe_player", full=True)
            day_rooms = {f"{hid}_{r['key']}" for r in (p["rooms"] if p else []) if r.get("role") == "hall"}
            here = [c for c in res if locs.get(c)]
            check(f"H7 by day the {sub}'s household stands in its rooms, in the hall or a bed room (never a passage)",
                  bool(here) and all(locs[c] in (day_rooms | set(bed_of.values())) for c in here), str(locs))
            before = sorted((r, n, pg) for r, n, _z, _b, pg in rms)
            again = gd.ensure_structure_interior(conn, hid)
            sid2, made2 = gd.materialize_single_lot(conn, sett, idx)
            rms2 = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                        "RETURN r.id, r.name, r.polygon ORDER BY r.id", {"b": hid})
            check(f"H7 the {sub}'s stored interior is never regenerated (a fill and a second raise change nothing)",
                  again is False and sid2 == hid and not made2 and sorted(tuple(x) for x in rms2) == before)
            # A HOLLOW copy of the same lot (the same blob, no rooms) filled lazily makes the same interior
            hollow = f"loc_probe_hollow_{idx}"
            srow = rows("MATCH (b:LocationNode {id: $b}) RETURN b.name, b.x, b.y, b.elevation", {"b": hid})[0]
            gd._insert_nodes_edges(conn, [{
                "id": hollow, "name": srow[0], "type": "Structure", "x": float(srow[1]), "y": float(srow[2]),
                "elevation": float(srow[3] or 0.0), "local_x": float(sblob[1]), "local_y": float(sblob[2]),
                "width": float(sblob[3]), "height": float(sblob[4]), "z_level": 0, "blob": sb}],
                [{"type": "CONTAINS", "from": sett, "to": hollow}])
            filled = gd.ensure_structure_interior(conn, hollow)
            rms3 = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                        "RETURN r.id, r.name, r.polygon ORDER BY r.id", {"b": hollow})
            def _shape(rs, sid):
                return sorted((r[len(sid):], n, json.dumps([[round(c, 3) for c in pt] for pt in json.loads(pg)[0]]))
                              for r, n, pg in rs)
            same = _shape(rms3, hollow) == _shape(rms2, hid)      # (to the millimetre: the angle is stored rounded)
            check(f"H7 a hollow {sub} of the same lot filled lazily gets the very interior the raise made",
                  bool(filled) and same, f"{len(rms3)} rooms vs {len(rms2)}: "
                  f"{sorted((r[len(hollow):], n, pg[:60]) for r, n, pg in rms3)[:1]} vs "
                  f"{sorted((r[len(hid):], n, pg[:60]) for r, n, pg in rms2)[:1]}")
    finally:
        if g_orig and g_orig[0][0] is not None and g_orig[0][1] is not None:
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": g_orig[0][0], "t": int(g_orig[0][1])})
    print(f"     (the places' layouts: {sorted({('v2' if v else 'v1') for v in v2.values()})})")


def h8():
    """P8c: the older slot names take their kind's forms, each with its own narrowing; none planned means a kept kit."""
    kind_ok = all(hp.HOUSE_KINDS[a] == hp.HOUSE_KINDS[b] for a, b in _ALIAS.items())
    check("H8 Cottage is a small house; Longhouse and Farmhouse are farm houses; the wilderness Farmstead stays on poi_generator", kind_ok and "Farmstead" not in hp.HOUSE_KINDS)
    seen = {a: set() for a in _ALIAS}
    bad, none = [], []
    for sub in _ALIAS:
        for size in SIZES:
            w, l = LOTS[sub][size]
            for tier in ("poor", "middling", "rich"):
                for n in range(8):
                    p = hp.plan_town_house(sub, f"h8_{sub}_{n}", w, l, mirror_key=f"{n}:{size}", town_key=TOWN,
                                           wealth=tier)
                    if p is None:
                        none.append((sub, size, tier))
                        continue
                    seen[sub].add(p["form"])
                    if sub == "Cottage" and p["form"] == "two_up" and tier != "rich":
                        bad.append(("two_up below rich", size, tier))
                    if sub == "Longhouse" and p["form"] not in ("longhouse", "laithe") and \
                            {"longhouse", "laithe"} & set(hp.forms_for("farm", w, l, tier)):
                        bad.append(("Longhouse form", p["form"], size))
    check("H8 every older slot name is planned on small, median and large lots", not none, str(none[:4]))
    check("H8 a Cottage takes the two-up house only on a wealthy lot; a Longhouse is a longhouse or a laithe",
          not bad, str(bad[:4]))
    check("H8 a Cottage varies (cot and two-cell both come)", {"cot", "two_cell"} <= seen["Cottage"], str(seen["Cottage"]))
    check("H8 a Farmhouse takes more than one farm form", len(seen["Farmhouse"]) >= 2, str(seen["Farmhouse"]))


def main():
    h1()
    h2()
    h3()
    h4()
    h5()
    h6()
    h8()
    work = tempfile.mkdtemp(prefix="house_forms_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "house_forms_probe"))
            ph.assert_single_identity()
            h7(conn)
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
