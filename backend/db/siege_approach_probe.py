"""SIEGE APPROACH probe (town-layout epic, package P11b, 2026-11-16; db/host_orders.py approach_options /
build_order / ai_approach, db/war_leaguer.py walk_refused, db/war_view.py siege_fields, db/war_engine.py
_rich_site_f; logs/townlay/PLAN_E.md R12, section 4; revplan_P7_argon.json M6).

The testbed predates seat forms, so this probe STAMPS its copy as siege_stages_probe does. Checks:

  A  the order offers "the town" or "the outer gate" only at a JOINED castle above a walled, untaken town whose
     curtain stands; build_order takes the outer gate only there, defaults to the town, refuses a bogus way,
     and a stance change keeps the outer gate while it is still there (else falls back to the town)
  B  the AI's way in: a stone wall and a strong host -> the outer gate; a ditch -> the town; a weak host -> the
     town; the same war and week decide the same way; the formula is the named constants'; an invested siege
     is never re-ordered
  C  the walk gate: nothing while no siege stands; the town held by the besieger bars the defender's side (and
     anyone else inside) both ways, rooms included, and the besieger only into the castle; a fallen castle
     bars nothing; in the town stage the defender walks the enclosure, the besieger is shut out
  D  the war view as data: no siege -> None; the stage, the way in, the town's name and its fall day
  E  the war-target weight moves the declaration's p by its constants only (1.0 with no rich site known)

Headless, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe siege_approach_probe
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
    from db import war_engine as we, manpower, host_orders as ho, war_leaguer as wl, war_view as wv, sites
    we._configured["done"] = False
    we.configure(conn)
    one = lambda q, p=None: wp._one(conn, q, p)  # noqa: E731

    def blob(lid):
        r = one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid})
        return json.loads(r[0]) if r and r[0] else {}

    def set_blob(lid, b):
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": lid, "b": json.dumps(b)})

    def stamp(fort, town, form, walled, curtain=True, level=2):
        fb = blob(fort)
        fb.update(seat_form=form, seat_town_id=town, walled_at_birth=bool(curtain))
        set_blob(fort, fb)
        tb = blob(town)
        tb.update(walls_built=bool(walled), wall_level=int(level) if walled else 0)
        set_blob(town, tb)

    d0 = wp._today(conn)
    ctx = we.WarContext(conn, d0)
    pid = we._player_and_titles(conn)[0]
    p_realm = ctx.realm_of_character(pid) if pid else None
    pairs = [(x, y) for (x, y) in wp._live_pairs(we, conn, ctx)
             if p_realm not in (ctx.realm_top(x), ctx.realm_top(y))]
    fx = None
    for a, b in sorted(pairs):
        for g in sorted(ctx.members(ctx.realm_top(b))):
            if ctx._title.get(g, ("",))[0] != "Count":
                continue
            fort, county = we._county_fort(conn, g), manpower.county_of_title(conn, g)
            town = one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                       "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1", {"c": county or ""})
            if fort and county and town and one("MATCH (f:LocationNode {id: $f}) RETURN f.type",
                                                {"f": fort})[0] == "Fortification":
                fx = (a, b, g, fort, county, town[0])
                break
        if fx:
            break
    if not fx:
        check("siege approach fixtures (skipped: no cross-realm county with a fort and a town)", True)
        return _end()
    a, b, g, fort, county, town = fx
    print(f"fixture: {a} against {g} (fort {fort}, town {town})")
    fst = fe._load_state(conn)
    book = (fst.get("military") or {}).get(g)
    if isinstance(book, dict) and book.get("walls"):
        book["walls"] = 0                      # the curtain is the stamp's alone
        fe._save_state(conn, fst)
    war = wp._craft_war(conn, we, "cb_border_raid", a, b, g, "", d0)
    host = {"id": "probe_host", "side": "attacker", "detail": "{}", "state": "camped", "banners": 0}

    def goal_row(w=None):
        return next((t for t in ho.valid_targets(conn, w or war) if t["goal"]), None)

    # ---- A. the order offers both only where allowed
    stamp(fort, town, "joined", True)
    r = goal_row()
    check("A joined + walled + curtain: the town or the outer gate", r and r["approaches"] == ["town", "outer_gate"]
          and r.get("town_wall_level") == 2, str(r))
    for label, args in (("a citadel", ("citadel", True)), ("a separate castle", ("separate", True)),
                        ("an unwalled town", ("joined", False))):
        stamp(fort, town, *args)
        r = goal_row()
        check(f"A {label}: one way only", r is not None and r["approaches"] == [], str(r))
    stamp(fort, town, "joined", True, curtain=False)
    r = goal_row()
    check("A no curtain of the castle's own: one way only", r is not None and r["approaches"] == [], str(r))
    stamp(fort, town, "joined", True)
    w_occ = dict(war, detail=json.dumps(dict(we._det(war["detail"]), occupied_settlements={town: {"fort": fort}})))
    r = goal_row(w_occ)
    check("A the town already taken: one way only", r is not None and r["approaches"] == [], str(r))
    o, err = ho.build_order(conn, war, host, "advance", None, None, d0)
    check("A the default way in is the town", not err and o["approach"] == "town", f"{o} {err}")
    o, err = ho.build_order(conn, war, host, "advance", fort, None, d0, approach="outer_gate")
    check("A the outer gate where it is offered", not err and o["approach"] == "outer_gate", f"{o} {err}")
    o2, err2 = ho.build_order(conn, war, host, "advance", None, None, d0, approach="the_sewer")
    check("A a way in that does not exist is refused", o2 is None and err2, err2)
    h_og = dict(host, detail=json.dumps({"order": o}))
    o3, err3 = ho.build_order(conn, war, h_og, "advance", None, "avoid", d0)
    check("A a stance change keeps the outer gate", not err3 and o3["approach"] == "outer_gate"
          and o3["target_loc"] == fort and o3["stance"] == "avoid", f"{o3} {err3}")
    stamp(fort, town, "joined", True, curtain=False)
    o4, err4 = ho.build_order(conn, war, host, "advance", None, None, d0, approach="outer_gate")
    check("A no outer gate to go at: refused", o4 is None and err4, err4)
    o5, err5 = ho.build_order(conn, war, h_og, "advance", None, "seek", d0)
    check("A a kept outer gate that is gone falls back to the town", not err5 and o5["approach"] == "town",
          f"{o5} {err5}")

    # ---- B. the AI's way in
    stamp(fort, town, "joined", True, level=2)
    cur = ho.default_order("attacker")
    gar = int(we.siege_garrison_of(conn, g, target_loc=fort)["garrison"] or 0)
    strong = dict(host, banners=max(1, gar) * 20)
    weak = dict(host, banners=max(1, gar) // 2)
    w1 = ho.ai_approach(conn, war, strong, cur, d0)
    check("B a stone wall and a strong host: the outer gate", w1[0] == "outer_gate", str(w1))
    check("B ... and the same war and week decide the same way", ho.ai_approach(conn, war, strong, cur, d0) == w1)
    check("B a weak host: the town", ho.ai_approach(conn, war, weak, cur, d0)[0] == "town")
    mid = dict(host, banners=int(max(1, gar) * ho.AI_OUTER_GATE_RATIO))
    ok = True
    for wk in range(12):
        way, why = ho.ai_approach(conn, war, mid, cur, d0 + 7 * wk)
        bar = ho.AI_OUTER_GATE_RATIO + (we.h01(f"approach|{war['id']}|{(d0 + 7 * wk) // 7}") - 0.5) \
            * ho.AI_OUTER_GATE_JITTER
        ok = ok and way == ("outer_gate" if int(mid["banners"]) / max(1, gar) >= bar else "town")
    check("B the choice is the named constants' keyed bar, week by week", ok)
    stamp(fort, town, "joined", True, level=1)
    check("B a ditch and palisade: the town", ho.ai_approach(conn, war, strong, cur, d0)[0] == "town")
    stamp(fort, town, "separate", True)
    check("B one way only: no choice made", ho.ai_approach(conn, war, strong, cur, d0)[0] is None)
    w_inv = dict(war, detail=json.dumps(dict(we._det(war["detail"]), siege={"invest_day": d0})))
    check("B an invested siege is never re-ordered", ho._ai_approach(conn, w_inv, strong, cur, d0) is False)

    # ---- C. the walk gate
    room = one("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1",
               {"f": fort})
    room = room[0] if room else fort

    def set_det(det):
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})

    base = we._det(war["detail"])
    set_det(base)
    check("C no siege: the walk is free", wl.walk_refused(conn, fort, town) is None)
    set_det(dict(base, occupied_settlements={town: {"fort": fort, "by": war["attacker_title"]}},
                 siege={"invest_day": d0, "stage": "castle", "target_loc": fort, "town_loc": town}))
    saved = (we._player_belligerent, we._player_ally_side)
    try:
        for side in (None, "defender"):
            we._player_belligerent = lambda c, w, _s=side: _s
            we._player_ally_side = lambda c, w: None
            check(f"C town taken ({side or 'neither side'}): castle to town barred",
                  wl.walk_refused(conn, fort, town) == wl.WALK_TOWN_TAKEN_LINE)
            check(f"C town taken ({side or 'neither side'}): town to castle barred",
                  wl.walk_refused(conn, town, fort) == wl.WALK_TOWN_TAKEN_LINE)
            check(f"C town taken ({side or 'neither side'}): from a room of the castle too",
                  wl.walk_refused(conn, room, town) == wl.WALK_TOWN_TAKEN_LINE)
            check(f"C town taken ({side or 'neither side'}): within the castle free",
                  wl.walk_refused(conn, room, fort) is None)
            check(f"C town taken ({side or 'neither side'}): the town to the county free",
                  wl.walk_refused(conn, town, county) is None)
        we._player_belligerent = lambda c, w: "attacker"
        check("C town taken, the besieger: not up into the castle",
              wl.walk_refused(conn, town, fort) == wl.WALK_CASTLE_SHUT_LINE)
        check("C town taken, the besieger: castle to town not his to refuse", wl.walk_refused(conn, fort, town) is None)
        set_det(dict(base, occupied_settlements={town: {"fort": fort}},
                     siege={"invest_day": d0, "stage": "castle", "target_loc": fort, "fallen_day": d0 + 5}))
        we._player_belligerent = lambda c, w: "defender"
        check("C the castle fallen: the gate bars nothing", wl.walk_refused(conn, fort, town) is None)
        set_det(dict(base, siege={"invest_day": d0, "stage": "town", "target_loc": fort, "town_loc": town}))
        check("C the town stage, the defender: the one enclosure, free both ways",
              wl.walk_refused(conn, fort, town) is None and wl.walk_refused(conn, town, fort) is None)
        we._player_belligerent = lambda c, w: "attacker"
        check("C the town stage, the besieger: shut out of both",
              wl.walk_refused(conn, town, fort) == wl.WALK_CASTLE_SHUT_LINE
              and wl.walk_refused(conn, fort, town) == wl.WALK_TOWN_SHUT_LINE)
    finally:
        we._player_belligerent, we._player_ally_side = saved
        set_det(base)

    # ---- D. the war view as data
    check("D no leaguer: no siege fields", wv.siege_fields(war) is None)
    sv = wv.siege_fields(dict(war, detail=json.dumps({"siege": {
        "invest_day": d0, "stage": "town", "approach": "town", "town_name": "Probetown"}})))
    check("D the town stage as data", sv == {"stage": "town", "approach": "town", "town_name": "Probetown",
                                             "town_fallen_day": None, "fallen": False}, str(sv))
    sv = wv.siege_fields(dict(war, detail=json.dumps({"siege": {
        "invest_day": d0 + 9, "stage": "castle", "approach": "town", "town_name": "Probetown",
        "town_fallen_day": d0 + 9}})))
    check("D the castle stage after the town fell", sv and sv["stage"] == "castle"
          and sv["town_fallen_day"] == d0 + 9, str(sv))
    sv = wv.siege_fields(dict(war, detail=json.dumps({"siege": {"invest_day": d0, "approach": "outer_gate"}})))
    check("D the outer gate as data", sv and sv["stage"] == "castle" and sv["approach"] == "outer_gate", str(sv))

    # ---- E. the war-target weight (P11b step 4: REVERTED 11-16 - it slowed war_probe past its cap; the
    # section runs again when the weighing returns)
    if not hasattr(we, "_rich_site_f"):
        return _end()
    real = sites.known_rich_sites_in_counties
    ruler = ctx.ruler_of(ctx.realm_top(a))
    try:
        got = {}
        for n in (0, 1, 2, 9):
            sites.known_rich_sites_in_counties = lambda *_a, _n=n: _n
            got[n] = we._rich_site_f(conn, ctx, ruler, ctx.realm_top(b))
        want = {n: 1.0 + min(we.RICH_SITE_WAR_CAP, we.RICH_SITE_WAR_WEIGHT * n) for n in got}
        check("E the weight is the constants' alone (none known: 1.0; capped)",
              all(abs(got[n] - want[n]) < 1e-9 for n in got) and got[0] == 1.0, f"{got} vs {want}")
    finally:
        sites.known_rich_sites_in_counties = real
    f_real = we._rich_site_f(conn, ctx, ruler, ctx.realm_top(b))
    check("E on the world: within its bounds", 1.0 <= f_real <= 1.0 + we.RICH_SITE_WAR_CAP + 1e-9, str(f_real))
    return _end()


def _end():
    print(f"=== {len(PASSED)} passed, {len(FAILED)} failed ===")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
