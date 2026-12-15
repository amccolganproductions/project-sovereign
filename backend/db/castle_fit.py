"""THE CASTLE FIRST, THE TOWN FITTED ROUND IT (PLAN_FIT D1 + F0-1..F0-4, phase FIT-3; logs/fit/).

A fit-rule seat town (setting.castle["fit_rule"]: worlds forged since FIT-2) reserves its castle's REAL
enclosure (castle_envelope.castle_fit), so the castle is built first: household, plan, grounds.
`ensure(conn, fort_id)` does it once, at a PLAYER's first need (the castle's or the town's first visit,
the player's own seat town at world birth), and stores the fitted town_joint on the fort blob, the fitted
gate in the cached castle plan, the town's heightmap and county-map miniature and, LAST, the fit itself
on the town blob (setting.castle["fit"]): its presence says every other write is in place. Idempotent;
a fort with no `town_fit_pre` (every world forged before FIT-2, a castle apart) returns at once.

Background passes (growth, raids, map reading) never fit: a PENDING seat town (pending_fort) is drawn
provisionally and never saved (generate_on_demand.ensure_layout_geometry fit=False), its houses do not
grow and its plot states are refused until its castle is fitted.
"""
import json
import os

from db import town_plots


def _row(conn, nid):
    """(blob dict, type, name, x, y) of a LocationNode, or None."""
    res = conn.execute("MATCH (n:LocationNode {id: $id}) RETURN n.blob, n.type, n.name, n.x, n.y", {"id": nid})
    if not res.has_next():
        return None
    b, t, nm, x, y = res.get_next()
    try:
        b = json.loads(b) if b else {}
    except (TypeError, ValueError):
        b = {}
    return (b if isinstance(b, dict) else {}), t, nm or "", x, y


def _castle_rec(blob):
    cs = ((blob or {}).get("setting") or {}).get("castle") if isinstance(blob, dict) else None
    return cs if isinstance(cs, dict) and cs.get("fit_rule") else None


def pending_fort(conn, town_id, blob=None):
    """The fort id of a seat town still waiting for its fit (setting.castle has fit_rule and no fit) and
    with no cached layout (a cached layout is the town: ensure marks it skipped, never refits), else None."""
    if blob is None:
        r = _row(conn, town_id)
        blob = r[0] if r else {}
    cs = _castle_rec(blob)
    if cs is None or cs.get("fit") or not cs.get("fort_id"):
        return None
    from db import generate_on_demand as god
    return None if os.path.exists(god.layout_path(town_id)) else str(cs["fort_id"])


def _set_fit(conn, town_id, fit, mini=None):
    """The town blob's setting.castle["fit"] (and its miniature): the blob re-read just before its SET,
    an UPDATE outside any transaction (a big STRING), '' for an empty miniature (Kuzu law 10)."""
    with town_plots._guard():
        b = _row(conn, town_id)[0]
        b["setting"]["castle"]["fit"] = fit
        if mini is None:
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": town_id, "b": json.dumps(b)})
        else:
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b, s.visual_buildings = $vb, "
                         "s.visual_roads = $vr", {"id": town_id, "b": json.dumps(b),
                                                  "vb": json.dumps(mini[0]) if mini[0] else "",
                                                  "vr": json.dumps(mini[1]) if mini[1] else ""})


def _set_joint(conn, fort_id, tj):
    with town_plots._guard():
        b = _row(conn, fort_id)[0]        # re-read: the household and the plan stamp this blob too
        b["town_joint"] = tj
        conn.execute("MATCH (f:LocationNode {id: $id}) SET f.blob = $b", {"id": fort_id, "b": json.dumps(b)})


def first_build(plan, tj):
    """(review B1) The fitted town_joint `tj` (the town's frame) with what a rebuild must keep of the castle's first
    build: `grounds_size` (its settled grounds: the ground is drawn per size), `crown` (the keep's crown, the town's
    frame - castle_site._local_joint moves it into the grounds' - or None: it stood on none) and `crown_rule` (0 when
    the first build gave its crown up: castle_plan.solve_plan rebuilds it without). tj as it is for a plan with no site."""
    st = (plan or {}).get("site")
    if not tj or not isinstance(st, dict) or not tj.get("centre"):
        return tj
    S, kc = float(st["grounds_size"]), (st.get("reading") or {}).get("crown")
    K = [float(v) for v in tj["centre"]]
    town = lambda q: [round(K[0] + float(q[0]) - S / 2.0, 2), round(K[1] + float(q[1]) - S / 2.0, 2)]  # noqa: E731
    gr = st.get("ground")
    if isinstance(gr, dict):
        # (PLAN_CT CT-5, D4) a packet castle: through its frame (the turn its reading took), and the turn kept on the
        # joint, so _local_joint, a rebuild and ensure's gate patch read the town's points in the same turned frame
        from db import castle_site
        t = float(gr.get("turn_deg") or 0.0)
        town = lambda q: [round(float(v), 2) for v in castle_site.to_town(K, t, q, (S / 2.0, S / 2.0))]  # noqa: E731
        tj = dict(tj, turn_deg=round(t, 1))
    # `site_reserved`: the reserved square the first build read its ground in (the pre-joint's ceiling square), so a
    # rebuild reads the same ground, crest and buildable and draws the same ward (on the fitted bound its ward moved
    # 4-35 m and left the bound by up to 734 m2 on the fit fixtures), its junctions still hard vertices
    return dict(tj, grounds_size=S, crown_rule=int(bool((st.get("setting") or {}).get("crown_rule"))),
                crown=town(kc) if kc else None,
                site_reserved=[town(q) for q in ((st.get("joint") or {}).get("reserved") or [])])


def forge_stamp(town_blob, fort_blob, layout, tier):
    """(PLAN_CT CT-4, D9) At forge, AFTER the seat town's plan_v2: read the castle feature's `spot` off `layout`
    and stamp it - the town blob's setting.castle["spot"]; the fort blob's `town_fit_pre` (v 2: the centre is the
    spot's, `reserved` D5's ROUND ceiling about it - radius max(0.7 x castle_reserve_m(tier), the half-diagonal of
    the largest house in the ground's `fits` + 30 m), no junctions, no gate), `envelope["ground"]` (castle_spot.
    ground) and `seat_stand`. Pure on the blobs (the caller keeps them); raises when the layout carries no spot, and
    the caller then strips the rule from the seat. No rng."""
    import math
    from db import castle_spot, settlement_setting
    cf = next((f for f in (layout or {}).get("features") or [] if f.get("kind") == "castle"), None)
    spot = json.loads(json.dumps(cf["spot"])) if cf and isinstance(cf.get("spot"), dict) else None
    if spot is None or not spot.get("k"):
        raise ValueError("the town plan placed no spot")
    town_blob["setting"]["castle"]["spot"] = spot
    ground = castle_spot.ground(spot)
    cw = float((fort_blob.get("envelope") or {}).get("county_wealth", 1.4))
    # (PLAN_CT2 P1) a borrowed tier-3 design's room is reserved only where the pick can draw it (its ground, its wealth)
    rooms = [math.hypot(*castle_spot.ARCH_ROOM[a]) / 2.0 for a in (ground.get("fits") or {}) if a in castle_spot.ARCH_ROOM
             and (a not in castle_spot.BORROW or castle_spot.pick_weight(ground, tier, cw, a) > 0.0)]
    r = max(0.7 * settlement_setting.castle_reserve_m(tier), max(rooms or [0.0]) + 30.0)
    ring = [[round(r * math.cos(2 * math.pi * i / 16), 2), round(r * math.sin(2 * math.pi * i / 16), 2)] for i in range(16)]
    fort_blob["town_fit_pre"] = {"v": 2, "seat_town_id": "", "fit": True, "spot": spot,
                                 "centre": [float(v) for v in spot["k"]], "approach_deg": spot.get("approach_deg"),
                                 "facing_deg": spot.get("approach_deg"), "reserved": ring, "junctions": [], "gate": None}
    env = dict(fort_blob.get("envelope") or {})
    env["ground"] = json.loads(json.dumps(ground))
    fort_blob["envelope"] = env
    fort_blob["seat_stand"] = spot.get("stand") or ""


def ensure(conn, fort_id):
    """Fit the fort's seat town round the castle (PLAN_FIT D1 'WHAT ensure DOES'). -> the town's fit record,
    or None for a fort that is no fit-rule seat. Never inside an open transaction (it mints a household)."""
    r = _row(conn, fort_id)
    pre = r[0].get("town_fit_pre") if r else None
    tid = pre.get("seat_town_id") if isinstance(pre, dict) else None
    tr = _row(conn, tid) if tid else None
    cs = _castle_rec(tr[0]) if tr else None
    if cs is None:
        return None
    if cs.get("fit"):               # 1. done (the fit is written last)
        return cs["fit"]
    from db import generate_on_demand as god
    from db import town_layout, town_plan
    cached = god.load_cached_layout(tid)
    if cached is not None or not town_layout.is_v2(tr[0]):
        # a town already drawn is never refitted: it keeps its square, its joint taken from its layout
        tj = town_plan.town_joint(cached) if cached is not None else None
        if tj:
            _set_joint(conn, fort_id, dict(tj, seat_town_id=tid))
        fit = {"v": 1, "skipped": "cached" if cached is not None else "v1"}
        _set_fit(conn, tid, fit)
        return fit
    # 2. the castle as it will stand: its household and its plan (a cached plan is never re-solved)
    from db import castle_plan, castle_site
    from db.castle_grounds import build_castle_grounds_layout
    from db.household_generator import ensure_castle_household
    ensure_castle_household(conn, fort_id)
    plan = castle_plan.ensure_castle_plan(conn, fort_id)
    # 3. its grounds, pure (nothing saved), as ensure_poi_grounds_layout lays them on the pre-joint
    src = castle_plan.site_source(conn, fort_id) or {}
    nat = None
    if plan.get("site") and isinstance(src.get("setting"), dict):
        nat = castle_site.natural_ground(fort_id, src["setting"], plan, int(round(float(plan["grounds_size"]))),
                                         src.get("joint"), None)
    # (PLAN_CT2 T4a) planned, not read: this layout is the house's own reserve, the town lays the castle out AFTER it
    lay = build_castle_grounds_layout(fort_id, r[2], r[3], r[4], plan=plan, ground=nat[0] if nat else None, town=False)
    keep = next((b for b in lay.get("buildings") or [] if b.get("name") == "Keep"), None)
    # 4. what the town reserves (PLAN_CT2 T1: a rule-2 castle IN its town - T2c: or apart - hands the town its house and both
    # moat rings - the town lays them out and decides the water: town_castle; else castle_envelope.castle_fit as before)
    from db import town_castle
    fit = town_castle.fit_house(plan, lay, castle_site.served_massing(plan, keep), cs.get("fit_rule"),
                                pre.get("spot") if pre.get("v") == 2 else None)
    # 5. the town drawn ONCE round it, from the blob exactly as it will be read back
    tb = json.loads(json.dumps(tr[0]))
    tb["setting"]["castle"]["fit"] = fit
    tb = json.loads(json.dumps(tb))
    lay_t, hf = town_layout.plan_v2(tid, town_layout.kind_for(tr[1], tb, tr[2]), tb, heightfield=True)
    tj = first_build(plan, town_plan.town_joint(lay_t))
    if tj and pre.get("v") == 2:        # (CT-4) a rule-2 seat: the stamped spot rides the joint through the first visit
        tj = dict(tj, spot=pre.get("spot"), approach_deg=pre.get("approach_deg"))
    mini = town_layout.miniature(lay_t, tr[3], tr[4])
    # 6./7. the writes: the joint, the plan's gate, the ground, then the fit (with the miniature) LAST
    with town_plots._guard():
        if tj:
            _set_joint(conn, fort_id, dict(tj, seat_town_id=tid))     # (keeps `size`: castle_town_ground)
            p2 = castle_plan.load_cached_plan(fort_id)
            sj = ((p2 or {}).get("site") or {}).get("joint")
            if isinstance(sj, dict) and tj.get("gate"):
                c = float(p2["site"]["grounds_size"]) / 2.0
                # ONLY the gate: reserved and junctions stay as solved, so the served lots are the fit's
                lj = castle_site._local_joint(dict(tj), (c, c))
                sj["gate"] = lj["gate"]
                if lj.get("gate_way"):   # (PLAN_CT CT-7, S6) and a rule-2 seat's gate street: the scene's king's road
                    sj["gate_way"] = lj["gate_way"]
                castle_plan._resave_plan(fort_id, p2, "fit gate")
            ts = town_stash(lay_t, tid)      # (PLAN_CT2 T4a) the castle the town laid out: its scene reads it (castle_grounds)
            if ts and isinstance((p2 or {}).get("site"), dict):
                p2["site"]["town_castle"] = ts
                castle_plan._resave_plan(fort_id, p2, "town castle")
        town_layout.write_heightmap(tid, hf)
        _set_fit(conn, tid, fit, mini)
    print(f"[castle_fit] {fort_id}: seat town {tid} fitted (reserve extent {fit.get('extent')})")
    return fit


def town_stash(lay_t, tid, hf_id=None):
    """(PLAN_CT2 T4a) The slice of the town layout's castle feature that castle_grounds reads for the castle's scene
    (`plan["site"]["town_castle"]`): the frame (centre K, turn), the lots, ways, moat record, revetments and floor, all
    in town metres, and the town's id and size (its heightmap file). None unless the town laid the castle out
    (town_castle.lay_grounds: the feature carries `lots`)."""
    cf = next((f for f in (lay_t or {}).get("features") or [] if f.get("kind") == "castle"), None)
    if cf is None or not isinstance(cf.get("lots"), list) or "turn_deg" not in cf:
        return None
    out = {"v": 1, "town_id": tid, "size": lay_t.get("size"), "k": [cf["x"], cf["z"]], "turn_deg": cf["turn_deg"],
           "lots": cf["lots"], "ways": cf.get("ways") or [], "lots_dropped": cf.get("lots_dropped") or [],
           "moat": cf["moat"] if isinstance(cf.get("moat"), dict) else None,
           "revetments": cf.get("revetments") or [], "floor": cf.get("floor") or {}, "keep_door": cf.get("keep_door")}
    if hf_id:
        out["hf_id"] = hf_id      # (PLAN_ESTATES E5a) the ground's file when it is not `<town_id>_heightmap.bin` (an estate's)
    return json.loads(json.dumps(out))


def ensure_stash(conn, fort_id):
    """(PLAN_CT2 T4a) A fitted rule-2 seat whose cached plan holds no town castle yet (fitted before the stash, or a
    plan re-solved since): the town's layout, drawn as it was (its cached one, else plan_v2 on the blob that carries the
    fit), stamped on the plan. Never raises; nothing for a seat the town laid nothing out for."""
    try:
        r = _row(conn, fort_id)
        pre = r[0].get("town_fit_pre") if r else None
        tid = pre.get("seat_town_id") if isinstance(pre, dict) else None
        tr = _row(conn, tid) if tid else None
        cs = _castle_rec(tr[0]) if tr else None
        if cs is None or not (isinstance(cs.get("fit"), dict) and cs["fit"].get("house")):
            return None
        from db import castle_plan
        plan = castle_plan.load_cached_plan(fort_id)
        st = (plan or {}).get("site")
        if not isinstance(st, dict) or (st.get("town_castle") or {}).get("town_id") == tid:
            return None
        from db import generate_on_demand as god
        from db import town_layout
        lay_t = god.load_cached_layout(tid) or town_layout.plan_v2(tid, town_layout.kind_for(tr[1], tr[0], tr[2]), tr[0])
        ts = town_stash(lay_t, tid)
        if ts:
            st["town_castle"] = ts
            castle_plan._resave_plan(fort_id, plan, "town castle")
        return ts
    except Exception as exc:
        print(f"[castle_fit] {fort_id}: no town castle stamped ({type(exc).__name__}: {exc})")
        return None


def fit_fort(conn, fort_id):
    """ensure, never raising: a failure marks the seat town skipped ('failed'), so it draws its ceiling
    square and is saved like any town rather than retried on every visit."""
    try:
        fit = ensure(conn, fort_id)
        if isinstance(fit, dict) and fit.get("house"):
            ensure_stash(conn, fort_id)     # (T4a) the castle's scene reads the town's layout: it is there before the grounds
        return fit
    except Exception as exc:
        print(f"[castle_fit] {fort_id}: fit failed, the town keeps its square ({type(exc).__name__}: {exc})")
        r = _row(conn, fort_id)
        pre = r[0].get("town_fit_pre") if r else None
        tid = pre.get("seat_town_id") if isinstance(pre, dict) else None
        if tid and pending_fort(conn, tid):
            _set_fit(conn, tid, {"v": 1, "skipped": "failed"})
        return None


def fit_town(conn, town_id, blob=None):
    """The player-driven door for a town: fit it first when it is a pending seat (fit_fort)."""
    fid = pending_fort(conn, town_id, blob)
    return fit_fort(conn, fid) if fid else None
