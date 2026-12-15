"""
town_arrival.py - where a party stands when it rides into a town (Inn & Arrival
epic W5, the Living Towns promise that was never built).

Bug inbox 2026-11-12: the lord rode into Deepford Town and "stood in the middle
of nowhere". Nothing placed him: tick_engine._player_arrival cleared his pose,
and both the settlement tier and world_api._lord_spot fell back to the castle
moat's idea of a gate, (size/2, size*0.22) - 680 m from the stables and 900 m
from the road in.

A v2 layout (db/town_plan, `version: 2`, town-layout B2) DOES record where each
real road enters (`entries`: rim point, bearing, the places it leads to): the
party comes in on the entry whose road leads to where it set out from, and
stands ON that road (`_arrival_v2`). Everything below is the v1 rule, unchanged.

A v1 town layout (generate_on_demand / poi_generator) is {size, buildings, roads};
it has NO walls and NO gate record, so the gate is computed, never stored (the
answer depends on which way the party came, and a scan of the road list is
cheap):

    the OUTERMOST END OF THE ROAD THE PARTY CAME BY - among road endpoints in a
    cone about the approach bearing (the vector from the town toward the place
    the party set out from), the king's road first, then an arterial, then a
    street, then a track; the farthest from the town's middle - stepped a few
    metres inward. A town with no road on that side gets the point where the
    bearing meets the edge of its map.

Layout frame: x east, z south (the same as the overworld's x, y), so the
approach vector is (from.x - to.x, from.y - to.y).

Pure functions over the layout dict; nothing here reads or writes the world
except approach_from_nodes (two LocationNode reads).
"""
import math

# Roads in the order a rider would take them to be "the road in".
ROAD_ORDER = ("kings_road", "arterial", "street", "track")
# Half the width of the cone about the approach bearing.
CONE_COS = math.cos(math.radians(60.0))
# A road end nearer the middle than this share of the half-map is a lane inside
# the town, not the way in.
MIN_RADIUS_SHARE = 0.30
# A better road wins over a track only when it reaches this share of the
# farthest end in the cone (an arterial that dies in the market is no gate).
ROAD_REACH = 0.7
# How far inside the road's end the party stands, metres.
STEP_IN_M = 8.0
# The stables count as "by the road in" within this share of the town's size
# of the gate (a third: a short ride up the street, never across town).
STABLES_REACH_SHARE = 0.33
# Where in the yard the party stands: this far in front of the stables' centre.
STABLES_YARD_M = 9.0


def _unit(dx, dz):
    n = math.hypot(dx, dz)
    if n < 1e-6:
        return None
    return dx / n, dz / n


def approach_from_nodes(conn, from_id, to_id):
    """Unit (dx, dz) from the town `to_id` toward the place the party set out
    from, or None when either end has no map point (a placed room has none: the
    outdoor node around it is read instead)."""
    def _pt(nid):
        if not nid:
            return None
        try:
            import move_engine
            out = move_engine.outdoor_of(nid) or nid
        except Exception:
            out = nid
        res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.x, l.y", {"id": out})
        if res.has_next():
            x, y = res.get_next()
            if x is not None and y is not None:
                return float(x), float(y)
        return None

    a, b = _pt(from_id), _pt(to_id)
    if a is None or b is None:
        return None
    return _unit(a[0] - b[0], a[1] - b[1])


def _ends(layout):
    for r in layout.get("roads") or []:
        t = r.get("type") or "street"
        for kx, kz in (("x1", "z1"), ("x2", "z2")):
            try:
                yield t, float(r[kx]), float(r[kz])
            except (KeyError, TypeError, ValueError):
                continue


class SeaApproach(tuple):
    """An approach vector that says the party came BY SEA: (dx, dz) toward the water. Every caller
    that hands `last_trip_approach` straight to `arrival_point` (the settlement payload, the lord's
    spot, the peopling order) then lands him by the water without being edited."""
    by_sea = True


# How far inland of the Docks' centre the lord stands, beyond half the lot, metres.
DOCKS_QUAY_M = 3.0


def approach_by_sea(conn, settlement_id):
    """The by-sea approach of a ship putting in at `settlement_id`: the unit vector from the town
    toward its nearest water (sea_lanes.water_bearing). Facing north when the town has no coast
    on record (a shore landing after a wreck; a world with no sea graph)."""
    try:
        from db import sea_lanes
        v = sea_lanes.water_bearing(conn, settlement_id)
    except Exception:
        v = None
    return SeaApproach(v if v else (0.0, -1.0))


def docks_near(layout, appr):
    """The Docks lot of a town layout nearest the water side (the largest push along `appr` from the
    town's middle; the lowest x, z breaks a tie), as {"x", "z", "w", "l"}, else None."""
    try:
        size = float(layout.get("size") or 0)
    except (TypeError, ValueError):
        size = 0.0
    cx = cz = size / 2.0
    best = None
    for b in layout.get("buildings") or []:
        if (b or {}).get("name") != "Docks":
            continue
        try:
            x, z = float(b["x"]), float(b["z"])
        except (KeyError, TypeError, ValueError):
            continue
        push = ((x - cx) * appr[0] + (z - cz) * appr[1]) if appr else 0.0
        key = (-push, x, z)
        if best is None or key < best[0]:
            best = (key, {"x": x, "z": z, "w": float(b.get("w") or 0), "l": float(b.get("l") or 0)})
    return best[1] if best else None


def arrival_point(layout, approach=None, from_id=None, by_sea=None):
    """{"x", "z", "facing": [fx, fz], "stables": [x, z] | None} for a town
    layout and an approach unit vector (None -> from the north edge, the
    layout's z = 0 side, the way the old fallback faced). facing is the unit
    vector from the gate into the town. None for a layout with no size.
    A v2 layout (db/town_plan, `version: 2`) is answered by `_arrival_v2`
    (its real road entries; `from_id`, the place the party set out from,
    picks the road that leads there); a v1 layout exactly as before.

    BY SEA (take-ship; `by_sea=True`, or an approach made by `approach_by_sea`/`SeaApproach`, which
    `last_trip_approach` returns for a trip that ended on a ship): `approach` is the vector toward
    the water, and he stands on the quay in front of the town's Docks ("at": "docks"), else at the
    road mouth nearest the water ("at": "gate"). Never in a stables yard: nobody rode in. A sea
    landing never takes a v2 layout's road entries: it is read off the Docks and the road ends."""
    if not isinstance(layout, dict):
        return None
    if by_sea is None:
        by_sea = bool(getattr(approach, "by_sea", False))
    # (town-layout P4a fix round 2, G6: a castle town with no rim entry left still comes in by
    # its castle gate; _arrival_v2 answers None for any other town with no entries)
    if not by_sea and layout.get("version") == 2 and (layout.get("entries") or layout.get("features")):
        got = _arrival_v2(layout, approach, from_id)
        if got is not None:
            return got
    try:
        size = float(layout.get("size") or 0)
    except (TypeError, ValueError):
        size = 0.0
    if size <= 0:
        return None
    appr = _unit(*approach) if approach else None
    if appr is None:
        appr = (0.0, -1.0)
    cx = cz = size / 2.0
    if by_sea:
        dk = docks_near(layout, appr)
        if dk is not None:
            # In front of the Docks, on the town's side of the lot (the water is behind the quay).
            reach = min(28.0, max(8.0, max(dk["w"], dk["l"]) / 2.0 + DOCKS_QUAY_M))
            to_town = _unit(cx - dk["x"], cz - dk["z"]) or (-appr[0], -appr[1])
            sx = min(max(dk["x"] + to_town[0] * reach, 2.0), size - 2.0)
            sz = min(max(dk["z"] + to_town[1] * reach, 2.0), size - 2.0)
            face = _unit(dk["x"] - sx, dk["z"] - sz) or (appr[0], appr[1])
            return {"x": round(sx, 2), "z": round(sz, 2),
                    "facing": [round(face[0], 4), round(face[1], 4)],
                    "stables": stables_near(layout, sx, sz), "at": "docks"}
    min_r = MIN_RADIUS_SHARE * size / 2.0

    by_class = {}
    for t, x, z in _ends(layout):
        dx, dz = x - cx, z - cz
        r = math.hypot(dx, dz)
        if r < min_r:
            continue
        if (dx * appr[0] + dz * appr[1]) / r < CONE_COS:
            continue
        by_class.setdefault(t if t in ROAD_ORDER else "street", []).append((r, x, z))
    pick = None
    farthest = max((e[0] for v in by_class.values() for e in v), default=0.0)
    for t in ROAD_ORDER:
        if by_class.get(t):
            best = max(by_class[t])
            if best[0] >= ROAD_REACH * farthest:
                pick = best
                break
    if pick is not None:
        _r, gx, gz = pick
    else:
        # No road on that side: the bearing meets the map's edge short of it.
        gx, gz = cx + appr[0] * size * 0.45, cz + appr[1] * size * 0.45
    face = _unit(cx - gx, cz - gz) or (-appr[0], -appr[1])
    gx = min(max(gx + face[0] * STEP_IN_M, 2.0), size - 2.0)
    gz = min(max(gz + face[1] * STEP_IN_M, 2.0), size - 2.0)
    stables = stables_near(layout, gx, gz)
    # THEY RIDE IN TO THE STABLES (user 11-12: "we are meant to be by a
    # stables"): when the town's stables stand within reach of the road in,
    # the party dismounts in their yard, in front of the stables on the side
    # they rode from; else at the road's mouth (a town with no stables, or
    # stables across town, would be a long ride through the streets).
    if stables and not by_sea:
        d = math.hypot(stables[0] - gx, stables[1] - gz)
        if 0.0 < d <= STABLES_REACH_SHARE * size:
            to_gate = _unit(gx - stables[0], gz - stables[1]) or face
            sx = min(max(stables[0] + to_gate[0] * STABLES_YARD_M, 2.0), size - 2.0)
            sz = min(max(stables[1] + to_gate[1] * STABLES_YARD_M, 2.0), size - 2.0)
            return {"x": round(sx, 2), "z": round(sz, 2),
                    "facing": [round(-to_gate[0], 4), round(-to_gate[1], 4)],
                    "stables": stables, "at": "stables"}
    return {"x": round(gx, 2), "z": round(gz, 2),
            "facing": [round(face[0], 4), round(face[1], 4)],
            "stables": stables, "at": "gate"}


# --- layout v2 (db/town_plan: `entries` at the real road bearings) ---------------------------
# How far along the road in, from the rim, the party stands (metres of road).
V2_STEP_IN_M = 12.0
# The road in is followed this share of the map's size (the stables "by the road in").
V2_ROAD_IN_SHARE = 0.33
# The stables stand by the road in when their door lies within this of it (metres).
V2_STABLES_OFF_ROAD_M = 30.0
# The road is traced from the rim this far (x size) to find where it reaches the TOWN; the
# share above and the stables search are then measured from there, not from the rim (a long
# country road from a far fort would otherwise end in empty woods: bug 20261120-152723).
V2_TRACE_MAX = 2.0
# a built plot within this of the road, or a built wall gate within V2_GATE_SNAP_M, is "the town"
V2_TOWN_NEAR_M = 25.0
V2_GATE_SNAP_M = 15.0
# the gate fallback stands this far short of the first building / this far inside a built gate
V2_EDGE_SHORT_M = 6.0
V2_GATE_INSIDE_M = 3.0
_RANK = {"track": 0, "lane": 1, "street": 2, "ford": 2, "bridge": 3, "arterial": 3, "kings_road": 4}
# a v2 plot with nothing standing to ride into (db/town_layout.NO_DOOR_STATES)
from db.town_layout import NO_DOOR_STATES as _NO_DOOR


def _brg(dx, dz):
    """Compass bearing of a layout vector (0 = -z = north, 90 = +x), town_plan's mapping."""
    return math.degrees(math.atan2(dx, -dz)) % 360.0


def _adiff(a, b):
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def _road_in(layout, start, reach):
    """The polyline of the road from the rim point `start` inward, up to `reach` metres: from
    the entry along its road, at each junction the way that keeps the best road and turns least
    (a ferry is not a road).

    BY RANK (town-layout fix round L7): a bridge or a ford is the road it CARRIES (the layout's
    `carries`: a king's road over its bridge stays the king's road, never "a worse road" like a
    bankside lane); each step is scored by how far it falls below the road it came by (0 when it
    keeps or betters it), then the turn, then its own rank; the road it came by is updated every
    step; and at the rim the best-ranked road wins before any coordinate tie-break."""
    key = lambda x, z: (round(float(x), 2), round(float(z), 2))  # noqa: E731
    adj = {}
    for r in layout.get("roads") or []:
        if r.get("type") == "ferry":
            continue
        try:
            a, b = key(r["x1"], r["z1"]), key(r["x2"], r["z2"])
        except (KeyError, TypeError, ValueError):
            continue
        if a == b:
            continue
        t = r.get("type") or "street"
        if t in ("bridge", "ford") and r.get("carries"):
            t = r["carries"]
        adj.setdefault(a, []).append((b, t))
        adj.setdefault(b, []).append((a, t))
    cur = key(*start)
    if cur not in adj:
        return None
    line, seen, run, prev_dir, prev_r = [cur], {cur}, 0.0, None, None
    while run < reach:
        best = None
        for nb, t in adj.get(cur, ()):
            if nb in seen:
                continue
            d = _unit(nb[0] - cur[0], nb[1] - cur[1])
            if d is None:
                continue
            rk = _RANK.get(t, 1)
            turn = 0.0 if prev_dir is None else 1.0 - (d[0] * prev_dir[0] + d[1] * prev_dir[1])
            fall = 0 if prev_r is None else max(0, prev_r - rk)
            score = (fall, turn, -rk, nb)
            if best is None or score < best[0]:
                best = (score, nb, d, rk)
        if best is None:
            break
        _s, nb, d, rk = best
        run += math.hypot(nb[0] - cur[0], nb[1] - cur[1])
        line.append(nb)
        seen.add(nb)
        cur, prev_dir, prev_r = nb, d, rk
    return line if len(line) >= 2 else None


def _at_along(line, s):
    """(point, unit tangent) at `s` metres along the polyline (clamped to its end)."""
    run = 0.0
    for a, b in zip(line, line[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg <= 1e-9:
            continue
        if run + seg >= s:
            f = (s - run) / seg
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), _unit(b[0] - a[0], b[1] - a[1])
        run += seg
    a, b = line[-2], line[-1]
    return b, _unit(b[0] - a[0], b[1] - a[1])


def _project(line, p):
    """(distance off the polyline, metres along it, the foot point)."""
    best, run = None, 0.0
    for a, b in zip(line, line[1:]):
        dx, dz = b[0] - a[0], b[1] - a[1]
        seg2 = dx * dx + dz * dz
        if seg2 <= 1e-12:
            continue
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / seg2))
        q = (a[0] + dx * t, a[1] + dz * t)
        d = math.hypot(p[0] - q[0], p[1] - q[1])
        if best is None or d < best[0]:
            best = (d, run + math.sqrt(seg2) * t, q)
        run += math.sqrt(seg2)
    return best


def v2_road_in(layout, start, size=None):
    """(line, land_s): the entry road from the rim point `start` inward, cut where the arrival
    rule stops looking, and the metres along it where a party with no stables stands.
    The road is traced V2_TRACE_MAX * size; where it reaches the TOWN is a built wall gate
    (layout walls.built) else the first built plot within V2_TOWN_NEAR_M of it; the line is
    kept V2_ROAD_IN_SHARE * size past that point (never past the town nucleus when the town
    has several entries: a stables across town is not used). `land_s` is V2_EDGE_SHORT_M
    short of the first building (V2_GATE_INSIDE_M inside a gate). A road with no building on
    it falls back to the rim rule: V2_ROAD_IN_SHARE * size of line, land_s = V2_STEP_IN_M.
    (None, 0.0) when `start` has no road."""
    size = float(size or layout.get("size") or 0)
    full = _road_in(layout, start, V2_TRACE_MAX * size)
    if full is None:
        return None, 0.0
    s_town, inside = None, 0.0
    w = layout.get("walls") or {}
    if w.get("built"):
        for g in w.get("gates") or []:
            try:
                pr = _project(full, (float(g["x"]), float(g["z"])))
            except (KeyError, TypeError, ValueError):
                continue
            if pr is not None and pr[0] <= V2_GATE_SNAP_M and (s_town is None or pr[1] < s_town):
                s_town, inside = pr[1], V2_GATE_INSIDE_M
    if s_town is None:
        for b in layout.get("buildings") or []:
            if (b or {}).get("plot_state") in _NO_DOOR:
                continue
            try:
                pr = _project(full, (float(b.get("door_x", b["x"])), float(b.get("door_z", b["z"]))))
            except (KeyError, TypeError, ValueError):
                continue
            if pr is not None and pr[0] <= V2_TOWN_NEAR_M and (s_town is None or pr[1] < s_town):
                s_town, inside = pr[1], -V2_EDGE_SHORT_M
    if s_town is None:
        return _cut_line(full, V2_ROAD_IN_SHARE * size), V2_STEP_IN_M
    end = s_town + V2_ROAD_IN_SHARE * size
    ents = [e for e in layout.get("entries") or [] if isinstance(e, dict) and e.get("joined", True)]
    nuc = layout.get("nucleus")
    if len(ents) > 1 and isinstance(nuc, (list, tuple)) and len(nuc) == 2:
        pn = _project(full, (float(nuc[0]), float(nuc[1])))
        if pn is not None and pn[1] > s_town:
            end = min(end, pn[1])
    return _cut_line(full, end), max(0.0, s_town + inside)


def _cut_line(line, s):
    """`line` shortened to `s` metres along it (whole when shorter)."""
    out, run = [line[0]], 0.0
    for a, b in zip(line, line[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if run + seg >= s:
            f = (s - run) / seg if seg > 1e-9 else 0.0
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            return out
        run += seg
        out.append(b)
    return out


def _castle_gate_arrival(layout, approach, from_id, pick):
    """A seat town's joined or citadel castle (the layout's castle feature with a `form`,
    town-layout P4a fix F5): a party coming FROM the fort, or along a road that now ends at the
    castle (its `roads_out`: no rim entry left for it), comes in by the castle gate - on the
    street there, facing the town's heart - never at a far rim gate. None otherwise."""
    cf = next((f for f in layout.get("features") or [] if isinstance(f, dict)
               and f.get("kind") == "castle" and f.get("form") in ("joined", "citadel")), None)
    if cf is None or not isinstance(cf.get("gate"), (list, tuple)):
        return None
    hit = bool(from_id) and str(from_id) == str(cf.get("fort_id") or "")
    if not hit and pick is None and from_id:
        # (fix round 2, G6) a road behind the castle that ends at its gate, by where it comes from
        hit = str(from_id) in [str(x) for x in cf.get("roads_out_ids") or []]
    if not hit and pick is None and cf.get("roads_out"):
        appr = _unit(*approach) if approach else None
        if appr is not None:
            b = _brg(*appr)
            hit = any(_adiff(b, float(x)) < 12.5 for x in cf["roads_out"])
    if not hit:
        return None
    gx, gz = float(cf["gate"][0]), float(cf["gate"][1])
    best = None
    for r in layout.get("roads") or []:
        if r.get("type") == "ferry":
            continue
        try:
            pr = _project([(float(r["x1"]), float(r["z1"])), (float(r["x2"]), float(r["z2"]))], (gx, gz))
        except (KeyError, TypeError, ValueError):
            continue
        if pr is not None and (best is None or pr[0] < best[0]):
            best = pr
    if best is not None and best[0] <= 20.0:
        gx, gz = best[2]
    nuc = layout.get("nucleus") or [layout.get("size", 0) / 2.0] * 2
    face = (_unit(float(nuc[0]) - gx, float(nuc[1]) - gz)
            or _unit(gx - float(cf.get("x", gx)), gz - float(cf.get("z", gz))) or (0.0, 1.0))
    return {"x": round(gx, 2), "z": round(gz, 2), "facing": [round(face[0], 4), round(face[1], 4)],
            "stables": stables_near(layout, gx, gz), "at": "castle_gate", "entry": None}


def _arrival_v2(layout, approach, from_id):
    """arrival_point for a v2 layout: the party rides in on the REAL road -- the entry whose
    road leads to `from_id` (entries[].to_ids), else the entry nearest the approach bearing --
    and stands on that road at the town's edge (v2_road_in; V2_STEP_IN_M from the rim when no building is on it), facing along it into the town; or,
    when the town's stables stand by that road within V2_ROAD_IN_SHARE of the map past the town edge, on the road
    in front of their door, facing them. None when no entry has a road (the v1 rule answers)."""
    try:
        size = float(layout.get("size") or 0)
    except (TypeError, ValueError):
        return None
    if size <= 0:
        return None
    ents = [e for e in layout.get("entries") or []
            if isinstance(e, dict) and isinstance(e.get("x"), (int, float)) and e.get("joined", True)]
    pick = None
    if from_id:
        pick = next((e for e in ents if from_id in (e.get("to_ids") or [])), None)
    at_castle = _castle_gate_arrival(layout, approach, from_id, pick)
    if at_castle is not None:
        return at_castle
    if not ents:
        return None
    if pick is None:
        appr = _unit(*approach) if approach else None
        if appr is None:
            appr = (0.0, -1.0)
        b = _brg(*appr)
        pick = min(ents, key=lambda e: (min(_adiff(b, float(x)) for x in
                                            (e.get("bearings") or [e["bearing_deg"]])),
                                        float(e["bearing_deg"])))
    line, land_s = v2_road_in(layout, (pick["x"], pick["z"]), size)
    if line is None or len(line) < 2:
        return None
    (gx, gz), face = _at_along(line, land_s)
    face = face or (0.0, 1.0)
    stables = None
    best = None
    for s in layout.get("buildings") or []:
        if (s or {}).get("name") != "Stables" or s.get("plot_state") in _NO_DOOR:
            continue
        try:
            door = (float(s.get("door_x", s["x"])), float(s.get("door_z", s["z"])))
        except (KeyError, TypeError, ValueError):
            continue
        pr = _project(line, door)
        if pr is None or pr[0] > V2_STABLES_OFF_ROAD_M:
            continue
        if best is None or pr[1] < best[0][1]:
            best = (pr, s)
    if best is not None:
        (_d, along, q), s = best
        stables = [round(float(s["x"]), 2), round(float(s["z"]), 2)]
        door = (float(s.get("door_x", s["x"])), float(s.get("door_z", s["z"])))
        look = _unit(door[0] - q[0], door[1] - q[1]) or face
        return {"x": round(q[0], 2), "z": round(q[1], 2),
                "facing": [round(look[0], 4), round(look[1], 4)],
                "stables": stables, "at": "stables", "entry": pick["bearing_deg"]}
    st_any = stables_near(layout, gx, gz)
    return {"x": round(gx, 2), "z": round(gz, 2), "facing": [round(face[0], 4), round(face[1], 4)],
            "stables": st_any, "at": "gate", "entry": pick["bearing_deg"]}


def journey_last_hop(j, dest_ids=()):
    """THE LAST PLACE ON THE JOURNEY'S PATH before its destination (town-layout fix round L7):
    the node the party rode in from, read off the itinerary's road edges
    (travel_model.build_itinerary: legs[].edges = [[from, to], ...] along the overworld path).
    A v2 layout's entries name only a road's DIRECT neighbour (`to_ids`), so a two-day ride's
    origin matched no entry and the crow-flies bearing could pick the far gate. None when the
    row holds no edges (a sea passage, a short local hop): the caller keeps the trip's origin.
    `dest_ids`: the destination's own ids (the town, the building in it) besides j["to"]."""
    if not isinstance(j, dict):
        return None
    dests = {x for x in (j.get("to"), *dest_ids) if x}
    nodes = []
    for leg in j.get("itinerary") or []:
        if not isinstance(leg, dict):
            continue
        for e in leg.get("edges") or []:
            if isinstance(e, (list, tuple)) and len(e) == 2:
                if not nodes or nodes[-1] != e[0]:
                    nodes.append(e[0])
                nodes.append(e[1])
    for n in reversed(nodes):
        if n and n not in dests:
            return n
    return None


def last_trip_from(conn, settlement_id):
    """The place the lord rode into this town FROM (the town's outdoor node for a room), or
    None: the `from_id` arrival_point takes to pick the road he came by. The last place on the
    journey's path (`last_hop`, journey_last_hop) when the trip recorded one, else its origin."""
    lt = _last_trip_here(conn, settlement_id)
    if lt is None:
        return None
    fid = lt.get("last_hop") or lt.get("from")
    try:
        import move_engine
        fid = move_engine.outdoor_of(fid) or fid
    except Exception:
        pass
    return fid


def arrival_for(conn, settlement_id, layout):
    """arrival_point for the lord's last (or present) trip to this town: its approach and, for
    a v2 layout, the place it set out from. A v1 layout is answered exactly as
    arrival_point(layout, last_trip_approach(...)) always answered it."""
    appr = last_trip_approach(conn, settlement_id)
    if isinstance(layout, dict) and layout.get("version") == 2:
        frm = last_trip_from(conn, settlement_id)
        if frm and not getattr(appr, "by_sea", False):
            # the bearing fallback from the place he rode in from, not the trip's far origin
            appr = approach_from_nodes(conn, frm, settlement_id) or appr
        return arrival_point(layout, appr, from_id=frm)
    return arrival_point(layout, appr)


def stables_near(layout, x, z):
    """Centre of the Stables lot nearest (x, z), or None if the town has none. A v2 town's
    stables on a spare, fallen or burnt plot (db/town_plots) are no stables to ride into; a v1
    lot has no plot_state and is built, as before."""
    best = None
    for b in layout.get("buildings") or []:
        if (b or {}).get("name") != "Stables":
            continue
        if b.get("plot_state") in _NO_DOOR:
            continue
        try:
            d = math.hypot(float(b["x"]) - x, float(b["z"]) - z)
        except (KeyError, TypeError, ValueError):
            continue
        if best is None or d < best[0]:
            best = (d, [round(float(b["x"]), 2), round(float(b["z"]), 2)])
    return best[1] if best else None


def _ends_in(conn, settlement_id, to):
    """Does a trip bound for `to` end in this town? `to` is the town itself, or (review
    2026-11-12) a BUILDING in it (its inn, its hall): the outdoor node around it is the town."""
    if to == settlement_id:
        return True
    town = None
    try:
        import move_engine
        town = move_engine.outdoor_of(to) if to else None
    except Exception:
        town = None
    if town is None and to:
        try:
            from db import lodging as _lodging
            town = _lodging._town_of(conn, to)
        except Exception:
            town = None
    return town == settlement_id


def _active_journey_here(conn, settlement_id):
    """THE ROAD HE IS ON (towns-missing F4): the player's in-flight journey (GameState.journeys,
    the v2 row with is_player) when it is bound for this town, as a last_trip-shaped dict
    {from, to, mode}; else None. GameState.last_trip is written only AFTER the arrival
    (tick_engine._player_arrival), so during the ride it is empty or the PREVIOUS trip's: the
    peopling order and the prefetched settlement's `mounted` read this first."""
    import json
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.journeys")
        raw = res.get_next()[0] if res.has_next() else None
        rows = json.loads(raw) if raw else []
    except Exception:
        return None
    for j in rows if isinstance(rows, list) else []:
        if not isinstance(j, dict) or j.get("v") != 2 or not j.get("is_player"):
            continue
        to = j.get("to")
        if to and _ends_in(conn, settlement_id, to):
            party = j.get("party") or {}
            return {"from": j.get("from"), "to": to, "mode": j.get("mode") or "horse",
                    "by_sea": bool(j.get("by_sea")) and j.get("mode") == "ship",
                    "last_hop": journey_last_hop(j, (settlement_id,)) or "",
                    "companions": list(party.get("companions") or []),
                    "knights": list(party.get("knights") or []),
                    "guards": list(party.get("guards") or []),
                    "horse": j.get("horse"),
                    "companion_mounts": j.get("companion_mounts") or {},
                    "_active": True}
        return None      # his road leads elsewhere: an earlier trip's record does not speak for this ride
    return None


def _last_trip_here(conn, settlement_id):
    """The trip that brings (or brought) the lord to this town (or to a building in it):
    his journey still under way when it is bound here (_active_journey_here), else
    GameState.last_trip when it ended here, else None."""
    import json
    act = _active_journey_here(conn, settlement_id)
    if act is not None:
        return act
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.last_trip")
        raw = res.get_next()[0] if res.has_next() else None
        lt = json.loads(raw) if raw else {}
    except Exception:
        return None
    if not lt or not isinstance(lt, dict):
        return None
    if not _ends_in(conn, settlement_id, lt.get("to")):
        return None
    return lt


def last_trip_approach(conn, settlement_id):
    """The approach unit vector of the lord's last trip when it ended at this
    town (GameState.last_trip {from, to}), else None."""
    lt = _last_trip_here(conn, settlement_id)
    if lt is None:
        return None
    if lt.get("by_sea") or lt.get("mode") == "ship":
        return approach_by_sea(conn, settlement_id)      # he came off a ship: the water side
    return approach_from_nodes(conn, lt.get("from"), settlement_id)


# Journey modes that bring the lord's own horse into the town with him. "ship" is NOT one: no
# horse is carried across the water (take-ship; horses are a deferred epic), so a lord who steps
# off a ship stands horseless in the port, and rides out again as any lord can.
MOUNTED_MODES = ("horse", "carriage")
MAX_PARTY_MOUNTS = 4


def _player_id(conn):
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1")
        return res.get_next()[0] if res.has_next() else None
    except Exception:
        return None


def mounted_here(conn, settlement_id, seat_id=None, pid=None):
    """True when the lord's own horse is at hand in this town (towns-missing B5 + Epic 2.5):
    his last trip ended here mounted (horse/carriage) or this is his seat town with no
    unmounted trip ending here, AND he actually holds an un-stabled mount (stabling his
    horse in town removes it from the street hitching rail)."""
    lt = _last_trip_here(conn, settlement_id)
    if lt is not None:
        if (lt.get("mode") or "horse") not in MOUNTED_MODES:
            return False
    elif not (bool(seat_id) and seat_id == settlement_id):
        return False
    try:
        from db import stables as _st
        p = pid or _player_id(conn)
        if p:
            return bool(_st.horses_of(conn, p))
    except Exception:
        pass
    return True


def arrival_mounts(conn, settlement_id, pid=None, seat_id=None, locations=None):
    """Arrival mount payload for SettlementPayload.arrival:
    {"mounted": bool, "mount": HorseLook|None, "party_mounts": [HorseLook, ...]} (up to 4)."""
    if not mounted_here(conn, settlement_id, seat_id=seat_id, pid=pid):
        return {"mounted": False, "mount": None, "party_mounts": []}
    p = pid or _player_id(conn)
    if not p:
        return {"mounted": True, "mount": None, "party_mounts": []}
    from db import stables as _st
    horses = _st.horses_of(conn, p)
    if not horses:
        return {"mounted": False, "mount": None, "party_mounts": []}
    horses.sort(key=lambda h: (not h["primary"], h["is_lame"], -float(h["speed_mult"]), h["item_id"]))
    lt = _last_trip_here(conn, settlement_id)
    trip_hid = (lt.get("horse") or {}).get("item_id") if isinstance(lt, dict) and isinstance(lt.get("horse"), dict) else ""
    mount = next((h for h in horses if trip_hid and h["item_id"] == trip_hid), horses[0])
    extra = [h for h in horses if h["item_id"] != mount["item_id"]]
    party_mounts = []
    if lt is not None and (lt.get("mode") or "horse") in MOUNTED_MODES:
        present = None
        if not lt.get("_active"):
            try:
                from db import journey_runtime as _jr
                present = _jr.lord_company_at(conn, settlement_id, locations=locations)
            except Exception:
                present = set()
        seen, extra_used = set(), set()
        cm_map = lt.get("companion_mounts") if isinstance(lt.get("companion_mounts"), dict) else {}

        def _rider_look(cid, guard=False, breed="rouncy"):
            coat = _st.COATS[_st._horse_hash(cid, "coat") % len(_st.COATS)]
            tint = round(0.94 + 0.12 * ((_st._horse_hash(cid, "tint") % 1000) / 1000.0), 3)
            return {"rider_id": cid, "guard": bool(guard), "breed": breed,
                    "breed_label": _st.BREEDS[breed]["label"], "coat": coat, "tint": tint}

        for role_k, guard_f, breed_k in (("companions", False, "rouncy"),
                                         ("knights", False, "destrier"),
                                         ("guards", True, "rouncy")):
            for cid in (lt.get(role_k) or []):
                if len(party_mounts) >= MAX_PARTY_MOUNTS:
                    break
                if not cid or cid in seen or (present is not None and cid not in present):
                    continue
                seen.add(cid)
                if role_k == "companions":
                    want_id = (cm_map.get(cid) or {}).get("item_id") if isinstance(cm_map.get(cid), dict) else ""
                    pick = next((h for h in extra if h["item_id"] not in extra_used and (not want_id or h["item_id"] == want_id)), None)
                    if pick is None and want_id:
                        pick = next((h for h in extra if h["item_id"] not in extra_used), None)
                    if pick is not None:
                        extra_used.add(pick["item_id"])
                        party_mounts.append({**pick, "rider_id": cid, "guard": False})
                        continue
                party_mounts.append(_rider_look(cid, guard=guard_f, breed=breed_k))
    return {"mounted": True, "mount": mount, "party_mounts": party_mounts}
