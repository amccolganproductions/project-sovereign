"""THE LOFTS — one castle, inside and out (Phase A1, 2026-11-21; plan logs/unify/PLAN_LOFTS.md).

The settlement tier draws each massing block at its `h`; the storey views draw the room stack.
The archetypes' height formulas overshoot their rooms by a storey or two, and keep_dims only
ever GROWS a block, so the gap showed outside as a phantom storey of fill windows and a crown a
floor above the battlements the storey views walk on. The user (11-21): keep the outside — "I
don't want the outside to look worse because of less windows" — and the loft "accessible, but
just nothing really going on there. Good place for dalliances or secret plots".

loft_pass(plan) makes a block's exterior and its rooms agree EXACTLY where a stair can carry it,
at solve time (castle_plan.solve_plan, before fit_sleepers, so emit_interior and serve_keep see
one plan):

- a block whose top storey a STAIR already reaches keeps its silhouette, snapped to whole storeys
  (its body top, keep_dims._body_top — a drum's parapet stays above it, review R1): the gap fills
  with up to MAX_LOFTS loft storeys reached by that stair, extended; a walk block's battlements
  rise to the crown over its lofts, and a walk joined by doors across blocks rises as one group
  or not at all (R3); a stairhead rises with its shaft, and a neighbour's stair tower may hold
  the risen shaft under its own authored top (its h kept). A loft is role `loft`:
  stored goods, slits, dim, nobody's bed, never barred, privacy 3.
- EVERY OTHER block, curtains included, keeps its authored h exactly as before (the orchestrator,
  11-21, the user's "don't make the outside look worse": no trims in A1; keep_dims still grows it
  where its rooms need more). Ladders into stairless blocks are A2; the curtains' walk-vs-crown
  gap is the user's A/B to come.
- a block whose top storey opens into its roof (keep_dims.open_roof_rooms, d29930c7) is left as
  it is, h and all (R2).

New rooms are only APPENDED to plan["rooms"] (emit_interior's rng draws for the rooms before them
stand, R9), and a block whose lofts would add a validate_plan / grammar-audit problem, close an
open roof, or land a loft in another block is left as it is, alone. Deterministic, no rng.
"""
import copy
from collections import defaultdict

from db import keep_dims as kd

MAX_LOFTS = 2          # A2: above this the block is clamped to two lofts and its h to them
MIN_SIDE = 3.0         # a block narrower than this on a side is never lofted
PIECE_MIN = 1.2        # validate_plan's smallest room side
ROOM_PATH_CAP = 32     # MIRROR move_engine.ROOM_PATH_CAP: a soul's room path is cut off past it
GRID_TOL = 0.02


def _issues(plan, grammar):
    from db.castle_plan import validate_plan
    out = list(validate_plan(plan))
    if grammar:
        from db.castle_grammar.assemble import audit
        out += audit(plan)
    return set(out)


def _homes(rooms_of):
    """room key -> the blocks keep_dims gives it."""
    home = defaultdict(set)
    for i, rs in rooms_of.items():
        for r, _k in rs:
            home[r.get("key")].add(i)
    return home


def _tops(rooms_of):
    return {i: max((r["z"] for r, _k in rs), default=None) for i, rs in rooms_of.items()}


def _gap(b, t, walk, level_y):
    """How many loft storeys fill block `b` (top storey `t`) up to its body top."""
    s = kd._body_top(b)
    lo = t if walk else t + 1
    best = min(range(lo, lo + MAX_LOFTS + 3), key=lambda z: (abs(level_y(z) - s), z))
    return min(best - lo, MAX_LOFTS)


def _lines(vals):
    out = []
    for v in sorted(round(float(x), 3) for x in vals):
        if not out or v - out[-1] > GRID_TOL:
            out.append(v)
    return out


def _pieces(src):
    """The loft's floor over rooms `src`: their shapes one to one when any is turned or
    polygonal (R4), else their union cut into rectangles (rows of grid cells, merged)."""
    from db.castle_grammar import geometry as G
    if any(G.has_shape(r) for r in src):
        return [{"rect": list(r["rect"]), **{k: copy.deepcopy(r[k]) for k in ("poly", "yaw", "pivot") if k in r}}
                for r in src]
    xs = _lines(v for r in src for v in (r["rect"][0], r["rect"][2]))
    ys = _lines(v for r in src for v in (r["rect"][1], r["rect"][3]))

    def inside(ix, iy):
        cx, cy = (xs[ix] + xs[ix + 1]) / 2.0, (ys[iy] + ys[iy + 1]) / 2.0
        return any(r["rect"][0] < cx < r["rect"][2] and r["rect"][1] < cy < r["rect"][3] for r in src)

    nx, ny, used, out = len(xs) - 1, len(ys) - 1, set(), []
    for iy in range(ny):
        for ix in range(nx):
            if (ix, iy) in used or not inside(ix, iy):
                continue
            ix2 = ix
            while ix2 + 1 < nx and (ix2 + 1, iy) not in used and inside(ix2 + 1, iy):
                ix2 += 1
            iy2 = iy
            while iy2 + 1 < ny and all((k, iy2 + 1) not in used and inside(k, iy2 + 1) for k in range(ix, ix2 + 1)):
                iy2 += 1
            used.update((k, j) for k in range(ix, ix2 + 1) for j in range(iy, iy2 + 1))
            rect = [xs[ix], ys[iy], xs[ix2 + 1], ys[iy2 + 1]]
            if min(rect[2] - rect[0], rect[3] - rect[1]) >= PIECE_MIN:
                out.append({"rect": rect})
    return out


def _stacked(a, b):
    """`b` is a stairs room standing exactly over `a` (rect, yaw, poly within 0.011 m: the
    audit's stacked-stair test). A legacy plan chains a stair to a walk or a chapel gallery."""
    def near(p, q):
        return len(p) == len(q) and all(abs(float(u) - float(v)) <= 0.011 for u, v in zip(p, q))
    pa, pb = a.get("poly") or [], b.get("poly") or []
    return (b.get("kind") == "stairs" and near(a["rect"], b["rect"])
            and near([a.get("yaw") or 0.0], [b.get("yaw") or 0.0])
            and len(pa) == len(pb) and all(near(p, q) for p, q in zip(pa, pb)))


def _extend(plan, by, s_key, top_z, fresh):
    """The shaft from stairs room `s_key` up to `top_z`: {z: stairs key}, reusing a stacked
    stairs room already linked there (anything else linked there stops it: None), else
    appending one (the same shape) chained in plan["stairs"]; the new keys go in `fresh`."""
    cur = s_key
    out = {by[cur]["z"]: cur}
    for z in range(by[cur]["z"] + 1, top_z + 1):
        up = next((o for a, b in plan["stairs"] if cur in (a, b)
                   for o in [b if a == cur else a] if o in by and by[o]["z"] == z), None)
        if up is not None and not _stacked(by[cur], by[up]):
            return None
        if up is None:
            up = f"{s_key}_up{z}"
            if up in by:
                return None
            r = copy.deepcopy(by[cur])
            r.update(key=up, z=z, beds=[], owner_cids=[], reserved=False, cradles=0)
            plan["rooms"].append(r)
            by[up] = r
            plan["stairs"].append([cur, up])
            fresh.append(up)
        out[z] = up
        cur = up
    return out


def _access(plan, i, t, top_keys, home, tops):
    """READ-ONLY (taken before any copy, L13): how block `i` (top storey `t`) is reached and
    what its lofts lie over -> (why not, None) or (None, (group, shafts, moved, rewire, src)).
    A walk brings its whole WALK GROUP (R3: the door-joined battlements of its storey, across
    blocks), which rises together in one trial or not at all."""
    by = {r["key"]: r for r in plan["rooms"]}
    top = [by[k] for k in top_keys]
    walk = [r for r in top if r["kind"] == "battlements"]

    def nbrs(k):
        return [(d, d["b"] if d["a"] == k else d["a"]) for d in plan["doors"]
                if k in (d["a"], d["b"]) and (d["b"] if d["a"] == k else d["a"]) in by]

    def shaft_ok(k):    # this block's stair, a stairhead's or a neighbour's (R3; _check: no roof is pierced)
        return by[k]["kind"] == "stairs" and by[k]["z"] == t and bool(home.get(k))

    moved, rewire, group = set(), [], {i}
    if walk:
        todo = [r["key"] for r in walk]
        while todo:
            k = todo.pop()
            if k not in moved:
                moved.add(k)
                todo += [o for _d, o in nbrs(k) if by[o]["kind"] == "battlements" and by[o]["z"] == t]
        if not all(home.get(k) for k in moved):
            return "its walk lies outside every block", None
        group = set().union(*(home[k] for k in moved))
        if any(plan["massing"][j].get("kind") == "wall" for j in group):
            return "its walk runs on along a curtain", None       # a curtain run never splits
        if any(tops.get(j) != t for j in group):
            return "its walk runs on under another block's roof", None
        shafts = set()
        for k in sorted(moved):
            for d, o in nbrs(k):
                if o in moved:
                    continue
                if not shaft_ok(o):
                    return f"its walk opens on a {by[o]['kind']}", None
                shafts.add(o)
                rewire.append((d, o))
        if not shafts:
            return "no stair reaches its walk", None
        src = [r for r in plan["rooms"] if r["key"] in moved]
    else:
        cands = {r["key"] for r in top if r["kind"] == "stairs"}
        cands |= {o for r in top for _d, o in nbrs(r["key"]) if by[o]["kind"] == "stairs" and by[o]["z"] == t}
        cands = sorted(k for k in cands if shaft_ok(k))
        own = [k for k in cands if home[k] == {i}]
        if not cands:
            return "no stair reaches its top storey", None
        shafts = set(own or cands[:1])    # every stair of its own rises (L10: no void over one)
        src = [r for r in top if r["kind"] != "stairs"]
    if not src:
        return "no room under its roof to loft over", None
    return None, (group, shafts, moved, rewire, src)


def _compass(c, mid):
    dx, dy = c[0] - mid[0], c[1] - mid[1]    # N is +y, E is +x (geometry.side_span)
    ns = ("North" if dy > 0 else "South") if abs(dy) > 1.0 else ""
    ew = ("East" if dx > 0 else "West") if abs(dx) > 1.0 else ""
    return "-".join(p for p in (ns, ew) if p) or "Middle"


def _build(plan, i, zs, top_z, acc):
    """Loft over `acc` (_access) in place: (None, new and moved keys) or (why not, None)."""
    from db.castle_grammar import assemble
    from db.castle_grammar import geometry as G
    _group, shafts, moved, rewire, src = acc
    by = {r["key"]: r for r in plan["rooms"]}
    stack, fresh = {}, []
    for s in sorted(shafts):
        stack[s] = _extend(plan, by, s, top_z, fresh)
        if stack[s] is None:
            return "its stair cannot rise", None
    for k in moved:                       # the walk rises to the crown, its stair doors with it
        by[k]["z"] = top_z
    for d, s in rewire:
        d["a" if d["a"] == s else "b"] = stack[s][top_z]

    core = "Tower Loft" if plan["massing"][i].get("kind") == "tower" else "Loft"
    ms = plan["massing"]
    mid = ((min(float(m["x1"]) for m in ms) + max(float(m["x2"]) for m in ms)) / 2.0,
           (min(float(m["y1"]) for m in ms) + max(float(m["y2"]) for m in ms)) / 2.0)
    used = {r.get("name") for r in plan["rooms"]}
    pieces = _pieces(src)
    new, new_doors = [], []
    for j, z in enumerate(zs):
        here = []
        for p, piece in enumerate(pieces):
            key = f"loft_{i}_{z}" + (f"_{p}" if p else "")
            if key in by:
                return "a loft key is taken", None
            c = G.shape_of(piece).centroid if G.has_shape(piece) else None
            cmp = _compass((c.x, c.y) if c is not None else G.centroid(piece["rect"]), mid)
            name = next(nm for nm in (("Upper " if j else "") + w for w in
                                      [core, f"{cmp} {core}"] + [f"{cmp} {core} {o}" for o in range(2, 99)])
                        if nm not in used)       # L8: no two rooms of one keep share a name
            used.add(name)
            here.append({"key": key, "name": name, "z": z, "kind": "loft", "windows": "outer",
                         "beds": [], "cradles": 0, "owner_cids": [], "reserved": False,
                         "privacy": 3, "fancy": 0, "outer": "N", "enfilade": False, **piece})
        # a door to each piece from the stair or from a piece already reached (one tree)
        reached = [by[stack[s][z]] for s in sorted(shafts)]
        left = list(here)
        while left:
            hit = next(((a, q) for q in left for a in reached if assemble._shared_span(a, q) >= 0.9), None)
            if hit is None:
                break
            a, q = hit
            new_doors.append({"a": a["key"], "b": q["key"], "x": 0.0, "y": 0.0,
                              "locked": False, "lock_dc": 0, "kind": "normal"})
            reached.append(q)
            left.remove(q)
        if left:      # L10: a piece no door reaches would be a void in the shell
            return "part of its loft cannot reach the stair", None
        for q in here:
            plan["rooms"].append(q)
            by[q["key"]] = q
            new.append(q["key"])

    # outer letters and window modes on the new rooms only, the new stair storeys
    # among them (L9; R5: never finish/centre_plan)
    stamps = {r["key"]: (r.get("windows"), r.get("outer")) for r in plan["rooms"]
              if r["key"] not in new and r["key"] not in fresh}
    G.apply_edges(plan)
    for r in plan["rooms"]:
        r.pop("sides", None)
        if r["key"] in stamps:
            r["windows"], r["outer"] = stamps[r["key"]]
    for k in fresh:   # a shaped stair keeps its copied mode in apply_edges: lit if its shaft is below
        r = by[k]
        if G.has_shape(r) and any(o.get("windows") not in (None, "none") and o["z"] < r["z"]
                                  and _stacked(o, r) for o in plan["rooms"]):
            r["windows"] = "outer"
    for d in new_doors:
        assemble.place_door(d, by[d["a"]], by[d["b"]], plan.get("seed", 0))
        if not d.pop("span", False):
            return f"no door seats between {d['a']} and {d['b']}", None
        plan["doors"].append(d)
    return None, new + fresh + sorted(moved)


def _hops(plan):
    adj = defaultdict(set)
    for d in plan["doors"]:
        adj[d["a"]].add(d["b"])
        adj[d["b"]].add(d["a"])
    for a, b in plan["stairs"]:
        adj[a].add(b)
        adj[b].add(a)
    start = plan["entrance"]["room"]
    dist, q = {start: 0}, [start]
    while q:
        k = q.pop(0)
        for o in sorted(adj[k]):
            if o not in dist:
                dist[o] = dist[k] + 1
                q.append(o)
    return dist


def _check(plan, group, keys, base, grammar, open_keys, tops, heads, within):
    """(why the lofted plan must not stand, None) or (None, its rooms by block). `base` None:
    the validate/audit runs once, at the end of the sweep (L13). A neighbour block a risen
    shaft climbs may hold it while the stair stays under its authored body top; it is added
    to `within` and keeps its h (R3)."""
    if base is not None:
        bad = sorted(_issues(plan, grammar) - base)
        if bad:
            return f"it would fail: {bad[0][:80]}", None
    rooms_of = kd.assign_rooms(plan)
    if kd.open_roof_rooms(plan, rooms_of) != open_keys:
        return "it would close an open roof", None
    home = _homes(rooms_of)
    if any(not home.get(k) or not home[k] <= group for k in keys if k.startswith("loft_")):
        return "a loft falls in another block", None
    now = _tops(rooms_of)
    level_y, _g = kd.storey_heights(plan, open_keys)
    rise = set()
    for j in now:
        if j in group or j in heads or now[j] == tops.get(j):
            continue
        if (tops.get(j) is not None and now[j] is not None
                and all(r["kind"] == "stairs" for r, _k in rooms_of[j] if r["z"] > tops[j])
                and level_y(now[j] + 1) <= kd._body_top(plan["massing"][j]) + kd.EPS):
            rise.add(j)
            continue
        return "its stair would rise through another block's roof", None
    dist = _hops(plan)
    if any(dist.get(k, ROOM_PATH_CAP + 1) > ROOM_PATH_CAP for k in keys):
        return f"a loft or walk lies past {ROOM_PATH_CAP} rooms", None
    within |= rise
    return None, rooms_of


def _heights(plan, blocks):
    """Each of `blocks` (the lofted ones, and those a risen stair raised) takes its h from its
    final rooms: a walk block's walk is its body top, any other block's roof deck is. Every
    other block keeps its authored h (the orchestrator, 11-21: no trims in A1)."""
    rooms_of = kd.assign_rooms(plan)
    level_y, _g = kd.storey_heights(plan, kd.open_roof_rooms(plan, rooms_of))
    for i in sorted(blocks):
        b, rs = plan["massing"][i], rooms_of.get(i) or []
        if not rs or b.get("kind") == "wall":
            continue
        t = max(r["z"] for r, _k in rs)
        walk = any(k in kd.WALK_KINDS and r["z"] == t for r, k in rs)
        h = (level_y(t) if walk else level_y(t + 1)) - (kd.TOWER_LIFT if b.get("kind") == "tower" else 0.0)
        if h > 0.5:
            b["h"] = round(h, 3)


def _sweep(plan, grammar, base):
    """One pass over the blocks, tallest first (a range reached by its corner tower's stair
    finds that shaft risen) -> (report, lofted blocks, blocks whose h follows their rooms)."""
    massing = plan["massing"]
    rooms_of = kd.assign_rooms(plan)
    open_keys = kd.open_roof_rooms(plan, rooms_of)
    level_y, _g = kd.storey_heights(plan, open_keys)
    home, tops = _homes(rooms_of), _tops(rooms_of)
    tops0 = dict(tops)
    heads = {i for i, rs in rooms_of.items() if rs and all(r.get("kind") == "stairs" for r, _k in rs)}
    lofted, within, done, report = set(), set(), set(), {}

    def narrow(b):
        return min(float(b["x2"]) - float(b["x1"]), float(b["y2"]) - float(b["y1"])) < MIN_SIDE

    for i in sorted(range(len(massing)), key=lambda j: (-kd._body_top(massing[j]), j)):
        b = massing[i]
        rs = rooms_of.get(i) or []
        if i in done or not rs or b.get("kind") == "wall" or i in heads:
            continue
        t = tops[i]
        top_keys = [r["key"] for r, _k in rs if r["z"] == t]
        if any(k in open_keys for k in top_keys):
            continue                      # R2: open to its roof, h and all
        walk = any(k in kd.WALK_KINDS and r["z"] == t for r, k in rs)
        if _gap(b, t, walk, level_y) <= 0:
            continue
        if narrow(b):
            report[i] = f"as is: under {MIN_SIDE} m a side"
            continue
        why, acc = _access(plan, i, t, top_keys, home, tops)
        group = acc[0] if acc else {i}
        n = min(_gap(massing[j], t, walk, level_y) for j in group)
        if why is None and any(narrow(massing[j]) for j in group):
            why = f"its walk runs on into a block under {MIN_SIDE} m a side"
        if why is None and n <= 0:
            why = "its walk group has no gap to fill"
        if why is None:
            backup = copy.deepcopy((plan["rooms"], plan["doors"], plan["stairs"]))
            zs, top_z = (list(range(t, t + n)) if walk else list(range(t + 1, t + 1 + n))), t + n
            why, keys = _build(plan, i, zs, top_z, acc)
            if why is None:
                why, now = _check(plan, group, keys, base, grammar, open_keys, tops, heads, within)
            if why is None:
                rooms_of, home, tops = now, _homes(now), _tops(now)     # L13 / R2: the grid again
                level_y, _g = kd.storey_heights(plan, open_keys)
                lofted |= group
                done |= group
                for j in group:
                    report[j] = f"{n} loft storey(s)" + (f" (walk group {sorted(group)})" if len(group) > 1 else "")
                continue
            plan["rooms"], plan["doors"], plan["stairs"] = backup
        done |= group
        for j in group:
            report[j] = f"as is: {why}"
    raised = (lofted | {j for j in tops if tops[j] != tops0[j]}) - (within - lofted)
    return report, lofted, raised


def loft_pass(plan, grammar=False, log=print):
    """Lofts and raised walks, in place (see the module docstring). Returns {block index: what
    became of it} for the blocks that had a gap to fill."""
    massing = (plan or {}).get("massing") or []
    if not massing or not plan.get("rooms"):
        return {}
    snap = copy.deepcopy((plan["rooms"], plan["doors"], plan["stairs"]))
    report, lofted, raised = _sweep(plan, grammar, None)
    if lofted:
        # L13: one validate/audit for the whole pass; only when it finds something new is the
        # sweep run again from the start with the check per block
        base = _issues(dict(plan, rooms=snap[0], doors=snap[1], stairs=snap[2]), grammar)
        if _issues(plan, grammar) - base:
            plan["rooms"], plan["doors"], plan["stairs"] = snap
            report, lofted, raised = _sweep(plan, grammar, base)
    # a stairhead whose shaft rose with a loft rises with it
    _heights(plan, raised)
    if lofted and "storeys" in plan:
        plan["storeys"] = max(int(plan["storeys"] or 0), max(int(r["z"]) for r in plan["rooms"]) + 1)
    if report:
        log(f"[lofts] {plan.get('fort_id', '?')}: " + "; ".join(f"b{i} {v}" for i, v in sorted(report.items()))[:600])
    return report

