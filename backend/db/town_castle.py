"""THE TOWN LAYS OUT ITS CASTLE (PLAN_CT2 D2 + section 2b, phase T1: hook (a); logs/fit/PLAN_CT2.md).

A rule-2 seat whose castle stands IN its town (spot stand inside | on_wall) keeps castle_fit's two stages (2b.1):
the forge reserves a round spot; the first need (castle_fit.ensure) solves the house FIRST, and `fit_house` adds
to its fit a `house` record - the solved plan's massing, entrance, curtain and both candidate moat rings (castle_moat's
own geometry: the wet ring `moat_ring`/`_wet_line`, the dry `_ditch`), every point relative to the placement point,
in the grounds' (unturned) frame, as castle_envelope.castle_fit's fields are. The fit's reserve then covers the moat
(ct47: `build_castle_grounds_layout` never sets layout["moat"], so the fit had none and the town wall met the ward
across the moat cut later).

The town then reads it (`lay_castle`, hook (a): in place_castle, after the natural ground and BEFORE skeleton() and
_walls()): the house turned and moved into town metres (`place`), and the moat DECIDED from the town's own water
(2b.3; ct26/ct05: a dry ditch beside the river): water within WATER_REACH_M of a ring of low relief -> wet at the
water's level when that stands between the low bank - RIVER_FREEBOARD_M and the low bank - REVET_MAX_M (and a leat to
it), else perched wet MOAT_DEPTH under the low bank; a dry ditch only when the ring falls more than MOAT_LINE_FALL_M.
(T1b, `_full`) A wet moat beside a river or stream, or none, then stands FULL, RIVER_FREEBOARD_M under its low bank: fed
by a leat taken off the water upstream where it stands higher, its overflow back downstream (`_leat`), or perched there
by a sluice; the streets and the wall cross a leat over culverts, and a plot on its line returns T1's moat (`_leat_way`).
The moat stays its own LayoutMoat record (castleMoat.ts's shape), never town water (a street would bridge it
anywhere): the castle's keep-out holds it, so no street crosses it but the gate street, on its bridge.
Old worlds, rule 1 and fits without a `house` record: nothing here runs (byte-identical).
(T2c) A rule-2 castle standing APART from its town (beside it, outside its wall) is on the town's map all the same (the
user's two layers: the castle's interior, and the whole town with the castle's grounds): it is laid out here too, its
lots and ways held to its own reserve and green, outside the town's wall, its road the town's gate street.
"""
import json
import math

WATER_REACH_M = 40.0       # (2b.3) the town's water this near the moat's ring feeds it, or sets its level
LEAT_REACH_M = 250.0       # (T1b) a leat takes off this far along its stream or river at most (either way of the nearest
#                            point: the first that stands high enough is upstream), and runs no longer than this
ESTATE_LEAT_REACH_M = 400.0  # (estate leat, the user 11-19 "fed by a leat from upstream") an estate's: its stream read at the
#                            client's water (_stream_levels), the first high enough is further up a carved bed
LEAT_FALL = 1.0 / 500.0    # ... falling this gently to the moat; what the head stands higher is a sluice's step at the moat
LEAT_HEAD_M = 0.1          # ... arriving at least this over the moat's water (and an overflow leaves at least this under)
BRIDGE_DOOR_BANK = 0.8     # (ct2-water) a keep door's bridge, its stand in the ditch: its door end this far past the lip (the carve's scarp ends at 0.6)
HOUSE_VERSION = 4         # (T2: + door, gate, courts; T2c: + rooms; T8: the door the entrance, every court its shape)
POUND_RISE_M = 1.2         # (T11) a full moat's bank stands at most this over its water anywhere round its pound,
POUNDS_MAX = 4             # ... the ring split into the fewest pounds that holds it, at most this many (else the
#                            fewest-rise split of this many),
POUND_MIN_M = 12.0         # ... no pound shorter than this along the ring,
WEIR_CLEAR_M = 5.3         # ... and no weir this near the gate bridge's crossing of the ring (its deck 4.6 m wide + 3 m)
# (PLAN_ESTATES E2) an ESTATE's moat (no town: _estate_moat reads every water within castle_spot.MOAT_FEED_REACH_M,
# the nearest first; never a cliff's sea) is wet only where it is FED (the user: "filled near the bank top, never a
# puddle at the bottom") - a leat off its water upstream into its TOP pound (every lower pound fed over a weir from
# it), or the water (the sea's 0) joined at its own level - its ring falling at most
ESTATE_WET_FALL_M = 8.0    # this (held in T11's pounds), its bank nowhere more than
ESTATE_BANK_RISE_M = 1.3   # this over its water (T11's POUND_RISE_M 1.2, read every metre); else dug a dry ditch.
ESTATE_LEAT_CUT_M = 2.0    # An estate leat's water stands at most this under the ground along its line (no cutting
ESTATE_LEAT_FILL_M = 1.0   # through a ridge) and this over it (banked), clear of the castle (its island, its stone) and its ring's
#                            other arcs, its take-off on the estate; a way over it a culvert (_leat_way)
# (E2 moat, the user 11-19: "partly wet ... the ditch can get a little deeper, up to 2m deeper. I don't mind water deep
# in the ditch"; "the water will taper ... pretty shallow before it becomes dry") a ring no feed fills all round is
# PARTLY WET (_partly): each fed stretch a level water, its ditch dug up to
ESTATE_EXTRA_DIG_M = 2.0   # this deeper than a full moat's cut, so its body holds water ESTATE_WATER_M deep (the client's
ESTATE_WATER_M = 1.5       # FULL_MOAT.depth) where its bank stands at most ESTATE_WET_BANK_MAX_M over the water;
ESTATE_WET_BANK_MAX_M = ESTATE_BANK_RISE_M + ESTATE_EXTRA_DIG_M
ESTATE_DIG_MAX_M = ESTATE_WET_BANK_MAX_M + ESTATE_WATER_M   # never cut deeper than this under the ground (served
#                            `dig_max`); past that bank the water shallows to a shore in the ditch and it runs on dry;
ESTATE_WET_BODY_M = 12.0   # a stretch's body (full depth) at least this long along the ring (T11's POUND_MIN_M), past
ESTATE_SHORE_M = 8.0       # its shore at either dry end: its floor rising out of the water over this (client ESTATE_SHORE)
ESTATE_SHORE_LIFT_M = 0.5  # ... to this over the water at the join (client ESTATE_SHORE_LIFT): the block past it stands so
#                            high at least (a shore, never water spilling), an end pound by a weir ESTATE_SHORE_M + 4 m long
ESTATE_DRY_MIN_M = 10.0    # (the user 11-19) a dry gap shorter than this is DUG THROUGH where its bank stands at most
ESTATE_DIG_THROUGH_M = 1.0  # this more over the water (served dig_max this deeper); else at the gate an earth CAUSEWAY
#                            carries the road over it (a cut, no bridge); else it stays
# (E2b, the user 11-19 "let's be adventurous") RIVER CASTLES: a ring passing within FLOW_NEAR_M of running water (the
FLOW_NEAR_M = 20.0         # river, or a stream castle_spot.CHANNEL_MIN_W wide) gets a FLOWING moat (_flowing): the water
FLOW_SIDE_M = 15.0         # one side (the ring's arc within this of its nearest left undug), a cut round the rest, its
FLOW_FEET_M = 10.0         # take-off and rejoin at least this apart along the water, its surface sloping between them,
#                            its bank RIVER_FREEBOARD_M over it off its two mouths (MOUTH_M past the water's bank)
FLOW_FALL_MIN_M = 0.1      # (review) and falling at least this: a stream's level is read off the 1 m drawn ground (a few
#                            cm of interpolation), so a smaller fall is no current - that water stands: a still moat's case
FLOW_MOUTH_M = 4.0
FLOW_CARVE_M = 10.0
STREAM_WATER_M = 0.3       # a stream's water stands this over the drawn ground on its centreline: the client's own reading
#                            (fromSettlement.ts townWater: hf.sample + 0.3), as estate.py's E4a ponds read it (review B1)


def embedded(fit_rule, spot):
    """A rule-2 seat (its castle in its town, on its wall, or apart beside it - T2c): the town lays out its castle."""
    return int(fit_rule or 0) >= 2 and ((spot or {}).get("stand") in ("inside", "on_wall", "apart", "estate"))


def _rel(S, sh):
    ox, oz = S / 2.0 + float(sh[0]), S / 2.0 + float(sh[1])
    return lambda x, z: [round(float(x) - ox, 2), round(float(z) - oz, 2)]


def _ring_candidates(lay, plan, massing):
    """castle_moat's two rings for a plan that rolled a moat, in the LAYOUT frame, whatever the castle's own reading
    said of its ground (the town decides): (wet: {source, line, width, channel} | None, ditch: {line, width, closed}
    | None). The wet ring as if moat_ok and no ring record (no fall read on the grounds' resampled square); the
    ditch as castle_moat digs it on dry ground (open on the seat's defended bearings)."""
    import copy
    from db import castle_moat as cm
    if not (plan.get("style") or {}).get("moat"):
        return None, None
    lay2 = dict(lay, terrace={k: v for k, v in (lay.get("terrace") or {}).items() if k != "moat_ring"})
    wet = dry = None
    if cm.site_reading(plan) is not None:
        p_wet, p_dry = copy.deepcopy(plan), copy.deepcopy(plan)
        p_wet["site"]["reading"]["moat_ok"], p_dry["site"]["reading"]["moat_ok"] = True, False
        ring = cm.moat_ring(lay2, p_wet, massing)
        if ring is not None:
            _inner, line, width = cm._wet_line(lay2, ring)
            wet = {"source": ring[0], "line": line, "width": round(width, 3),
                   "channel": cm.CHANNEL if ring[0] != "template" else 0.0}
        d = cm._ditch(lay2, p_dry, massing)
        if d is not None:
            dry = {"line": d["line"], "width": d["width"], "closed": bool(d["closed"])}
    return wet, dry


def fit_house(plan, lay, massing, fit_rule=0, spot=None):
    """castle_envelope.castle_fit, and for an embedded rule-2 seat its reserve over the moat and the `house` record
    (module docstring). Pure; the layout is not touched."""
    from db import castle_envelope as ce
    from db import castle_moat as cm
    if not embedded(fit_rule, spot):
        return ce.castle_fit(plan, lay, massing)
    wet, dry = _ring_candidates(lay, plan, massing)
    mo = (dict(wet, cuts=[], bridges=[]) if wet else
          dict(dry, source="ditch", cuts=[], bridges=[]) if dry else None)
    # (PLAN_CT2 PAL review B3) the town decides wet or dry later (decide): a dry ditch DITCH_OUT_M farther out than
    # the wet ring is reserved too, so the reserve, approach and forecourt hold whichever is dug
    fit = ce.castle_fit(plan, dict(lay, moat=mo, **({"moat_extra": [dry]} if wet and dry else {})) if mo else lay, massing)
    S, sh = float(lay["size"]), (plan.get("site") or {}).get("shift") or [0.0, 0.0]
    rel = _rel(S, sh)
    blds = lay.get("buildings") or []
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    house = {"v": HOUSE_VERSION, "archetype": plan.get("archetype"), "curtain": bool(plan.get("curtain")),
             "moat": {"wet": None, "ditch": None}, "massing": [], "entrance": None,
             "rooms": sorted({r.get("kind") for r in plan.get("rooms") or [] if r.get("kind")})}  # (T2c: what it holds)
    for k, r in (("wet", wet), ("ditch", dry)):
        if r:
            house["moat"][k] = dict(r, line=[rel(x, z) for x, z in r["line"]])
    if keep is not None:
        for m in massing or []:
            s = cm._block_shape(m, foot=False)
            if s is not None and not s.is_empty:
                g = cm._to_layout(s, keep)
                house["massing"].append({"kind": m.get("kind"), "poly": [rel(x, z) for x, z in g.exterior.coords[:-1]]})
        for a, b, T, _h in cm.wall_runs([m for m in massing or [] if m.get("kind") == "wall"]):
            s = cm._run_shape(a, b, T, foot=False)
            if s is not None:
                g = cm._to_layout(s, keep)
                house["massing"].append({"kind": "wall", "poly": [rel(x, z) for x, z in g.exterior.coords[:-1]]})
        ent = plan.get("entrance") if isinstance(plan.get("entrance"), dict) else {}
        if "x" in ent and "y" in ent:
            from shapely.geometry import Point
            q = cm._to_layout(Point(float(ent["x"]), float(ent["y"])), keep)
            house["entrance"] = rel(q.x, q.y)
        house.update(_doors(plan, massing, keep, rel))
    fit["house"] = house
    return fit


def _doors(plan, massing, keep, rel):
    """(T2) The house's doors as the town's ways reach them, in rel points: `door` the keep's exterior door (its sill,
    where the way out of the door first leaves the served stone, and its stand DOOR_STAND on); `courts` its court
    rooms (every castle_grammar COURT_KINDS room on the ground, its true shape: a curtain's yards are inner courts
    whose rect is only their furnishing box); `passages` a gate-entered house's gate passage rooms (the town's ways
    open through them). (T8) The door is ALWAYS the plan's entrance - the room the interior stands the player in
    (castle_plan.emit_interior links the parent to plan.entrance): castle_grounds.keep_exterior_door (out -y, through
    a forebuilding or porch); a curtain's gate (any side: a sited curtain's gate faces its ground) out of its gate room,
    away from the room's middle. T2 took a gate-entered house's court door for it, 10-72 m in from the gate on 16 of
    the 64 fixtures: the town drew the door there and the player came in at the gate."""
    from shapely.geometry import Point, box
    from shapely.ops import unary_union
    from db import castle_moat as cm
    from db.castle_grammar import geometry as G
    from db.castle_grammar.curtain import COURT_KINDS
    from db.castle_grounds import DOOR_STAND, GATE_ROOMS, keep_exterior_door
    lay = lambda x, y: cm._to_layout(Point(x, y), keep).coords[0]     # noqa: E731
    blocks = [(m.get("kind"), cm._block_shape(m, foot=False)) for m in massing or []]
    stone = cm._to_layout(unary_union([s for k, s in blocks if s is not None and k != "gate"]), keep)
    ent, rooms = plan.get("entrance") or {}, {r["key"]: r for r in plan.get("rooms") or []}
    # (T8, the user twice: "That kitchen garden is still inside the walls") the courts by their true shapes
    courts = [G.shape_of(r) for _k, r in sorted(rooms.items()) if r.get("kind") in COURT_KINDS and int(r.get("z") or 0) == 0]
    out = {"door": None, "gate": None,
           "courts": [[rel(*lay(x, y)) for x, y in g.exterior.coords[:-1]] for g in courts if not g.is_empty]}
    if "x" not in ent or "y" not in ent:
        return out
    ex, ey = float(ent["x"]), float(ent["y"])
    ds = []
    if plan.get("curtain") and ent.get("room") in GATE_ROOMS:
        # (its passage rooms: the house's own gate is a way in through its range, as _site_roads' open_mask opens it)
        # (each run on 1 m through its long sides' ends: the range's face stands proud of the room)
        ps = [r["rect"] for r in rooms.values() if r.get("kind") in GATE_ROOMS and "yaw" not in r and len(r.get("rect") or ()) == 4]
        ps = [(a - 1.0, b, c_ + 1.0, d_) if c_ - a > d_ - b else (a, b - 1.0, c_, d_ + 1.0) for a, b, c_, d_ in ps]
        out["passages"] = [[rel(*lay(x, y)) for x, y in box(*r).exterior.coords[:-1]] for r in ps]
        gc = G.shape_of(rooms[ent["room"]]).centroid if ent["room"] in rooms else None
        u = (ex - gc.x, ey - gc.y) if gc is not None else (0.0, -1.0)
        L = math.hypot(*u)
        ds.append(((ex, ey), (u[0] / L, u[1] / L) if L > 0.1 else (0.0, -1.0)))
    else:
        q = keep_exterior_door((ex, ey), massing)
        ds += [(q, (0.0, -1.0))] if q is not None else []
    sb, s3 = stone.buffer(0.05), stone.buffer(0.3)
    opts = []
    for (x, y), (nx, ny) in ds:     # (those whose stand is open ground first: a court too narrow for it is passed over)
        P0, P1 = lay(x, y), lay(x + nx, y + ny)
        u = (P1[0] - P0[0], P1[1] - P0[1])
        t = 0.0
        while t < 4.0 and sb.contains(Point(P0[0] + u[0] * t, P0[1] + u[1] * t)):
            t += 0.1
        s = (P0[0] + u[0] * t, P0[1] + u[1] * t)
        st = (s[0] + u[0] * DOOR_STAND, s[1] + u[1] * DOOR_STAND)
        opts.append((s3.contains(Point(st)), len(opts), {"sill": rel(*s), "stand": rel(*st)}))
    opts = [o[2] for o in sorted(opts, key=lambda o: o[:2])]
    if opts:        # (the keep's door, and the next best should no way reach it: lay_grounds)
        out["door"], out["door_alts"] = opts[0], opts[1:6]
    return out


def place(house, K, turn_deg):
    """The whole solved house in TOWN metres: every rel point turned by the fit's turn about the placement point
    (as town_plan._fit_turn turns the fit) and moved to K. -> a copy of `house`, its points placed."""
    a = math.radians(float(turn_deg or 0.0) % 360.0)
    ca, sa, kx, kz = math.cos(a), math.sin(a), float(K[0]), float(K[1])

    def p(q):
        return [round(kx + ca * q[0] - sa * q[1], 2), round(kz + sa * q[0] + ca * q[1], 2)]
    out = dict(house, moat={k: (dict(r, line=[p(q) for q in r["line"]]) if r else None)
                            for k, r in (house.get("moat") or {}).items()},
               massing=[dict(m, poly=[p(q) for q in m["poly"]]) for m in house.get("massing") or []],
               entrance=p(house["entrance"]) if house.get("entrance") else None,
               courts=[[p(q) for q in g] for g in house.get("courts") or []],
               passages=[[p(q) for q in g] for g in house.get("passages") or []])
    for k in ("door", "gate"):      # (T2)
        if house.get(k):
            out[k] = {n: p(q) for n, q in house[k].items()}
    out["door_alts"] = [{n: p(q) for n, q in d.items()} for d in house.get("door_alts") or []]
    return out


def _band(rec):
    from shapely.geometry import LinearRing, LineString
    if rec.get("cuts"):     # (E2: an estate's causeway; a town's record has none)
        from db import castle_moat as cm
        return cm.water_shape(rec)
    ln = LinearRing(rec["line"]) if rec.get("closed", True) else LineString(rec["line"])
    return ln.buffer(float(rec["width"]) / 2.0, quad_segs=12)


def _ring_ground(P, rec):
    """The town's NATURAL ground under a ring (castle_moat.ring_ground's rule on the town grid): min/max along its
    centreline at 1 m, bank_m the lowest on the band and RING_BANK past each lip."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LinearRing
    from db import castle_moat as cm
    lr, h, c = LinearRing(rec["line"]), P._h_natural, float(P.c)

    def at(pts):
        return ndimage.map_coordinates(h, [[q[1] / c for q in pts], [q[0] / c for q in pts]], order=1, mode="nearest")
    cl = at([lr.interpolate(t).coords[0] for t in np.arange(0.0, lr.length, 1.0)])
    g = lr.buffer(float(rec["width"]) / 2.0 + cm.RING_BANK, quad_segs=12).boundary
    lips = [ln.interpolate(t).coords[0] for ln in getattr(g, "geoms", [g]) for t in np.arange(0.0, ln.length, 1.0)]
    bank = float(min(cl.min(), at(lips).min())) if lips else float(cl.min())
    return {"min_m": round(float(cl.min()), 2), "max_m": round(float(cl.max()), 2), "bank_m": round(bank, 2)}


def _town_water(P, band):
    """The town's water nearest the ring, within WATER_REACH_M: (kind, distance, level or None, the nearest point on
    the water, on the ring) or None. The river's level at its nearest point (its per-vertex levels), the sea's 0, a
    stream's its bed (the natural ground on its line: town streams carry no levels)."""
    return (_waters(P, band, WATER_REACH_M) or [None])[0]


def _waters(P, band, reach, cliff=True):
    """Every water within `reach` of the ring as `_town_water`'s tuples, the nearest first (ties in its order: the
    river, the sea, the streams); cliff=False leaves out a cliff coast's sea (PLAN_ESTATES E2: no moat off a cliff)."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LineString
    from shapely.ops import nearest_points
    got = []
    if getattr(P, "river_poly", None) is not None and P.river and "levels" in P.river:
        got.append(("river", P.river_poly, None))
    if getattr(P, "sea", None) is not None and (cliff or (getattr(P, "coast", None) or {}).get("kind") != "cliff"):
        got.append(("sea", P.sea, 0.0))
    for t in getattr(P, "tribs", None) or []:
        g = LineString(t["line"]).buffer(float(t["W"]) / 2.0, cap_style=2)
        got.append(("stream", g if P.water_main is None else g.difference(P.water_main), t))
    out = []
    for kind, g, extra in got:
        if g is None or g.is_empty:
            continue
        d = float(band.distance(g))
        if d <= reach:
            w, r = nearest_points(g, band)
            if kind == "river":
                rl = LineString(P.river["line"])
                lv = float(np.interp(rl.project(w), P.river["cum"], P.river["levels"]))
            elif kind == "stream" and getattr(P, "estate", False):     # (estate leat: the client's water, never the
                sl = LineString(extra["line"])                            # natural ground over its carved bed)
                lv = float(_stream_levels(_drawn(P), sl, float(extra["W"]), [sl.project(w)])[0])
            elif kind == "stream":
                q = LineString(extra["line"]).interpolate(LineString(extra["line"]).project(w))
                lv = float(ndimage.map_coordinates(P._h_natural, [[q.y / P.c], [q.x / P.c]], order=1, mode="nearest")[0])
            else:
                lv = extra
            out.append((kind, d, lv, (w.x, w.y), (r.x, r.y)))
    return sorted(out, key=lambda q: q[1])


def _bridge(band, F, d, back=None):
    """The gate's bridge: the gate street's axis from the gate mouth F outward along d, over the band, each end
    BRIDGE_ABUT onto its bank, or None (the ditch is open where the gate is).
    `back` (a keep door's bridge: the metres from its stand F to the sill): a stand INSIDE the band (a ditch that hugs
    the door; ct00's stood 0.5 m in) had its door end clamped at F, short of the bank, 1.3 m over the ditch floor. The
    door end now runs back to the far lip and BRIDGE_DOOR_BANK on, never closer than 0.15 m to the sill."""
    from shapely.geometry import LineString, Point
    from db import castle_moat as cm
    ray = LineString([F, (F[0] + d[0] * 80.0, F[1] + d[1] * 80.0)])
    hit = ray.intersection(band)
    if hit.is_empty:
        return None
    first = min(getattr(hit, "geoms", [hit]), key=lambda g: ray.project(Point(g.coords[0])))   # (the nearest crossing)
    ts = [ray.project(Point(q)) for q in first.coords]
    t0, t1 = max(0.0, min(ts) - cm.BRIDGE_ABUT), max(ts) + cm.BRIDGE_ABUT
    a, b = ray.interpolate(t0), ray.interpolate(t1)
    a = (a.x, a.y)
    if back is not None and min(ts) < 1e-6:      # the stand is in the water: back to the lip and on
        tb = 0.0
        while tb < back and band.contains(Point(F[0] - d[0] * tb, F[1] - d[1] * tb)):
            tb += 0.05
        tb = min(tb + BRIDGE_DOOR_BANK, max(0.0, back - 0.15))
        if tb > 0.0:
            a = (F[0] - d[0] * tb, F[1] - d[1] * tb)
    return {"x1": round(a[0], 3), "z1": round(a[1], 3), "x2": round(b.x, 3), "z2": round(b.y, 3), "w": cm.BRIDGE_W}


def _mill_works(P):
    """(PLAN_ESTATES E7fix) An estate's forge mill (setting['estate_mill'], db/estate_mill: placed BEFORE the castle)
    as plan metres: its head-race, wheel and tail race buffered past the water's centreline (the water between its head
    and its tail is the mill's), or None. A moat leat never takes off inside it nor crosses it."""
    from shapely.geometry import LineString, Point
    rec = P.st.get("estate_mill") if getattr(P, "estate", False) else None
    if not isinstance(rec, dict):
        return None
    cx, cz = float(P.C[0]), float(P.C[1])
    pts = [(cx + a, cz + b) for a, b in list(rec.get("leat") or []) + list(rec.get("tail") or [])[1:]]
    g = LineString(pts) if len(pts) > 1 else Point(cx + rec["dx_m"], cz + rec["dy_m"])
    return g.buffer(12.0 + float(rec.get("river_w_m") or 0.0) + 5.0)


def _leat(P, band, water, target, up):
    """(T1b) A leat between the ring (band) and its water (the `_town_water` tuple, a river or a stream): `up`, the FEED
    taken off where the water stands at least LEAT_HEAD_M + its fall (LEAT_FALL) over the moat's `target`; else the
    OVERFLOW back to it where it stands LEAT_HEAD_M under. Sampled every 2 m within LEAT_REACH_M along the water's line
    of its nearest point (the river's per-vertex levels; a stream's the natural ground on its centreline, as
    `_town_water`), the shortest straight line from the water's bank to the ring crossing no other water; or None."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LineString, Point
    from shapely.ops import nearest_points
    kind, w = water[0], Point(water[3])
    est = bool(getattr(P, "estate", False))     # (estate leat: the client's stream water, ESTATE_LEAT_REACH_M up it)
    R = ESTATE_LEAT_REACH_M if est else LEAT_REACH_M
    if kind == "river":
        ln = LineString(P.river["line"])
    else:
        tr = min(P.tribs or [], key=lambda t: LineString(t["line"]).distance(w))
        ln = LineString(tr["line"])
    t0 = ln.project(w)
    ts = np.unique(np.append(np.arange(max(0.0, t0 - R), min(ln.length, t0 + R), 2.0), t0))
    qs = [ln.interpolate(float(t)) for t in ts]
    if kind == "river":
        lv = np.interp(ts, P.river["cum"], P.river["levels"])
    elif est:
        lv = _stream_levels(_drawn(P), ln, float(tr["W"]), ts)
    else:
        lv = ndimage.map_coordinates(P._h_natural, [[q.y / P.c for q in qs], [q.x / P.c for q in qs]], order=1, mode="nearest")
    best, av = None, getattr(P, "_leat_avoid", None)     # (an estate's guards: _estate_moat)
    mill = _mill_works(P)
    for t, q, h in zip(ts, qs, lv):
        if (h < target + LEAT_HEAD_M) if up else (h > target - LEAT_HEAD_M):
            continue
        if mill is not None and mill.contains(q):
            continue                        # (E7fix) the mill's race holds the water here: above its head or below its tail
        r = nearest_points(band, q)[0]
        seg = LineString([q, r])
        if mill is not None and seg.intersects(mill):
            continue
        dry = seg.difference(P.water_all) if P.water_all is not None and seg.length > 0.0 else seg
        if dry.is_empty:
            dry = LineString([r, r])        # (the ring meets the water)
        elif dry.geom_type != "LineString":
            continue                        # (it crosses water again)
        a, b = dry.coords[0], dry.coords[-1]
        hd = a if math.dist(a, q.coords[0]) <= math.dist(b, q.coords[0]) else b     # (the bank, at the water's end)
        if est and kind == "stream":    # (its water where the leat leaves the bank, as the client reads it there)
            h = float(_stream_levels(_drawn(P), ln, float(tr["W"]), [ln.project(Point(hd))])[0])
            if (h < target + LEAT_HEAD_M) if up else (h > target - LEAT_HEAD_M):
                continue
        L = math.dist(hd, r.coords[0])
        if L > R or (up and h < target + LEAT_HEAD_M + L * LEAT_FALL):
            continue
        if av is not None and not _leat_clear(P, av, band, hd, r.coords[0], float(h), h - L * LEAT_FALL if up else target):
            continue
        if best is None or (L, abs(t - t0)) < (best[0], best[1]):
            best = (L, abs(t - t0), float(h), hd, (r.x, r.y))
    if best is None:
        return None
    L, reach, h, hd, r = best
    line = [hd, r] if up else [r, hd]
    pts = [LineString(line).interpolate(f, normalized=True) for f in np.linspace(0.0, 1.0, max(2, int(L) + 1))]
    gmin = float(ndimage.map_coordinates(P._h_natural, [[p.y / P.c for p in pts], [p.x / P.c for p in pts]], order=1,
                                         mode="nearest").min())
    end = h - L * LEAT_FALL
    return {"line": [[round(x, 3), round(z, 3)] for x, z in line], "kind": kind, "len_m": round(L, 1),
            "reach_m": round(reach, 1), "ground_min_m": round(gmin, 2),
            "levels": [round(h, 2), round(end, 2)] if up else [round(target, 2), round(h, 2)],
            "step_m": round(end - target, 2) if up else round(target - h, 2)}


def _leat_clear(P, av, band, hd, r, s_hd, s_r):
    """(PLAN_ESTATES E2, review B3) An estate leat from the water's bank `hd` (its water s_hd) to the ring at `r`
    (s_r) is clear: both ends on the estate (2 m in), off the castle (its island and stone; its ward, `av["keep"]`) and the ring's other arcs (`av`), and its
    water within ESTATE_LEAT_CUT_M under / ESTATE_LEAT_FILL_M over the ground along it - (review 11-19) the 1 m ground
    the client draws (P._hf_ground, held as P._leat_hf), every metre off the ring past its head's first 2 m (its head in
    the water's carve, which rasterised runs ~1.2 m past its edge; a leat glancing off along it fills over that)."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LineString, Point
    inner = P.mapbox.buffer(-2.0)
    if not (inner.contains(Point(hd)) and inner.contains(Point(r))):
        return False
    L = math.dist(hd, r)
    if L < 0.5:
        return True
    seg = LineString([hd, r])
    if seg.intersects(av["ward"]) or seg.intersects(av["ring"].difference(band.buffer(1.0))):
        return False
    if getattr(P, "estate", False) and av.get("keep") is not None and seg.difference(band.buffer(1.0)).intersects(av["keep"]):
        return False        # (orchestrator 11-19: an estate's moat is fed from outside its walls - never over the ward)
    if av.get("mill") is not None and seg.intersects(av["mill"]):
        return False        # (estates-int3: E7's mill works - its races and the water between - never a leat's)
    import shapely
    f = np.linspace(0.0, 1.0, max(2, int(L) + 1))
    x, z = hd[0] + (r[0] - hd[0]) * f, hd[1] + (r[1] - hd[1]) * f
    off = (f * L >= 2.0) & ~shapely.contains_xy(av["ring"], x, z)      # (its head's first 2 m in the water's carve)
    if getattr(P, "_leat_hf", None) is None:
        P._leat_hf = P._hf_ground()
    if not off.any():
        return True
    g = ndimage.map_coordinates(P._leat_hf, [z[off], x[off]], order=1, mode="nearest")
    s = (s_hd + (s_r - s_hd) * f)[off]
    return bool((g - s).max() <= ESTATE_LEAT_CUT_M and (s - g).max() <= ESTATE_LEAT_FILL_M)


def _ring_blocks(P, wet):
    """(T11, from _pounds) The ring's natural ground in 2 m blocks: (its length, the block count, each block's lowest
    and highest ground on the centreline and RING_BANK past either lip, read every metre)."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LinearRing
    from db import castle_moat as cm
    lr, h, c = LinearRing(wet["line"]), P._h_natural, float(P.c)
    L, off = lr.length, float(wet["width"]) / 2.0 + cm.RING_BANK
    ts = np.arange(0.0, L, 1.0)
    pts = []
    for t in ts:
        a, b = lr.interpolate(t), lr.interpolate((t + 0.5) % L)
        n = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        nx, nz = -(b.y - a.y) / n, (b.x - a.x) / n
        pts += [(a.x, a.y), (a.x + nx * off, a.y + nz * off), (a.x - nx * off, a.y - nz * off)]
    g = ndimage.map_coordinates(h, [[q[1] / c for q in pts], [q[0] / c for q in pts]], order=1, mode="nearest")
    g = g.reshape(-1, 3)
    nb = int(math.ceil(len(ts) / 2.0))
    return (L, nb, np.array([g[2 * i:2 * i + 2].min() for i in range(nb)]),
            np.array([g[2 * i:2 * i + 2].max() for i in range(nb)]))


LEAT_WAY_M = 3.0      # (E2b, orchestrator on p2: a 100 m feed straight beside its approach road) an estate leat keeps a
LEAT_CROSS = 30.0     # way's half width + this off it, crossing it only square (every metre in that strip this dear)
LEAT_SET_M = 0.8      # ... and follows the ground with its water about this under it (a cut channel, banked nowhere)
LEAT_FALL_MIN = 1.0 / 2000.0   # ... a feed longer than its straight line runs flatter, to this at the least (still runs)


def _leat_route(P):
    """(E2b) An estate's feed and overflow, laid again once its roads are (estate.plan, before lay_grounds): each a
    POLYLINE from head to foot (`_router` on a 1 m grid round them) that falls gently along the ground and bends with it -
    every metre's cost its drawn ground's departure from LEAT_SET_M over the water, never past ESTATE_LEAT_CUT_M over it
    nor ESTATE_LEAT_FILL_M under - off the castle, its ring (but at the foot), the lots and other water, and LEAT_WAY_M
    past a road's half width off every road but where it crosses (that strip LEAT_CROSS a metre: the shortest crossing,
    square; _leat_way puts the culvert). A feed whose longer course no longer reaches its moat LEAT_HEAD_M over it, or a
    route that fails the ground's test, keeps its straight line. Served: `line` the polyline, `levels` its two ends."""
    import numpy as np
    import shapely
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from db import town_plan as tp
    c = P.castle or {}
    rec = c.get("moat_rec") or {}
    ch = rec.get("channel_to_river") or {}
    legs = [(k, ch[k]) for k in ("feed", "overflow") if ch.get(k) and LineString(ch[k]["line"]).length > 4.0]
    if not legs or not getattr(P, "estate", False):
        return
    hf = P._hf_ground()
    S = hf.shape[0]
    roads = [LineString(w["pts"]).buffer(tp.ROAD_HW.get(w["type"], 3.0) + LEAT_WAY_M) for w in P.ways if len(w["pts"]) >= 2]
    stone = [Polygon(m["poly"]).buffer(0) for m in (c.get("house") or {}).get("massing") or [] if len(m["poly"]) >= 3]
    hard = unary_union([c["ward"].buffer(1.0), Polygon(rec["line"]).buffer(1.0)] + stone + ([c["moat"]] if c.get("moat") is not None else [])
                       + ([P.water_all] if P.water_all is not None else []) + [g for g in [_mill_works(P)] if g is not None])
    for k, lg in legs:
        (ax, az), (bx, bz) = lg["line"][0], lg["line"][-1]
        x0, z0 = max(0, int(min(ax, bx)) - 60), max(0, int(min(az, bz)) - 60)
        x1, z1 = min(S - 1, int(max(ax, bx)) + 61), min(S - 1, int(max(az, bz)) + 61)
        X, Z = np.meshgrid(np.arange(x0, x1 + 1.0), np.arange(z0, z1 + 1.0))
        g = hf[z0:z1 + 1, x0:x1 + 1].astype(float)
        dz = g - (lg["levels"][0] + lg["levels"][1]) / 2.0
        ends_geom = unary_union([Point(ax, az).buffer(4.0), Point(bx, bz).buffer(4.0)])
        ends = shapely.contains_xy(ends_geom, X, Z)
        ok = ((dz <= ESTATE_LEAT_CUT_M) & (dz >= -ESTATE_LEAT_FILL_M) & ~shapely.contains_xy(hard, X, Z)) | ends
        cost = 1.0 + 2.0 * np.abs(dz - LEAT_SET_M) + LEAT_CROSS * shapely.contains_xy(unary_union(roads), X, Z) \
            if roads else 1.0 + 2.0 * np.abs(dz - LEAT_SET_M)
        cl = lambda x, z: (min(z1 - z0, max(0, int(round(z - z0)))), min(x1 - x0, max(0, int(round(x - x0)))))  # noqa: E731
        path = _router(ok, cost, np.zeros_like(g))([cl(ax, az)], cl(bx, bz))
        if path is None:
            continue
        pts = [(ax, az)] + [(float(X[q]), float(Z[q])) for q in path[1:-1]] + [(bx, bz)]
        ln = LineString(pts).simplify(0.75)
        if ln.difference(ends_geom).intersects(hard):
            continue
        L0, L = LineString(lg["line"]).length, ln.length      # (a longer feed runs flatter, to LEAT_FALL_MIN at the least)
        fall = min(LEAT_FALL, (lg["step_m"] + L0 * LEAT_FALL - LEAT_HEAD_M) / L) if k == "feed" else 0.0
        lv = [lg["levels"][0], round(lg["levels"][0] - L * fall, 2)] if k == "feed" else list(lg["levels"])
        step = lg["step_m"] + (L0 * LEAT_FALL - L * fall) if k == "feed" else lg["step_m"]
        if rec.get("at_level"):
            fall, lv, step = 0.0, list(lg["levels"]), 0.0
        f = np.arange(2.0, L - 2.0, 1.0)
        q = np.array([ln.interpolate(float(t)).coords[0] for t in f]) if len(f) else np.zeros((0, 2))
        gq = hf[np.clip(np.round(q[:, 1]).astype(int), 0, S - 1), np.clip(np.round(q[:, 0]).astype(int), 0, S - 1)] if len(q) else q
        s = lv[0] + (lv[1] - lv[0]) * f / L
        inq = shapely.contains_xy(c["moat"], q[:, 0], q[:, 1]) if len(q) and c.get("moat") is not None else np.zeros(len(q), bool)
        if (k == "feed" and not rec.get("at_level") and fall < LEAT_FALL_MIN) or (len(q) and (((gq - s) > ESTATE_LEAT_CUT_M) | ((s - gq) > ESTATE_LEAT_FILL_M))[~inq].any()):
            continue
        lg.update(line=[[round(x, 3), round(z, 3)] for x, z in ln.coords], len_m=round(L, 1), levels=lv,
                  step_m=round(step, 2), ground_min_m=round(float(gq.min()), 2) if len(q) else lg.get("ground_min_m"), routed=True)


def _pounds(P, wet, gate_t):
    """(T11; T10's seat 5: one level round a ring falling 3 m left the high side's bank 3.8 m over its water, a deep
    cut with dark water at its foot) A full moat on sloping ground held in POUNDS, each by a weir: the ring (t its
    distance along, from its first point, as LinearRing measures it) cut into the fewest arcs whose bank (the natural
    ground on the centreline and RING_BANK past either lip, read in 2 m blocks) stands at most POUND_RISE_M over the
    arc's water, RIVER_FREEBOARD_M under the arc's lowest bank; no arc shorter than POUND_MIN_M, no weir within
    WEIR_CLEAR_M of the gate's crossing (gate_t). More than POUNDS_MAX: the POUNDS_MAX-arc split of the least rise.
    [(t0, t1, level)] in ring order (t0 > t1: the arc runs over t = 0), or None (one level holds: as before)."""
    from db import castle_moat as cm
    L, nb, lo, hi = _ring_blocks(P, wet)
    fb = cm.RIVER_FREEBOARD_M
    dist = lambda t: min(abs(t - gate_t), L - abs(t - gate_t)) if gate_t is not None else 1e9  # noqa: E731
    ok = [dist(2.0 * i) >= WEIR_CLEAR_M for i in range(nb)]
    kmin = int(math.ceil(POUND_MIN_M / 2.0))

    def split(R):
        best = None
        for s in (i for i in range(nb) if ok[i]):
            cuts, i, worst = [s], 0, 0.0
            while i < nb:
                k, mn, mx = 0, 1e9, -1e9
                while i + k < nb:
                    j = (s + i + k) % nb
                    if max(mx, hi[j]) - min(mn, lo[j]) + fb > R:
                        break
                    mn, mx, k = min(mn, lo[j]), max(mx, hi[j]), k + 1
                if i + k < nb:      # (cut at the farthest allowed boundary, the pound no shorter than kmin blocks)
                    k = next((q for q in range(k, kmin - 1, -1) if ok[(s + i + q) % nb]), 0)
                    if k == 0 or nb - i - k < kmin:
                        cuts = None
                        break
                    cuts.append((s + i + k) % nb)
                seg = [(s + i + q) % nb for q in range(k)]
                worst = max(worst, hi[seg].max() - lo[seg].min() + fb)
                i += k
                if len(cuts) > POUNDS_MAX:
                    cuts = None
                    break
            if cuts and (best is None or (len(cuts), worst) < (len(best[0]), best[1])):
                best = (cuts, worst)
        return best
    # (where the ring runs across a slope its two lips stand apart however short the pound: that much rise no weir
    # takes away, so the pounds are cut to it, not spent in vain on it)
    r0 = max(POUND_RISE_M, float((hi - lo).max()) + fb + 0.05)
    if hi.max() - lo.min() + fb <= r0:
        return None
    best = split(r0)
    if best is None:            # (too steep for POUNDS_MAX pounds at the rise: the least rise that POUNDS_MAX hold)
        a, b = r0, float(hi.max() - lo.min() + fb)
        for _ in range(12):
            m = (a + b) / 2.0
            a, b = (a, m) if split(m) is not None else (m, b)
        best = split(b)
    if best is None or len(best[0]) < 2:
        return None
    cuts = best[0]
    out = []
    for q, s in enumerate(cuts):
        e = cuts[(q + 1) % len(cuts)]
        seg = [(s + i) % nb for i in range((e - s) % nb or nb)]
        out.append((round(2.0 * s, 2), round(2.0 * e, 2), round(float(lo[seg].min()) - fb, 2)))
    return out


def _arc_band(wet, t0, t1):
    """The band of the ring's arc t0 -> t1 (over t = 0 when t0 > t1), flat-ended."""
    from shapely.geometry import LinearRing, LineString
    from shapely.ops import substring
    ln = LineString(LinearRing(wet["line"]).coords)
    pts = (list(substring(ln, t0, ln.length).coords) + list(substring(ln, 0.0, t1).coords)[1:] if t0 > t1
           else list(substring(ln, t0, t1).coords))
    return LineString(pts).buffer(float(wet["width"]) / 2.0, cap_style=2)


def _weirs(wet, pounds):
    """(T11) The weir between each pound and the next round the ring: its place and the ring's way there (ux, uz: t
    rising), the moat's width, the two levels and the crest (the upper pound's water: it holds it), `flow` +1 where the
    water spills toward t rising."""
    from shapely.geometry import LinearRing
    lr = LinearRing(wet["line"])
    out = []
    for q, (t0, t1, lv) in enumerate(pounds):
        nx = pounds[(q + 1) % len(pounds)][2]
        a, b = lr.interpolate(max(0.0, t1 - 0.5)), lr.interpolate(t1 + 0.5)
        n = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        p = lr.interpolate(t1)
        out.append({"t": t1, "x": round(p.x, 3), "z": round(p.y, 3), "ux": round((b.x - a.x) / n, 4),
                    "uz": round((b.y - a.y) / n, 4), "width": wet["width"], "upper": max(lv, nx), "lower": min(lv, nx),
                    "crest": max(lv, nx), "fall": round(abs(lv - nx), 2), "flow": 1 if lv >= nx else -1})
    return out


def _full(P, rec, wet, low, fall, water):
    """(T1b; ct26 "No water in the moat?", ct05) A wet moat stands FULL: its water RIVER_FREEBOARD_M under its low bank,
    held there by a sluice where the ring is of low relief (castle_site.MOAT_RELIEF_M). Fed by a LEAT taken off its
    stream or river UPSTREAM, where that stands higher (`_leat`), its overflow back to the water downstream; with no
    take-off within LEAT_REACH_M, perched at that level all the same (rain and springs). The old channel_to_river keys
    (x1..z2: the ring to the nearest water, which the client reads) stay; `feed` and `overflow` are added. The sea's
    moat and a ring of more relief: as T1 decided."""
    from db import castle_moat as cm
    from db.castle_site import MOAT_RELIEF_M
    if fall > (ESTATE_WET_FALL_M if getattr(P, "estate", False) else MOAT_RELIEF_M) or (water is not None and water[0] == "sea"):
        return
    target = round(low - cm.RIVER_FREEBOARD_M, 2)
    band = _band(wet)
    # (T11) on sloping ground the ring held in pounds: the feed joins the highest pound it can reach (the water falls
    # over the weirs from there), the overflow leaves the lowest; `grade` the gate's pound's (the deck's water)
    c = P.castle or {}
    br = _bridge(band, tuple(map(float, c["street_end"])), tuple(map(float, c["toward"]))) \
        if c.get("street_end") is not None else None
    from shapely.geometry import LinearRing, Point
    lr = LinearRing(wet["line"])
    gate_t = lr.project(Point((br["x1"] + br["x2"]) / 2.0, (br["z1"] + br["z2"]) / 2.0)) if br else None
    pounds = _pounds(P, wet, gate_t)
    feed = over = None
    if pounds:
        lowest = min(pounds, key=lambda p: p[2])
        top = max(p[2] for p in pounds) if getattr(P, "estate", False) else None    # (E2 B2: an estate's into its top)
        for t0, t1, lv in sorted(pounds, key=lambda p: -p[2]) if water is not None else []:
            if top is not None and lv < top:
                break
            feed = _leat(P, _arc_band(wet, t0, t1), water, lv, True)
            if feed is not None:
                break
        over = _leat(P, _arc_band(wet, lowest[0], lowest[1]), water, lowest[2], False) if water is not None else None
        g = next((p for p in pounds if gate_t is not None and (p[0] <= gate_t < p[1] if p[0] < p[1]
                                                                else (gate_t >= p[0] or gate_t < p[1]))), lowest)
        # (a pound lower than both its neighbours, not the lowest, takes their spill and has no weir out: a waste sluice
        # to the ground holds it, as the overflow holds the lowest)
        recs = []
        for q, (t0, t1, lv) in enumerate(pounds):
            recs.append({"t": [t0, t1], "level": lv})
            if pounds[q] is not lowest and lv < min(pounds[q - 1][2], pounds[(q + 1) % len(pounds)][2]):
                recs[-1]["waste"] = True
        rec.update(pounds=recs, weirs=_weirs(wet, pounds),
                   ring_len=round(lr.length, 3))
        target = g[2]
    else:
        feed = _leat(P, band, water, target, True) if water is not None else None
        over = _leat(P, band, water, target, False) if water is not None else None
    rec["grade"] = target
    if feed is None:
        rec["why"] = "perched: held full by a sluice, %s" % (
            "no water within %.0f m" % WATER_REACH_M if water is None else
            "the %s no higher within %.0f m%s" % (water[0], LEAT_REACH_M, ", its overflow to it" if over else ""))
        if over is None:        # (no leat either way: nothing joins it to the water)
            rec.pop("channel_to_river", None)
            water = None
    if water is not None:
        _channel(rec, wet, water, target, feed, over)
    if pounds:
        rec["why"] += "; held in %d pounds by %d weirs" % (len(pounds), len(rec["weirs"]))


def _estate_moat(P, wet, rg, fall):
    """(PLAN_ESTATES E2) An estate's wet moat record, or (None, why it is dug dry). Each water within
    MOAT_FEED_REACH_M, the nearest first (no cliff's sea), may FEED it: a leat off it upstream into the ring's top pound
    (T1b `_full`; every pound then fed over the weirs from it, `_pounds_fed`), else the water joined at its own level
    (`_at_level`); its bank nowhere more than ESTATE_BANK_RISE_M over its water (`_bank_rise`). Every leat clear of
    the castle (`_leat_clear`)."""
    from db import castle_moat as cm
    from db.castle_spot import MOAT_FEED_REACH_M
    # (E2b) beside running water the flowing moat: its water all along its cut (wet share 1.0, the water its other side)
    # is never less than a still ring's, all round at best - and a cut falling under FLOW_FALL_MIN_M is that still
    # ring's case (review). The drawn ground it reads (P._leat_hf) is kept for the leats below (review nit; decide clears)
    rec = _flowing(P, wet, rg)
    if rec is not None:
        return rec, None
    if fall > ESTATE_WET_FALL_M:
        return None, "ditch: the ring falls %.1f m" % fall
    low, band = min(rg["min_m"], rg["bank_m"]), _band(wet)
    waters = _waters(P, band, MOAT_FEED_REACH_M, cliff=False)
    if not waters:
        return None, "ditch: no water within %.0f m to feed it" % MOAT_FEED_REACH_M
    # (the castle a leat keeps off: the island its ring encloses and the house's stone - a curtain round its bailey -
    # and (orchestrator 11-19) the castle's ward, an open keep's green included: a leat never crosses it; one that
    # cannot reach the ring round it is refused and the ring takes its water at its own level, else is dug dry)
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    stone = [Polygon(m["poly"]).buffer(0) for m in (P.castle.get("house") or {}).get("massing") or [] if len(m["poly"]) >= 3]
    P._leat_avoid = {"ward": unary_union([Polygon(wet["line"]).buffer(0)] + stone).buffer(1.0), "ring": band,
                     "keep": P.castle["ward"].buffer(1.0) if P.castle.get("ward") is not None else None,
                     "mill": _mill_works(P)}
    whys, part = [], None       # (review 11-19: a ring wet all round off any water before one partly wet)
    try:
        for water in waters:
            rec = {"source": wet["source"], "wet": True, "closed": True, "line": wet["line"], "width": wet["width"],
                   "cuts": [], "bridges": [], "channel": wet["channel"], "ring": rg}
            _full(P, rec, wet, low, fall, water)
            rec0 = json.loads(json.dumps(rec))      # (_full's pounds, should _at_level's one level hold no stretch)
            if not ((rec.get("channel_to_river") or {}).get("feed") and _pounds_fed(rec, wet)) and \
                    not _at_level(P, rec, wet, low, water, band, cm.RIVER_FREEBOARD_M):
                if "grade" in rec and _partly_low(P, rec, wet, water):     # (a lower pound a leat reaches)
                    if not rec["partly"]:
                        return rec, None
                    part = part or rec
                    continue
                whys.append("the %s %.0f m off reaches neither its top nor its level" % (water[0], water[1]))
                continue
            rec["bank_rise_m"] = round(_bank_rise(P, rec, wet), 2)
            if rec["bank_rise_m"] <= ESTATE_BANK_RISE_M:
                return rec, None
            for r in (rec, rec0) if rec.get("at_level") and "grade" in rec0 else (rec,):
                if _partly_low(P, r, wet, water):
                    if not r["partly"]:
                        return r, None
                    part = part or r
                    break
            else:
                whys.append("the %s %.0f m off: its bank %.1f m over the water" % (water[0], water[1], rec["bank_rise_m"]))
    finally:
        P._leat_avoid = P._leat_hf = None
    return (part, None) if part is not None else (None, "ditch: no water can feed it (%s)" % "; ".join(whys))


def _running(P):
    """(E2b) The estate's running water a flowing moat may take off: [(kind, centreline, width, level at a point)] - the
    river (its per-vertex levels) and every stream castle_spot.CHANNEL_MIN_W wide or more (review B1: its level the water
    the client draws - the drawn ground (P._hf_ground, held as P._leat_hf) on its centreline + STREAM_WATER_M - never the
    natural ground over its carved bed). A narrower brook could not keep a cut running."""
    import numpy as np
    from shapely.geometry import LineString, Point
    from db.castle_spot import CHANNEL_MIN_W
    out = []
    _drawn(P)
    if P.river and "levels" in P.river:
        rl = LineString(P.river["line"])
        out.append(("river", rl, float(P.river["W"]),
                    lambda p, rl=rl: float(np.interp(rl.project(Point(p)), P.river["cum"], P.river["levels"]))))
    for t in P.tribs or []:
        if float(t["W"]) >= CHANNEL_MIN_W:
            ln = LineString(t["line"])

            def lv(p, ln=ln, hf=P._leat_hf, W=float(t["W"])):
                return float(_stream_levels(hf, ln, W, [ln.project(Point(p))])[0])
            out.append(("stream", ln, float(t["W"]), lv))
    return out


def _drawn(P):
    """The client's 1 m drawn ground (P._hf_ground), held as P._leat_hf while an estate's moat is decided."""
    if getattr(P, "_leat_hf", None) is None:
        P._leat_hf = P._hf_ground()
    return P._leat_hf


def _stream_levels(hf, ln, W, ss):
    """(E2b review B1, from _running) A stream's water as the client draws it at each arc length `ss` along its centreline
    `ln` (width W) on the drawn ground `hf`: the ground on the centreline + STREAM_WATER_M, no higher than its lower bank
    W/2 + 1.5 out - 0.05, a hand over its bed (water.ts)."""
    import numpy as np
    from scipy import ndimage
    bo, L = W / 2.0 + 1.5, ln.length
    q, a, b = (np.array([ln.interpolate(min(L, max(0.0, float(s) + d))).coords[0] for s in ss]) for d in (0.0, -1.0, 1.0))
    n = np.hypot(b[:, 0] - a[:, 0], b[:, 1] - a[:, 1])
    n = np.where(n == 0.0, 1.0, n)
    ux, uz = (b[:, 1] - a[:, 1]) / n * bo, -(b[:, 0] - a[:, 0]) / n * bo
    x, z = q[:, 0], q[:, 1]
    g = ndimage.map_coordinates(hf, [np.r_[z, z + uz, z - uz], np.r_[x, x + ux, x - ux]], order=1, mode="nearest").reshape(3, -1)
    return np.maximum(np.minimum(g[0] + STREAM_WATER_M, np.minimum(g[1], g[2]) - 0.05), g[0] + 0.06)


def _flow(P, pts, src, width, ring=None):
    """(E2b, the user 11-19) A FLOWING moat on the centreline `pts`, its ends on running water (`src` the _running
    entries at its two ends): its water surface sloping evenly along it from the higher end's water to
    the lower's - no weir, never dry - where the bank (the client's 1 m ground on the line and RING_BANK past each lip,
    off the water's own carve) stands at most ESTATE_WET_BANK_MAX_M over it and never under it + RIVER_FREEBOARD_M (no
    spill). -> the served record (line upstream first, `levels` per vertex), or None."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LineString, Point
    from shapely.ops import substring
    from db import castle_moat as cm
    pts = [tuple(map(float, q)) for q in pts]
    la, lb = src[0][3](pts[0]), src[1][3](pts[-1])
    if lb > la:
        pts, src, la, lb = pts[::-1], src[::-1], lb, la
    if la - lb < FLOW_FALL_MIN_M:
        return None
    ln = LineString(pts)
    L = ln.length
    mw = _mill_works(P)      # (estates-int3: no flowing cut through E7's mill works)
    if mw is not None and ln.buffer(float(width) / 2.0).intersects(mw):
        return None
    m0, m1 = src[0][2] / 2.0 + FLOW_MOUTH_M, src[1][2] / 2.0 + FLOW_MOUTH_M      # (review B5: its two MOUTHS, by its ends)
    if L < ESTATE_WET_BODY_M or not P.mapbox.buffer(-2.0).contains(ln) or (L > m0 + m1 and P.water_all is not None and
                                                                            substring(ln, m0, L - m1).intersects(P.water_all)):
        return None                      # (off them, it crosses no water: another stream, the sea, another bend)
    cum = np.r_[0.0, np.cumsum(np.hypot(*np.diff(np.asarray(pts), axis=0).T))]
    if getattr(P, "_leat_hf", None) is None:
        P._leat_hf = P._hf_ground()          # (the client's 1 m ground, as _leat_clear reads it; cleared by the caller)
    hf = P._leat_hf
    off, rise, low, hump = float(width) / 2.0 + cm.RING_BANK, 0.0, 1e9, 0.0
    for t in np.arange(0.5, L, 1.0):
        a, b = ln.interpolate(t - 0.5), ln.interpolate(min(L, t + 0.5))
        p = ln.interpolate(t)
        if p.distance(Point(pts[0])) < m0 or p.distance(Point(pts[-1])) < m1:
            continue                     # (its mouths: the water's own bank)
        n = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        nx, nz = -(b.y - a.y) / n, (b.x - a.x) / n
        g = ndimage.map_coordinates(hf, [[p.y, p.y + nz * off, p.y - nz * off], [p.x, p.x + nx * off, p.x - nx * off]],
                                    order=1, mode="nearest")
        lv = la + (lb - la) * t / L      # (review B5: freeboard all along; in the water's own carve, FLOW_CARVE_M of a
        fb = 0.05 if min(p.distance(Point(pts[0])) - m0, p.distance(Point(pts[-1])) - m1) < FLOW_CARVE_M else \
            cm.RIVER_FREEBOARD_M         # mouth, no more than the water's own banks keep: water.ts's 0.05)
        rise, low = max(rise, float(g.max()) - lv), min(low, float(g.min()) - lv - fb)
        hump += 1.0 if float(g.max()) - lv > ESTATE_WET_BANK_MAX_M else 0.0
    # (the user 11-19: a short hump dug through, up to ESTATE_DIG_THROUGH_M deeper over under ESTATE_DRY_MIN_M of it)
    if rise > ESTATE_WET_BANK_MAX_M + (ESTATE_DIG_THROUGH_M if hump < ESTATE_DRY_MIN_M else 0.0) or not 0.0 <= low < 1e8:
        return None
    lvs = [round(la + (lb - la) * float(s) / L, 3) for s in cum]
    end = lambda q, s, v: {"x": round(q[0], 3), "z": round(q[1], 3), "level": round(v, 2), "kind": s[0], "water_w": s[2]}  # noqa: E731
    return {"source": "flowing", "wet": True, "closed": False, "flowing": True, "width": width, "cuts": [], "bridges": [],
            "channel": 0.0, "line": [[round(x, 3), round(z, 3)] for x, z in pts], "levels": lvs, "grade": round(la, 2),
            "take_off": end(pts[0], src[0], la), "rejoin": end(pts[-1], src[1], lb), "len_m": round(L, 1),
            "fall_m": round(la - lb, 2), "slope_m_per_km": round(1000.0 * (la - lb) / L, 2), "bank_rise_m": round(rise, 2),
            "dig_max": ESTATE_DIG_MAX_M + (ESTATE_DIG_THROUGH_M if hump else 0.0), "wet_share": 1.0,
            **({"dug_through": True} if hump else {}), **({"ring": ring} if ring else {}),
            "why": "flowing: a cut %.0f m round from the %s, its water falling %.2f m (%.2f m/km), its bank up to %.1f m over it" % (
                L, src[0][0], la - lb, 1000.0 * (la - lb) / L, rise)}


def _flowing(P, wet, rg):
    """(E2b, the user 11-19: "a FLOWING moat for a castle beside a river") The running water passing within FLOW_NEAR_M of
    the ring is the castle's defence on that side - the ring's arc within FLOW_SIDE_M of its nearest is left undug - and a
    cut channel takes off from it at one end of that arc, runs round the ring's far arc and rejoins it at the other: an
    artificial island (`island` its shore, the land between the cut and the water). -> `_flow`'s record, or None."""
    import numpy as np
    from shapely.geometry import LinearRing, LineString, Point, Polygon
    from shapely.ops import substring, unary_union
    lr = LinearRing(wet["line"])
    L = lr.length
    ts = np.arange(0.0, L, 2.0)
    hw = float(wet["width"]) / 2.0
    inner = Polygon(lr).buffer(-hw)              # (the ring's inner lip: the castle's island, its berm and stone)
    for run in sorted(_running(P), key=lambda s: s[1].distance(lr) - s[2] / 2.0):     # (the nearest BANK first)
        d = np.array([run[1].distance(lr.interpolate(float(t))) - run[2] / 2.0 for t in ts])
        k0, n = int(np.argmin(d)), len(ts)
        if d[k0] > FLOW_NEAR_M:
            continue
        bank = d <= d[k0] + FLOW_SIDE_M
        if bank.all():
            continue
        a, b = k0, k0
        while bank[(a - 1) % n]:
            a -= 1
        while bank[(b + 1) % n]:
            b += 1
        t0, t1 = float(ts[b % n]), float(ts[a % n])        # (the far arc, t0 round to t1)
        ring = LineString(lr.coords)
        arc = (list(substring(ring, t0, L).coords) + list(substring(ring, 0.0, t1).coords)[1:]) if t0 > t1 else \
            list(substring(ring, t0, t1).coords)
        fa, fb = (run[1].interpolate(run[1].project(Point(q))) for q in (arc[0], arc[-1]))
        if abs(run[1].project(fa) - run[1].project(fb)) < FLOW_FEET_M:
            continue
        legs = [LineString([fa, arc[0]]), LineString([arc[-1], fb])]
        # (review: each leg's WATER - its band - off the inner lip, never just its centreline: at most 1 m into the
        # berm, WALLED_BERM 1.8 m wide, where it meets the ring)
        if any(g.buffer(hw).intersection(inner.buffer(-1.0)).area > 0.5 for g in legs) or legs[0].intersects(legs[1]):
            continue
        rec = _flow(P, [(fa.x, fa.y)] + arc + [(fb.x, fb.y)], (run, run), wet["width"], rg)
        if rec is None:
            continue
        p0, p1 = sorted((run[1].project(fa), run[1].project(fb)))     # (review B2: the end nearer p0, by the midpoint)
        shore = Polygon(rec["line"] + list(substring(run[1], p0, p1).coords)[::(1 if run[1].project(Point(rec["line"][-1])) <= (p0 + p1) / 2.0 else -1)]).buffer(0)
        water = unary_union([LineString(rec["line"]).buffer(hw), run[1].buffer(run[2] / 2.0)])
        shore = max(_polys(shore.difference(water)), key=lambda g: g.area, default=None)
        if shore is None or not shore.buffer(0.5).contains(inner):
            continue
        rec.update(island="flowing", island_shore=[[round(x, 2), round(z, 2)] for x, z in shore.exterior.coords])
        return rec
    return None


def _neck(P, iq, width, wet):
    """(E2b) A neck island's cut (castle_spot.island_view's `neck`, its ends on the stream's centreline): `wet`, the
    FLOWING cut across it (_flow); else a dry ditch on the neck line trimmed to its dry banks (review: RING_BANK off the
    water, 2 m in from the map's edge - never dug into the stream's bed). Either kept off the castle (review B4: its band
    and a berm off the ward and the house's stone) -> the record, or None."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from db import castle_moat as cm
    if wet:
        run = _running(P)
        ends = [min(run, key=lambda s: s[1].distance(Point(q)), default=None) for q in iq["neck"]]
        rec = _flow(P, iq["neck"], ends, width) if all(ends) else None
        if rec is not None:
            rec.update(island="neck", source="neck", why="the neck cut: " + rec["why"])
    else:
        ln = LineString(iq["neck"]).intersection(P.mapbox.buffer(-2.0))
        ln = ln.difference(P.water_all.buffer(cm.RING_BANK)) if P.water_all is not None else ln
        ln = max([g for g in getattr(ln, "geoms", [ln]) if g.geom_type == "LineString"], key=lambda g: g.length, default=None)
        rec = None if ln is None or ln.length < ESTATE_WET_BODY_M else {
            "source": "neck", "wet": False, "closed": False, "island": "neck", "cuts": [], "bridges": [], "channel": 0.0,
            "line": [[round(x, 2), round(z, 2)] for x, z in ln.coords], "width": width,
            "why": "ditch: across the island's neck (no running water keeps a cut there)"}
    c = P.castle
    keep = unary_union([c["ward"]] + [Polygon(m["poly"]).buffer(0) for m in (c.get("house") or {}).get("massing") or []
                                      if len(m["poly"]) >= 3])
    mw = _mill_works(P)      # (estates-int3: nor through E7's mill works)
    keep = unary_union([keep, mw]) if mw is not None else keep
    if rec is not None and LineString(rec["line"]).buffer(width / 2.0 + cm.WALLED_BERM).intersects(keep):
        P.notes.append("castle moat: the island's neck cut would cross the castle: not cut there")
        return None
    return rec


def _stream_arcs(P, rec):
    """(E2b, orchestrator on p2: a still ring 2.8-6 m off a 6.6 m brook's centreline for ~90 m, its water ending over
    the brook's channel in stair steps) Where an estate's closed ring runs within a stream's half width + its own half
    width + RING_BANK of the stream's centreline, the STREAM is the moat: `stream_arcs` [[t0, t1]] (ring t, as pounds;
    the client neither digs nor waters them) and no water of the ring's own there - a wet pound across one cut at it
    (a piece under ESTATE_WET_BODY_M left dry; weirs there dropped). Not the ring kept off: it is the solved house's,
    fixed by now. Not the ring's water at the stream's level: a pound holds one level, the brook falls along it (p2 0.5 m)
    and stands 2 m down its own carve (a 4 m bank over it: the flowing moat's refusal there)."""
    import numpy as np
    from shapely.geometry import LinearRing, LineString
    from db import castle_moat as cm
    lr = LinearRing(rec["line"])
    ts = np.arange(0.0, lr.length, 1.0)
    pts = [lr.interpolate(float(t)) for t in ts]
    near = np.zeros(len(ts), dtype=bool)
    for s in P.tribs or []:
        ln, lim = LineString(s["line"]), float(s["W"]) / 2.0 + float(rec["width"]) / 2.0 + cm.RING_BANK
        near |= np.array([ln.distance(p) < lim for p in pts])
    if not near.any() or near.all():
        return
    ps = rec.get("pounds") or ([{"t": [0.0, 0.0], "level": rec["grade"]}] if rec.get("wet") else [])
    own = lambda t: next((p for p in ps if ((p["t"][0] <= t < p["t"][1]) if p["t"][0] < p["t"][1] else (t >= p["t"][0] or t < p["t"][1]))), None)  # noqa: E731
    lab = [(None, True, True) if near[i] else ((own(t) or {}).get("level"), bool((own(t) or {"dry": True}).get("dry")), False)
           for i, t in enumerate(ts)]
    k0, n = int(np.argmin(near)), len(ts)       # (a ring metre off the stream: the runs begin past it)
    while lab[k0] == lab[(k0 - 1) % n]:
        k0 = (k0 + 1) % n
    runs, T = [], lambda i: float(ts[(k0 + i) % n])       # noqa: E731 (runs [i0, i1, label] round the ring from k0)
    for i in range(n):
        if runs and lab[(k0 + i) % n] == runs[-1][2]:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1, lab[(k0 + i) % n]])
    rec["stream_arcs"] = [[T(a), T(b)] for a, b, q in runs if q[2]]
    if rec.get("wet"):
        from itertools import groupby
        from shapely.geometry import Point
        L, ch = lr.length, rec.get("channel_to_river") or {}
        inarc = lambda t, a, b: (a <= t < b) if a < b else (t >= a or t < b)  # noqa: E731
        fd, _L, nb, lo, _hi = ch.get("feed"), *_ring_blocks(P, rec)
        ft = lr.project(Point(fd["line"][-1])) % L if fd and len(fd.get("line") or ()) >= 2 else None
        while True:
            cut = [i for i in range(n) if not lab[i][1] and any(
                lab[(i + k) % n][1] and float(lo[((i + k) % n // 2) % nb]) < float(lab[i][0]) + ESTATE_SHORE_LIFT_M - 0.01 for k in (-1, 1))]
            if not cut:
                dem = {q for q, (a, b, r) in enumerate(runs) if not r[1] and (b - a) < ESTATE_WET_BODY_M}
                if not dem:
                    fed = {q for q, (a, b, r) in enumerate(runs) if not r[1] and ft is not None and inarc(ft, T(a), T(b))}
                    while more := {q for q in range(len(runs)) if q not in fed and not runs[q][2][1]
                                   and any(j % len(runs) in fed and float(runs[j % len(runs)][2][0]) >= float(runs[q][2][0]) for j in (q - 1, q + 1))}:
                        fed |= more
                    dem = {q for q, (_a, _b, r) in enumerate(runs) if not r[1] and q not in fed}
                cut = [(k0 + i) % n for q in dem for i in range(runs[q][0], runs[q][1])]
            if not cut:
                break
            for i in cut:
                lab[i] = (lab[i][0], True, False)
            while lab[k0] == lab[(k0 - 1) % n]:
                k0 = (k0 + 1) % n
            runs, pos = [], 0
            for q, grp in groupby(lab[(k0 + i) % n] for i in range(n)):
                runs.append([pos, pos := pos + sum(1 for _ in grp), q])
        new = [{"t": [T(a), T(b)], "level": q[0] if q[0] is not None else rec["grade"],
                **({"dry": True} if q[1] or (b - a) < ESTATE_WET_BODY_M else {}), **({"stream": True} if q[2] else {})}
               for a, b, q in runs]
        if (ov := ch.get("overflow")) and len(ov.get("line") or ()) >= 2 and not any(
                not p.get("dry") and inarc(lr.project(Point(ov["line"][0])) % L, *p["t"]) for p in new):
            ch["overflow"] = None
        rec.setdefault("dig_max", ESTATE_DIG_MAX_M)
        rec.update(pounds=new, partly=True, wet_share=round(sum(b - a for a, b, q in runs if not q[1] and b - a >= ESTATE_WET_BODY_M) / n, 3),
                   weirs=[w for w in rec.get("weirs") or [] if not near[int(w["t"]) % n] and not lab[int(w["t"]) % n][1]
                          and not lab[(int(w["t"]) - 1) % n][1]])
        rec["why"] += "; the stream its moat for %d m" % int(near.sum())
        if not rec["wet_share"]:      # (no stretch of its own left wet: the ring dug dry, the stream its water)
            for k in ("pounds", "weirs", "channel_to_river", "partly", "wet_share", "dig_max"):
                rec.pop(k, None)
            rec.update(wet=False, channel=0.0, why="ditch: " + rec["why"])


def _pounds_fed(rec, wet):
    """(E2 B2) Every pound fed: the one the feed joins, and each next to a fed pound standing at or over it (its weir
    spills into it); a pound higher than its fed neighbours has no water."""
    from shapely.geometry import Point
    ps, end = rec.get("pounds") or [], Point(rec["channel_to_river"]["feed"]["line"][-1])
    n = len(ps)
    fed = {min(range(n), key=lambda i: (round(_arc_band(wet, *ps[i]["t"]).distance(end), 1), -ps[i]["level"]))} if ps else set()
    while ps and fed:
        more = {i for i in range(n) if i not in fed and any(
            j % n in fed and ps[j % n]["level"] >= ps[i]["level"] for j in (i - 1, i + 1))}
        if not more:
            break
        fed |= more
    return not ps or len(fed) == n


ESTATE_LOWER_STEP_M = 0.5   # (estate leat) _partly_low brings the ring's water down by this a step


def _partly_low(P, rec, wet, water):
    """(estate leat, the user 11-19: "the ditch can get a little deeper, up to 2m deeper") `_partly` at the ring's own
    levels; where no leat reaches them, the same with every level brought down ESTATE_LOWER_STEP_M at a time, at most
    ESTATE_EXTRA_DIG_M, to meet a feed the water does reach. Never dug past the allowance: `_partly`'s body still holds
    the bank at most ESTATE_WET_BANK_MAX_M over the lowered water (served dig_max unchanged). True with rec rebuilt."""
    if _partly(P, rec, wet, water):
        return True
    if rec.get("at_level") or water[0] == "sea":
        return False
    for k in range(1, int(round(ESTATE_EXTRA_DIG_M / ESTATE_LOWER_STEP_M)) + 1):
        d, r = k * ESTATE_LOWER_STEP_M, json.loads(json.dumps(rec))
        r["grade"] = round(float(r["grade"]) - d, 2)
        for p in r.get("pounds") or []:
            p["level"] = round(float(p["level"]) - d, 2)
        if _partly(P, r, wet, water):
            r.update(lowered_m=d, why=r["why"] + "; its water %.1f m down to meet its leat" % d)
            rec.clear()
            rec.update(r)
            return True
    return False


def _partly(P, rec, wet, water):
    """(E2 moat, the user 11-19) A ring wet where it is fed and low enough, dry where the ground rises: each 2 m block
    (`_ring_blocks`) at its pound's water (rec's `_full` pounds, else its one level `grade`; the water's own level
    when `_at_level` joined it) holds water ESTATE_WATER_M deep while its bank stands at most ESTATE_WET_BANK_MAX_M
    over it. The wet stretch grows from where the water joins - a leat into the highest pound's longest such run
    it reaches, or the level's channel - both ways round the ring, over weirs downhill only, until the bank stands
    higher; there its floor rises out of the water over ESTATE_SHORE_M (the client's carve) and the ring runs on a dry
    ditch. (Review 11-19: `trim`, `settle`) never a spill past a shore, an end pound too short or a shore under the
    gate's bridge; a short dry gap dug through or made the gate's causeway; the feed and overflow on the body; the dry
    stretch split at its crest, each half at its own side's water. True with rec rebuilt (pounds each {t, level,
    dry?}, weirs between wet pounds only, `dig_max`, `cuts` + `causeway`), else False (rec untouched)."""
    from shapely.geometry import LinearRing, Point
    from db import castle_moat as cm
    L, nb, lo, hi = _ring_blocks(P, wet)
    lr, at = LinearRing(wet["line"]), bool(rec.get("at_level"))
    ps = [tuple(p["t"]) + (p["level"],) for p in rec.get("pounds") or []] or [(0.0, L, float(rec["grade"]))]
    inarc = lambda t, a, b: (a <= t < b) if a < b else (t >= a or t < b)  # noqa: E731
    pid = [next((q for q, p in enumerate(ps) if inarc(2.0 * i, p[0], p[1])), 0) for i in range(nb)]
    lv = lambda i: ps[pid[i % nb]][2]  # noqa: E731
    rise = [float(hi[i]) - lv(i) for i in range(nb)]
    low_ok = [float(lo[i]) - cm.RIVER_FREEBOARD_M >= lv(i) - 0.01 for i in range(nb)]    # (levels rounded to 0.01)
    body = [rise[i] <= ESTATE_WET_BANK_MAX_M and low_ok[i] for i in range(nb)]
    te = lambda i: 2.0 * (i % nb)  # noqa: E731
    near = lambda t, u: min(abs(t - u) % L, L - abs(t - u) % L)  # noqa: E731
    c = P.castle or {}
    br = _bridge(_band(wet), tuple(map(float, c["street_end"])), tuple(map(float, c["toward"]))) \
        if c.get("street_end") is not None else None
    gt = lr.project(Point((br["x1"] + br["x2"]) / 2.0, (br["z1"] + br["z2"]) / 2.0)) if br else None

    def grow(seeds):
        run = set(seeds)
        for s in seeds:
            for d in (1, -1):
                i = s
                while (j := (i + d) % nb) not in run and body[j] and ps[pid[j]][2] <= ps[pid[i]][2] + 1e-9:
                    run.add(j)
                    i = j
        return run

    def joins(run):
        return [te(i) for i in run if (i - 1) % nb not in run] + [te(i + 1) for i in run if (i + 1) % nb not in run]

    def trim(run, gate):
        # (review 11-19) each end cut back until the block past it stands ESTATE_SHORE_LIFT_M over its water (a shore,
        # never a spill), its end pound by a weir ESTATE_SHORE_M + 4 m long, and (gate) its join clear of the gate's crossing
        while 0 < len(run) < nb:
            for i, k in ((i, k) for i in sorted(run) for k in (1, -1) if (i + k) % nb not in run):
                arc = [i]
                while len(arc) < len(run) and (q := (arc[-1] - k) % nb) in run and pid[q] == pid[i]:
                    arc.append(q)
                short = len(arc) < len(run) and 2.0 * len(arc) < ESTATE_SHORE_M + 4.0
                if short or float(lo[(i + k) % nb]) < lv(i) + ESTATE_SHORE_LIFT_M - 0.01 or \
                        (gate and gt is not None and near(te(i + (k > 0)), gt) < WEIR_CLEAR_M):
                    run = run - (set(arc) if short else {i})
                    break
            else:
                break
        return run

    def settle(seeds, tf):
        # the stretch grown and trimmed; a dry gap under ESTATE_DRY_MIN_M dug through (its every block's pound in the
        # stretch, its bank at most ESTATE_DIG_THROUGH_M higher), else at the gate a causeway; the feed (ring t `tf`)
        # in the body, ESTATE_SHORE_M off a shore -> (run, how) or (None, None)
        run, how = trim(grow(seeds), False), None
        gap = [j for j in range(nb) if j not in run]
        if run and 0.0 < 2.0 * len(gap) < ESTATE_DRY_MIN_M:
            if all(pid[j] in {pid[i] for i in run} and low_ok[j] and rise[j] <= ESTATE_WET_BANK_MAX_M + ESTATE_DIG_THROUGH_M
                   for j in gap):
                run, how = set(range(nb)), "dug"
            elif gt is not None and min(near(te(j) + 1.0, gt) for j in gap) <= 3.0:
                how = "causeway"
        if how is None:
            run = trim(run, True)
        if not run or int(tf // 2.0) % nb not in run or any(near(tf, j) < ESTATE_SHORE_M for j in joins(run)) or \
                2.0 * len(run) < ESTATE_WET_BODY_M + (2.0 * ESTATE_SHORE_M if len(run) < nb else 0.0):
            return None, None
        return run, how
    feed, run, seed, how = None, None, None, None
    if at:
        tf = lr.project(Point(rec["channel_to_river"]["x1"], rec["channel_to_river"]["z1"]))
        s = int(tf // 2.0) % nb
        (run, how), seed, feed = settle([s], tf) if body[s] else (None, None), 0, True
    elif water[0] != "sea":
        for q in sorted(range(len(ps)), key=lambda k: -ps[k][2]):
            runs, cur = [], []      # (the pound's longest body run, its blocks in ring order from a gap)
            st = next((i for i in range(nb) if not (pid[i] == q and body[i])), None)
            for k in range(nb):
                i = ((st or 0) + 1 + k) % nb
                if pid[i] == q and body[i]:
                    cur.append(i)
                elif cur:
                    runs, cur = runs + [cur], []
            runs += [cur] if cur else []
            if not runs:
                continue
            r0 = max(runs, key=len)
            ins = ESTATE_SHORE_M if len(r0) < nb else 0.0      # (the leat into the body, never on a shore)
            if 2.0 * len(r0) <= 2.0 * ins + 2.0:
                continue
            ab = _band(wet) if len(r0) == nb else _arc_band(wet, (te(r0[0]) + ins) % L, (te(r0[-1] + 1) - ins) % L)
            feed = _leat(P, ab, water, ps[q][2], True)
            if feed is not None:
                run, how = settle(r0, lr.project(Point(feed["line"][-1])))
                if run:
                    seed = q
                    break
    if not run:
        return False
    a = 0 if len(run) == nb else next(i for i in run if (i - 1) % nb not in run)
    arcs, i = [], a       # ([t0, t1, level, dry]) in ring order from the stretch's first block
    while i < a + nb and (i % nb) in run:
        if not arcs or pid[i % nb] != pid[(i - 1) % nb]:
            arcs.append([te(i), te(i + 1), ps[pid[i % nb]][2], False])
        arcs[-1][1] = te(i + 1)
        i += 1
    if len(run) < nb:
        # (review 11-19) the dry stretch split at its crest, each side's floor held no lower than its own water
        la, lb = arcs[-1][2], arcs[0][2]
        cr = max((j for j in range(nb) if j not in run), key=lambda j: float(lo[j]))
        tc = te(cr) + min(1.0, (L - te(cr)) / 2.0)
        arcs += [[te(i), tc, la, True], [tc, te(a), lb, True]] if abs(la - lb) > 1e-9 else [[te(i), te(a), la, True]]
    elif len(arcs) > 1 and pid[a] == pid[(a - 1) % nb]:     # (the first pound runs on over t = 0)
        arcs[0][0] = arcs.pop()[0]
    wa = [p for p in arcs if not p[3]]
    g = next((p for p in wa if gt is not None and inarc(gt, p[0], p[1])), None)
    grade = round(g[2] if g else (ps[pid[a]][2] if at else ps[seed][2]), 2)
    for k in ("pounds", "weirs", "ring_len") + (() if at else ("channel_to_river",)):
        rec.pop(k, None)
    if len(arcs) > 1:
        ws = _weirs(wet, [tuple(p[:3]) for p in arcs])
        rec.update(pounds=[dict({"t": [round(p[0], 2), round(p[1], 2)], "level": p[2]}, **({"dry": True} if p[3] else {}))
                           for p in arcs], ring_len=round(lr.length, 3),
                   weirs=[w for q, w in enumerate(ws) if not (arcs[q][3] or arcs[(q + 1) % len(arcs)][3])])
    rec["grade"] = grade
    if not at:
        k = arcs.index(min(wa, key=lambda p: p[2]))     # (the overflow off the lowest's body, never its shores)
        t0 = arcs[k][0] + (ESTATE_SHORE_M if arcs[k - 1][3] else 0.0)
        t1 = arcs[k][1] - (ESTATE_SHORE_M if arcs[(k + 1) % len(arcs)][3] else 0.0)
        ob = _band(wet) if len(arcs) == 1 else _arc_band(wet, t0 % L, t1 % L) if (t1 - t0) % L > 2.0 else None
        _channel(rec, wet, water, grade, feed, _leat(P, ob, water, arcs[k][2], False) if ob is not None else None)
    if how == "causeway":       # (the user 11-19: the dry gap at the gate the castle's earth causeway, the road on it)
        n = math.hypot(*c["toward"]) or 1.0
        u = (c["toward"][0] / n, c["toward"][1] / n)
        rec["cuts"] = [{"x": round((br["x1"] + br["x2"]) / 2.0, 3), "z": round((br["z1"] + br["z2"]) / 2.0, 3),
                        "ux": round(-u[1], 6), "uz": round(u[0], 6), "vx": round(u[0], 6), "vz": round(u[1], 6),
                        "hw": round(cm.BRIDGE_W / 2.0 + 0.5, 3), "hl": round(float(wet["width"]) / 2.0 + 1.0, 3), "r": 1.0}]
        rec.update(channel=0.0, causeway=True)
    body_rise = max(rise[i] for i in run)
    rec.update(dig_max=ESTATE_DIG_MAX_M + (ESTATE_DIG_THROUGH_M if how == "dug" else 0.0), wet_share=round(len(run) / nb, 3),
               bank_rise_m=round(body_rise, 2), shore_m=2.0 * ESTATE_SHORE_M if len(run) < nb else 0.0,
               partly=len(run) < nb, **({"dug_through": True} if how == "dug" else {}))
    rec["why"] = "%s; %s, its bank up to %.1f m over its water%s" % (
        rec.get("why") or "fed", "partly wet (%d%% of the ring, the rest a dry ditch%s)" % (
            round(100 * len(run) / nb), ", a causeway at the gate" if how == "causeway" else "")
        if len(run) < nb else "wet all round" + (", a short rise dug through" if how == "dug" else ""), body_rise,
        ", in %d pounds" % len(wa) if len(wa) > 1 else "")
    return True


def _at_level(P, rec, wet, low, water, band, fb):
    """(E2 B4) The moat dug to its water's own level (the sea's 0), one level all round, when that stands at least
    `fb` (RIVER_FREEBOARD_M) under the low bank: a channel on the ring's nearest line to it, at that level both ways
    (rebuilt: none of `_full`'s pounds, feed or overflow kept), clear as a leat. -> True, else False (rec untouched)."""
    import numpy as np
    from scipy import ndimage
    lv, hd, r = float(water[2]), water[3], water[4]
    if lv > low - fb or not _leat_clear(P, P._leat_avoid, band, hd, r, lv, lv):
        return False
    for k in ("pounds", "weirs", "ring_len", "channel_to_river"):
        rec.pop(k, None)
    f = np.linspace(0.0, 1.0, max(2, int(math.dist(hd, r)) + 1))
    gmin = ndimage.map_coordinates(P._h_natural, [(hd[1] + (r[1] - hd[1]) * f) / P.c, (hd[0] + (r[0] - hd[0]) * f) / P.c],
                                   order=1, mode="nearest").min()
    feed = {"line": [[round(hd[0], 3), round(hd[1], 3)], [round(r[0], 3), round(r[1], 3)]], "kind": water[0],
            "len_m": round(math.dist(hd, r), 1), "reach_m": 0.0, "ground_min_m": round(float(gmin), 2),
            "levels": [round(lv, 2), round(lv, 2)], "step_m": 0.0}
    rec["grade"] = round(lv, 2)
    _channel(rec, wet, water, rec["grade"], feed, None)
    rec.update(at_level=True, why="fed: the %s %.0f m off at its own level, %.1f m under the low bank" % (
        water[0], water[1], low - lv))
    return True


def _bank_rise(P, rec, wet):
    """The most the bank stands over the moat's water (its pound's, else its grade): the natural ground on the
    centreline and RING_BANK past each lip, every metre round the ring."""
    import numpy as np
    from scipy import ndimage
    from shapely.geometry import LinearRing
    from db import castle_moat as cm
    lr, c = LinearRing(wet["line"]), float(P.c)
    L, off = lr.length, float(wet["width"]) / 2.0 + cm.RING_BANK
    worst = 0.0
    for t in np.arange(0.0, L, 1.0):
        a, b = lr.interpolate(t), lr.interpolate((t + 0.5) % L)
        n = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        nx, nz = -(b.y - a.y) / n, (b.x - a.x) / n
        pts = [(a.x, a.y), (a.x + nx * off, a.y + nz * off), (a.x - nx * off, a.y - nz * off)]
        hi = float(ndimage.map_coordinates(P._h_natural, [[q[1] / c for q in pts], [q[0] / c for q in pts]], order=1,
                                           mode="nearest").max())
        lv = rec["grade"]
        for p in rec.get("pounds") or []:
            t0, t1 = p["t"]
            if (t0 <= t < t1) if t0 < t1 else (t >= t0 or t < t1):
                lv = p["level"]
                break
        worst = max(worst, hi - float(lv))
    return worst


def _channel(rec, wet, water, target, feed, over):
    (wx, wz), (rx, rz) = water[3], water[4]
    lw = round(min(float(wet["width"]), 4.0), 3)
    rec["channel_to_river"] = {"x1": round(rx, 3), "z1": round(rz, 3), "x2": round(wx, 3), "z2": round(wz, 3), "w": lw,
                               "reaches_river": True, "river_m": round(water[2], 2),
                               "step_m": round(abs(water[2] - target), 2), "kind": water[0],
                               "feed": dict(feed, w=lw) if feed else None, "overflow": dict(over, w=lw) if over else None}
    if feed is not None:
        rec["why"] = "fed: a leat %.0f m from the %s, taken off %.0f m along it, a %.1f m sluice step" % (
            feed["len_m"], water[0], feed["reach_m"], feed["step_m"])


def _leat_way(P):
    """(T1b, from hook (b): the town's streets, plots, houses and wall now laid) a street or the wall crossing a leat does
    so over a culvert (recorded on the leg); a plot or a house on the feed sends the moat back to T1's record (an
    overflow on one is dropped: the sluice spills)."""
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    from db import town_plan as tp
    c = P.castle or {}
    rec = c.get("moat_rec")
    ch = (rec or {}).get("channel_to_river") or {}
    things = unary_union([p["poly"] for p in P.plots if not p.get("dead")]
                         + [tp.footprint(b) for b in P.buildings if not b.get("dead")])
    for k in ("feed", "overflow"):
        lg = ch.get(k)
        if not lg:
            continue
        ln = LineString(lg["line"])
        if ln.length > 0.5 and not things.is_empty and ln.buffer(lg["w"] / 2.0).intersection(things).area > 0.5:
            if k == "overflow":
                ch[k] = None
                continue
            keep = {q: rec[q] for q in ("bridges", "cuts") if q in rec}    # (the gate's bridge, added after T1's copy)
            rec.clear()
            rec.update(c.get("moat_today") or {}, **keep)
            P.notes.append("castle moat: the leat would run through plots: as T1 (%s)" % rec.get("why"))
            return
        cul = []
        gw = ((c.get("grounds") or {}).get("ways") or []) if getattr(P, "estate", False) else []   # (E2 B3: its tracks)
        for kind, g in [(w["type"] if "type" in w else w["kind"], LineString(w["pts"])) for w in list(P.ways) + gw if len(w["pts"]) >= 2] + (
                [("wall", P.wall["geom"])] if P.wall else []):
            x = ln.intersection(g) if ln.length > 0.5 else None
            for p in (getattr(x, "geoms", [x]) if x is not None and not x.is_empty else []):
                p = p.representative_point()
                cul.append({"x": round(p.x, 2), "z": round(p.y, 2), "on": kind})
        lg["culverts"] = cul
    if ch and not ch.get("feed") and not ch.get("overflow"):
        rec.pop("channel_to_river", None)       # (nothing joins it to the water now)


def decide(P, placed):
    """The moat as the town lays it: the LayoutMoat record (town metres) and its band, or (None, None). `why` says
    how the water was decided."""
    from db import castle_moat as cm
    from db.castle_spot import REVET_MAX_M
    wet, dry = (placed.get("moat") or {}).get("wet"), (placed.get("moat") or {}).get("ditch")
    est = bool(getattr(P, "estate", False))
    iq = None
    if est:                  # (E2b) a castle on an island the water rings: no moat, or a bend's neck cut
        from db import castle_spot as sp
        iq = sp.island_at(P, P.castle["centre"])
        if iq is not None and iq["kind"] == "natural":
            P.notes.append("castle moat: none (a natural island, r %.0f m: the water all round)" % iq["r_in"])
            return None, None
    if not wet and not dry and iq is None:       # (review: a neck island is cut whatever ring its house has)
        return None, None
    if est and not wet and dry and dry.get("closed"):
        # (E2) an estate seat whose wet ring fits neither inside its reserved line nor round it: the ditch's closed
        # line (DITCH_OUT_M farther out) is the ring its water may fill
        wet = {"source": "reserve", "line": dry["line"], "width": dry["width"], "channel": cm.CHANNEL}
    rg = _ring_ground(P, wet) if wet else None
    fall = (rg["max_m"] - rg["min_m"]) if rg else None
    # (E2b) a neck island: the flowing cut across its neck; else the ring's moat when that is wet; else a dry ditch
    # across the neck (the bend's water the rest) - never a worse moat than the ring's (review)
    nw = float((wet or dry or {}).get("width") or cm.WALLED_WIDTH)
    rec = _neck(P, iq, nw, True) if iq is not None else None
    nowet = None
    if rec is None:
        rec, nowet = _estate_moat(P, wet, rg, fall) if (est and wet) else (None, None)
    if rec is None and iq is not None:
        rec = _neck(P, iq, nw, False)
    if est:
        P._leat_hf = None
    if rec is None and not wet and not dry:
        return None, None
    water = _town_water(P, _band(wet)) if (wet and not est) else None
    if wet and not est and fall <= cm.MOAT_LINE_FALL_M:
        low = min(rg["min_m"], rg["bank_m"])
        rec = {"source": wet["source"], "wet": True, "closed": True, "line": wet["line"], "width": wet["width"],
               "cuts": [], "bridges": [], "channel": wet["channel"], "ring": rg}
        if water is not None and low - REVET_MAX_M <= water[2]:
            # at the water's own level when that sits in the bank's band; a water standing higher (it would flood the
            # ring out) feeds it down a leat with a sluice's step, the moat MOAT_DEPTH under its low bank (castle_moat's
            # river channel: step_m); a water lower than the band cannot feed it (perched, below)
            (wx, wz), (rx, rz) = water[3], water[4]
            same = water[2] <= low - cm.RIVER_FREEBOARD_M
            g = round(water[2] if same else low - cm.MOAT_DEPTH, 2)
            rec.update(grade=g, why=("fed: %s %.0f m off at its level" % (water[0], water[1]) if same else
                                     "fed: %s %.0f m off, %.1f m above the ring: the leat steps down" % (
                                         water[0], water[1], water[2] - g)))
            if math.hypot(wx - rx, wz - rz) > 0.5:     # (the leat, from the ring to the water)
                rec["channel_to_river"] = {"x1": round(rx, 3), "z1": round(rz, 3), "x2": round(wx, 3), "z2": round(wz, 3),
                                           "w": round(min(float(wet["width"]), 4.0), 3), "reaches_river": True,
                                           "river_m": round(water[2], 2), "step_m": round(max(0.0, water[2] - g), 2),
                                           "kind": water[0]}
        else:
            rec.update(grade=round(low - cm.MOAT_DEPTH, 2),
                       why=("perched: %s %.0f m off at %.1f m, the low bank %.1f m" % (water[0], water[1], water[2], low)
                            if water is not None else "perched: no water within %.0f m" % WATER_REACH_M))
        if P.castle is not None:
            P.castle["moat_today"] = json.loads(json.dumps(rec))    # (T1's record: kept should the leat find no way)
        _full(P, rec, wet, low, fall, water)
    if rec is None:
        # (PLAN_ESTATES E2, the user: "never a puddle") an estate's ring no water can feed is dug dry (_estate_moat)
        why = nowet or (("ditch: the ring falls %.1f m" % fall) if wet else "ditch: no wet ring fits")
        if dry:
            rec = {"source": "ditch", "wet": False, "closed": dry["closed"], "line": dry["line"], "width": dry["width"],
                   "cuts": [], "bridges": [], "channel": 0.0, "why": why}
        else:   # (no ditch faces an open side: the wet ring's line, dug dry all round)
            rec = {"source": "ditch", "wet": False, "closed": True, "line": wet["line"], "width": wet["width"],
                   "cuts": [], "bridges": [], "channel": 0.0, "why": why + " (the ring dug dry)"}
        if rg:
            rec["ring"] = rg
    if est and rec.get("closed"):
        _stream_arcs(P, rec)
    band = _band(rec)
    c = P.castle
    if c.get("street_end") is not None and not rec.get("causeway") and rec.get("island") != "neck":     # (E2: a causeway carries the road; a neck cut lies outside the gate stem)
        br = _bridge(band, tuple(map(float, c["street_end"])), tuple(map(float, c["toward"])))
        if br is not None:
            rec["bridges"].append(br)
    return rec, band


def lay_castle(P):
    """Hook (a), from town_plan.place_castle once the castle is placed (its natural ground built, before skeleton()
    and _walls()): an embedded rule-2 seat's house placed in town metres (P.castle["house"]) and its moat decided
    (P.castle["moat"] the band every wall and street reads; P.castle["moat_rec"] the LayoutMoat record, exported as
    features[castle].moat). The castle's keep-out holds the band, so streets and plots keep off it but at the gate.
    No-op for anything else (a fit without a house record: every world fitted before T1)."""
    from shapely.ops import unary_union
    c, cs = P.castle or {}, P.castle_st or {}
    if getattr(P, "estate", False):     # (PLAN_ESTATES E2) an estate has no seat town's record: its castle's own fit
        cs = {"fit": c.get("fit"), "fit_rule": 2}
    house = (cs.get("fit") or {}).get("house") if isinstance(cs.get("fit"), dict) else None
    if not (house and c.get("fit") is not None and embedded(cs.get("fit_rule"), c.get("spot"))):
        return
    placed = place(house, c["centre"], (cs.get("fit") or {}).get("turn_deg"))
    c["house"] = placed
    rec, band = decide(P, placed)
    if rec is None:
        c["moat"] = None
        return
    c["moat"], c["moat_rec"] = band, rec
    c["keepout"] = unary_union([c["keepout"], band])
    P.notes.append("castle moat: %s %s (%s)" % ("wet" if rec["wet"] else "dry", rec["source"], rec["why"]))


# --- (PLAN_CT2 T2, hook (b)) the castle's lots and ways, in town metres --------------------------------------------
# build_castle_grounds_layout's outbuildings (name, w, l, shape), in _site_lots' order: rect lots first, the largest
# first, then the well, then the gardens
LOTS = (("Barracks", 13, 7, "rect"), ("Chapel", 7, 11, "rect"), ("Stables", 11, 6, "rect"), ("Storehouse", 7, 8, "rect"),
        ("Smithy", 8, 6, "rect"), ("Kennels", 5, 5, "rect"), ("Courtyard Well", 3, 3, "well"),
        ("Kitchen Garden", 12, 9, "garden"), ("Kitchen Garden", 9, 7, "garden"))
GARDEN_GENTLE_M = 1.5     # (330615e5) a kitchen garden's ground falls at most this under it,
GARDEN_HEM_M = 6.0        # tall stone this near on 3 of its 4 sides hems it in, and never in a court: no garden there
WAY_STONE_M = 0.8         # a way's 1 m cells keep this off stone, so its line between them never enters it
WAY_TIGHT_M = 0.45        # ... or this, a lane's, where no way to the keep door is left at the first (narrow yards)
WAY_PINCH_M = 0.15        # ... or this (T2c, seat 56: a hall range 1.3 m off its gate towers, the yard its plan walks)
LOT_SPREAD_M = 20.0       # a lot the ward and the green cannot hold may stand this much farther out, on open town ground
# (T2c) a lot whose function the house already holds in a room of these kinds (castle_plan's room kinds) is not laid
# (not the chapel: every house holds one, and a bailey chapel beside the keep's own is the castle's way)
LOT_ROOMS = {"Barracks": ("barracks",), "Smithy": ("smithy",), "Kennels": ("kennels",), "Stables": ("stables",)}
DOOR_DETOUR_M = 15.0      # (T2c, seat 8) a keep door whose way is this much longer (and 1.5x) than another court door's
#                           way from the gate - a walk round the house - gives way to the nearer door


def _polys(g):
    return [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon" and not q.is_empty] if g is not None else []


def _door(lot):
    """A rect lot's (sill, stand): its door face's middle, and DOOR_STAND out (castle_grounds' door, facing `angle`)."""
    from db.castle_grounds import DOOR_STAND
    t = math.radians(float(lot["angle"]))
    u, hl = (math.sin(t), -math.cos(t)), float(lot["l"]) / 2.0
    return ((lot["x"] + u[0] * hl, lot["z"] + u[1] * hl), (lot["x"] + u[0] * (hl + DOOR_STAND), lot["z"] + u[1] * (hl + DOOR_STAND)))


def _router(ok, cost, hz):
    """castle_grounds._site_roads' `route` on a 1 m grid (scipy's dijkstra): 8 neighbours over the open cells, a step's
    cost its length x the cells' cost x (1 + PATH_SLOPE_COST x (grade / cart grade - 1/2)) past half a cart's grade.
    -> route(sources, target): the cells source..target, or None."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    from db.castle_grounds import PATH_CART_GRADE, PATH_SLOPE_COST
    ny, nx = ok.shape
    ix = np.arange(ny * nx).reshape(ny, nx)
    R, C, W = [], [], []
    for (sa, sb), L in (((np.s_[:, :-1], np.s_[:, 1:]), 1.0), ((np.s_[:-1, :], np.s_[1:, :]), 1.0),
                        ((np.s_[:-1, :-1], np.s_[1:, 1:]), 2 ** 0.5), ((np.s_[:-1, 1:], np.s_[1:, :-1]), 2 ** 0.5)):
        m = ok[sa] & ok[sb]
        gr = np.abs(hz[sb] - hz[sa]) / L
        w = L * (cost[sa] + cost[sb]) / 2.0 * (1.0 + PATH_SLOPE_COST * np.clip(gr / PATH_CART_GRADE - 0.5, 0.0, None))
        R.append(ix[sa][m])
        C.append(ix[sb][m])
        W.append(w[m])
    G = coo_matrix((np.concatenate(W), (np.concatenate(R), np.concatenate(C))), shape=(ny * nx, ny * nx)).tocsr()

    def route(sources, tgt):
        src = sorted({int(ix[s]) for s in sources if ok[s]})
        if not src or not ok[tgt]:
            return None
        dist, pred, _s = dijkstra(G, directed=False, indices=src, min_only=True, return_predecessors=True)
        t = int(ix[tgt])
        if not np.isfinite(dist[t]):
            return None
        walk = [t]
        while pred[walk[-1]] >= 0:
            walk.append(int(pred[walk[-1]]))
        return [divmod(v, nx) for v in reversed(walk)]
    return route


def lay_grounds(P):
    """Hook (b), from town_plan._plan_pass after the walls, the fringe and the spare plots, before spurs_and_trim: an
    embedded rule-2 seat's outbuildings and ways in town metres (P.castle["grounds"], exported in features[castle]).
    WAYS on a 1 m grid round the ward and the green, hard-blocked by the stone (the gate passage laid straight through
    its gate), the lots, the moat (but its bridges), the town wall, the water and the town's plots and houses: the
    spine (kings_road) from the gate street's end through the gate passage to the keep door's sill, then a track
    from it to each outbuilding's door. LOTS by _site_lots' rules: in the ward first (backs to its wall, doors to the
    court; else standing free, door to the house), clear of the stone, the house, the spine and the gate's ground,
    each held to its fall (LOT_MAX_FALL_M) and a way to its door; a lot with no room in the ward stands in the castle's
    green INSIDE the town wall, off the town's streets, plots and wall, reached by a short track from a town street.
    A kitchen garden only on gentle, open, non-court ground. No-op for anything T1 did not lay out (old worlds).
    (T2c) A castle APART keeps its lots and ways on its own reserve and green, outside the town's wall; a lot whose
    function the house holds (LOT_ROOMS) is dropped; a walled house's keep door gives way to a nearer court door when
    the ranked one is a walk round the house (DOOR_DETOUR_M). (T8) A curtained house's door is its gate (the plan's
    entrance, _doors): the spine ends there, and the tracks to the bailey's lots go in through the gate's passage."""
    import numpy as np
    import shapely
    from scipy import ndimage
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import nearest_points, unary_union
    from db import town_plan as tp
    from db.castle_grounds import KR_HALF_W, LOT_MAX_FALL_M, LOT_NEAR_GATE, _lot_poly
    c = P.castle or {}
    try:
        _leat_way(P)                # (T1b: the leat's culverts, or back to T1's moat)
    except Exception as exc:        # noqa: BLE001 (the leat never costs the castle its grounds)
        P.notes.append("castle leat check failed: %s: %s" % (type(exc).__name__, exc))
    h = c.get("house")
    if not (h and h.get("door") and c.get("street_end") is not None and c.get("ward") is not None):
        return
    mass = [(m["kind"], Polygon(m["poly"]).buffer(0)) for m in h.get("massing") or [] if len(m["poly"]) >= 3]
    stone = unary_union([g for k, g in mass if k != "gate"])
    gates = unary_union([g for k, g in mass if k == "gate"])
    hp = unary_union([g for k, g in mass if k in ("keep", "range") or (k == "tower" and g.area > 120.0)])
    house = unary_union([Polygon(q.exterior) for q in _polys(hp if not hp.is_empty else stone)])   # (holes filled)
    walled = bool(h.get("curtain")) and any(k == "wall" for k, _g in mass)
    ward_src = c["ward"] if (walled or c["ward"].area > 1.5 * house.area) else house.buffer(24.0, join_style=2)
    moat, rec, tw = c.get("moat"), c.get("moat_rec"), P.wall
    # (the ground the defences hold: inside the town wall, or the castle's own ward. On a seat ON the wall the house and
    # its moat close the line: a lot or a way past them, round the moat's outer bank, would stand in the country)
    held = unary_union([tw["poly"], c["ward"].buffer(1.0)]) if tw else None
    apart = P._ct_stand() == "apart" or getattr(P, "estate", False)    # (PLAN_ESTATES E2: an estate as apart, no wall)
    if apart:
        # (T2c) a castle APART: no town wall round it. Its lots and ways keep to its own ground - its reserve and its
        # green - and out of the town's (inside the town's wall, its plots and streets: `town` below)
        held = unary_union([c["poly"], c["ward"].buffer(1.0)] + ([c["green"]] if c.get("green") is not None else []))
        if getattr(P, "estate", False) and c.get("green") is not None:
            held = unary_union([held, c["green"].buffer(LOT_SPREAD_M)])     # (an estate's open ground: the lots' spread)
        held = held.difference(tw["poly"].buffer(3.0)) if tw else held
    ward_src = ward_src.intersection(held) if held is not None else ward_src
    F, sill, stand = tuple(map(float, c["street_end"])), tuple(h["door"]["sill"]), tuple(h["door"]["stand"])
    gt = h.get("gate")
    spine0 = [F] + ([tuple(gt["outer"]), tuple(gt["inner"])] if gt else [])
    # the town's own things: its streets, plots, houses, wall and water
    things = [p["poly"] for p in P.plots if not p.get("dead")] + [tp.footprint(b) for b in P.buildings if not b.get("dead")]
    wl = [w for w in P.ways if len(w["pts"]) >= 2]
    streets = unary_union([LineString(w["pts"]) for w in wl])
    town = unary_union([LineString(w["pts"]).buffer(tp.ROAD_HW.get(w["type"], 3.0)) for w in wl] + things
                       + ([tw["geom"].buffer(5.0)] if tw else []) + ([P.water_all.buffer(3.5)] if P.water_all is not None else [])
                       + ([c["forecourt"]] if c.get("forecourt") is not None else [])
                       + [LineString(lg["line"]).buffer(lg["w"] / 2.0 + 1.0) for lg in (
                           ((rec or {}).get("channel_to_river") or {}).get(k) for k in ("feed", "overflow")) if lg])
    mw = _mill_works(P)          # (E7b) an estate mill's races and wheel: no lot, no way over them
    if mw is not None:
        town = unary_union([town, mw])
    green, spread = c.get("green"), None
    if green is not None:
        # (lots-spread, the user: "more spread out IF NEEDED, otherwise on flat terrain, they can stay a bit closer")
        # past the green, LOT_SPREAD_M on, on the open ground the town left
        green, spread = (g.difference(ward_src.buffer(3.0)).difference(town) for g in (green, green.buffer(LOT_SPREAD_M)))
        if apart:
            green, spread = green.intersection(held), spread.intersection(held)
        elif tw:
            green, spread = green.intersection(tw["poly"]), spread.intersection(tw["poly"])
    # the grid, 1 m
    # (E2b review: an estate's moat - a flowing cut's legs run 35 m+ past its ring - in the grid, and its band 0.9 m
    # wider (the client's MOAT.lip), so no track runs on a lip that falls on a grid line: 57e9cb7c's 17.9 m on x = 355)
    est_moat = moat.buffer(0.9) if moat is not None and getattr(P, "estate", False) else None
    x0, z0, x1, z1 = unary_union([ward_src, Point(F).buffer(4.0)] + ([spread.buffer(4.0)] if spread is not None else [])
                                 + ([est_moat] if est_moat is not None else [])).bounds
    x0, z0 = math.floor(x0) - 4.0, math.floor(z0) - 4.0
    X, Z = np.meshgrid(np.arange(x0, x1 + 5.0), np.arange(z0, z1 + 5.0))
    ny, nx = X.shape
    cell = lambda q: (min(ny - 1, max(0, int(round(q[1] - z0)))), min(nx - 1, max(0, int(round(q[0] - x0)))))  # noqa: E731
    xy = lambda v: (float(X[v]), float(Z[v]))       # noqa: E731
    mask = lambda g: (shapely.contains_xy(g, X, Z) if g is not None and not g.is_empty  # noqa: E731
                      else np.zeros(X.shape, dtype=bool))
    brg = lambda: unary_union([LineString([(b["x1"], b["z1"]), (b["x2"], b["z2"])]).buffer(b["w"] / 2.0)  # noqa: E731
                               for b in (rec or {}).get("bridges") or []])
    if (not gt and tw and tw["geom"].distance(Point(F)) < 3.0
            and (stand[0] - F[0]) * c["toward"][0] + (stand[1] - F[1]) * c["toward"][1] < 0.0):
        # (T8: not when the door is the castle's own gate at F - a curtain's gate, its stand out in the street)
        # (a town wall the castle shares - CT-6's arc on its would-be line - is passed at the castle's gate F only:
        # square in, on a stem until clear of it, as _site_roads' gate-match stem)
        d = np.asarray(c["toward"], dtype=float)
        s_in = 3.0
        while s_in < 10.0 and tw["geom"].distance(Point(F[0] - d[0] * s_in, F[1] - d[1] * s_in)) < 2.5:
            s_in += 0.5
        spine0.append((F[0] - d[0] * s_in, F[1] - d[1] * s_in))
    s0g = (LineString(spine0) if len(spine0) > 1 else Point(F)).buffer(1.5)
    rest = mask(unary_union(things + ([mw] if mw is not None else []) + ([tw["geom"].buffer(2.0).difference(s0g)] if tw else [])
                            + ([P.water_all] if P.water_all is not None else [])))
    if held is not None:
        rest |= ~mask(held)
    # the gates are openings in the stone, and a gate passage cuts through its range (as _site_roads' open_mask)
    pss = [Polygon(q).buffer(0) for q in h.get("passages") or [] if len(q) >= 3]
    # (PLAN_CT2 D1, ct10 "That road from the right looks like it's going under the keep?") an uncurtained house's gate
    # - its porch - is entered at its outer arch only: stone to every way (ct10's track to the chapel ran 3.4 m through
    # it from the sill); a curtained house's gates stay openings (T8: its door is its gate, the bailey's tracks go in
    # through it - seat 40's has no passage record, and closing it lost the Barracks)
    porch = unary_union([g for k, g in mass if k == "gate" and not h.get("curtain") and not any(g.intersects(q) for q in pss)])
    opening = unary_union([gates.difference(porch)] + pss)
    opened = mask(opening) & ~mask(stone.difference(opening))

    def blocks(mg):     # (the moat but its bridges: recomputed as a bridge is added)
        f = (rest | mask(stone.buffer(mg)) | mask(porch.buffer(mg))) & ~opened
        return f | mask((moat if est_moat is None else est_moat).difference(brg())) if moat is not None else f
    hz = ndimage.map_coordinates(P._h_natural, [Z / P.c, X / P.c], order=1, mode="nearest")
    near = shapely.distance(stone, shapely.points(X, Z)) if not stone.is_empty else np.full(X.shape, 9.0)
    cost = 1.0 + 2.0 * np.clip(1.0 - near / 3.0, 0.0, 1.0)      # (a way keeps off the walls where it can)
    in_stone = mask(stone)
    lots, ends = [], [stand, spine0[-1]]

    def grid(extra=None):
        okm = ~fixed
        if lots or extra is not None:
            okm &= ~mask(unary_union([_lot_poly(b, 0.5) for b in lots + ([extra] if extra is not None else [])]))
        wet = mask(moat.difference(brg()) if moat is not None else None)
        for q in ends:      # (the ends' own ground is open, never the stone or the water itself)
            okm |= (((X - q[0]) ** 2 + (Z - q[1]) ** 2) <= 1.3 ** 2) & ~in_stone & ~wet
        return okm

    def cells_of(pts):
        return {cell((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)) for a, b in zip(pts, pts[1:])
                for f in np.linspace(0.0, 1.0, int(math.dist(a, b) * 2) + 2)}
    # 1. the spine: the gate street's end, the gate passage (straight), routed on to the keep door's stand, its sill
    walk, nb0 = None, len((rec or {}).get("bridges") or [])
    # the keep's door, the next best if no way reaches it; then a lane's margin off the stone (a ward of narrow yards)
    for mg, dr in [(mg, dr) for mg in (WAY_STONE_M, WAY_TIGHT_M, WAY_PINCH_M)
                   for dr in [h["door"]] + list(h.get("door_alts") or [])]:
        fixed = blocks(mg)
        sill, stand = tuple(dr["sill"]), tuple(dr["stand"])
        ends[0] = stand
        walk = _router(grid(), cost, hz)([cell(spine0[-1])], cell(stand))
        if walk is None and moat is not None and rec is not None:
            # (a keep's own moat round its door: the door's bridge, straight out over it, as _site_roads' knee)
            u = (stand[0] - sill[0], stand[1] - sill[1])
            br = _bridge(moat, stand, (u[0] / (math.hypot(*u) or 1.0), u[1] / (math.hypot(*u) or 1.0)), back=math.hypot(*u))
            if br is not None:
                rec["bridges"].append(br)
                fixed = blocks(mg)
                walk = _router(grid(), cost, hz)([cell(spine0[-1])], cell(stand))
                if walk is None:
                    rec["bridges"].pop()
                    fixed = blocks(mg)
        if walk is not None:
            break
    if walk is not None and walled and len((rec or {}).get("bridges") or []) == nb0:
        # (T2c, seat 8) a walled house whose keep door is a walk round the house from the gate, when another court
        # door stands near it: that door (the way the player walks in by), the ranked one only when no other is near
        span = lambda w: sum(math.dist(xy(a), xy(b)) for a, b in zip(w, w[1:]))     # noqa: E731
        best = (span(walk), walk, sill, stand)
        for dr in [h["door"]] + list(h.get("door_alts") or []):
            s2, t2 = tuple(dr["sill"]), tuple(dr["stand"])
            if t2 == stand:
                continue
            ends[0] = t2
            w2 = _router(grid(), cost, hz)([cell(spine0[-1])], cell(t2))
            if (w2 is not None and span(walk) - span(w2) > DOOR_DETOUR_M and span(walk) > 1.5 * span(w2)
                    and span(w2) < best[0]):
                best = (span(w2), w2, s2, t2)
        _l, walk, sill, stand = best
        ends[0] = stand
    ways, dropped, out = [], [], []

    def way(kind, head, walk, tail):
        """the walk string-pulled (_site_roads' pull): from each corner straight on to the farthest point it sees over
        the open cells of the grid it was routed on, so a way never stairs along a wall; its head and tail kept"""
        okm, mid = grid(), [head[-1]] + [xy(v) for v in walk[1:-1]] + [tail[0]]
        sees = lambda a, b: all(okm[cell(q)] for q in (  # noqa: E731
            (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f) for f in np.linspace(0.0, 1.0, int(math.dist(a, b) * 3) + 2)))
        pts, i = [mid[0]], 0
        while i < len(mid) - 1:
            j = len(mid) - 1
            while j > i + 1 and not sees(mid[i], mid[j]):
                j -= 1
            pts.append(mid[j])
            i = j
        ways.append({"kind": kind, "pts": [[round(x, 2), round(z, 2)] for x, z in head[:-1] + pts + tail[1:]]})
    if walk is None:
        P.notes.append("castle grounds: no way from the gate to the keep door")
        c["grounds"] = {"lots": [], "ways": [], "lots_dropped": [{"name": "(all)", "why": "the keep door unreached"}]}
        return
    way("kings_road", spine0, walk, [stand, sill])
    cts = [Polygon(q).buffer(0) for q in h.get("courts") or [] if len(q) >= 3]
    if h.get("passages") and cts:
        # (T8) the spine ends at a curtain's gate now: the bailey's tracks go in through its passage, at the margin
        # the gate allows (seat 56: a hall range 1.3 m off its gate towers, WAY_PINCH_M), as the spine went in before
        # (the widest margin that reaches the most of the courts: a sliver by the gate is not the bailey)
        inner, got = mask(unary_union(cts).buffer(-1.0)), []
        for mg2 in [m for m in (WAY_STONE_M, WAY_TIGHT_M, WAY_PINCH_M) if m <= mg]:
            fixed = blocks(mg2)
            lab = ndimage.label(grid(), structure=np.ones((3, 3), dtype=int))[0]
            got.append((int((lab[inner] == lab[cell(stand)]).sum()) if lab[cell(stand)] else 0, mg2))
        best = max(n_ for n_, _m in got)
        fixed = blocks(next(m for n_, m in got if n_ >= 0.9 * best) if best > 0 else mg)
    tree = cells_of([tuple(q) for q in ways[0]["pts"]])
    spine = LineString(ways[0]["pts"])
    # 2. the lots
    blocked = unary_union([stone.buffer(1.5), gates.buffer(1.5), house.buffer(1.5), spine.buffer(KR_HALF_W + 1.0),
                           Point(F).buffer(6.0), Point(spine0[-1]).buffer(6.0)] + ([moat.buffer(1.5)] if moat is not None else []))
    hardp = unary_union([stone.buffer(0.8), house.buffer(0.8)] + ([moat] if moat is not None else []))
    inside = ward_src.difference(blocked).difference(town)      # (an unwalled house's ward may reach the town's streets)
    greenf = green.difference(blocked) if green is not None else None
    spreadf = spread.difference(blocked) if spread is not None else None
    courts = unary_union([Polygon(q).buffer(0) for q in h.get("courts") or [] if len(q) >= 3])
    Wp = max(_polys(ward_src), key=lambda q: q.area, default=None)
    W = Wp.exterior if Wp is not None else None
    steps = [W.interpolate(2.0 * i) for i in range(int(W.length // 2.0) + 1)] if W is not None else []
    gq = spine0[-1]

    PTS = shapely.points(X, Z)

    def fall(poly):
        g = list(PTS[mask(poly)]) or [poly.centroid]
        v = ndimage.map_coordinates(P._h_natural, [[q.y / P.c for q in g], [q.x / P.c for q in g]], order=1, mode="nearest")
        return float(np.ptp(v))

    def hemmed(lot):
        t = math.radians(float(lot["angle"]))
        u, v = (math.sin(t), -math.cos(t)), (math.cos(t), math.sin(t))
        hits = 0
        for a, half in ((u, float(lot["l"]) / 2.0), ((-u[0], -u[1]), float(lot["l"]) / 2.0),
                        (v, float(lot["w"]) / 2.0), ((-v[0], -v[1]), float(lot["w"]) / 2.0)):
            p0 = (lot["x"] + a[0] * half, lot["z"] + a[1] * half)
            hits += LineString([p0, (p0[0] + a[0] * GARDEN_HEM_M, p0[1] + a[1] * GARDEN_HEM_M)]).intersects(stone)
        return hits >= 3

    street_cells = mask(streets.buffer(1.0)) if not streets.is_empty else np.zeros(X.shape, dtype=bool)
    tree_m = np.zeros(X.shape, dtype=bool)
    for v in tree:
        tree_m[v] = True

    def reaches(lot):
        src = tree_m | street_cells
        okm = grid(lot) | src
        lab = ndimage.label(okm, structure=np.ones((3, 3), dtype=int))[0]
        home = set(np.unique(lab[src]).tolist()) - {0}
        need = [cell(q) for q in ends] + ([cell(_door(lot)[1])] if lot["shape"] == "rect" else [])
        return all(int(lab[q]) in home for q in need)
    placed, held_rooms = [], set(h.get("rooms") or ())
    for name, w, l, shape in LOTS:
        dup = sorted(held_rooms & set(LOT_ROOMS.get(name, ())))
        if dup:     # (T2c) the house holds it already: no second smithy, kennels or barracks in the yard
            dropped.append({"name": name, "why": "the house holds its own %s" % dup[0].replace("_", " ")})
            continue
        b = {"name": name, "district": "Castle", "w": w, "l": l, "shape": shape, "structure_id": ""}
        got, why = None, "no room in the ward or the green"
        for where, area in (("ward", inside), ("green", greenf), ("spread", spreadf)):
            if area is None or area.is_empty:
                continue
            free = area.difference(unary_union(placed)) if placed else area
            shapely.prepare(free)
            spots = []
            if where == "ward":
                offs = (6.0, 10.0, 14.0) if shape == "well" else (1.0, 2.5, 4.0, 6.0, 8.5, 11.0, 14.0)
                for p in steps:     # backs to the wall, doors to the court
                    a_, b_ = W.interpolate(max(0.0, W.project(p) - 1.0)), W.interpolate(min(W.length, W.project(p) + 1.0))
                    n = (-(b_.y - a_.y), b_.x - a_.x)
                    ln_ = math.hypot(*n) or 1.0
                    n = (n[0] / ln_, n[1] / ln_)
                    if not Wp.contains(Point(p.x + n[0], p.y + n[1])):
                        n = (-n[0], -n[1])
                    spots += [(0, (p.x + n[0] * (o + l / 2.0), p.y + n[1] * (o + l / 2.0)), n) for o in offs]
            to = house if (where == "ward" or streets.is_empty) else streets
            fx0, fz0, fx1, fz1 = free.bounds
            for qx in np.arange(fx0, fx1 + 0.01, 2.5):     # standing free: its door to the house (the green's: its street)
                for qz in np.arange(fz0, fz1 + 0.01, 2.5):
                    if not shapely.contains_xy(free, qx, qz):
                        continue        # (E2 review: a lot round a centre off `free` is never inside it - skipped below)
                    tq = nearest_points(to, Point(qx, qz))[0]
                    dd = math.hypot(tq.x - qx, tq.y - qz) or 1.0
                    spots.append((1, (float(qx), float(qz)), ((tq.x - qx) / dd, (tq.y - qz) / dd)))
            cands = []
            for k_, q, n in spots:
                lot = dict(b, x=round(q[0], 3), z=round(q[1], 3), angle=round(math.degrees(math.atan2(n[0], -n[1])) % 360.0, 2))
                dn = math.dist(q, gq if where == "ward" else F)
                cands.append((k_ if where == "ward" else 0, dn if (name in LOT_NEAR_GATE or where != "ward") else -dn,
                              lot["x"], lot["z"], lot))
            pu = unary_union(placed) if placed else None
            for *_k, lot in sorted(cands, key=lambda e: e[:4]):
                fp = _lot_poly(lot)
                if not free.contains(fp):
                    continue
                if shape == "rect":
                    sp = Point(_door(lot)[1])
                    if hardp.contains(sp) or (pu is not None and pu.contains(sp)):
                        continue
                if fall(fp) > (GARDEN_GENTLE_M if shape == "garden" else LOT_MAX_FALL_M):
                    why = "its ground falls too much"
                    continue
                if shape == "garden" and (fp.intersection(courts).area > 1.0 or hemmed(lot)):
                    why = "no open ground off the courts"
                    continue
                if reaches(lot):
                    got = dict(lot, where=where)
                    break
                why = "no way to its door"
            if got is not None:
                break
        if got is None:
            dropped.append({"name": name, "why": why})
            continue
        lots.append(got)
        placed += [_lot_poly(got, 1.2)] + ([Point(_door(got)[1]).buffer(2.0)] if shape == "rect" else [])
        if shape == "rect":
            ends.append(_door(got)[1])
    # 3. the tracks: each door from the spine (a lot in the green: from a town street), the ward's nearest the gate first
    route = _router(grid(), cost, hz)
    src_street = list(zip(*np.nonzero(street_cells)))
    for b in sorted([b for b in lots if b["shape"] == "rect"], key=lambda b: (b["where"] != "ward", math.dist(_door(b)[1], gq))):
        s_, st_ = _door(b)
        walk = (route(list(tree), cell(st_)) if b["where"] == "ward" else None) or route(src_street, cell(st_))
        if walk is None:
            continue
        way("track", [xy(walk[0])], walk, [st_, s_])
        if b["where"] == "ward":
            tree |= set(walk)
    for b in lots:
        out.append({"name": b["name"], "shape": b["shape"], "where": b["where"], "x": b["x"], "z": b["z"], "w": b["w"],
                    "l": b["l"], "angle": b["angle"],
                    "footprint": [[round(x, 2), round(z, 2)] for x, z in _lot_poly(b).exterior.coords[:-1]],
                    "door": [round(v, 2) for v in _door(b)[0]] if b["shape"] == "rect" else None})
    c["grounds"] = {"lots": out, "ways": ways, "lots_dropped": dropped,
                    "keep_door": {"sill": [round(v, 2) for v in sill], "stand": [round(v, 2) for v in stand]}}
    P.notes.append("castle grounds: %d lots (%d past the ward), %d ways%s" % (
        len(out), sum(1 for b in out if b["where"] != "ward"), len(ways),
        "; dropped " + ", ".join("%s (%s)" % (d["name"], d["why"]) for d in dropped) if dropped else ""))


# --- (PLAN_CT2 T3) the castle's floor on the town's ground --------------------------------------------------------
FLOOR_FEATHER_M = 6.0     # the floor runs back into the town's own ground over this past the castle's green and lots
GATE_KEEP_RUN_M = 8.0     # (T2c) a gate's level pad keeps this far off the house it leads to (the way's climb between)
# (T3b; seats 2, 10, 11, 41, 42, 49, 60, 61: a keep's bench 1.5-2.5 m over the gate on a short way, 0.46 over 3 m)
GATE_LANDING_M = 3.0      # a gate with no gatehouse holds the gate level only this far in from its face
WAY_PLAN_GRADE = 0.12     # the benches are set so a way between them climbs at most this (PATH_GRADE less its curves)
STEP_RISE_M = 0.18        # a keep door's flight of steps: one step's rise,
STEP_RISE_MAX_M = 1.2     # the flight's (between the door's sill and its stand: DOOR_STAND, ~0.3 m a tread)
KEEP_SHIFT_MAX_M = 1.0    # what the flight cannot take: the keep's bench moved this much at most toward the gate level
LOT_SHIFT_MAX_M = 2.0     # a lot's bench moved this much at most toward the level its track leaves the way at


def _benches(h, gr, F, d, gz):
    """castle_site._footprints' benches from the town's own records (town metres): the house core one bench with the
    keep door's stand, each curtain gatehouse (its gate blocks and their drums) one, the gatehouse at the town's gate
    F at the gate level gz (else the gate passage itself), each other curtain tower its own, every rect lot its own
    with its door's stand, a well its own (gardens unbenched). -> (footprints, the curtain runs, doors [(index into
    footprints, name, sill)])."""
    from shapely.geometry import LineString, MultiPoint, Point, Polygon
    from shapely.ops import unary_union
    from db import town_plan as tp
    from db.castle_grounds import DOOR_STAND
    mass = [(m["kind"], Polygon(m["poly"]).buffer(0)) for m in h.get("massing") or [] if len(m["poly"]) >= 3]
    walls = unary_union([g for k, g in mass if k == "wall"])
    ru = walls.buffer(0.5) if not walls.is_empty else None
    house, gates, towers, loose = [], [], [], []
    for k, g in mass:
        if k == "wall" or g.is_empty:
            continue
        on = ru is not None and g.intersects(ru)
        (gates if k == "gate" and on else towers if k == "tower" and on and g.area <= 120.0
         else loose if k == "gate" else house).append(g)
    hs = unary_union(house).buffer(0.5) if house else None
    cur = [g for g in loose if (n_ := sum(t.intersects(g.buffer(1.0)) for t in towers)) >= 2
           or (n_ == 1 and (hs is None or not g.intersects(hs)))]
    while True:     # (a diagonal gate's boxes, touching the curtain's gate)
        more = [g for g in loose if not any(g is q for q in cur) and any(q.intersects(g.buffer(0.5)) for q in cur)]
        if not more:
            break
        cur += more
    house += [g for g in loose if not any(g is q for q in cur)]
    gates += cur
    fps = [{"key": "Keep", "foot": unary_union(house) if house else Point(h["door"]["sill"]).buffer(2.0)}]
    groups = []
    for i, g in enumerate(gates):
        hit = [q for q in groups if any(gates[j].intersects(g.buffer(0.5)) for j in q)]
        groups = [q for q in groups if not any(q is e for e in hit)] + [sum(hit, []) + [i]]
    for q in sorted(groups, key=min):
        q = [gates[j] for j in q]
        drums = [t for t in towers if any(t.intersects(g.buffer(1.0)) for g in q)]
        towers = [t for t in towers if not any(t is e for e in drums)]
        gu = unary_union(q + drums)
        fps.append({"key": "Gatehouse %d" % len(fps), "foot": gu, "feather": [gu]})
    gh = [fp for fp in fps[1:] if fp["foot"].distance(Point(F)) < 12.0]
    if gh:      # (G1: the gatehouse at the town's gate stands at the gate level, where the town's street meets it)
        min(gh, key=lambda fp: fp["foot"].distance(Point(F)))["z"] = gz
    else:
        # (T3b) no gatehouse: the gate level is the street's LANDING only, GATE_LANDING_M in from the face (seat 42: a
        # 10 m flat at the gate level left the way 12 m to climb 3 m to the keep)
        pas = MultiPoint([tuple(p) for p in tp.gate_passage_points(F, d)
                          if (p[0] - F[0]) * d[0] + (p[1] - F[1]) * d[1] >= -GATE_LANDING_M]).convex_hull.buffer(0.5)
        # (T2c) a keep with no gatehouse close by its gate (an apart tower on its hill: 41, 49): the gate level holds
        # only GATE_KEEP_RUN_M short of the house, so the way climbs to the keep's bench over a run, not a 2 m step
        cut = pas.difference(fps[0]["foot"].buffer(GATE_KEEP_RUN_M))
        pas = max(_polys(cut), key=lambda q: q.area) if _polys(cut) and cut.area > 4.0 else pas
        fps.append({"key": "Gate", "foot": pas, "feather": [pas], "z": gz})
    fps += [{"key": "Tower %d" % i, "foot": t} for i, t in enumerate(towers)]
    # the keep's door: its stand held at its own bench's level (a gatehouse's or the gate's, where the door is theirs)
    s, st = tuple(gr["keep_door"]["sill"]), tuple(gr["keep_door"]["stand"])
    sg = LineString([s, st]).buffer(1.2)
    k = min(range(len(fps)), key=lambda i: (not (fps[i]["key"].startswith("Gate")
                                                 and fps[i]["foot"].distance(Point(s)) < 3.0), i))
    fps[k] = dict(fps[k], lock=unary_union([fps[k]["foot"], sg]), feather=list(fps[k].get("feather") or []) + [sg])
    doors = [(k, "Keep", s)]
    for b in gr.get("lots") or []:
        foot = Polygon(b["footprint"])
        if b["shape"] == "rect" and b.get("door"):
            t = math.radians(float(b["angle"]))
            u, s = (math.sin(t), -math.cos(t)), tuple(b["door"])
            sg = LineString([s, (s[0] + u[0] * DOOR_STAND, s[1] + u[1] * DOOR_STAND)]).buffer(1.0)
            doors.append((len(fps), b["name"], s))
            fps.append({"key": b["name"], "foot": foot, "lock": unary_union([foot, sg]), "feather": [sg]})
        elif b["shape"] != "garden":
            fps.append({"key": b["name"], "foot": foot})
    gp = next((fp for fp in fps if fp["key"] == "Gate"), None)
    lots = unary_union([fp.get("lock") or fp["foot"] for fp in fps if fp["key"] in {b["name"] for b in gr.get("lots") or []}])
    if gp is not None and not lots.is_empty and not gp["foot"].difference(lots.buffer(1.0)).is_empty:
        # (the gate passage is open ground: a lot T2 stood by the gate (LOT_NEAR_GATE) keeps its own pad)
        gp["foot"] = gp["foot"].difference(lots.buffer(1.0))
        gp["feather"] = [gp["foot"]]
    return fps, (walls if not walls.is_empty else None), doors


def lay_floor(P):
    """(PLAN_CT2 T3; PLAN_CT D6; ct62: "sudden drop by the door") An embedded seat's floor on the TOWN's 1 m ground, by
    castle_site's own rules on a square window of it in town metres: the ward floored (`ward_floor`: 1:8 at most, cut
    or filled REVET_MAX_M at most, revetments where an unwalled ward's edge stands filled), the house, gatehouses,
    towers and every lot benched level with their doors' stands (`bench`: no step at a sill), the ways graded as
    built roads meeting the stands (`_grade_paths`). The change runs back to the town's ground over FLOOR_FEATHER_M
    past the castle's green and lots; the moat band (as T1 cut it), the river, streams and sea, and the town's own
    streets, plots and houses past the green's feather keep their ground. P.castle["floor_patch"] the window
    heightfield() lays in. -> the castle feature's {revetments, floor} (town metres), or {} (nothing T2 laid)."""
    import numpy as np
    import shapely
    from scipy import ndimage
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from db import castle_site as cs
    from db import town_plan as tp
    from db.castle_spot import REVET_MAX_M
    c = P.castle or {}
    if "floor_out" in c:
        return c["floor_out"]
    c["floor_out"] = {}
    h, gr = c.get("house"), c.get("grounds")
    if not (h and gr and gr.get("keep_door") and c.get("ward") is not None and c.get("street_end") is not None):
        return c["floor_out"]
    try:
        F, d = tuple(map(float, c["street_end"])), tuple(map(float, c["toward"]))
        fps, walls, doors = _benches(h, gr, F, d, float(c["gate_z"]))
        mass = [Polygon(m["poly"]).buffer(0) for m in h.get("massing") or [] if m["kind"] in ("keep", "range") and len(m["poly"]) >= 3]
        core = unary_union([Polygon(q.exterior) for q in _polys(unary_union(mass))])
        walled = walls is not None and bool(h.get("curtain"))
        ward = c["ward"] if (walled or core.is_empty or c["ward"].area > 1.5 * core.area) else core.buffer(24.0, join_style=2)
        ward = max(_polys(ward), key=lambda q: q.area)
        if ward.buffer(-0.5).geom_type != "Polygon":
            # (T2c, seat 60) a ward pinched to a neck under a metre wide: its main body (ward_floor reads one ring in)
            ward = max(_polys(ward.buffer(-0.5).buffer(0.5)) or [ward], key=lambda q: q.area)
        if getattr(P, "estate", False) and ward.buffer(-0.5).geom_type != "Polygon" and _polys(ward.buffer(-0.5)):
            # (PLAN_ESTATES E2: 4 of 197 estates; estates only) the reopened body still erodes into parts (a sliver at
            # its neck): its largest eroded part, reopened (where ward_floor would raise and the castle lose its floor)
            ward = max(_polys(ward.buffer(-0.5)), key=lambda q: q.area).buffer(0.5)
        lots = unary_union([fp.get("lock") or fp["foot"] for fp in fps[1:]])
        reach = unary_union([ward, c.get("green") or ward, lots.buffer(cs.BENCH_APRON_M + 1.0)])
        ways = [w for w in gr.get("ways") or [] if len(w["pts"]) >= 2]
        S = P.size
        x0, z0, x1, z1 = unary_union([reach.buffer(FLOOR_FEATHER_M + 4.0)] + [LineString(w["pts"]).buffer(8.0) for w in ways]).bounds
        n = min(S, int(math.ceil(max(x1 - x0, z1 - z0))) + 2)
        j0, i0 = (min(max(0, int(math.floor(v))), S - n) for v in (x0, z0))
        T = lambda g: affinity.translate(g, -j0, -i0)       # noqa: E731
        base = P._hf_ground()[i0:i0 + n, j0:j0 + n].astype(np.float64)
        X, Z = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float))
        mask = lambda g: (shapely.contains_xy(T(g), X, Z) if g is not None and not g.is_empty  # noqa: E731
                          else np.zeros(X.shape, dtype=bool))
        hf0, frec = cs.ward_floor(base, T(ward), open_edge=not walled)
        nat = mask(walls) if walls is not None else None
        at = lambda H, q: float(ndimage.map_coordinates(H, [[q[1] - i0], [q[0] - j0]], order=1, mode="nearest")[0])  # noqa: E731
        gz, steps = float(c["gate_z"]), []
        # (T3b) the keep's bench set so its way from the gate can climb to it at WAY_PLAN_GRADE: what the way's run
        # cannot take, a flight of steps down from the keep's door to its stand (STEP_RISE_MAX_M: a keep's door up a
        # short flight is the castle's way), and past that the keep's bench itself moved toward the gate level
        if doors[0][0] == 0 and ways and ways[0]["kind"] == "kings_road":
            gate_ft = unary_union([fp["foot"] for fp in fps if fp["key"].startswith("Gate") and fp.get("z") is not None])
            run = LineString(ways[0]["pts"][:-1]).difference(gate_ft).length if not gate_ft.is_empty else 0.0
            m_ = cs._cells(T(fps[0]["foot"]), n)
            zk = float(np.median(hf0[m_]))
            rise = zk - gz
            spare = abs(rise) - WAY_PLAN_GRADE * max(0.0, run - 2.0 * cs.PATH_PIN_M)
            if spare > 0.05:
                r_ = round(STEP_RISE_M * min(math.ceil(spare / STEP_RISE_M), int(STEP_RISE_MAX_M / STEP_RISE_M)), 2) if rise > 0 else 0.0
                fps[0]["z"] = float(np.clip(zk - math.copysign(min(max(0.0, spare - r_), KEEP_SHIFT_MAX_M), rise),
                                            base[m_].max() - REVET_MAX_M, base[m_].min() + REVET_MAX_M))
                if r_ > 0.0:
                    s, st = tuple(gr["keep_door"]["sill"]), tuple(gr["keep_door"]["stand"])
                    fps[0] = dict(fps[0], lock=unary_union([fps[0]["foot"], LineString([s, st]).interpolate(0.3).buffer(0.6)]),
                                  feather=[])
                    fps.append({"key": "Keep steps", "foot": Point(st).buffer(1.2), "z": fps[0]["z"] - r_,
                                "feather": [Point(st).buffer(1.2)]})
                    steps.append({"door": "Keep", "top": [round(v, 2) for v in s], "foot": [round(v, 2) for v in st],
                                  "top_m": round(fps[0]["z"], 2), "foot_m": round(fps[0]["z"] - r_, 2), "rise_m": r_,
                                  "n": int(round(r_ / STEP_RISE_M)), "w": 2.4})
                    for w in ways[1:]:      # (a track T2 led off the door's sill leaves from the flight's foot)
                        if (LineString([s, st]).distance(Point(w["pts"][0])) < 1.0
                                and not LineString([st, w["pts"][1]]).intersects(fps[0]["foot"])):
                            w["pts"][0] = [round(v, 2) for v in st]
        roads = [{"x1": a[0] - j0, "z1": a[1] - i0, "x2": b[0] - j0, "z2": b[1] - i0, "type": w["kind"]}
                 for w in ways for a, b in zip(w["pts"], w["pts"][1:])]

        # (T3b, seat 49: a 0.8 m hump by the gate) the town's gate street and its ramp out of the gate are the town's:
        # the floor never feathers over them, it runs back to them over FLOOR_FEATHER_M (a bench keeps its own level),
        # and a castle way that runs on them is met at their levels
        L_ = max(6.0, float(c.get("ramp_m") or 0.0))
        ramp = [LineString([F, (F[0] + d[0] * L_, F[1] + d[1] * L_)]).buffer(tp.CASTLE_RAMP_HW)]
        if c.get("street") is not None:
            ramp.append(c["street"].buffer(tp.ROAD_HW["street"]))
        gm = mask(unary_union(ramp)) & ((X + j0 - F[0]) * d[0] + (Z + i0 - F[1]) * d[1] >= 0.0)
        fac = tp._smooth01(0.0, FLOOR_FEATHER_M, ndimage.distance_transform_edt(~gm)) if gm.any() else np.ones(X.shape)

        def floor():
            lfp = [dict(fp, foot=T(fp["foot"]), lock=T(fp["lock"]) if fp.get("lock") is not None else None,
                        feather=[T(g) for g in fp.get("feather") or []]) for fp in fps]
            hb, rows = cs.bench(hf0, lfp, natural=nat)
            held = np.zeros(hb.shape, dtype=bool) if nat is None else nat.copy()
            meet = np.zeros(hb.shape, dtype=bool)
            for k, fp in enumerate(lfp):
                held |= cs._cells(fp.get("lock") or fp["foot"], n)
                for g in (fp.get("feather") or []) + ([fp.get("lock") or fp["foot"]] if k == 0 == doors[0][0] and not steps else []):
                    meet |= cs._cells(g, n)
            fh = np.where(held, 1.0, fac)
            hb = base + (hb - base) * fh
            meet |= gm & ~held
            # (T3b) a way is met at the levels it SERVES (a door's stand, a gate's passage; the house whose door is at its
            # level), never pinned to a bench it only runs beside (seat 49: the spine along the flank of a keep up its
            # flight held to the keep's floor, 0.3 over 3 m); every bench and the curtain's runs keep their own ground
            hf = cs.ease_paths(hb, roads, meet, across=True).astype(np.float64)
            hf[held] = hb[held]
            # (seat 49: a door's apron over the ward's filled edge, 3.7 m) never cut or filled past REVET_MAX_M
            hf = np.where(held, hf, np.clip(hf, base - REVET_MAX_M, base + REVET_MAX_M))
            return hf, rows, held
        hf, rows, held = floor()
        # (T3b) a lot whose track (from the way, or a town street) is too short for the levels it joins: its bench moved
        # toward the level its track leaves at, and the floor laid again (seats 10, 11, 60: 1.3 m over a 4-5 m track)
        moved = False
        for w in ways[1:]:
            k = next((k for k, nm, s in doors[1:] if math.dist(s, w["pts"][-1]) < 0.05), None)
            if k is None:
                continue
            zh, zl = at(hf, w["pts"][0]), rows[k]["z_m"]
            run = LineString(w["pts"][:-1]).length
            spare = abs(zl - zh) - WAY_PLAN_GRADE * max(0.0, run - 2.0 * cs.PATH_PIN_M)
            if spare > 0.05:     # (never cut or filled past REVET_MAX_M under it, off the town's own ground)
                g_ = base[cs._cells(T(fps[k]["foot"]), n)]
                z_ = zl - math.copysign(min(spare, LOT_SHIFT_MAX_M), zl - zh)
                fps[k]["z"], moved = float(np.clip(z_, g_.max() - REVET_MAX_M, g_.min() + REVET_MAX_M)), True
        if moved:
            hf, rows, held = floor()
        # back to the town's ground past the castle's reach; the moat, the water and the town's own things kept
        wgt = 1.0 - tp._smooth01(0.0, FLOOR_FEATHER_M, ndimage.distance_transform_edt(~mask(reach)))
        town = unary_union([LineString(w["pts"]).buffer(tp.ROAD_HW.get(w["type"], 3.0)) for w in P.ways if len(w["pts"]) >= 2]
                           + [p["poly"] for p in P.plots if not p.get("dead")]
                           + [tp.footprint(b) for b in P.buildings if not b.get("dead")])
        keep_m = mask(town.difference((c.get("green") or ward).buffer(FLOOR_FEATHER_M)))
        for g, b in ((c.get("moat"), 0.0), (P.river_poly, 0.5), (P.streams, 0.5), (P.sea, 0.5)):
            if g is not None and not g.is_empty:     # (the moat's own band: a door's stand may reach its lip)
                keep_m |= mask(g.buffer(b) if b else g)
        wgt[keep_m] = 0.0
        out = base + (hf - base) * wgt
        c["floor_patch"] = ((i0, j0), out.astype(np.float32))
        zs = [r["z_m"] for r in rows]
        revs = [dict(r, line=[[round(x + j0, 2), round(z + i0, 2)] for x, z in r["line"]]) for r in frec.pop("revetments")]
        c["floor_out"] = {"revetments": revs, "floor": {
            "ward": frec, "benches": rows,
            "doors": [{"name": nm, "sill": [round(v, 2) for v in s], "z_m": zs[k]} for k, nm, s in doors]} | ({"steps": steps} if steps else {})}
        P.notes.append("castle floor: ward cut %.1f fill %.1f m, %d benches, %d revetments" % (
            frec["cut_m"], frec["fill_m"], len(rows), len(revs)))
    except Exception as exc:      # (the floor never costs the town its plan: the castle stands on its natural ground)
        c.pop("floor_patch", None)
        c["floor_out"] = {}
        P.notes.append("castle floor failed: %s: %s" % (type(exc).__name__, exc))
    return c["floor_out"]
