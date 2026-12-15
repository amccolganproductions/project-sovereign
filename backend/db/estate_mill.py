"""THE ESTATE'S REAL MILL (PLAN_ESTATES E7a, user 11-19: "a real county Watermill ... so the economy, the mill counter
and the map agree"; "the mill is placed BEFORE the castle; the seat search treats its reach as taken; undershot on the
bank where no leat fits").

A forge pass (poi_generator, after fort_setting, a LONE ESTATE-marked fort only) raises a Riverbank point and a Watermill
Structure on the estate's river -- the forge's own wild-landmark shape (a Riverbank point under the county, a Structure
under it, the econ site flags, hidden False), so db.econ, sites, works and mill_counter count it as any county mill. This
module is the PURE half: where on the water. No database, no `random` (a keyed `unit` only).

`forge_site` returns the record the pass stores on the fort's `setting["estate_mill"]` (E1's seat search reads it):
  mode      "leat" (the water falls `fall_m` from the race's head to the tail's return: a head-race can be cut) | "undershot"
  x, y      the wheel's place on the bank, world units; `dx_m`, `dy_m` its offset from the fort in metres (atlas axes:
            +x east, +y south, the estate plan's own: heightmap cols / rows)
  reach_m   the radius round the wheel the castle must keep clear (mill, race, yard)
  leat      the head-race as [[dx_m, dy_m], ...] metres from the fort: its head on the bank upstream first, the wheel
            last (E7fix: off the water, along the bank); `leat_levels` its water [head, wheel]; `leat_m` its length
  tail      the tail race [wheel, its return to the bank downstream]; both [] when undershot
  river_xy  the water's centreline point beside the wheel (world units); river_w_m its width; flow_deg its downstream
            bearing there; brook True on a brook (no river)
"""
import math

M = 0.015                 # world units per metre (settlement_setting: size * 0.015 / 2 is a radius in units)
HEIGHT_SCALE = 30.0       # town_plan.HEIGHT_SCALE: atlas height x this = metres
STEP_M = 20.0             # candidate spacing along a river
EDGE_M = 60.0             # the whole mill (reach) stays this far inside the estate rim
CLEAR_M = 165.0           # ... and this far from the fort itself (>= max r_f + MILL_SEAT_GAP_M + REACH_M = 149.5 m; inside 240 m rim)
BANK_M = 12.0             # the wheel stands this far off the river's edge, on the bank
LEAT_M = 80.0             # the head-race takes off this far upstream
FALL_MIN_M, FALL_MAX_M, FALL_GOAL_M = 0.8, 6.0, 2.0
REACH_M = 45.0
MIN_W_M = 3.0             # a river the wheel can turn in
STREAM_MIN_W_M = 2.0      # ... and a stream of the estate's ground: a mill-pond brook turns a wheel from ~2 m (the planner's run 6-10)
TAIL_M = 30.0             # (E7fix B2) the tail race rejoins the water this far downstream of the wheel
TAKE_M = 1.5              # ... the race leaves (and the tail rejoins) the water this far past its edge: the bank
TAN_M = 5.0               # the bank normal from a chord this long (review: 1 unit bent it on a meander)
LEAT_FALL = 1.0 / 500.0   # the race falls this gently (town_castle.LEAT_FALL): its head's level less this per metre
MOAT_CLEAR_M = 15.0       # a moated site's ring: its dry island's radius + the brook's width + this (the moat and its bank)


def _units(m):
    return m * M


def forge_site(fx, fy, estate_m, unit, avoid=None, sources=(), wet=None, keep=None):
    """The estate's mill site, or None. `sources` (E7fix) the estate ground's own running water, world units:
    [(LineString, width_m, level_m(s) its water s units along it, ground_m(x, y), both)], the plan river first (its
    flow known: the head upstream, the smaller s), the natural brooks after (`both`: no flow known, the head cut
    whichever way the water stands higher); a brook is looked at only where no river candidate is. `wet` the ground's
    water (wheel and races stay dry), `avoid` other places' feet and mills already raised (the wheel keeps off),
    `keep` the moat's water and its feed's take-off reach (the whole works keep off). `unit(label)` a keyed 0..1 draw.
    The head-race LEAVES the water on the wheel's bank LEAT_M upstream and runs along the bank, drawing away from it,
    falling LEAT_FALL, to the wheel; the tail race goes back to the bank TAIL_M downstream."""
    from shapely.geometry import LineString, Point
    from db.settlement_setting import bearing
    from db import town_castle as tcs
    rad = estate_m * M / 2.0
    inner, clear = rad - _units(EDGE_M), _units(CLEAR_M)
    here = Point(fx, fy)

    def ok(x, y):
        pt = Point(x, y)
        return (clear <= here.distance(pt) <= inner and (wet is None or not wet.contains(pt))
                and (avoid is None or not avoid.contains(pt)))

    def bank(ln, s, sg, o):
        a, b = ln.interpolate(max(0.0, s - _units(TAN_M))), ln.interpolate(min(ln.length, s + _units(TAN_M)))
        hx, hy = b.x - a.x, b.y - a.y
        hl = math.hypot(hx, hy) or 1.0
        c = ln.interpolate(s)
        return (c.x - sg * hy / hl * _units(o), c.y + sg * hx / hl * _units(o))
    cands = []
    for ln, w_m, lv, gm, both in sources:
        if both and any(not c["both"] for c in cands):
            break                                      # a river reaches: the brooks are not looked at
        if w_m < (STREAM_MIN_W_M if both else MIN_W_M):
            continue
        L, T, off, o0 = _units(LEAT_M), _units(TAIL_M), BANK_M + w_m / 2.0, w_m / 2.0 + TAKE_M
        for i in range(1, int(ln.length // _units(STEP_M)) + 1):
            s = i * _units(STEP_M)
            for d in ((-1.0, 1.0) if both else (-1.0,)):    # the head this way (upstream), the tail the other
                sh, st = s + d * L, s - d * T
                leat_in = 0.0 <= sh <= ln.length and 0.0 <= st <= ln.length
                under_dir = (not both) or (uf := lv(max(0.0, min(ln.length, s + d * L))) - lv(max(0.0, min(ln.length, s - d * L)))) > 0.0 or (uf == 0.0 and d < 0)
                if not leat_in and not under_dir:
                    continue
                fall = lv(sh) - lv(st) if leat_in else 0.0
                a, b = ln.interpolate(max(0.0, min(ln.length, s + d * _units(TAN_M)))), ln.interpolate(max(0.0, min(ln.length, s - d * _units(TAN_M))))
                for sg in (1.0, -1.0):
                    q = bank(ln, s, sg, off)
                    if not ok(*q):
                        continue
                    under = under_dir and (keep is None or not Point(q).buffer(_units(REACH_M)).intersects(keep))
                    if not leat_in:
                        if under:
                            cands.append({"leat": False, "fall": 0.0, "s": s, "sg": sg, "d": d, "q": q, "p": ln.interpolate(s),
                                          "w": w_m, "race": [], "tail": [], "lvh": 0.0, "both": both, "flow": bearing(a.x, a.y, b.x, b.y)})
                        continue
                    race = [bank(ln, sh + (s - sh) * t / 4.0, sg, o0 + (off - o0) * t / 4.0) for t in range(4)] + [q]
                    tail = [q, bank(ln, st, sg, o0)]
                    works = LineString(race + tail[1:])
                    lw = lv(sh)       # the race's water along it vs the ground: cut and banked as a moat leat's (ESTATE_LEAT_*)
                    dz = ([gm(*r) - (lw - LEAT_FALL * k * LEAT_M / 4.0) for k, r in enumerate(race)]
                          + [gm(q[0] + (tail[1][0] - q[0]) * k / 4.0, q[1] + (tail[1][1] - q[1]) * k / 4.0) - lv(st) for k in range(5)])
                    leat = (FALL_MIN_M <= fall <= FALL_MAX_M and all(ok(*r) for r in race[:-1] + tail[1:])
                            and max(dz) <= tcs.ESTATE_LEAT_CUT_M and -min(dz) <= tcs.ESTATE_LEAT_FILL_M
                            and (wet is None or not works.intersects(wet))
                            and (keep is None or not works.buffer(_units(BANK_M)).intersects(keep)))
                    if leat or under:
                        cands.append({"leat": leat, "fall": fall, "s": s, "sg": sg, "d": d, "q": q, "p": ln.interpolate(s),
                                      "w": w_m, "race": race, "tail": tail, "lvh": lv(sh), "both": both,
                                      "flow": bearing(a.x, a.y, b.x, b.y)})
    if not cands:
        return None
    pool = [c for c in cands if c["leat"]]
    if pool:
        pool.sort(key=lambda c: (abs(c["fall"] - FALL_GOAL_M), c["s"], c["d"], c["sg"]))
        pool = pool[:max(1, len(pool) // 3)]               # the best third by fall: a keyed pick, not always one reach
    else:
        pool = cands
    c = pool[min(len(pool) - 1, int(unit("pick") * len(pool)))]

    def rel(x, y):
        return [round((x - fx) / M, 1), round((y - fy) / M, 1)]
    q, p, leat = c["q"], c["p"], c["leat"]
    race_m = sum(math.dist(u, v) for u, v in zip(c["race"], c["race"][1:])) / M
    dx, dy = rel(q[0], q[1])
    return {"mode": "leat" if leat else "undershot", "x": round(q[0], 4), "y": round(q[1], 4), "dx_m": dx, "dy_m": dy,
            "reach_m": REACH_M, "leat": [rel(*r) for r in c["race"]] if leat else [],
            "tail": [rel(*r) for r in c["tail"]] if leat else [], "fall_m": round(c["fall"] if leat else 0.0, 2),
            "leat_m": round(race_m, 1) if leat else 0.0,
            "leat_levels": [round(c["lvh"], 2), round(c["lvh"] - race_m * LEAT_FALL, 2)] if leat else [],
            "river_xy": [round(p.x, 4), round(p.y, 4)], "river_w_m": round(c["w"], 1), "flow_deg": round(c["flow"], 1),
            "brook": bool(c["both"])}
