"""SHOP FORMS PROBE (P8, 2026-11-14): the town shops' five forms (db/town_shop_plan.py: burgage, side entry, stall,
yard, townhouse), chosen by the building's real lot and its trade, its arrangement keyed on the building.

The user (11-14): "they all have the same layout. I would like to see more procedural generation, so the buildings
don't look the same every time you visit the same type in a different city!"

F1  every form of every trade on its small, median and large lot, free-standing, mid-row and on a corner (either hand):
    the plan validates (landmark_plans.validate_plan), every room reachable, the ground floor TILES the lot, the upper
    floor stays inside it, the street door is the town's own (0, -l/2) and opens into the SHOP at least 1.2 m from its
    side walls; the shop, the work room, the two stair rects (one rect), a chamber or a sleeping loft stand; the beds
    hold the household. Every lot from the least (4.8 x 7.5) to 18 x 26 has a form (never the old kit for a shop lot).
F2  emitted (the very nodes the game stores): the COUNTER stands in the shop, its customer side reached from the street
    door by a walk round the furniture and its keeper's side clear; the trade's signature pieces in its work room; EVERY
    door of each storey reached on foot (from the street door below, from the stair above) round the furniture; no
    floor piece in a doorway's keep-out; no two pieces overlap; nothing essential missed; every room lit; beds only in
    the chamber, the garret or the sleeping loft, each backed on a wall; no window in a row neighbour's party wall,
    in a loft's open void wall over the shop, or in an outdoor yard; every fire on an outer wall (the street's, the
    yard's or a party wall's chimney, never a loft void); every name a catalogue name
F3  each building its own: the same trade's lot in sixteen towns takes more than one form (where more than one fits) and
    at least 90% of town pairs differ in form or arrangement (the rooms, the hand); two lots of one town differ; the
    small, the median and the large lot of one trade do not all take one form
F4  determinism: the same inputs give the same plan and the same emitted pieces, whatever the structure's id
F5  lot_context reads the v2 slot (row_touch: left is the lot's +x; the yard behind its back wall from its plot); a
    corner plot's side-entry work room or townhouse counting room is on its open side; house_means steps a big lot up
    and a small one down by at most one tier (only with the lot's facts: emit keeps the town's tier without them)
F6  the keeper by role (presence_seed._house_room_for on real `emit` room blobs): `emit` stamps `shop_room` on the
    front Shop and `work_room` on `work` (and `work2`); by day the master keeps his `shop_room` without the 1-in-4
    bedroom retreat, a hand keeps the `work_room` (now and then in his room), everyone abed at night; a house with no
    work room is unchanged
F7  on a world COPY: a town's two shop lots raised (materialize_single_lot): every room `shop_plan` 2 with its
    `shop_form`; the street door opens into the Shop; the counter in it; the master found and seeded in the Shop; a v2
    lot's Structure blob carries its `shop_lot`; the stored interior is never regenerated (ensure_structure_interior and
    a second raise leave the same rooms); the pure plan for the same inputs names the very rooms that were stored; and
    with real `emit` rooms and real master/hand role strings where `hand_cid < master_cid`, `seed_structure_presence`
    stands the master in the Shop and the Apprentice / Hand in the work room

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe shop_forms_probe
"""
import datetime
import itertools
import json
import math
import os
import shutil
import sys
import tempfile
import zlib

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
from db import town_shop_plan as ts  # noqa: E402
from db import town_shop_probe as tsp  # noqa: E402  (its counter walk, door boxes and catalogue tables)
from db.castle_grammar import doors as castle_doors  # noqa: E402
from db.sleep_assign import BED_CAPACITY  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


CTX = {"free": {}, "row": {"touch_left": True, "touch_right": True, "yard": 0.0},
       "cornerL": {"touch_left": False, "touch_right": True, "yard": 4.0},
       "cornerR": {"touch_left": True, "touch_right": False, "yard": 0.0}}
SIZES = ("small", "median", "large")
BEDROOMS = ("chamber", "garret", "loftbed")
TOWN = "loc_probe_forms_town"
KNOWN = set(lp.MAPPED_NAMES) | set(lz.NEW_PROPS) | set(rc.FOOTPRINT) | set(lz.NEW_SIZE) | set(lp.SIZE)


def _lots(sub):
    lots = tsp.LOTS[sub]
    if sub == "Smithy":
        lots = [(9, 13), (10, 14), (12, 17)]
    return {"small": lots[0], "median": lots[len(lots) // 2], "large": lots[-1]}


def _plans(sizes=SIZES, ctxs=tuple(CTX), forms=ts.FORMS, tier="middling"):
    """(sub, size, (w, l), ctx name, form, plan) for every form each lot fits."""
    for sub in sorted(ts.SHOP_KINDS):
        trade = ts.SHOP_KINDS[sub]
        for size in sizes:
            w, l = _lots(sub)[size]
            fits = ts.forms_for(trade, float(w), float(l), tier)
            for form in forms:
                if form not in fits:
                    continue
                for cn in ctxs:
                    mk = th.lot_key(10.0 + w, 20.0 + l)
                    yield sub, size, (w, l), cn, form, ts.plan_town_shop(
                        sub, "probe", w, l, mirror_key=mk, town_key=TOWN, wealth=tier, lot=CTX[cn], form=form)


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def f1():
    bad, missing, total, seen_forms, refused = [], [], 0, {}, []
    for sub, size, (w, l), cn, form, plan in _plans():
        total += 1
        tag = f"{sub} {size} {w}x{l} {cn} {form}"
        if plan is None:
            refused.append(tag)   # (the fit could not furnish the form cleanly on this lot: it is not offered)
            continue
        seen_forms.setdefault(ts.SHOP_KINDS[sub], set()).add(plan["form"])
        if plan["form"] != form:
            bad.append(f"{tag}: forced form came back {plan['form']}")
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
        what = {r["key"]: r["what"] for r in plan["rooms"]}
        ent = plan["entrance"]
        if what.get(ent["room"]) != "shop" or abs(ent["x"]) > 1e-6 or abs(ent["y"] + l / 2.0) > 1e-6:
            bad.append(f"{tag}: entrance {ent}")
        shop = next(r for r in plan["rooms"] if r["key"] == "shop")
        if not (shop["rect"][0] + 1.2 <= 0.0 <= shop["rect"][2] - 1.2):
            bad.append(f"{tag}: the street door is too near the shop's side wall {shop['rect']}")
        have = set(what.values())
        need = {"shop", "work", "stairs"}
        if need - have or not (have & {"chamber", "loftbed"}):
            missing.append(f"{tag}: {sorted(have)}")
        stairs = [r for r in plan["rooms"] if r["what"] == "stairs"]
        if len(stairs) != 2 or stairs[0]["rect"] != stairs[1]["rect"]:
            bad.append(f"{tag}: the stairs {[s['rect'] for s in stairs]}")
        if plan["capacity"] < ts.headcount_of(sub):
            bad.append(f"{tag}: {plan['capacity']} beds for {ts.headcount_of(sub)}")
    check(f"F1 every form of every trade on its small, median and large lot, free, mid-row and corner ({total} cases, "
          f"{total - len(refused)} planned): validates, tiles the lot, street door (0, -l/2) into the shop", not bad,
          "; ".join(bad[:4]))
    print(f"     ({len(refused)} of {total} cases refused by the fit -- the form could not be furnished cleanly on that "
          f"lot, so it is never dealt there: {refused[:6]})")
    check("F1 the fit refuses at most a quarter of the cases the lot's size would allow",
          len(refused) <= total // 4, f"{len(refused)} of {total}")
    check("F1 the shop, the work room, the stairs and a bed-chamber (or sleeping loft) stand in every form",
          not missing, "; ".join(missing[:4]))
    every = {t: f for t, f in seen_forms.items()}
    # (the tanner's lots are all wide yards, 12 x 18 m and over: too wide for a burgage, too big for a stall-house, and
    # a townhouse only for a rich one; it takes the side entry and the yard)
    check("F1 every trade can take at least three forms on its lots (the tanner two)",
          all(len(f) >= (2 if t == "tanner" else 3) for t, f in every.items()),
          str({t: sorted(f) for t, f in every.items()}))
    none = []
    for sub in sorted(ts.SHOP_KINDS):
        for w in (4.8, 5.5, 6.5, 7.5, 8.5, 9.5, 11.0, 13.0, 15.0, 18.0):
            for l in (7.5, 8.5, 10.0, 12.0, 14.0, 16.0, 19.0, 22.0, 26.0):
                for tier in th.WEALTH_TIERS:
                    if ts.plan_town_shop(sub, "p", w, l, mirror_key=th.lot_key(w, l), town_key=TOWN,
                                         wealth=tier) is None:
                        none.append(f"{sub} {w}x{l} {tier}")
    check("F1 every lot from the least (4.8 x 7.5) to 18 x 26, every tier, has a form (no shop lot falls to the old kit)",
          not none, "; ".join(none[:5]))
    check("F1 a lot under the least, or a kind that is no shop, has none (the old kit keeps it)",
          ts.plan_town_shop("Jeweler", "p", 4.0, 9.0) is None and ts.plan_town_shop("Bakery", "p", 8.0, 6.0) is None
          and ts.plan_town_shop("Tavern", "p", 8.0, 12.0) is None)


# ---- the walk ---------------------------------------------------------------------------------------------------------
BODY = 0.22          # the walker's radius
WALL = 0.12          # half a wall's thickness


def _floor_shapes(pieces):
    return [lz.foot(n, x, y, f) for n, x, y, f, hung in pieces
            if not hung and n not in lz.WALL_FLAT and n not in tsp.HANGINGS and n not in rc._WALL_HUNG]


def _door_list(plan, z):
    """[(a, b, x, y, kind)] of the storey's doors (the emitter's points and kinds), with the street door (a = None)."""
    by = {r["key"]: r for r in plan["rooms"]}
    out = []
    for a, b in plan["links"]:
        ra, rb = by[a], by[b]
        if ra["z"] != z or rb["z"] != z:
            continue
        e = lp._shared_edge(ra["rect"], rb["rect"])
        horiz = abs(ra["rect"][3] - rb["rect"][1]) < 1e-6 or abs(ra["rect"][1] - rb["rect"][3]) < 1e-6
        out.append((a, b, e[0], e[1], lp._door_kind(ra, rb, e[2], plan["door_opts"].get((a, b))), horiz))
    if z == 0:
        ent = plan["entrance"]
        out.append((None, ent["room"], ent["x"], ent["y"], "normal", True))
    return out


def walk_faults(plan, out, z, step=0.1):
    """The doors of storey z a walker cannot reach round the furniture, from the street door (ground) or the stair."""
    from collections import deque
    rooms = [r for r in plan["rooms"] if r["z"] == z]
    if not rooms:
        return []
    shapes = {r["key"]: _floor_shapes(out[r["key"]]) for r in rooms}
    xs = [v for r in rooms for v in (r["rect"][0], r["rect"][2])]
    ys = [v for r in rooms for v in (r["rect"][1], r["rect"][3])]
    x0, y0, x1, y1 = min(xs) - 1.0, min(ys) - 1.0, max(xs) + 1.0, max(ys) + 1.0
    nx, ny = int((x1 - x0) / step) + 1, int((y1 - y0) / step) + 1
    doors = _door_list(plan, z)
    inset = WALL + BODY

    def blocked(key, x, y):
        return any(tsp._inside(s, x, y, BODY) for s in shapes[key])

    free = {}

    def ok(i, j):
        if (i, j) in free:
            return free[(i, j)]
        x, y = x0 + i * step, y0 + j * step
        res = False
        for r in rooms:
            rx1, ry1, rx2, ry2 = r["rect"]
            if rx1 + inset <= x <= rx2 - inset and ry1 + inset <= y <= ry2 - inset:
                res = not blocked(r["key"], x, y)
                break
        if not res:
            # a doorway: the opening (less the body) across the wall's band
            for a, b, dx, dy, kind, horiz in doors:
                hw = castle_doors.half_w(kind) - 0.12
                along, across = (x - dx, y - dy) if horiz else (y - dy, x - dx)
                if abs(along) <= hw and abs(across) <= inset + step:
                    keys = [k for k in (a, b) if k]
                    res = not any(blocked(k, x, y) for k in keys)
                    break
        free[(i, j)] = res
        return res

    def cell(x, y):
        return int(round((x - x0) / step)), int(round((y - y0) / step))

    if z == 0:
        ent = plan["entrance"]
        start = cell(ent["x"], ent["y"] + inset + 0.15)
    else:
        st = next(r for r in rooms if r["what"] == "stairs")
        start = cell((st["rect"][0] + st["rect"][2]) / 2.0, (st["rect"][1] + st["rect"][3]) / 2.0)
    if not ok(*start):
        # (the stair's middle may hold its light's stand: any free cell of the stair room)
        st = next(r for r in rooms if r["key"] == (plan["entrance"]["room"] if z == 0 else "stairs1"))
        cand = [(i, j) for i in range(nx) for j in range(ny)
                if st["rect"][0] < x0 + i * step < st["rect"][2] and st["rect"][1] < y0 + j * step < st["rect"][3]
                and ok(i, j)]
        if not cand:
            return ["no free floor at the start"]
        start = cand[0]
    seen = {start}
    q = deque([start])
    while q:
        i, j = q.popleft()
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (i + di, j + dj)
            if 0 <= n[0] < nx and 0 <= n[1] < ny and n not in seen and ok(*n):
                seen.add(n)
                q.append(n)
    lost = []
    for a, b, dx, dy, _kind, _h in doors:
        c = cell(dx, dy)
        if not any((c[0] + di, c[1] + dj) in seen for di in range(-2, 3) for dj in range(-2, 3)):
            lost.append(f"door {a}-{b}")
    return lost


def keeper_side_clear(room, pieces):
    """The keeper's side of the counter (between it and its wall): a body stands there."""
    ctr = next(((x, y, f) for n, x, y, f, _h in pieces if n == "Counter"), None)
    if ctr is None or ctr[2] is None:
        return False
    cx, cy, (fx, fy) = ctr
    others = [s for s in _floor_shapes(pieces) if s.name not in ("Counter", "Stool")]
    # (a place behind it, between its back and the wall, within its length, clear of every other piece: the rule
    # town_shop_plan.keeper_spot states and its fit keeps)
    return ts.keeper_spot(room, cx, cy, fx, fy, others) is not None


def f2():
    bad, unreach, keeper, walk, door_bad, overlap, ess, dark, names_bad, beds_bad, party_bad, void_bad, yard_bad, sig = (
        [], [], [], [], [], [], [], [], [], [], [], [], [], [])
    n = void_seen = yard_seen = 0
    for tier in th.WEALTH_TIERS:
        sizes = SIZES if tier == "middling" else ("median",)
        ctxs = tuple(CTX) if tier == "middling" else ("row", "cornerL")
        for sub, size, (w, l), cn, form, plan in _plans(sizes, ctxs, tier=tier):
            if plan is None:
                continue
            n += 1
            tag = f"{sub} {size} {cn} {form} {tier}"
            trade = plan["trade"]
            seed = f"{TOWN}|{th.lot_key(10.0 + w, 20.0 + l)}"
            out, made = tsp._emitted(plan, tier, seed=seed)
            if made["essential"]:
                ess.append(f"{tag}: {made['essential']}")
            if plan["form"] == "stall" and not any(rm.get("void") for rm in plan["rooms"] if rm["z"] > 0):
                void_bad.append(f"{tag}: stall plan has no loft void wall")
            work_names = set()
            beds = 0
            for r in plan["rooms"]:
                ps = out[r["key"]]
                names = [p[0] for p in ps]
                for nm in set(names) - KNOWN:
                    names_bad.append(f"{tag}: {nm}")
                if not any(lp._LIGHTABLE.search(nm) for nm in names):
                    dark.append(f"{tag} {r['key']}")
                shapes = _floor_shapes(ps)
                for i, s in enumerate(shapes):
                    for t in shapes[i + 1:]:
                        if rc.penetration(s, t) > rc.overlap_allowance(s.name, t.name) + 1e-6:
                            overlap.append(f"{tag} {r['key']}: {s.name} x {t.name}")
                    for k in tsp._door_boxes(plan, r):
                        if rc.door_blocks(s, k):
                            door_bad.append(f"{tag} {r['key']}: {s.name} in a doorway")
                cap = sum(BED_CAPACITY.get(nm, 0) for nm in names)
                beds += cap
                if cap and r["what"] not in BEDROOMS:
                    bad.append(f"{tag}: a bed in the {r['what']}")
                if r["what"] in ("work", "work2"):
                    work_names |= set(names)
                if r["what"] == "yard":
                    yard_seen += 1
                    if r.get("windows"):
                        yard_bad.append(f"{tag} {r['key']}: outdoor yard has windows={r.get('windows')}")
                if r["what"] == "shop":
                    if "Counter" not in names:
                        bad.append(f"{tag}: no counter in the shop")
                    else:
                        if not tsp.counter_reachable(r, ps, (plan["entrance"]["x"], plan["entrance"]["y"])):
                            unreach.append(tag)
                        if not keeper_side_clear(r, ps):
                            keeper.append(tag)
                room = lz._Room(r, plan["rooms"], plan["entrance"], [], "x")
                if r.get("void"):
                    void_seen += 1
                    for sd in r["void"]:
                        if sd in (r.get("party") or ()):
                            void_bad.append(f"{tag} {r['key']}: void side {sd} merged into party")
                        if room.exterior_spans(sd) or room.fire_spans(sd):
                            void_bad.append(f"{tag} {r['key']}: void side {sd} kept exterior/fire spans {room.segs[sd]}")
                for s in shapes:
                    if s.name in BED_CAPACITY:
                        gap = room.backed_gap(s)
                        if gap is None or gap > rc.WALL_CLEAR + 0.1:
                            beds_bad.append(f"{tag} {r['key']}: a {s.name} {gap} off its wall")
                    if s.name in lz.FIRES:
                        # a fire on an outer wall: the street's, the yard's, or a row neighbour's party wall (its
                        # chimney stack), never a partition, stair or loft void
                        side = room._side_of(s.cx, s.cy)
                        c = s.cx if side in ("S", "N") else s.cy
                        kinds = {k for a, b, k in room.segs[side] if a - 1e-6 <= c <= b + 1e-6}
                        if "void" in kinds:
                            void_bad.append(f"{tag} {r['key']}: the {s.name} on a void wall")
                        if not kinds <= {"exterior", "party"}:
                            party_bad.append(f"{tag} {r['key']}: the {s.name} on a {kinds} wall")
            lack = ts.signature_missing(trade, work_names)
            if lack:
                sig.append(f"{tag}: the work room lacks {sorted(lack)}")
            if beds < ts.headcount_of(sub):
                bad.append(f"{tag}: {beds} beds for {ts.headcount_of(sub)}")
            for z in (0, 1):
                walk += [f"{tag} z{z}: {x}" for x in walk_faults(plan, out, z)]
            # no window on a party wall, a loft void wall, or an outdoor yard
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
                            party_bad.append(f"{tag} {r['key']}: a window in its {sd} party wall")
                    for sd in (r.get("void") or ()):
                        if on.get(sd):
                            void_bad.append(f"{tag} {r['key']}: a window in its {sd} loft void wall")
                    if r["what"] == "yard" and (any(on.values()) or (x1 < wx < x2 and y1 < wy < y2)):
                        yard_bad.append(f"{tag} {r['key']}: a window at ({wx:.2f}, {wy:.2f}) in outdoor yard")
    v_room = {"key": "loft", "name": "Sleeping Loft", "rect": (-3.0, 0.0, 3.0, 3.5), "z": 1, "kind": "bedroom",
              "windows": True, "void": ["S"],
              "zones": {"ops": [lz.hearth(("S", "N"), 0.5, vignette="hearth_bare"),
                                lz.windows_max(4, prefer=("S",))]}}
    zr_open = lz.furnish(v_room, [v_room], None, [], "probe_void_open")
    sibs = [{"key": "n", "rect": (-3.0, 3.5, 3.0, 6.0), "z": 1, "kind": "storage"},
            {"key": "w", "rect": (-5.0, 0.0, -3.0, 3.5), "z": 1, "kind": "storage"},
            {"key": "e", "rect": (3.0, 0.0, 5.0, 3.5), "z": 1, "kind": "storage"}]
    zr_boxed = lz.furnish(v_room, [v_room] + sibs, None, [], "probe_void_boxed")
    fires_open = [p for p in zr_open["pieces"] if p["name"] in lz.FIRES]
    fires_boxed = [p for p in zr_boxed["pieces"] if p["name"] in lz.FIRES]
    check(f"F2 the counter in every shop; beds hold the household, only in a bed-chamber ({n} emitted)", not bad,
          "; ".join(bad[:4]))
    check("F2 the counter's customer side is reached from the street door round the furniture", not unreach,
          "; ".join(unreach[:4]))
    check("F2 the keeper's side of the counter is clear (he can stand at it)", not keeper, "; ".join(keeper[:4]))
    check("F2 the trade's signature pieces stand in its work room", not sig, "; ".join(sig[:4]))
    check("F2 every door of each storey is reached on foot (street door below, the stair above)", not walk,
          "; ".join(walk[:4]))
    check("F2 no floor piece stands in a doorway's keep-out", not door_bad, "; ".join(door_bad[:3]))
    check("F2 no two pieces overlap", not overlap, "; ".join(overlap[:3]))
    check("F2 nothing essential is missed (a counter, a fire, a table, a bed)", not ess, "; ".join(ess[:3]))
    check("F2 every room has a light", not dark, "; ".join(dark[:3]))
    check("F2 every bed is backed on a wall", not beds_bad, "; ".join(beds_bad[:3]))
    check("F2 no window in a row neighbour's party wall; every fire on an outer wall (a party wall's stack allowed)", not party_bad, "; ".join(party_bad[:3]))
    check("F2 loft open void wall is separate from party and gets neither a window nor a fire",
          void_seen > 0 and not void_bad
          and zr_open["wall_kinds"]["S"] == [(-3.0, 3.0, "void")]
          and bool(zr_open["windows"]) and all(sd != "S" for sd, _c in zr_open["windows"])
          and len(fires_open) == 1
          and lz._Room(v_room, [v_room], None, [], "probe_void_open")._side_of(fires_open[0]["x"], fires_open[0]["y"]) == "N"
          and not zr_boxed["windows"] and not fires_boxed and "Hearth" in zr_boxed["missed"],
          "; ".join(void_bad[:3]) or f"open={zr_open} boxed={zr_boxed}")
    check("F2 outdoor yard room gets no windows",
          yard_seen > 0 and not yard_bad,
          "; ".join(yard_bad[:3]) or f"yard_seen={yard_seen}")
    check("F2 every piece is a catalogue name", not names_bad, "; ".join(names_bad[:3]))


def _sig(plan):
    # (the arrangement a visitor sees: the form, the hand, the rooms, the counter's wall, the set piece's wall)
    return (plan["form"], plan["mirrored"], plan["variety"]["counter"], plan["variety"]["set"],
            tuple(sorted((r["z"], r["what"], tuple(round(v, 1) for v in r["rect"])) for r in plan["rooms"])))


def f3():
    towns = [f"loc_probe_town_{i:02d}" for i in range(16)]
    ctxs = list(CTX.values())
    low, poor_pairs, mono = [], [], []
    shares = {}
    for sub in sorted(ts.SHOP_KINDS):
        trade = ts.SHOP_KINDS[sub]
        w, l = _lots(sub)["median"]
        sigs, forms = [], set()
        for i, t in enumerate(towns):
            p = ts.plan_town_shop(sub, "s", w, l, mirror_key=th.lot_key(100.0, 200.0), town_key=t, wealth="middling",
                                  lot=ctxs[i % len(ctxs)])
            sigs.append(_sig(p))
            forms.add(p["form"])
        fits = ts.forms_for(trade, float(w), float(l), "middling")
        if len(fits) > 1 and len(forms) < 2:
            low.append(f"{sub}: {forms} of {fits}")
        pairs = list(itertools.combinations(range(len(towns)), 2))
        share = sum(1 for a, b in pairs if sigs[a] != sigs[b]) / len(pairs)
        shares[sub] = round(share, 3)
        if share < 0.9:
            poor_pairs.append(f"{sub}: {share:.2f}")
        by_size = {ts.plan_town_shop(sub, "s", *_lots(sub)[sz], mirror_key=th.lot_key(1.0, 2.0), town_key=t)
                   ["form"] for sz in SIZES for t in towns[:3]}
        if len(by_size) < 2 and sub != "Jeweler":
            mono.append(f"{sub}: {by_size}")
    check("F3 the same trade's lot in sixteen towns takes more than one form (where more than one fits)", not low,
          "; ".join(low[:4]))
    check("F3 at least 90% of pairs of one trade's shop in two towns differ in form or arrangement", not poor_pairs,
          "; ".join(poor_pairs[:4]) + f" {shares}")
    print(f"     (pairs that differ, by trade: {shares})")
    a = ts.plan_town_shop("Bakery", "s", 8, 12, mirror_key=th.lot_key(100.0, 200.0), town_key=towns[3])
    b = ts.plan_town_shop("Bakery", "s", 8, 12, mirror_key=th.lot_key(160.0, 200.0), town_key=towns[3])
    check("F3 two bakeries of one town (two lots) differ", _sig(a) != _sig(b))
    check("F3 a trade's small, median and large lots in three towns do not all take one form", not mono, "; ".join(mono[:4]))


def f4():
    mk = th.lot_key(100.0, 200.0)
    lot = CTX["cornerL"]
    a = ts.plan_town_shop("Tailor", "s1", 8, 13, mirror_key=mk, town_key=TOWN, wealth="middling", lot=lot)
    b = ts.plan_town_shop("Tailor", "s2", 8, 13, mirror_key=mk, town_key=TOWN, wealth="middling", lot=lot)
    same = [(r["key"], r["what"], r["rect"], r["zones"]) for r in a["rooms"]] == \
        [(r["key"], r["what"], r["rect"], r["zones"]) for r in b["rooms"]]
    n1, n2 = [], []
    ts.emit(n1, [], "probe-shop-1", "Tailor", 100.0, 200.0, 8.0, 13.0, 0.0, 0.0, TOWN, wealth="middling", lot=lot)
    ts.emit(n2, [], "probe-shop-2", "Tailor", 100.0, 200.0, 8.0, 13.0, 0.0, 0.0, TOWN, wealth="middling", lot=lot)

    def pieces(ns):
        return [(n["name"], round(n["local_x"], 4), round(n["local_y"], 4)) for n in ns if n["type"] == "AssetPoint"]
    check("F4 the same inputs give the same plan and the same emitted pieces, whatever the structure's id",
          same and a["variety"] == b["variety"] and pieces(n1) == pieces(n2) and pieces(n1))


def f5():
    slot = {"x": 50.0, "z": 80.0, "w": 8.0, "l": 12.0, "angle": 0.0, "row_touch": {"left": True, "right": False},
            "plot": 0}
    layout = {"plots": [{"poly": [[46.0, 74.0], [54.0, 74.0], [54.0, 91.0], [46.0, 91.0]]}]}
    c = ts.lot_context(slot, layout)
    check("F5 lot_context reads the row and the yard behind the back wall (5 m here)",
          c["touch_left"] and not c["touch_right"] and abs(c["yard"] - 5.0) < 1e-6, str(c))
    slot90 = dict(slot, angle=90.0)
    # (a lot turned 90 degrees: its local +y, its back, runs toward world -x; its back wall at x = 44, the plot's far
    # edge at x = 38: 6 m of yard)
    layout90 = {"plots": [{"poly": [[38.0, 76.0], [56.0, 76.0], [56.0, 84.0], [38.0, 84.0]]}]}
    c90 = ts.lot_context(slot90, layout90)
    check("F5 lot_context turns with the lot (6 m of yard behind a lot turned 90 degrees)",
          abs(c90["yard"] - 6.0) < 1e-6, str(c90))
    check("F5 a slot with nothing known reads as free-standing with no yard",
          ts.lot_context({"x": 0, "z": 0, "w": 6, "l": 9}) == {"touch_left": False, "touch_right": False, "yard": 0.0})
    # a corner plot: the side-entry work room is on the open side (left = +x is the neighbour here, so the work room
    # stands at -x), the townhouse's counting room likewise
    wrong = []
    for lot, open_sign in (({"touch_left": True, "touch_right": False}, -1), ({"touch_left": False, "touch_right": True}, 1)):
        for t in range(6):
            p = ts.plan_town_shop("Mercer", "c", 10, 14, mirror_key=th.lot_key(t, 3.0), town_key=TOWN, lot=lot,
                                  form="side_entry")
            work = next(r for r in p["rooms"] if r["key"] == "work")
            if (work["rect"][0] + work["rect"][2]) / 2.0 * open_sign <= 0:
                wrong.append(f"side_entry {lot} work at {work['rect']}")
    check("F5 a corner plot's side-entry work room is on its open side", not wrong, "; ".join(wrong[:3]))
    steps = []
    for trade, (w, l) in (("baker", (12.0, 14.0)), ("baker", (6.0, 9.0)), ("jeweler", (5.0, 8.0))):
        got = {ts.house_means(trade, "middling", w, l, f"k{i}") for i in range(40)}
        steps.append((trade, w, l, sorted(got)))
    up = steps[0][3] == ["middling", "rich"]
    down = steps[1][3] == ["middling", "poor"]
    check("F5 house_means: a big lot is sometimes a step richer, a small one a step poorer, never more",
          up and down and ts.house_means("baker", "rich", 20, 20, "x") == "rich"
          and ts.house_means("baker", "poor", 4.8, 7.5, "x") == "poor", str(steps))

    def _lot_x_for(w, l, want):
        return next(10.0 + i * 7.0 for i in range(64)
                    if ts.house_means("baker", "middling", w, l, f"{TOWN}|{th.lot_key(10.0 + i * 7.0, 20.0)}") == want)



def f6():
    from db import presence_seed as ps
    ns, es = [], []
    made = ts.emit(ns, es, "sid_f6", "Bakery", 10.0, 20.0, 8.0, 15.0, 0.0, 0.0, TOWN, wealth="middling")
    rooms = [n for n in ns if n.get("type") == "Room"]
    meta = sorted([(n["id"], n["z_level"], json.dumps(n["blob"]) if n.get("blob") else "") for n in rooms],
                  key=lambda r: (r[1] or 0, r[0]))
    by_id = {n["id"]: (n.get("blob") or {}) for n in rooms}
    shop_id = "sid_f6_shop"
    work_id = "sid_f6_work"
    bed_id = next((n["id"] for n in rooms if (n.get("blob") or {}).get("plan_key") in BEDROOMS), None)
    check("F6 emit stamps shop_room on the front Shop and work_room on the work room",
          bool(made) and made.get("form") == "burgage"
          and by_id.get(shop_id, {}).get("shop_room") is True
          and by_id.get(work_id, {}).get("work_room") is True
          and bool(meta) and meta[0][0] != shop_id,
          f"made={made} first={meta[0][0] if meta else None} shop={by_id.get(shop_id)}")

    ymade = None
    yns = []
    for k in range(20):
        yns, yes = [], []
        ymade = ts.emit(yns, yes, "sid_f6y", "Tanner", 10.0 + k * 7.0, 20.0, 14.0, 18.0, 0.0, 0.0, TOWN,
                        wealth="middling")
        if ymade and ymade.get("form") == "yard":
            break
    yblobs = {(n.get("blob") or {}).get("plan_key"): (n.get("blob") or {})
              for n in yns if n.get("type") == "Room"}
    check("F6 wide yard workshop stamps work_room on both work and work2",
          bool(ymade) and ymade.get("form") == "yard"
          and yblobs.get("work", {}).get("work_room") is True
          and yblobs.get("work2", {}).get("work_room") is True,
          f"ymade={ymade} keys={sorted(k for k in yblobs if k)}")

    pairs = [(f"c{i}", f"1066-03-{d:02d}") for i in range(16) for d in range(1, 5)]
    has_retreat_roll = any((zlib.crc32(f"{c}|{d}".encode()) % 4) == 0 for c, d in pairs)
    master = {ps._house_room_for(c, 11, d, meta, bed_id, hand=False) for c, d in pairs}
    hands = {ps._house_room_for(c, 11, d, meta, bed_id, hand=True) for c, d in pairs}
    night = {ps._house_room_for(f"c{i}", 23, "1066-03-01", meta, bed_id, hand=h)
             for i in range(8) for h in (False, True)}
    house = [("h_hall", 0, json.dumps({"room_role": "hall"})), ("h_bed", 1, "{}")]
    plain = [ps._house_room_for(c, 11, d, house, "h_bed", hand=True) for c, d in pairs]
    plain0 = [ps._house_room_for(c, 11, d, house, "h_bed", hand=False) for c, d in pairs]
    check("F6 by day on real emitted blobs the master stays in shop_room, a hand keeps work_room "
          "(now and then in his room), abed at night, and a house with no work room is unchanged",
          bool(bed_id) and has_retreat_roll and master == {shop_id} and hands == {work_id, bed_id}
          and night == {bed_id} and plain == plain0 and set(plain) == {"h_hall", "h_bed"},
          f"master={master} hands={hands} night={night} plain={set(plain)} vs {set(plain0)}")


def f7(conn):
    from db import generate_on_demand as gd
    from db import physique
    from db import placeholder_generator as pg
    from db import presence_seed as ps
    from db import sleep_assign
    from db import town_layout
    from db import trade_engine
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    towns = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id")
    picks = []
    v2 = False
    for sid, blob in towns:
        try:
            kind = (json.loads(blob or "{}") or {}).get("kind")
        except ValueError:
            kind = None
        if kind != "Town":
            continue
        lay, _ = gd.ensure_layout_geometry(conn, sid)
        cand = [(i, b) for i, b in enumerate(lay.get("buildings") or [])
                if b.get("name") in ts.SHOP_KINDS and not b.get("structure_id") and town_layout.has_door(b)]
        if len({b["name"] for _i, b in cand}) >= 2:
            names = set()
            for i, b in cand:
                if b["name"] not in names:
                    names.add(b["name"])
                    picks.append((sid, i, b["name"]))
                if len(picks) == 2:
                    break
            v2 = town_layout.is_v2_layout(lay)
            break
    if len(picks) < 2:
        check("F7 a town with two unraised shop lots", False, str(picks))
        return
    import move_engine
    move_engine.configure(conn, lambda: {})
    g_orig = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    try:
        for sett, idx, kind in picks:
            if g_orig and g_orig[0][0] is not None and g_orig[0][1] is not None:
                conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                             {"d": g_orig[0][0], "t": int(g_orig[0][1])})
            shop_id, made = gd.materialize_single_lot(conn, sett, idx)
            check(f"F7 the {kind} lot is raised", bool(shop_id) and made)
            rms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                       "RETURN r.id, r.name, r.z_level, r.blob, r.polygon ORDER BY r.id", {"b": shop_id})
            blobs = [json.loads(b or "{}") for _r, _n, _z, b, _p in rms]
            forms = {b.get("shop_form") for b in blobs}
            check(f"F7 the {kind} is built by the forms (every room shop_plan 2, one shop_form)",
                  rms and all(b.get("shop_plan") == ts.SHOP_PLAN_VERSION for b in blobs) and len(forms) == 1
                  and next(iter(forms)) in ts.FORMS, str(forms))
            shop_room = next((r for r, n, _z, _b, _p in rms if n == "Shop"), None)
            work_rooms = {r for (r, _n, _z, _b, _p), b in zip(rms, blobs) if b.get("work_room")}
            bed_rooms = {r for (r, _n, _z, _b, _p), b in zip(rms, blobs) if b.get("plan_key") in BEDROOMS}
            try:
                er = move_engine.entrance_room_of(shop_id)
            except Exception as exc:
                er = f"error {exc}"
            check(f"F7 the {kind}'s street door opens into the Shop", er == shop_room and shop_room, str(er))
            ctr = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                       "WHERE a.type = 'AssetPoint' AND a.name = 'Counter' RETURN r.id", {"b": shop_id})
            check(f"F7 the {kind}'s counter stands in its Shop", [r[0] for r in ctr] == [shop_room], str(ctr))
            master = trade_engine._master_of(conn, shop_id, kind)
            check(f"F7 the {kind}'s master is found", bool(master), str(master))
            if g_orig:
                conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                             {"d": datetime.date(1066, 3, 2), "t": 11 * 60})
            r_locs = {}
            ps.seed_structure_presence(conn, shop_id, r_locs, player_id="ch_probe_player", full=True)
            staff_rows = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                              "RETURN c.id ORDER BY c.id", {"b": shop_id})
            other_cids = [r[0] for r in staff_rows if not master or r[0] != master["cid"]]
            check(f"F7 the {kind}'s master stands in its Shop by day (and hands in work or room, never Shop)",
                  bool(master) and r_locs.get(master["cid"]) == shop_room
                  and all(r_locs.get(c) in (work_rooms | bed_rooms) for c in other_cids),
                  f"master={master} locs={r_locs}")
            sblob = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob, b.local_x, b.local_y, b.width, b.height",
                         {"b": shop_id})[0]
            sb = json.loads(sblob[0] or "{}")
            if v2:
                check(f"F7 the {kind}'s Structure blob carries its lot (shop_lot)", isinstance(sb.get("shop_lot"), dict),
                      str(sb.get("shop_lot")))
            # never regenerated
            before = sorted((r, n, p) for r, n, _z, _b, p in rms)
            again = gd.ensure_structure_interior(conn, shop_id)
            sid2, made2 = gd.materialize_single_lot(conn, sett, idx)
            rms2 = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                        "RETURN r.id, r.name, r.polygon ORDER BY r.id", {"b": shop_id})
            check(f"F7 the {kind}'s stored interior is never regenerated (a fill and a second raise change nothing)",
                  again is False and sid2 == shop_id and not made2 and sorted(tuple(x) for x in rms2) == before)
            # the pure plan for the same inputs names the stored rooms
            tier = gd._hall_wealth(conn, sett, (kind,))
            lot = sb.get("shop_lot")
            mk = th.lot_key(sblob[1], sblob[2])
            vkey = f"{sett}|{mk}"
            tier = ts.house_means(ts.SHOP_KINDS[kind], tier or "middling", float(sblob[3]), float(sblob[4]), vkey)
            p = ts.plan_town_shop(kind, shop_id, sblob[3], sblob[4], mirror_key=mk, town_key=sett, wealth=tier, lot=lot)
            check(f"F7 the pure plan for the {kind}'s inputs names the very rooms stored (one interior per lot)",
                  p is not None and sorted(r["name"] for r in p["rooms"]) == sorted(n for _r, n, _p in before),
                  f"{sorted(r['name'] for r in p['rooms']) if p else None} vs {sorted(n for _r, n, _p in before)}")

        # Real `emit` blobs + real master/hand roles with `hand_cid < master_cid`
        sett0 = picks[0][0]
        s_xy = rows("MATCH (s:LocationNode {id: $s}) RETURN s.x, s.y, s.elevation", {"s": sett0})[0]
        ksid = "loc_probe_keeper_shop"
        k_nodes = [{
            "id": ksid,
            "name": "Bakery #99",
            "type": "Structure",
            "x": float(s_xy[0] or 0.0),
            "y": float(s_xy[1] or 0.0),
            "elevation": float(s_xy[2] or 0.0),
            "local_x": 10.0,
            "local_y": 20.0,
            "width": 8.0,
            "height": 15.0,
            "z_level": 0,
            "blob": {"charter_category": "Commercial", "charter_subcategory": "Bakery"},
        }]
        k_edges = [{"type": "CONTAINS", "from": sett0, "to": ksid}]
        k_made = ts.emit(k_nodes, k_edges, ksid, "Bakery", 10.0, 20.0, 8.0, 15.0, 0.0, float(s_xy[2] or 0.0),
                         sett0, wealth="middling")
        gd._insert_nodes_edges(conn, k_nodes, k_edges)

        hand_cid = "ch_0000_probe_hnd"  # a different LENGTH from the master id: crc32 is linear, so two equal-length ids differing only in a prefix share their %4 day draws and no "master retreats, hand does not" day exists
        master_cid = "ch_zzzz_probe_master"
        pg.insert_placeholder_char(conn, hand_cid, "Hob Underhand", datetime.date(1046, 5, 10), "Male",
                                   is_noble=False, roles=["Resident", "Baker's Apprentice"],
                                   religion_id=physique.SECULAR)
        pg.insert_placeholder_char(conn, master_cid, "Wat Baker", datetime.date(1028, 4, 12), "Male",
                                   is_noble=False, roles=["Resident", "Baker"],
                                   religion_id=physique.SECULAR)
        for cid in (hand_cid, master_cid):
            conn.execute("MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) CREATE (c)-[:LOCATED_IN]->(s)",
                         {"cid": cid, "sid": ksid})
        by_bed = sleep_assign.ensure_sleep_assignments(conn, ksid)
        bed_of = {cid: rid for rid, cids in by_bed.items() for cid in cids}

        d_open = next(
            d for d in (datetime.date(1066, 3, 1) + datetime.timedelta(days=k) for k in range(256))
            if (zlib.crc32(f"{master_cid}|{d}".encode()) % 4) == 0
            and (zlib.crc32(f"{hand_cid}|{d}".encode()) % 4) != 0
        )
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d_open, "t": 11 * 60})
        k_rms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                     "RETURN r.id, r.z_level, r.blob ORDER BY r.z_level, r.id", {"b": ksid})
        locs_a = {}
        ps.seed_structure_presence(conn, ksid, locs_a, player_id="ch_probe_player", full=True)
        k_master = trade_engine._master_of(conn, ksid, "Bakery")
        check("F7 keeper vs Apprentice on real emitted rooms (hand_cid < master_cid, master %4==0 day): "
              "master in Shop, Apprentice in work room",
              hand_cid < master_cid and bool(k_made) and k_made.get("form") == "burgage"
              and bool(k_rms) and k_rms[0][0] != f"{ksid}_shop"
              and bool(k_master) and k_master["cid"] == master_cid
              and locs_a.get(master_cid) == f"{ksid}_shop"
              and locs_a.get(hand_cid) == f"{ksid}_work",
              f"k_master={k_master} first={k_rms[0][0] if k_rms else None} locs_a={locs_a}")

        conn.execute("MATCH (c:Character {id: $cid}) SET c.roles = $roles",
                     {"cid": hand_cid, "roles": ["Resident", "Baker's Hand"]})
        locs_h = {}
        ps.seed_structure_presence(conn, ksid, locs_h, player_id="ch_probe_player", full=True)
        check("F7 keeper vs Hand on real emitted rooms (hand_cid < master_cid): master in Shop, Hand in work room",
              locs_h.get(master_cid) == f"{ksid}_shop" and locs_h.get(hand_cid) == f"{ksid}_work",
              f"locs_h={locs_h}")

        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d_open, "t": 23 * 60})
        locs_n = {}
        ps.seed_structure_presence(conn, ksid, locs_n, player_id="ch_probe_player", full=True)
        check("F7 keeper and hand sleep in their assigned bedrooms at night",
              bool(bed_of.get(master_cid)) and bool(bed_of.get(hand_cid))
              and locs_n.get(master_cid) == bed_of.get(master_cid)
              and locs_n.get(hand_cid) == bed_of.get(hand_cid),
              f"locs_n={locs_n} bed_of={bed_of}")
    finally:
        if g_orig and g_orig[0][0] is not None and g_orig[0][1] is not None:
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": g_orig[0][0], "t": int(g_orig[0][1])})
    print(f"     (the town's layout is v{'2' if v2 else '1'})")


def main():
    f1()
    f2()
    f3()
    f4()
    f5()
    f6()
    work = tempfile.mkdtemp(prefix="shop_forms_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "shop_forms_probe"))
            ph.assert_single_identity()
            f7(conn)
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
