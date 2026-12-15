"""Go-home order offline probe (GH1..GH8), no model.

The lord, away from home with his company, bids a companion "Go home"
(command chip do='go_home'). This drives the offer, the refusals and the
accept without a model: main._deed_chips resolves the chip, main's
chip_menu_payload names who may be sent, and ride_home.order_home_accepted is
what parley_turn calls when she answers order_response 'accept'.
  GH1  in a town, the chip resolves to a go_home proposal naming her home
       place (id and name), the order line put to her names it, and the chip
       menu offers her.
  GH2  refused (a verdict, no proposal) and not offered for: a soul at home in
       her own castle, the player; refused while the lord is on the road.
  GH3  on accept she is on a home_ride journey or home at once, out of the
       last-trip company (the other companion still in it), her tail on the
       lord ended.
  GH4  no left-behind memory was written for her.
  GH5  a second accept for her changes nothing.
  GH6  the lord setting out from the town afterwards does not send her again,
       nor give her the left-behind memory.
  GH7  a second companion sent home in the same stay goes too.
  GH8  once she is gone the chip menu no longer offers her.

Run:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe go_home_probe
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

# The runner (run_probes.py) hands every probe a pristine copy of the testbed
# world in SOVEREIGN_WORLD_DIR and deletes it afterwards. Never the live one.
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import dialogue_dynamic_prompts as ddp  # noqa: E402
from db import journey_runtime, ride_home, roster, schedule_model  # noqa: E402
from db import drama_engine  # noqa: E402

conn = main.conn
locs = main.character_locations

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {label}" + (f" -- {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {label}" + (f" -- {detail}" if detail else ""))


def _rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(q, p=None):
    r = _rows(q, p)
    return r[0] if r else None


def _anchor_of(cid):
    r = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
             "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    return r[0] if r else None


def _name(cid):
    r = _one("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (r[0] if r else None) or cid


def _chip(player, target_cid, npcs):
    tok = {"verb": "command", "do": "go_home", "target_cid": target_cid}
    return main._deed_chips(conn, player, npcs, [tok], "", drama_engine.now_abs(conn))


def _menu(members):
    prev = set(main.active_parley_members)
    try:
        main.active_parley_members.clear()
        main.active_parley_members.update(members)
        return main.chip_menu_payload(pid).get("go_home") or []
    finally:
        main.active_parley_members.clear()
        main.active_parley_members.update(prev)


def _left_mems(cid):
    return _rows(
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.id STARTS WITH 'mem_left_' OR m.subjective_summary CONTAINS 'without me' "
        "RETURN m.id, m.subjective_summary ORDER BY m.id", {"id": cid})


try:
    print("\n--- Setup: player, home castle, two bedded companions, a far town ---")
    pid = move_engine.player_id()
    castle_id = journey_runtime._fort_above(conn, _anchor_of(pid))
    if not castle_id:
        r = _one("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
                 "-[:CAPITAL_LOCATION]->(f:LocationNode) "
                 "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                 {"p": pid})
        castle_id = r[0] if r else None
    assert pid and castle_id, f"missing player ({pid}) or castle ({castle_id})"
    roster.fort_roster(conn, castle_id, deep=True)
    if not _rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                 {"f": castle_id}):
        from db import generate_on_demand
        generate_on_demand.ensure_fortification_structures(conn, castle_id)
        generate_on_demand.assign_castle_rooms(conn, castle_id)
    bedded = _rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
        "AND coalesce(c.gaoled_until_day, 0) <= 0 "
        "AND coalesce(c.stocks_until_min, 0) <= 0 "
        "RETURN DISTINCT c.id, s.id, r.id ORDER BY c.id",
        {"f": castle_id, "p": pid})
    assert len(bedded) >= 3, f"expected >=3 bedded castle souls, found {len(bedded)}"
    comp, comp_struct, comp_bed = bedded[0]
    comp2, comp2_struct, comp2_bed = bedded[1]
    stay, stay_struct, stay_bed = bedded[2]
    for c, s, b in (bedded[0], bedded[1], bedded[2]):
        move_engine.place_npc(c, b, anchor_id=s)
    castle_name = (_one("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                        {"id": castle_id}) or [""])[0] or ""

    cxy = _one("MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y", {"f": castle_id})
    cx, cy = (cxy[0] or 0.0, cxy[1] or 0.0) if cxy else (0.0, 0.0)
    towns = _rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                  "RETURN s.id, s.name, s.x, s.y ORDER BY s.id")
    assert towns, "no Settlement/Village in world"
    towns.sort(key=lambda r: -(((r[2] or 0.0) - cx) ** 2 + ((r[3] or 0.0) - cy) ** 2))
    town_id, town_name = towns[0][0], towns[0][1]
    print(f"  castle={castle_id} ({castle_name}) comp={comp} comp2={comp2} "
          f"stay={stay} town={town_id} ({town_name})")

    j_to_town = {
        "char_id": pid, "char_name": "Player", "from": castle_id, "to": town_id,
        "is_player": True, "v": 2, "kind": "party", "trip_id": "probe_go_home",
        "mode": "horse",
        "party": {"leader": pid, "companions": [comp, comp2], "knights": [],
                  "guards": []},
    }
    journey_runtime.arrive_party(conn, j_to_town, locs.__setitem__, [])
    tick_engine._player_arrival(j_to_town, [])
    _to0, cids0 = journey_runtime.last_trip_company(conn)
    assert comp in cids0 and comp2 in cids0, f"company not recorded: {cids0}"

    player = {"id": pid, "name": _name(pid)}
    npcs = [{"id": c, "name": _name(c)} for c in (comp, comp2, stay)] + \
        [{"id": pid, "name": player["name"]}]

    # GH1 -------------------------------------------------------------------
    print("\n--- GH1: offered and resolved in the town ---")
    _a, cmd1, ver1 = _chip(player, comp, npcs)
    prop1 = (cmd1 or {}).get("proposal") or {}
    line1 = ddp.fill(ddp.DYN_ORDER_GO_HOME, place=prop1.get("place_name"))
    menu1 = _menu([comp, comp2, stay])
    check("GH1 the chip resolves to a go_home proposal naming her home place",
          cmd1 is not None and cmd1.get("target_cid") == comp
          and prop1.get("do") == "go_home" and prop1.get("place_id") == castle_id
          and bool(castle_name) and prop1.get("place_name") == castle_name
          and castle_name in line1 and not ver1,
          f"cmd={cmd1} verdicts={ver1} line={line1!r}")
    check("GH1 the chip menu offers both companions and not the soul at home",
          comp in menu1 and comp2 in menu1 and stay not in menu1,
          f"menu={menu1}")

    # GH2 -------------------------------------------------------------------
    print("\n--- GH2: refused for one at home, the player, and from the road ---")
    _a, cmd_s, ver_s = _chip(player, stay, npcs)
    _a, cmd_p, ver_p = _chip(player, pid, npcs)
    menu_p = _menu([pid, stay])
    prev_j = tick_engine._load_journeys()
    try:
        tick_engine._save_journeys(prev_j + [{
            "char_id": pid, "from": town_id, "to": castle_id, "v": 2,
            "kind": "party", "is_player": True,
            "party": {"leader": pid, "companions": [], "guards": []}}])
        _a, cmd_r, ver_r = _chip(player, comp, npcs)
        menu_r = _menu([comp])
    finally:
        tick_engine._save_journeys(prev_j)
    check("GH2 a soul at home is refused plainly and not offered",
          cmd_s is None and len(ver_s) == 1 and ver_s[0].get("outcome") == "impossible"
          and "home" in (ver_s[0].get("line") or ""),
          f"cmd={cmd_s} verdicts={ver_s}")
    check("GH2 the player is refused and not offered",
          cmd_p is None and len(ver_p) == 1 and menu_p == [],
          f"cmd={cmd_p} verdicts={ver_p} menu={menu_p}")
    check("GH2 nobody is sent home while the lord is on the road",
          cmd_r is None and len(ver_r) == 1 and "road" in (ver_r[0].get("line") or "")
          and menu_r == [],
          f"cmd={cmd_r} verdicts={ver_r} menu={menu_r}")
    # (orchestrator, 2026-11-10, after review B) ONLY HIS OWN COMPANY, ONLY AWAY FROM HIS ROOF.
    # can_send_home alone offered the order to any soul whose home is elsewhere: a hired servant
    # with no bed at his own keep (her home falls back to an old town house), a stranger in a town.
    from db import ride_home as _rh_gh
    co_stay = _rh_gh.can_order_home(conn, pid, stay)
    co_comp = _rh_gh.can_order_home(conn, pid, comp)
    lt_raw = _one("MATCH (g:GameState) RETURN g.last_trip")[0]
    try:
        lt_home = json.loads(lt_raw)
        lt_home["to"] = _rh_gh.home_place_of(conn, pid) or castle_id
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps(lt_home)})
        co_home = _rh_gh.can_order_home(conn, pid, comp)
    finally:
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": lt_raw})
    check("GH2b the order is for his company only, and never under his own roof",
          co_stay == (False, "not_in_company") and co_comp[0] is True
          and co_home == (False, "already_home"),
          f"stay={co_stay} comp={co_comp} at_home={co_home}")

    # GH3 -------------------------------------------------------------------
    print("\n--- GH3: she accepts ---")
    from db import idle_engine as _ie
    tailed = comp in _ie.active_followers()
    res = ride_home.order_home_accepted(conn, comp)
    _to3, cids3 = journey_runtime.last_trip_company(conn)
    j3 = schedule_model._journey_of(conn, comp)
    on_road = bool(j3) and j3.get("kind") == ride_home.KIND and j3.get("to") == castle_id
    at_home = _anchor_of(comp) == comp_struct and locs.get(comp) == comp_bed
    check("GH3 on accept she rides home (or is home at once)",
          bool(res.get("ok")) and res.get("to") == castle_id
          and ((res.get("mode") == "ride" and on_road and comp not in locs)
               or (res.get("mode") == "at_once" and at_home)),
          f"res={res} on_road={on_road} at_home={at_home}")
    check("GH3 she is out of his company; the other companion is not",
          comp not in cids3 and comp2 in cids3, f"company={sorted(cids3)}")
    check("GH3 her tail on the lord has ended",
          comp not in _ie.active_followers(), f"tailed before={tailed}")

    # GH4 -------------------------------------------------------------------
    check("GH4 no left-behind memory for her", not _left_mems(comp),
          f"mems={_left_mems(comp)}")

    # GH5 -------------------------------------------------------------------
    print("\n--- GH5: a second accept ---")
    snap = (json.dumps(tick_engine._load_journeys(), sort_keys=True),
            _anchor_of(comp), locs.get(comp),
            _one("MATCH (g:GameState) RETURN g.last_trip")[0])
    res5 = ride_home.order_home_accepted(conn, comp)
    after = (json.dumps(tick_engine._load_journeys(), sort_keys=True),
             _anchor_of(comp), locs.get(comp),
             _one("MATCH (g:GameState) RETURN g.last_trip")[0])
    check("GH5 a second accept changes nothing",
          res5.get("ok") is False and bool(res5.get("reason")) and snap == after,
          f"res={res5} unchanged={snap == after}")

    # GH6 -------------------------------------------------------------------
    print("\n--- GH6: the lord sets out from the town ---")
    import travel_api  # noqa: E402
    n_rows = sum(1 for j in tick_engine._load_journeys() if j.get("char_id") == comp)
    sent6 = travel_api._send_left_behind_home(
        {"from": town_id, "to": castle_id,
         "party": {"leader": pid, "companions": [comp2], "knights": [], "guards": []}},
        pid)
    n_rows6 = sum(1 for j in tick_engine._load_journeys() if j.get("char_id") == comp)
    check("GH6 setting out does not send her again nor write the left-behind memory",
          sent6 == [] and n_rows6 == n_rows and not _left_mems(comp),
          f"sent={sent6} rows {n_rows}->{n_rows6} mems={_left_mems(comp)}")

    # GH7 -------------------------------------------------------------------
    print("\n--- GH7: a second companion in the same stay ---")
    _a, cmd7, ver7 = _chip(player, comp2, npcs)
    res7 = ride_home.order_home_accepted(conn, comp2) if cmd7 else {}
    _to7, cids7 = journey_runtime.last_trip_company(conn)
    check("GH7 the second companion is offered and goes home too",
          cmd7 is not None and bool(res7.get("ok")) and comp2 not in cids7
          and not _left_mems(comp2),
          f"cmd={cmd7} verdicts={ver7} res={res7} company={sorted(cids7)}")

    # GH8 -------------------------------------------------------------------
    menu8 = _menu([comp, comp2])
    _a, cmd8, ver8 = _chip(player, comp, npcs)
    check("GH8 once gone she is neither offered nor resolved",
          menu8 == [] and cmd8 is None and len(ver8) == 1,
          f"menu={menu8} cmd={cmd8} verdicts={ver8}")

    # L ---------------------------------------------------------------------
    print("\n--- L: her own choice to leave (take_road_home) ---")
    from db import idle_engine as ie
    from db import idle_render
    from db import needs as needs_l
    from db import drama_engine as de_l
    import copy

    now_l = drama_engine.now_abs(conn)
    # a WRITTEN soul (the town's roster holds no placeholder; the bars switch
    # on only for a soul with a sheet), bedded at the castle, not yet used
    lc_rows = _rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.soul, '') <> '' "
        "AND coalesce(c.gaoled_until_day, 0) <= 0 "
        "AND coalesce(c.stocks_until_min, 0) <= 0 "
        "AND NOT c.id IN $used RETURN DISTINCT c.id, s.id, r.id, c.roles "
        "ORDER BY c.id",
        {"f": castle_id, "p": pid, "used": [comp, comp2, stay]})
    # ...and no sworn man (a knight / guard is never offered: L3 adds the role)
    lc_rows = [r for r in lc_rows
               if not ({str(x).strip().lower().replace(" ", "_").replace("-", "_")
                        for x in (r[3] or [])} & ie._TOWN_SWORN_TOKENS)]
    assert lc_rows, "no written, unsworn bedded castle soul for L"
    lc, lc_struct, lc_bed = lc_rows[0][:3]
    move_engine.place_npc(lc, lc_bed, anchor_id=lc_struct)
    j_l = {
        "char_id": pid, "char_name": "Player", "from": castle_id, "to": town_id,
        "is_player": True, "v": 2, "kind": "party", "trip_id": "probe_go_home_L",
        "mode": "horse",
        "party": {"leader": pid, "companions": [lc], "knights": [],
                  "guards": []},
    }
    journey_runtime.arrive_party(conn, j_l, locs.__setitem__, [])
    tick_engine._player_arrival(j_l, [])
    _toL, cidsL = journey_runtime.last_trip_company(conn)
    assert lc in cidsL, f"company L not recorded: {cidsL}"
    needs_l.activate(conn, lc, now_l)
    print(f"  lc live={locs.get(lc)} anchor={_anchor_of(lc)} "
          f"lord live={locs.get(pid)} town={town_id} company={cidsL} to={_toL} "
          f"ph={_one('MATCH (c:Character {id: $i}) RETURN c.is_placeholder, c.is_dead', {'i': lc})}")
    roster_l = de_l._load_settlement_roster(conn, town_id, locs, pid)
    rids_l = {m["cid"] for m in roster_l}
    company_l = frozenset(cidsL)
    stay_home = (_one("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                      {"id": ride_home.home_place_of(conn, lc)}) or [""])[0]
    print(f"  lc={lc} home={stay_home!r} in_roster={lc in rids_l}")

    def mk_ctx(who=lc):
        member = next(m for m in roster_l if m["cid"] == who)
        return ie._town_ctx(
            ie._snapshot_context(conn, town_id, member, roster_l, locs, pid,
                                 drama_engine.now_abs(conn)),
            town_id, company_l, rids_l, locs, pid, conn=conn)

    def bars(**kw):
        base = dict(hunger=70, energy=70, social=70, ease=70, love=70,
                    purpose=70)
        base.update(kw)
        needs_l.set_level(conn, lc, drama_engine.now_abs(conn), **base)

    # 2026-12-07 (Vitals M1 commit 1e9d1357): hunger retired (NEEDS=('energy',));
    # _town_leave_offer now triggers on energy < 25, health < 45, or stress >= 75.
    # L1
    bars(energy=20)
    ctx_l1 = mk_ctx()
    tail_l1 = "\n".join(idle_render._tail(ctx_l1, "", "", ""))
    check("L1 exhausted company member in town is offered take_road_home",
          bool(ctx_l1.get("town_leave"))
          and ctx_l1["town_leave"].get("home") == stay_home
          and "take_road_home" in tail_l1 and stay_home in tail_l1,
          f"town_leave={ctx_l1.get('town_leave')} needs={ctx_l1.get('needs')}")

    # L2
    bars()
    ctx_l2 = mk_ctx()
    tail_l2 = "\n".join(idle_render._tail(ctx_l2, "", "", ""))
    check("L2 the same soul with every bar at 70 is not offered",
          not ctx_l2.get("town_leave") and "take_road_home" not in tail_l2,
          f"town_leave={ctx_l2.get('town_leave')}")

    # L3
    bars(energy=20)
    roles_l = list((_one("MATCH (c:Character {id: $id}) RETURN c.roles",
                         {"id": lc}) or [[]])[0] or [])
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                     {"id": lc, "r": roles_l + ["Household Knight"]})
        ctx_l3 = mk_ctx()
    finally:
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                     {"id": lc, "r": roles_l})
    check("L3 a sworn knight in the company is not offered",
          not ctx_l3.get("town_leave"), f"town_leave={ctx_l3.get('town_leave')}")

    # L4: a soul at home in the castle (comp2: gone home after GH7)
    l4 = ie._town_leave_offer(conn, {"cid": comp2, "name": "castle soul",
                                     "needs": {"energy": 20}}, True)
    check("L4 a soul in a castle (at home) is not offered",
          l4 is None, f"offer={l4}")

    # L5: the gate
    dec5a = {"intent": "take_road_home", "target": None,
             "opening": "Farewell, my lord.", "doing": "takes the road home."}
    got5a = ie._town_gate(conn, ctx_l1, dec5a, locs, pid)
    dec5b = {"intent": "take_road_home", "target": None,
             "opening": "Farewell.", "doing": "leaves."}
    got5b = ie._town_gate(conn, ctx_l2, dec5b, locs, pid)
    check("L5 the gate accepts take_road_home when offered, demotes it when not",
          got5a == "take_road_home" and got5b == "brood"
          and dec5b.get("town_demoted") == "take_road_home",
          f"offered={got5a} not_offered={got5b}")

    # L7: the understudy never chooses it
    seen = set()
    for i in range(80):
        c7 = copy.copy(ctx_l1)
        c7["now_min"] = drama_engine.now_abs(conn) + i * 37
        c7["cid"] = ctx_l1["cid"]
        try:
            d7 = ie._decide_understudy(c7)
        except Exception as exc:
            d7 = {"intent": f"ERR {exc}"}
        seen.add(ie.normalize_intent(d7.get("intent")))
    check("L7 the understudy never returns take_road_home (80 draws)",
          "take_road_home" not in seen and not any(s.startswith("ERR") for s in seen),
          f"seen={sorted(seen)}")

    # L6: execute
    bars(energy=20)
    ctx_l6 = mk_ctx()
    beside6 = locs.get(lc) is not None and locs.get(lc) == locs.get(pid)
    ev6 = []
    dec6 = {"intent": "take_road_home", "target": None,
            "opening": "Farewell, my lord; I ride for home.",
            "doing": "takes the road home.", "reasoning": "", "note_to_self": None}
    ie._town.update(sid=town_id, roster=roster_l, company=company_l, active=True)
    try:
        ie._note(lc).pop("next_after", None)
        with ie._PUMP_LOCK:
            applied6 = ie._execute_town(conn, town_id, ctx_l6, dec6, locs, pid, ev6)
    finally:
        ie._town["active"] = False
    j6 = schedule_model._journey_of(conn, lc)
    on_road6 = bool(j6) and j6.get("kind") == ride_home.KIND
    home_anchor6 = _anchor_of(lc)
    at_home6 = (not on_road6) and lc not in locs or (
        ride_home.home_place_of(conn, lc) != "" and not on_road6)
    _to6, cids6 = journey_runtime.last_trip_company(conn)
    check("L6 executing it sends her home through send_home and out of his company",
          str(applied6).startswith("take_road_home:") and lc not in cids6
          and (on_road6 or at_home6),
          f"applied={applied6} on_road={on_road6} anchor={home_anchor6} "
          f"company={sorted(cids6)}")
    check("L6 beside the lord, her own words are delivered",
          (not beside6) or any("Farewell, my lord" in e for e in ev6),
          f"beside={beside6} events={ev6}")
    # A2 (review 2026-11-11), through the engine's own doors: a soul riding home is in no town, and
    # her bars were banked as she left - not at some later pulse a Wait could outrun.
    live6 = lambda: bool((_one("MATCH (c:Character {id: $id}) RETURN coalesce(c.needs_live, false)",
                               {"id": lc}) or [False])[0])
    check("L6 substrate: she took the road (a home_ride journey), not an at-once settle",
          on_road6, f"j={j6}")
    check("L6 her bars are banked the moment she goes (no pulse needed): needs_live is false",
          not live6())
    # the worst case: the bars are on again (a stale pump, a reload) while she is still on the road
    needs_l.activate(conn, lc, drama_engine.now_abs(conn))
    memo6 = {}
    check("L6 a soul on the road is in no town: needs._in_place says no though her LOCATED_IN is "
          "the town", needs_l._in_place(conn, town_id, lc, locs, memo6) is False
          and _anchor_of(lc) is not None)
    check("L6 ...so the town's live roster does not list her", lc not in needs_l._live_here(conn, town_id, locs))
    noon6 = (drama_engine.now_abs(conn) // 1440) * 1440 + 12 * 60
    conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = 0", {"id": lc})
    needs_l.town_pass(conn, town_id, noon6, 30, locations=locs)
    check("L6 ...and the noon pass gives her no bread at the post (last_meal_min untouched)",
          int((_one("MATCH (c:Character {id: $id}) RETURN c.last_meal_min", {"id": lc}) or [0])[0]
              or 0) == 0)
    needs_l.deactivate(conn, lc, drama_engine.now_abs(conn))
    # a second turn of hers changes nothing (she is gone): demoted to brood
    dec6b ={"intent": "take_road_home", "target": None, "opening": "",
             "doing": "x"}
    ie._town.update(sid=town_id, roster=roster_l, company=company_l, active=True)
    try:
        with ie._PUMP_LOCK:
            applied6b = ie._execute_town(conn, town_id, ctx_l6, dec6b, locs, pid, [])
    finally:
        ie._town["active"] = False
    check("L6 a second take_road_home after she has gone is a brood",
          applied6b == "brood", f"applied={applied6b}")

finally:
    try:
        conn.close()
    except Exception:
        pass
    try:
        main.db.close()
    except Exception:
        pass

print(f"\n=== go_home_probe: {PASS} passed, {FAIL} failed ===")
if FAIL:
    sys.exit(1)
