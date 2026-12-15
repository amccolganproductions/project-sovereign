"""SALLY PORT probe (PLAN_SALLY, logs/fit/PLAN_SALLY.md). Phase S1a: the unit-level helpers only (the full probe, the doors
and the capture, lands in phase P):

  A  siege_fort: target_loc a Fortification -> it; an old-shape siege (no target_loc) -> the goal's fort; a County
     node or no node -> None
  B  in_enclosure / the ward latch: the fort's subtree; the castle stage's town node only while the latch names the
     fort, its buildings never; the town stage's whole town subtree; a fortless siege never
  C  siege_exit: free when no siege, from outside, keep -> bailey, inside the town stage; a sally from the keep to
     the open and from the latched bailey to a building; an attacker never rolls; a fortless siege is free
  D  siege_side: a foreign fort is a guest's; the player's own seat fort is a defender's; his war title as attacker
  E  the odds: clamped, heads raise them, dark lowers them, the band is a word and no float leaves sally_view
  F  outside_place: a Settlement/Village, never a County node, the fort's town or a held town
  G  sally_tried: the per-day latch;  in_walls: false with no siege
  H  move_engine._ward_track writes and clears the latch

Headless, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe sally_port_probe
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import war_probe as wp  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
        sys.exit(2)
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine as fe
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    from db import war_engine as we, manpower, war_leaguer as wl
    import move_engine as me
    we._configured["done"] = False
    we.configure(conn)
    one = lambda q, p=None: wp._one(conn, q, p)  # noqa: E731
    d0 = wp._today(conn)
    ctx = we.WarContext(conn, d0)
    pid = we._player_and_titles(conn)[0]
    p_realm = ctx.realm_of_character(pid) if pid else None
    fx = None
    for a, b in sorted(x for x in wp._live_pairs(we, conn, ctx) if p_realm not in (ctx.realm_top(x[0]), ctx.realm_top(x[1]))):
        for g in sorted(ctx.members(ctx.realm_top(b))):
            if ctx._title.get(g, ("",))[0] != "Count":
                continue
            fort, county = we._county_fort(conn, g), manpower.county_of_title(conn, g)
            town = one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Settlement' "
                       "RETURN s.id ORDER BY s.id LIMIT 1", {"c": county or ""})
            if fort and county and town and one("MATCH (f:LocationNode {id: $f}) RETURN f.type", {"f": fort})[0] == "Fortification":
                fx = (a, b, g, fort, county, town[0])
                break
        if fx:
            break
    if not fx:
        check("sally port fixtures (skipped: no cross-realm county with a fort and a town)", True)
        return _end()
    a, b, g, fort, county, town = fx
    print(f"fixture: {a} against {g} (fort {fort}, town {town})")
    war = wp._craft_war(conn, we, "cb_border_raid", a, b, g, "", d0)
    wid = war["id"]

    def set_siege(**kw):
        sg = {"invest_day": d0, "stage": "castle", "town_loc": town, "target_loc": fort, "garrison": 100, "supply": 40}
        sg.update(kw)
        sg = {k: v for k, v in sg.items() if v is not None}
        det = we._det(one("MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wid})[0])
        det["siege"] = sg
        conn.execute("MATCH (w:WarNode {id: $i}) SET w.detail = $d", {"i": wid, "d": json.dumps(det)})
        return next(w for w in we.active_wars(conn) if w["id"] == wid), sg

    def ward(fort_id):
        st = we._load_state(conn)
        st["ward"] = fort_id
        we._save_state(conn, st)

    bld = one("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(c:LocationNode) RETURN c.id ORDER BY c.id LIMIT 1", {"t": town})
    outside = one("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] AND s.id <> $t RETURN s.id ORDER BY s.id LIMIT 1",
                  {"t": town})[0]

    # the fixture town is rule-2 EMBEDDED unless a check says otherwise (the bailey is resolved ONLY by castle_link)
    from db import generate_on_demand as god
    real_god_link, embedded = god.castle_link, [True]
    god.castle_link = lambda c, n: ({"town_id": town, "fort_id": fort} if embedded[0] and n in (town, fort) else None)

    # ---- A. siege_fort
    w1, sg = set_siege()
    check("A target_loc a Fortification -> the fort", wl.siege_fort(conn, sg, w1) == fort)
    w1, sg = set_siege(target_loc=None)
    check("A an old-shape siege (no target_loc) -> the goal's fort", wl.siege_fort(conn, sg, w1) == fort)
    check("A a County node is no fort", wl.siege_fort(conn, {"target_loc": county}, w1) is None)
    check("A an empty siege is no fort", wl.siege_fort(conn, {}, {"goal_title": ""}) is None)

    # ---- B. the enclosure and the ward latch (castle stage)
    w1, sg = set_siege()
    ward("")
    check("B the fort is inside", wl.in_enclosure(conn, w1, sg, fort))
    check("B the town node without the latch is not", not wl.in_enclosure(conn, w1, sg, town))
    ward(fort)
    check("B the town node with the latch names the bailey", wl.in_enclosure(conn, w1, sg, town))
    check("B a town building never (castle stage)", not bld or not wl.in_enclosure(conn, w1, sg, bld[0]))
    check("B another place is outside", not wl.in_enclosure(conn, w1, sg, outside))
    w2, sg2 = set_siege(stage="town")
    check("B the town stage: the town and its buildings", wl.in_enclosure(conn, w2, sg2, town)
          and (not bld or wl.in_enclosure(conn, w2, sg2, bld[0])))
    w3, sg3 = set_siege(target_loc=county)
    check("B a fortless siege has no enclosure", not wl.in_enclosure(conn, w3, sg3, fort))

    # ---- C. siege_exit (the player is a guest of this foreign war)
    set_siege(); ward("")
    check("C a siege and src outside: free", wl.siege_exit(conn, outside, None) is None)
    r = wl.siege_exit(conn, fort, outside)
    check("C the keep to the open is a sally", bool(r) and r["why"] == "sally" and r["fort"] == fort and r["war_id"] == wid
          and r["side"] == "guest" and r["stage"] == "castle", str(r))
    check("C keep -> bailey (the town node) is inside", wl.siege_exit(conn, fort, town) is None)
    ward(fort)
    check("C the latched bailey to a building is a sally", not bld or wl.siege_exit(conn, town, bld[0]) is not None)
    check("C the latched bailey back to the keep is free", wl.siege_exit(conn, town, fort) is None)
    set_siege(stage="town"); ward("")
    check("C town stage: fort <-> town and buildings are free", wl.siege_exit(conn, fort, town) is None
          and (not bld or wl.siege_exit(conn, town, bld[0]) is None))
    check("C town stage: out of the town is a sally", wl.siege_exit(conn, town, outside) is not None)
    set_siege(target_loc=county)
    check("C a fortless siege is free", wl.siege_exit(conn, fort, outside) is None)
    set_siege(fallen_day=d0)
    check("C a fallen siege is free", wl.siege_exit(conn, fort, outside) is None)
    top = [we._player_war_title(conn)[1]] if we._player_war_title(conn)[1] else []
    if top:
        conn.execute("MATCH (w:WarNode {id: $i}) SET w.attacker_title = $t", {"i": wid, "t": top[0]})
        set_siege()
        check("C the besieger never rolls", wl.siege_exit(conn, fort, outside) is None)
        conn.execute("MATCH (w:WarNode {id: $i}) SET w.attacker_title = $t", {"i": wid, "t": a})

    # ---- D. sides
    w1, sg = set_siege()
    det = we._det(w1["detail"])
    check("D a foreign fort, no part in the war: guest", wl.siege_side(conn, w1, det, sg, fort) == "guest")
    own = None
    try:
        from db import knights
        top_t = knights.top_title_of(conn, pid)
        own = knights.seat_fort_of(conn, top_t, holder_cid=pid) if top_t else None
    except Exception:
        own = None
    if own:
        check("D his own seat fort besieged: defender", wl.siege_side(conn, w1, det, dict(sg, target_loc=own), own) == "defender")
    if top:
        check("D his war title as attacker", wl.siege_side(conn, dict(w1, attacker_title=top[0]), det, sg, fort) == "attacker")

    # ---- E. odds and band
    p1, p4 = wl.sally_odds(conn, w1, 1, dark=False), wl.sally_odds(conn, w1, 4, dark=False)
    pd = wl.sally_odds(conn, w1, 1, dark=True)
    check("E odds are clamped", all(wl.SALLY_MIN <= x <= wl.SALLY_MAX for x in (p1, p4, pd)), f"{p1} {p4} {pd}")
    check("E more heads raise the odds", p4 > p1 or p1 >= wl.SALLY_MAX - 1e-9, f"{p1} {p4}")
    check("E the dark lowers them", pd < p1 or p1 <= wl.SALLY_MIN + 1e-9, f"{p1} {pd}")
    check("E the band is a word and a line", all(isinstance(x, str) and x for x in wl.sally_band(p1)))
    check("E bands rise with the chance", [wl.sally_band(x)[0] for x in (0.1, 0.3, 0.6, 0.85)] == ["slight", "real", "heavy", "grave"])
    view = wl.sally_view(conn, w1, fort, 3)
    check("E the view carries a band and no number", set(view) == {"band", "line", "fort_name", "out_to", "out_to_name"}
          and not any(isinstance(v, float) for v in view.values()), str(view))

    # ---- F. outside_place
    o = wl.outside_place(conn, fort)
    ot = one("MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": o})[0] if o else None
    check("F a real place, never a County node", o is not None and ot in ("Settlement", "Village"), f"{o} {ot}")
    check("F not the fort's own town", o != town)
    det = we._det(one("MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wid})[0])
    det["occupied_settlements"] = {o: {"fort": fort}}
    conn.execute("MATCH (w:WarNode {id: $i}) SET w.detail = $d", {"i": wid, "d": json.dumps(det)})
    check("F not a town the besieger holds", wl.outside_place(conn, fort) != o)

    # ---- G. the latch and in_walls
    check("G not tried at first", not wl.sally_tried(conn, wid, d0))
    wl.mark_sally_tried(conn, wid, d0)
    check("G tried today, free tomorrow", wl.sally_tried(conn, wid, d0) and not wl.sally_tried(conn, wid, d0 + 1))
    check("G in_walls is false with no siege on the player", not wl.in_walls(conn))

    # ---- I. review fixes: no link, no bailey
    set_siege(town_loc=""); ward(fort); embedded[0] = False
    check("I lone castle (no town_loc, no link): a village is a sally, not free", wl.siege_exit(conn, fort, outside) is not None)
    check("I lone castle: no town node is inside", not wl.in_enclosure(conn, w1, {"town_loc": "", "target_loc": fort}, outside))
    set_siege(); ward("")
    check("I joined castle NOT embedded: fort -> town at castle stage rolls", wl.siege_exit(conn, fort, town) is not None)
    set_siege(stage="town")
    check("I joined castle not embedded, town stage: fort <-> town free", wl.siege_exit(conn, fort, town) is None)
    embedded[0] = True
    wl.mark_sally_tried(conn, wid, 0)
    check("I sally_tried works on day 0", wl.sally_tried(conn, wid, 0))
    wl.mark_sally_tried(conn, wid, 5)
    check("I old latch days pruned", not wl.sally_tried(conn, wid, 0))
    check("I heads raise odds from the floor", wl.sally_odds(conn, w1, 30, dark=True) >= wl.sally_odds(conn, w1, 1, dark=True))
    cmd = (we._hosts_of(conn, wid).get("attacker") or {}).get("commander_cid")
    if cmd:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": cmd})
        check("I a dead commander is no searcher", wl._searcher(conn, w1) != cmd)
    if pid:
        real_pt = we._player_and_titles
        we._player_and_titles = lambda c: (pid, [g])
        try:
            check("I a held county's fort is a defender's", wl.siege_side(conn, w1, we._det(w1["detail"]), sg, fort) == "defender")
        finally:
            we._player_and_titles = real_pt

    # ---- H. move_engine._ward_track
    me.configure(conn, lambda: {})
    real_link = me.castle_link
    me.castle_link = lambda n: {"town_id": town, "fort_id": fort} if n == town else None
    try:
        ward("")
        me._ward[0] = None
        me._ward_track(fort, town)
        check("H keep -> town node latches the fort", wl.ward_of(conn) == fort)
        me._ward_track(town, fort)
        check("H any other move clears it", wl.ward_of(conn) == "")
        me._ward_track(outside, town)
        check("H a street walk onto the town node does not latch", wl.ward_of(conn) == "")
        me._ward_track(fort, town)
        me._ward_track(town, town)
        check("H a same-node re-placement keeps the latch", wl.ward_of(conn) == fort)
        me.forget_player()
        check("H forget_player drops the cached latch", me._ward[0] is None)
    finally:
        me.castle_link = real_link
        god.castle_link = real_god_link

    # ---- J. S1b: capture, teardown, the headless placer, release outside the lines
    if pid:
        from db import idle_engine as ie, war_field as wf
        import player_api
        fort2 = one("MATCH (f:LocationNode) WHERE f.type = 'Fortification' AND f.id <> $f RETURN f.id ORDER BY f.id LIMIT 1",
                    {"f": fort})
        fort2 = fort2[0] if fort2 else None
        w1, sg = set_siege(); ward("")
        st = we._load_state(conn)
        real_cf, real_ps = we._county_fort, player_api.primary_seat
        edge = lambda: one("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) RETURN p.war_id", {"c": pid})  # noqa: E731
        loc = lambda: (one("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": pid}) or [None])[0]  # noqa: E731
        try:
            we._county_fort = lambda c, t: None if t == a else real_cf(c, t)
            check("J no captor fort: turned back, nothing touched", wl.sally_capture(conn, w1, d0, st) is None
                  and not edge() and not st.get("captivity"))
            we._county_fort = lambda c, t: county if t == a else real_cf(c, t)   # a County node is no captor fort
            st = we._load_state(conn)
            check("J a County node is no captor fort: turned back", wl.sally_capture(conn, w1, d0, st) is None and not edge())
            real_pt = we._player_and_titles
            we._player_and_titles = lambda c: (pid, [a])
            we._county_fort = lambda c, t: fort2 or real_cf(c, t)
            check("J a self-capture (the besieger's title is his own) is turned back, nothing touched",
                  wl.sally_capture(conn, w1, d0, st) is None and not edge() and not st.get("captivity"))
            we._player_and_titles = real_pt
            if fort2:
                from db import pose_book as pb
                we._county_fort = lambda c, t: fort2 if t == a else real_cf(c, t)
                ward(fort); st = we._load_state(conn)   # a stale latch from the bailey
                me._conn, me._get_locations, me._pid_cache = None, None, None   # no configure: probes and replay
                ie._note("sally_probe_tail")["follow"] = {"is_player": True, "t_cid": pid}
                ie._note("sally_probe_leader")["lead"] = {"t_cid": pid, "dest": fort, "dest_name": "Keep", "seeker_name": "Guide"}
                _bk = pb._load(conn)
                _bk[pid] = {"room": fort, "station": "sally_probe_seat", "stance": "seated", "until": None}
                pb._save(conn, _bk)
                r = wl.sally_capture(conn, w1, d0, st)
                check("J a defender caught is a captive at the captor's fort", bool(r) and r["captive"] and r["fort"] == fort2
                      and edge() and edge()[0] == wid and loc() == fort2, str(r))
                check("J the ward latch is cleared by the capture", wl.ward_of(conn) == "" and me._ward[0] in ("", None))
                check("J the headless placer fills both stores", (me._get_locations() or {}).get(pid) == fort2)
                check("J the state carries the captivity (captor, 30-day cap)", (we._load_state(conn).get("captivity") or {}).get(
                    "captor_top") == a)
                check("J his tails are ended", "sally_probe_tail" not in ie.player_tails(parked=True))
                check("J the moved departure teardown ends his leaders and releases pose_book",
                      "sally_probe_leader" not in ie.player_leaders() and pid not in pb._load(conn))
                check("J a second catch while held is turned back", wl.sally_capture(conn, w1, d0, we._load_state(conn)) is None)
                # the release: his seat (the besieged fort) -> a real place outside the lines, never a County node
                player_api.primary_seat = lambda c, p: (g, county)
                we._county_fort = real_cf
                w1, sg = set_siege()
                st = we._load_state(conn)
                st["ward"] = fort   # a stale caller dict: the release must clear it, and the caller's save must carry that
                wf.captivity_release(conn, d0 + 40, st)
                we._save_state(conn, st)
                check("J the ward latch is clear after release + the caller's save", wl.ward_of(conn) == "")
                o2, expect = loc(), wl.outside_place(conn, fort)
                t2 = one("MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": o2 or ""})
                check("J released with the seat still besieged: outside the lines, never a County node",
                      o2 == expect and bool(t2) and t2[0] in ("Settlement", "Village") and o2 != fort, f"{o2} {expect}")
                check("J ...and in both stores", (me._get_locations() or {}).get(pid) == o2)
                # the unbesieged release: placed through the placer, both stores, on the fort itself
                we._county_fort = lambda c, t: fort2 if t == a else real_cf(c, t)
                st = we._load_state(conn)
                check("J recaptured for the unbesieged release", bool(wl.sally_capture(conn, w1, d0 + 41, st)) and edge())
                we._county_fort = real_cf
                real_ls = wl._live_sieges
                wl._live_sieges = lambda c: []
                try:
                    wf.captivity_release(conn, d0 + 90, st)
                finally:
                    wl._live_sieges = real_ls
                check("J released unbesieged: on his own fort in BOTH stores",
                      loc() == fort and (me._get_locations() or {}).get(pid) == fort, f"{loc()}")
            # the carry-over: a county the enemy holds is no free ground
            conn.execute("MATCH (t:TitleNode {id: $g}), (u:TitleNode {id: $a}) CREATE (t)-[:OCCUPIED_BY {war_id: $w, since_day: $d}]->(u)",
                         {"g": g, "a": a, "w": wid, "d": d0})
            o3 = wl.outside_place(conn, fort)
            check("J outside_place skips an enemy-held county", o3 is None or county not in wl._ancestry(conn, o3), str(o3))
            conn.execute("MATCH (:TitleNode {id: $g})-[o:OCCUPIED_BY]->(:TitleNode) DELETE o", {"g": g})
        finally:
            we._county_fort, player_api.primary_seat = real_cf, real_ps
        # ---- K. S1c: the journey doors (travel_api._build_plan / plan_confirm / travel_set_out)
        import tick_engine
        import travel_api as ta
        from fastapi import HTTPException
        from db import heir_travel, trade_engine as te
        from db.travel_routing import RouteEngine
        player_api.configure(conn, None, get_room=lambda k: None, set_room=lambda *x: None)
        engine = RouteEngine(conn)
        ta.configure(conn, engine, set_room=lambda *x: None, enrich=lambda cid: None)
        # reset J's captivity; stand him on the fort again, a guest of the foreign war
        conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": pid})
        st = we._load_state(conn)
        st["captivity"] = None
        st["sally_tried"] = {}
        we._save_state(conn, st)
        w1, sg = set_siege(); ward("")
        heir_travel.place_player_headless(conn, pid, fort, reason="probe K")
        gold = lambda: int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": pid})[0])  # noqa: E731
        stress = lambda: int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": pid})[0])  # noqa: E731
        out_to = wl.outside_place(conn, fort) or outside
        registered = []

        class _Stop(Exception):
            pass

        def _reg(row):
            registered.append(row)
            raise _Stop()

        def pend(cost=50, at=None, mode="foot", extra=None):
            row = {"char_id": pid, "from": fort, "to": out_to, "mode": mode, "trip_id": "t_sally",
                   "party": {"leader": pid, "companions": [], "knights": [], "guards": [], "carriage": False}}
            ta._save_pending({"row": row, "trip_id": "t_sally", "to_name": "Out", "depart_at": 0, "gold_cost": cost,
                              "muster": {"kind": "node", "node": at or fort, "name": "Walls"}, **(extra or {})})
            return row

        def call(fn, *args):
            try:
                return fn(*args), None
            except HTTPException as e:
                return None, e
            except _Stop:
                return "departed", None

        def codes(e):
            return (e.status_code, (e.detail or {}).get("reason")) if e else None

        # the planner: the band is read at the top and rides on every reply, a trivial one included
        pb = ta.PlanBody(target_id=out_to, mode="horse")
        pl = None
        try:
            pl = ta._build_plan(pb)
        except HTTPException as e:
            check("K a besieged plan builds (not refused)", False, str(e.detail))
        if pl is not None:
            sv = pl.get("sally")
            check("K the plan carries the band, never a number", bool(sv) and set(sv) == {"band", "line", "fort_name", "out_to", "out_to_name"}
                  and isinstance(sv["band"], str), str(sv))
            check("K a horse plan is forced to foot", pl["mode"] == "foot")
            g0 = gold()
            ta._save_pending(None)
            r, e = call(ta.plan_confirm, pb)
            check("K plan_confirm without the flag: 423 sally, nothing mutated",
                  codes(e) == (423, "sally_confirm") and ta._load_pending() is None and gold() == g0 and not wl.sally_tried(conn, wid, d0),
                  str(codes(e)))
        real_simple, real_route, real_bi = player_api.simple_trip, engine.get_route_between, ta.travel_model.build_itinerary
        try:
            player_api.simple_trip = lambda *args, **k: {"simple": True, "minutes": 5}
            engine.get_route_between = lambda *args, **k: {"success": True, "total_time_minutes": 5, "segments": []}
            ta.travel_model.build_itinerary = lambda *args, **k: {"legs": [], "path": [], "tolls": []}
            tp = ta._build_plan(pb)
            check("K the trivial reply carries the band too", tp.get("trivial") and bool((tp.get("sally") or {}).get("band")), str(tp))
            pv = ta.plan_preview(pb)
            check("K the trivial preview carries the band", pv.get("trivial") and bool((pv.get("sally") or {}).get("band")))
        except Exception as exc:
            check("K trivial plan", False, repr(exc))
        finally:
            player_api.simple_trip, engine.get_route_between, ta.travel_model.build_itinerary = real_simple, real_route, real_bi
        # no siege: no band field at all (replies unchanged)
        conn.execute("MATCH (w:WarNode {id: $i}) SET w.status = 'ended'", {"i": wid})
        pn = ta._build_plan(pb)
        check("K no siege: no sally, the old mode", not pn.get("sally") and pn["mode"] == "horse")
        conn.execute("MATCH (w:WarNode {id: $i}) SET w.status = 'raging'", {"i": wid})
        set_siege()

        # set_out: the commit
        real_h01, real_reg, real_lots = we.h01, tick_engine.register_journey, te.carried_lots
        tick_engine.register_journey = _reg
        try:
            row = pend()
            r, e = call(ta.travel_set_out, None)
            check("K set_out without the flag: 423 sally_confirm, no mutation, no roll", codes(e) == (423, "sally_confirm")
                  and ta._load_pending() is not None and row["mode"] == "foot" and not wl.sally_tried(conn, wid, d0)
                  and not registered, str(codes(e)))
            check("K ...the 423 carries a band word only", e is not None and isinstance(((e.detail or {}).get("sally") or {}).get("band"), str)
                  and set(e.detail["sally"]) == {"band", "line", "fort_name", "out_to", "out_to_name"})
            # refusals come BEFORE the question: a retry latch, an open leaguer scene, a mounted trip priced before the siege
            wl.mark_sally_tried(conn, wid, d0)
            r, e = call(ta.travel_set_out, None)
            check("K sally_tried is refused before sally_confirm is asked", codes(e) == (423, "sally_tried"), str(codes(e)))
            st = we._load_state(conn)
            st["sally_tried"] = {}
            st["leaguer"] = {"day": d0, "phase": "esc_station", "done": False}
            we._save_state(conn, st)
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K an open leaguer scene refuses the sally before any roll", codes(e) == (423, "scene_open")
                  and not wl.sally_tried(conn, wid, d0) and ta._load_pending() is not None and not registered, str(codes(e)))
            st = we._load_state(conn)
            st["leaguer"] = None
            we._save_state(conn, st)
            pend(mode="horse")
            gm = gold()
            r, e = call(ta.travel_set_out, ta.SetOutBody())
            check("K a trip confirmed on a horse before the siege: 423 sally_confirm offering the on-foot replan, nothing rolled",
                  codes(e) == (423, "sally_confirm") and (e.detail or {}).get("afoot_replan") is True
                  and not wl.sally_tried(conn, wid, d0) and ta._load_pending() is not None, str(codes(e)))
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K ...confirmed: the trip is cancelled (refunded) for an afoot replan, nothing rolled, no soft-lock",
                  isinstance(r, dict) and r.get("replan_afoot") is True and ta._load_pending() is None
                  and not wl.sally_tried(conn, wid, d0) and not registered, str(r or codes(e)))
            pend()
            te.carried_lots = lambda c, p: [{"id": "x"}]
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K carried trade lots: refused before any roll", codes(e) == (423, "no_cart")
                  and not wl.sally_tried(conn, wid, d0) and ta._load_pending() is not None)
            te.carried_lots = real_lots
            # not caught: departs on foot
            we.h01 = lambda k: 0.99
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K not caught: the trip departs, on foot", r == "departed" and registered
                  and registered[-1]["mode"] == "foot" and not registered[-1]["party"]["carriage"], str(codes(e)))
            check("K one roll a day: the latch is set", wl.sally_tried(conn, wid, d0))
            ta._save_pending(None)
            registered.clear()
            pend()
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K a second try the same day is refused, no second roll", codes(e) == (423, "sally_tried") and not registered)
            # caught as a guest: turned back, refunded in full, nothing registered, stress
            st = we._load_state(conn)
            st["sally_tried"] = {}
            we._save_state(conn, st)
            we.h01 = lambda k: 0.0
            g0, s0 = gold(), stress()
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K a guest caught is turned back (no captivity), refunded, no journey, stressed",
                  isinstance(r, dict) and r["caught"]["captive"] is False and r["caught"]["line"] and not registered
                  and ta._load_pending() is None and gold() == g0 + 50 and stress() > s0 and not edge(), str(r or codes(e)))
            check("K ...he stays inside and the latch holds", loc() == fort and wl.sally_tried(conn, wid, d0))
            # the barn's share of the provisions comes back too
            from db import econ as _econ
            st = we._load_state(conn)
            st["sally_tried"] = {}
            we._save_state(conn, st)
            pend(extra={"barn_draw": {"fort_id": fort, "pd": 100}, "barn_fort": fort})
            b0 = _econ.barn_food_pd(_econ.load(conn), fort)
            r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            check("K a caught trip returns the barn draw", isinstance(r, dict) and _econ.barn_food_pd(_econ.load(conn), fort) > b0,
                  str(r or codes(e)))
            # caught as a defender: a captive at the besieger's fort
            st = we._load_state(conn)
            st["sally_tried"] = {}
            we._save_state(conn, st)
            pend()
            real_pt2 = we._player_and_titles
            we._player_and_titles = lambda c: (pid, [g])
            we._county_fort = lambda c, t: fort2 if (t == a and fort2) else real_cf(c, t)
            g0 = gold()
            try:
                r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
            finally:
                we._player_and_titles = real_pt2
            if fort2:
                check("K a defender caught is a captive, refunded, no journey, pending gone",
                      isinstance(r, dict) and r["caught"]["captive"] is True and not registered and ta._load_pending() is None
                      and gold() == g0 + 50 and bool(edge()) and loc() == fort2, str(r or codes(e)))
                pend(at=fort2)
                r, e = call(ta.travel_set_out, ta.SetOutBody(sally_confirm=True))
                check("K a captive is refused at set_out before anything", codes(e) == (423, "captive") and not registered)
                st = we._load_state(conn)
                st["captivity"] = None
                st["sally_tried"] = {}
                we._save_state(conn, st)
                conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": pid})
            # re-entry: a planned destination inside the enclosure, from outside, is refused
            we._county_fort = real_cf
            ta._save_pending(None)
            heir_travel.place_player_headless(conn, pid, out_to, reason="probe K outside")
            w1, sg = set_siege()
            r, e = call(ta._build_plan, ta.PlanBody(target_id=fort, mode="horse"))
            check("K re-entry into the besieged enclosure is refused (besieged_in)", codes(e) == (423, "besieged_in"), str(codes(e)))
            row = pend()
            row["to"] = fort
            ta._save_pending({"row": row, "trip_id": "t_sally", "to_name": "Home", "depart_at": 0, "gold_cost": 0,
                              "muster": {"kind": "node", "node": out_to, "name": "Out"}})
            r, e = call(ta.travel_set_out, None)
            check("K ...and at set_out for a trip planned before the siege", codes(e) == (423, "besieged_in"), str(codes(e)))
            # L: the LIVE journey (S1d): continue and autopilot share one door; auto halts; amend re-entry
            from db import journey_runtime as jr
            conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": pid})
            st = we._load_state(conn)
            st["captivity"] = None
            st["sally_tried"] = {}
            we._save_state(conn, st)
            ward("")
            heir_travel.place_player_headless(conn, pid, fort, reason="probe L")
            set_siege()
            lj = {"v": 2, "is_player": True, "char_id": pid, "from": fort, "to": out_to, "mode": "foot", "state": "at_stop",
                  "leg_index": 0, "auto": False, "provisions": 5, "trip_id": "t_live",
                  "party": {"leader": pid, "companions": [], "knights": [], "guards": [], "carriage": False},
                  "itinerary": [{"stop": {"type": "settlement", "poi_id": fort, "name": "Home"}, "m1": 100},
                                {"stop": {"type": "arrive"}, "m1": 200}]}
            saved = []
            real_pj, real_sj, real_lj = ta._player_journey, tick_engine._save_journeys, tick_engine._load_journeys
            ta._player_journey = lambda: lj
            tick_engine._load_journeys = lambda: [lj]
            tick_engine._save_journeys = lambda rows: saved.append(rows)
            try:
                we.h01 = lambda k: 0.99
                for name, fn, mk in (("continue", ta.travel_continue, lambda c: ta.ContinueBody(sally_confirm=c)),
                                     ("autopilot", ta.travel_autopilot, lambda c: ta.AutopilotBody(on=True, sally_confirm=c))):
                    r, e = call(fn, mk(False))
                    check(f"L {name} out of a besieged stop without the flag: 423 sally_confirm, no mutation, auto unchanged",
                          codes(e) == (423, "sally_confirm") and isinstance(((e.detail or {}).get("sally") or {}).get("band"), str)
                          and not wl.sally_tried(conn, wid, d0) and lj["auto"] is False and lj["state"] == "at_stop", str(codes(e)))
                lj["mode"] = "horse"
                r, e = call(ta.travel_continue, ta.ContinueBody(sally_confirm=False))
                check("L a horse journey is offered the sally ON FOOT (423 sally_confirm naming the horses), nothing rolled",
                      codes(e) == (423, "sally_confirm") and "horses" in str((e.detail or {}).get("message"))
                      and not wl.sally_tried(conn, wid, d0), str(codes(e)))
                lj["mode"] = "foot"
                # caught as a guest: journey dropped, party unstashed, turned back, one roll, no refund
                we.h01 = lambda k: 0.0
                g0, s0 = gold(), stress()
                lj["stash_rooms"] = {}
                r, e = call(ta.travel_continue, ta.ContinueBody(sally_confirm=True))
                check("L continue caught (guest): journey dropped, turned back, stressed, latch set, no refund",
                      isinstance(r, dict) and r.get("journey_ended") and r["caught"]["captive"] is False and saved
                      and all(x.get("char_id") != pid for x in saved[-1]) and "stash_rooms" not in lj
                      and wl.sally_tried(conn, wid, d0) and gold() == g0 and stress() > s0, str(r or codes(e)))
                r, e = call(ta.travel_autopilot, ta.AutopilotBody(on=True, sally_confirm=True))
                check("L the same day the autopilot door is refused too (one roll a day)", codes(e) == (423, "sally_tried")
                      and lj["auto"] is False, str(codes(e)))
                # not caught: the door returns None (the journey goes on); the latch is set
                st = we._load_state(conn)
                st["sally_tried"] = {}
                we._save_state(conn, st)
                we.h01 = lambda k: 0.99
                saved.clear()
                check("L not caught: the shared door lets the journey on and drops nothing",
                      ta._journey_door(lj, True) is None and not saved and wl.sally_tried(conn, wid, d0))
                # an auto journey halts, auto off, at a stop inside the enclosure; none rolls
                st["sally_tried"] = {}
                we._save_state(conn, st)
                lj["auto"] = True
                ev = []
                halted = jr.siege_halts_auto(conn, lj, lj["itinerary"][0], ev)
                check("L an auto journey halts with auto OFF at a stop inside the enclosure, never rolling",
                      halted and lj["auto"] is False and ev and not wl.sally_tried(conn, wid, d0), str(ev))
                # entering: a stop outside, the next inside = refused for a non-attacker
                heir_travel.place_player_headless(conn, pid, out_to, reason="probe L out")
                lj2 = dict(lj, **{"to": fort, "from": out_to, "itinerary": [{"stop": {"type": "camp"}, "m1": 100},
                                                                           {"stop": {"type": "arrive"}, "m1": 200}]})
                r, e = call(ta._journey_door, lj2, True)
                check("L continuing a journey INTO the enclosure is refused (besieged_in)", codes(e) == (423, "besieged_in"), str(codes(e)))
                # amend into the leaguer
                lj["state"] = "at_stop"
                lj["itinerary"] = [{"stop": {"type": "settlement", "poi_id": out_to, "name": "Out"}, "m0": 0, "f0": 0.0, "m1": 100, "f1": 0.5},
                                {"stop": {"type": "arrive"}, "m0": 100, "f0": 0.5, "m1": 200, "f1": 1.0}]
                lj["to"] = out_to
                r, e = call(ta._build_amend, ta.AmendBody(target_id=fort))
                check("L amend into the besieged enclosure is refused (besieged_in)", codes(e) == (423, "besieged_in"), str(codes(e)))
                # no siege: nothing changes
                conn.execute("MATCH (w:WarNode {id: $i}) SET w.status = 'ended'", {"i": wid})
                lj["auto"] = True
                check("L no siege: the auto journey is never halted and no door stands",
                      not jr.siege_halts_auto(conn, lj, lj["itinerary"][0], []) and lj["auto"] is True
                      and ta._journey_door(lj, False) is None)
            finally:
                ta._player_journey, tick_engine._save_journeys, tick_engine._load_journeys = real_pj, real_sj, real_lj
        finally:
            we.h01, tick_engine.register_journey, te.carried_lots = real_h01, real_reg, real_lots
            we._county_fort = real_cf
            ta._save_pending(None)
        # ---- M. S1e: the on-foot doors (walk_door: player_travel + room travel), passage by place, the WarBar guard
        real_h01m, real_lots_m = we.h01, te.carried_lots
        # M walks keep -> bailey: the fixture town must be the fort's rule-2 bailey again (H restored the real
        # castle_link, and the fixture fort and town are not embedded in every world)
        god.castle_link = lambda c, n: ({"town_id": town, "fort_id": fort} if n in (town, fort) else None)
        try:
            st = we._load_state(conn)
            st["captivity"], st["sally_tried"] = None, {}
            we._save_state(conn, st)
            conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": pid})
            te.carried_lots = lambda c, p: []
            we.h01 = lambda k: 0.99
            conn.execute("MATCH (w:WarNode {id: $i}) SET w.status = 'raging'", {"i": wid})   # L ended the war: re-seed
            w1, sg = set_siege(); ward("")
            heir_travel.place_player_headless(conn, pid, fort, reason="probe M")
            from db import war_field as wf_m
            real_tr = wf_m.travel_refused
            wf_m.travel_refused = lambda c: True      # a captive: keep -> bailey passes, bailey -> town / village does not
            try:
                r, e = call(ta.walk_door, fort, town, True)
                ward(fort)
                r2, e2 = call(ta.walk_door, town, out_to, True)
                check("M a captive: keep -> bailey passes, bailey -> a village is 423 captive (no two-click escape)",
                      r is None and e is None and codes(e2) == (423, "captive"), str((codes(e), codes(e2))))
                ward("")
            finally:
                wf_m.travel_refused = real_tr
            r, e = call(ta.walk_door, fort, out_to, False)
            check("M keep -> a village without the flag: 423 sally_confirm, a band, no roll, no mutation",
                  codes(e) == (423, "sally_confirm") and isinstance(((e.detail or {}).get("sally") or {}).get("band"), str)
                  and not wl.sally_tried(conn, wid, d0), str(codes(e)))
            r, e = call(ta.walk_door, fort, town, False)
            check("M keep -> bailey (the town node) never rolls or asks", r is None and e is None and not wl.sally_tried(conn, wid, d0))
            ward(fort)
            r, e = call(ta.walk_door, fort, out_to, True)
            check("M confirmed and not caught: the door opens, one roll marked, the ward latch cleared",
                  r is None and e is None and wl.sally_tried(conn, wid, d0) and wl.ward_of(conn) == "", str((r, codes(e))))
            r, e = call(ta.walk_door, fort, out_to, True)
            check("M the same day: sally_tried refuses, no second roll", codes(e) == (423, "sally_tried"), str(codes(e)))
            st = we._load_state(conn)
            st["sally_tried"] = {}
            we._save_state(conn, st)
            we.h01 = lambda k: 0.0
            r, e = call(ta.walk_door, fort, out_to, True)
            check("M caught (a guest): turned back, 200 {ok, caught: {line, captive: False}}, he does not move",
                  isinstance(r, dict) and r.get("ok") and r["caught"]["captive"] is False and bool(r["caught"]["line"])
                  and loc() == fort, str(r or codes(e)))
            we.h01 = lambda k: 0.99
            heir_travel.place_player_headless(conn, pid, out_to, reason="probe M out")
            r, e = call(ta.walk_door, out_to, fort, True)
            check("M a village -> the besieged keep: 423 besieged_in, never a roll", codes(e) == (423, "besieged_in"), str(codes(e)))
            r, e = call(ta.walk_door, out_to, outside, True)
            check("M a free walk outside any enclosure passes", r is None and e is None)
            set_siege(stage="town")
            shut_town = wl.siege_exit(conn, town, None) is not None
            set_siege()
            check("M passage by place: the town stage shuts the port, the castle stage does not",
                  shut_town and wl.siege_exit(conn, town, None) is None)
            # the WarBar guard: outside an invested unfallen siege = no chip; inside, a storm-phase, fallen, fortless = none
            w1, sg = set_siege()
            check("M outside the walls: the leaguer guard stands", wl._outside_own_walls(conn, sg, w1))
            heir_travel.place_player_headless(conn, pid, fort, reason="probe M in")
            check("M inside the walls: no guard", not wl._outside_own_walls(conn, sg, w1))
            heir_travel.place_player_headless(conn, pid, out_to, reason="probe M out")
            check("M a storm-phase (no siege), a fallen siege, a fortless siege: no guard",
                  not wl._outside_own_walls(conn, None, w1) and not wl._outside_own_walls(conn, dict(sg, fallen_day=d0), w1)
                  and not wl._outside_own_walls(conn, dict(sg, target_loc=county), set_siege(target_loc=county)[0]))
            conn.execute("MATCH (w:WarNode {id: $i}) SET w.status = 'ended'", {"i": wid})
            r, e = call(ta.walk_door, fort, out_to, False)
            check("M no siege: every walk passes untouched", r is None and e is None)
        finally:
            we.h01, te.carried_lots = real_h01m, real_lots_m
            god.castle_link = real_god_link
    return _end()


def _end():
    print(f"=== {len(PASSED)} passed, {len(FAILED)} failed ===")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
