"""babies_epic_probe.py — world-agnostic integration probe for the Babies Epic."""
import datetime, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main, infant_api, player_api, travel_api, world_api  # noqa: E402
from db import (  # noqa: E402
    bed_favourite, body_bake, body_truth, castle_plan, crime_actions, death_engine, deed_menu,
    dungeon, fight, generator, household_generator as hg, idle_engine, infant_care as ic, level_up,
    lifecycle_engine as lc, noble_travel, pose_book, probe_fixtures as pf, religion,
    religion_ceremonies as rc, religion_engine, schedule_model, span_engine, town_house_plan as thp,
    town_rites, town_shop_plan as tsp, word,
)
from db.castle_grammar import arch_palace  # noqa: E402
from db.ages import ADULT_AGE, CHILD_AGE, INFANT_AGE  # noqa: E402

PASS, FAIL, conn, locs = 0, 0, main.conn, main.character_locations


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")


def _rows(q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out


def _one(q, p=None): r = _rows(q, p); return r[0] if r else None


def _loc(lid, name, ltype, blob=None, parent=None, *, poly=None, x=0.0, y=0.0, z=0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    props = {"id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "z_level": int(z),
             "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or "")}
    if poly is not None: props["polygon"] = json.dumps(poly)
    pf.create_full(conn, "LocationNode", props)
    if parent: conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})


def _soul(cid, name, dob, *, gender="Female", roles=None, noble=True, room_id=None, sleep_room=None,
          home_id="", visible=None, hidden=None, sexuality="Heterosexual", placeholder=False,
          stress=10, faith=None, soul_str="", physique="", outfit=""):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": dob, "is_noble": bool(noble),
        "is_placeholder": bool(placeholder), "roles": list(roles or ["Resident"]),
        "home_id": str(home_id or ""), "visible_traits": list(visible or []),
        "hidden_traits": list(hidden or []), "values": [], "physical_traits": [],
        "sexuality": str(sexuality or ""), "stress": int(stress), "soul": str(soul_str or ""),
        "physique": physique or json.dumps({"complexion": "fair", "hair_colour": "brown", "height_cm": 165}),
        "outfit": str(outfit or ""),
    })
    for rel, tgt in (("LOCATED_IN", room_id), ("SLEEPS_AT", sleep_room)):
        if tgt: conn.execute(f"MATCH (c:Character {{id: $c}}), (l:LocationNode {{id: $l}}) CREATE (c)-[:{rel}]->(l)", {"c": cid, "l": tgt})
    if faith: religion.follow(conn, cid, faith)
    if room_id: locs[cid] = room_id


def _edge(rel, a, b):
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{rel}]->(y)", {"a": a, "b": b})


def _dob(today, years, days_offset=0):
    try: base = datetime.date(today.year - years, today.month, today.day)
    except ValueError: base = datetime.date(today.year - years, 2, 28)
    return base + datetime.timedelta(days=days_offset)


def _setup_fort(today):
    _loc("be_cty", "Beckenham", "County")
    _loc("be_fort", "Beckenham Keep", "Fortification", {"tier": "castle"}, parent="be_cty")
    _loc("be_keep", "Keep", "Structure", {"is_keep": True, "castle_keep": True, "kind": "Keep"}, parent="be_fort")
    poly = [[0.0, 0.0], [6.0, 0.0], [6.0, 6.0], [0.0, 6.0]]
    for rid, nm, role in (("be_nursery", "Nursery", "nursery"), ("be_solar", "Lord's Solar", "solar"),
                          ("be_chapel", "Keep Chapel", "chapel"), ("be_dorm", "Servants Dorm", "servant_dorm"),
                          ("be_hall", "Great Hall", "great_hall"), ("be_camp", "Wayside Camp", "camp")):
        _loc(rid, nm, "Room", {"room_role": role, "plan_key": role}, parent="be_keep", poly=poly, x=3.0, y=3.0)
    for aid, nm, pr, xy in (("be_cradle_1", "Cradle", "be_nursery", (1.5, 1.5)),
                            ("be_bed_s", "Lord's Bed", "be_solar", (2.0, 2.0)), ("be_bed_d", "Cot", "be_dorm", (2.0, 2.0))):
        _loc(aid, nm, "AssetPoint", {"facing": 0.0}, parent=pr, x=xy[0], y=xy[1])
    conn.execute("MATCH (t:TitleNode {id: 'be_tit'}) DETACH DELETE t")
    pf.create_full(conn, "TitleNode", {"id": "be_tit", "name": "County of Beckenham", "tier": "Count"})
    conn.execute("MATCH (t:TitleNode {id: 'be_tit'}), (c:LocationNode {id: 'be_cty'}) CREATE (t)-[:CAPITAL_LOCATION]->(c)")
    conn.execute("MATCH (t:TitleNode {id: 'be_tit'}), (r:ReligionNode {id: 'rel_catholic'}) CREATE (t)-[:STATE_RELIGION]->(r)")
    _soul("be_lord", "Hugh of Beckenham", _dob(today, 30), gender="Male", roles=["Resident", "Lord"], room_id="be_solar", sleep_room="be_solar", home_id="be_fort", faith="rel_catholic")
    conn.execute("MATCH (c:Character {id: 'be_lord'}), (t:TitleNode {id: 'be_tit'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
    _soul("be_mom", "Eleanor of Beckenham", _dob(today, 26), roles=["Resident", "Lady"], room_id="be_nursery", sleep_room="be_solar", home_id="be_fort", faith="rel_catholic")
    _soul("be_nurse", "Agnes Nurse", _dob(today, 29), noble=False, roles=["Resident", "Wet-Nurse"], room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    _soul("be_chap", "Father Osric", _dob(today, 40), gender="Male", noble=False, roles=["Resident", "Chaplain"], room_id="be_keep", sleep_room="be_dorm", home_id="be_fort", faith="rel_catholic")
    _soul("be_b1", "Aldith of Beckenham", _dob(today, 0, -40), room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    _soul("be_b2", "Wulf of Beckenham", _dob(today, 1, -20), gender="Male", room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    for a, b in (("be_mom", "be_b1"), ("be_lord", "be_b1"), ("be_mom", "be_b2")): _edge("IS_PARENT_OF", a, b)
    _edge("MARRIED_TO", "be_lord", "be_mom")


def section_1_infant_care(today, day_ord, now_min, pid):
    print("\n1. infant_care, settle triggers, B1/B2/B4/B5/B7 & OI-426 bedroll safety")
    r1 = ic.pick_up(conn, "be_mom", "be_b1", "be_nursery", day=day_ord, minute=540)
    r_cap = ic.pick_up(conn, "be_mom", "be_b2", "be_nursery", day=day_ord, minute=540)
    check("1a pick_up & 1-babe carry cap rejection",
          r1.get("ok") and ic.carrier_of(conn, "be_b1") == "be_mom" and ic.carried_by(conn, "be_mom") == "be_b1" and not r_cap.get("ok"),
          f"r1={r1} r_cap={r_cap}")

    _soul("be_tod_b5", "Small Kid", _dob(today, 3), room_id="be_nursery", home_id="be_fort")
    steal = ic.hand_over(conn, "", "be_nurse", "be_b1", day=day_ord, minute=540)
    bad_inf = ic.hand_over(conn, "be_mom", "be_nurse", "be_tod_b5", day=day_ord, minute=540)
    bad_rec = ic.hand_over(conn, "be_mom", "be_tod_b5", "be_b1", day=day_ord, minute=540)
    r_ho = ic.hand_over(conn, "be_mom", "be_nurse", "be_b1", day=day_ord, minute=540)
    r_lay = ic.lay_down(conn, "be_nurse", "be_b1", "be_nursery")
    pb_rec = pose_book.peek(conn, "be_b1", now_min)
    check("1b B5 hand_over guards, transfer & lay_down books INFANT_SRC",
          not steal.get("ok") and not bad_inf.get("ok") and not bad_rec.get("ok")
          and r_ho.get("ok") and r_lay.get("ok") and ic.carrier_of(conn, "be_b1") is None
          and pb_rec and pb_rec.get("src") == pose_book.INFANT_SRC, f"steal={steal} ho={r_ho} lay={r_lay} pb={pb_rec}")

    locs["be_mom"], locs["be_b1"] = "be_hall", "be_nursery"
    r_off = ic.pick_up(conn, "be_mom", "be_b1", room_id=None, day=day_ord, minute=540)
    b4_ok = r_off.get("ok") and locs.get("be_b1") == "be_hall"
    ic.clear_infant_state(conn, "be_b1"); locs["be_mom"] = locs["be_b1"] = "be_nursery"
    infant_api.mint_infant_met(conn, pid, "be_b2")
    b2_ok = bool(_one("MATCH (:Character {id: $p})-[:KNOWS_NAME]->(:Character {id: 'be_b2'}) RETURN 1", {"p": pid}))
    check("1c B4 off-screen pickup sync & B2 mint_infant_met records KNOWS_NAME", b4_ok and b2_ok, f"b4={b4_ok} b2={b2_ok}")

    for cid in ("be_sc_d", "be_sc_c", "be_sc_b", "be_sc_f", "be_sc_ft", "be_sc_foe", "be_sc_pop"):
        _soul(cid, f"Carer {cid}", _dob(today, 25), noble=False, room_id="be_nursery", sleep_room="be_dorm", home_id="be_fort")
    def _tr(cid, fn):
        ic.pick_up(conn, cid, "be_b1", "be_nursery", day=day_ord, minute=540); fn()
        ok = ic.carrier_of(conn, "be_b1") != cid; ic.clear_infant_state(conn, "be_b1"); return ok
    _edge("MARRIED_TO", "be_lord", "be_sc_f"); bed_favourite.choose(conn, "be_lord", "be_sc_f", now_min)
    ok_d = _tr("be_sc_d", lambda: death_engine.kill(conn, "be_sc_d", "probe", at_minute=now_min, locations=locs))
    ok_c = _tr("be_sc_c", lambda: dungeon.capture(conn, "be_sc_c", "be_lord", day_ord, "probe"))
    ok_b = _tr("be_sc_b", lambda: crime_actions.banish(conn, "be_sc_b", day_ord, home_node="be_fort"))
    ok_f = _tr("be_sc_f", lambda: bed_favourite.night_place(conn, "be_lord", "be_fort", {"be_sc_f", "be_lord"}, locations=locs))
    ok_ft = _tr("be_sc_ft", lambda: fight.start(conn, ["be_sc_ft"], ["be_sc_foe"], kind="brawl", room_id="be_nursery", now_min=now_min, aims={}, locations=locs))
    ok_pop = _tr("be_sc_pop", lambda: idle_engine._pop_room(conn, locs, "be_sc_pop"))
    check("1d settle_carried on death, capture, banish, bed_fav, B7 fight.start & _pop_room",
          ok_d and ok_c and ok_b and ok_f and ok_ft and ok_pop, f"d={ok_d} c={ok_c} b={ok_b} f={ok_f} ft={ok_ft} pop={ok_pop}")

    f_day, f_min = next(((day_ord + d, m) for d in range(10) for m in range(0, 1440, 30)
                         if ic.infant_mood(conn, "be_b1", day_ord + d, m) == "fussing"), (day_ord, 600))
    conn.execute("MATCH (c:Character {id: 'be_mom'}) SET c.stress = 20")
    sres = ic.soothe_infant(conn, "be_b1", "be_mom", f_day, f_min)
    st_after = int(_one("MATCH (c:Character {id: 'be_mom'}) RETURN c.stress")[0])
    ic.clear_infant_state(conn, "be_b2"); locs["be_mom"] = locs["be_b2"] = "be_camp"
    babe_rec = {"id": "be_b2", "mother_id": "be_mom", "sleeps_at": "be_camp"}
    places = body_truth.infant_places(conn, "be_camp", [babe_rec], {"be_mom": {"x": 1.0, "z": 1.0}},
                                      now_min, assets=[{"id": "be_br1", "name": "Bedroll", "rolled": True}], write=True)
    check("1e soothe_infant stress relief & OI-426 stowed camp bedroll puts babe in arms",
          sres.get("was_fussing") and sres.get("mood") != "fussing" and sres.get("stress_relief") == 3 and st_after == 17
          and babe_rec.get("carrier_id") == "be_mom" and places.get("be_b2") is None and ic.carrier_of(conn, "be_b2") == "be_mom",
          f"sres={sres} babe={babe_rec}")
    ic.clear_infant_state(conn, "be_b2"); locs["be_mom"] = locs["be_b2"] = "be_nursery"

    srow = _one("MATCH (l:LocationNode) WHERE l.type IN ['Town', 'Village'] RETURN l.id ORDER BY l.id LIMIT 1")
    if srow:
        sid = srow[0]; locs["be_mom"] = locs["be_b1"] = sid
        ic.pick_up(conn, "be_mom", "be_b1", room_id=None, day=day_ord, minute=540)
        life = world_api.world_settlement_life(sid, consume=False)
        p_ids = {p["id"] for p in life.get("people") or []}
        mom_p = next((p for p in life.get("people") or [] if p["id"] == "be_mom"), None)
        inf_ids = {b["id"] for b in life.get("infants") or []}
        check("1f B1 outdoor /life filters infants from people & attaches carrying_infant_id",
              "be_b1" not in p_ids and ("be_mom" not in p_ids or (mom_p and mom_p.get("carrying_infant_id") == "be_b1" and "be_b1" in inf_ids)),
              f"b1_in_p={'be_b1' in p_ids} mom_in_p={'be_mom' in p_ids} inf_ids={inf_ids}")
        ic.clear_infant_state(conn, "be_b1"); locs["be_mom"] = locs["be_b1"] = "be_nursery"


def section_2_carers_nurseries(today):
    print("\n2. Carers, B3/OI-3738, OI-3722, Nurseries & Town House/Shop Cradles")
    conn.execute("MATCH (c:Character {id: 'be_nurse'}) SET c.is_dead = true")
    _soul("be_m_lov", "Maid Lover", _dob(today, 22), noble=False, roles=["Resident", "Chambermaid"], room_id="be_keep", sleep_room="be_dorm", home_id="be_fort")
    _soul("be_m_ok", "Maid Plain", _dob(today, 23), noble=False, roles=["Resident", "Chambermaid"], room_id="be_keep", sleep_room="be_dorm", home_id="be_fort")
    _edge("IS_LOVER", "be_lord", "be_m_lov")
    conn.execute("MATCH (c:Character {id: 'be_b1'})-[r:LOCATED_IN]->() DELETE r")
    conn.execute("MATCH (c:Character {id: 'be_b1'}), (k:LocationNode {id: 'be_keep'}) CREATE (c)-[:LOCATED_IN]->(k)")
    hg.ensure_nursemaids(conn, fort_id="be_fort", today=today)
    lov_r, ok_r = (_one("MATCH (c:Character {id: 'be_m_lov'}) RETURN c.roles")[0] or []), (_one("MATCH (c:Character {id: 'be_m_ok'}) RETURN c.roles")[0] or [])
    by_role = {"nursery": ["be_nursery"], "great_hall": ["be_hall"], "solar": ["be_solar"]}
    wn_morn = schedule_model.castle_room_target("be_m_ok", hg.role_key_of(ok_r), 9, today.isoformat(), by_role, {}, "be_nursery")
    wn_fam = schedule_model.castle_room_target("be_m_ok", hg.role_key_of(ok_r), 13, today.isoformat(), by_role, {}, "be_nursery")
    check("2a OI-3738 lover-maid deprioritised & B3 role_key_of=='wet_nurse' schedules @wet_nurse",
          "Chambermaid" in lov_r and "Wet-Nurse" in ok_r and hg.role_key_of(ok_r) == "wet_nurse"
          and wn_morn == "be_nursery" and wn_fam in ("be_hall", "be_solar"),
          f"lov={lov_r} ok={ok_r} rk={hg.role_key_of(ok_r)} morn={wn_morn} fam={wn_fam}")

    conn.execute("MATCH (:LocationNode {id: 'be_nursery'})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' DETACH DELETE a")
    conn.execute("MATCH (c:Character {id: 'be_m_ok'})-[s:SLEEPS_AT]->() DELETE s")
    conn.execute("MATCH (c:Character {id: 'be_m_ok'}), (r:LocationNode {id: 'be_nursery'}) CREATE (c)-[:SLEEPS_AT]->(r)")
    ens = ic.ensure_cradles_and_nursery(conn, "be_fort")
    check("2b OI-3722 dynamic Fitter cradle & nurse trundle-bed placement",
          ens.get("ok") and ens.get("cradles_added", 0) >= 1 and ens.get("nurse_beds_added", 0) >= 1, f"ens={ens}")
    conn.execute("MATCH (c:Character {id: 'be_nurse'}) SET c.is_dead = false")

    manifest = {"tier": 4, "requirements": [{"kind": "lord_solar", "label": "Solar", "owners": ["be_lord"], "beds": [["Bed", 1]], "cradles": 0},
                                            {"kind": "canopy_chamber", "label": "Lady Chamber", "owners": ["be_mom"], "beds": [["Bed", 1]], "cradles": 1}]}
    pal = arch_palace.solve("be_fort", manifest, {"be_lord": "Hugh", "be_mom": "Eleanor"}, random.Random(7), 7)
    nurs_rms = [r for r in pal["rooms"] if r.get("key") == "nursery"]
    other_cr = sum(int(r.get("cradles", 0) or 0) for r in pal["rooms"] if r.get("key") != "nursery")
    placed = []
    castle_plan._furnish_fixed("nursery", {}, (0.0, 0.0, 5.0, 5.0), 0, "be_nursery", 5.0, 5.0,
                               random.Random(3), lambda n, *_a, **_k: placed.append(n) or True, lambda n, *_a, **_k: placed.append(n) or True)
    check("2c Nursery placed when lord_cradles=0 (no waiver bug) & furnished",
          bool(nurs_rms) and nurs_rms[0].get("cradles", 0) == 1 and other_cr == 0
          and any(x in placed for x in ("Chair", "Stool")) and "Chest" in placed and "Brazier" in placed,
          f"nurs={nurs_rms} other_cr={other_cr} placed={placed}")

    th1, th0 = thp.plan_town_house("Small House", "be_th1", 7.0, 9.0, headcount=3, cradles=1), thp.plan_town_house("Small House", "be_th1", 7.0, 9.0, headcount=3, cradles=0)
    ts1, ts0 = tsp.plan_town_shop("Bakery", "be_ts1", 7.5, 9.5, headcount=3, cradles=1), tsp.plan_town_shop("Bakery", "be_ts1", 7.5, 9.5, headcount=3, cradles=0)
    check("2d Town house & town shop plans place Cradle iff cradles>0",
          th1 is not None and "Cradle" in str(th1) and "Cradle" not in str(th0)
          and ts1 is not None and "Cradle" in str(ts1) and "Cradle" not in str(ts0))


def section_3_4_autonomy_travel(today, now_min, pid):
    print("\n3 & 4. Toddler autonomy gate (A3) & mounted travel safety")
    for cid, nm, yrs in (("be_tod3", "Toddler Three", 3), ("be_tod4", "Toddler Four", 4), ("be_kid5", "Child Five", 5)):
        _soul(cid, nm, _dob(today, yrs), room_id="be_hall", sleep_room="be_nursery", home_id="be_fort")
    for c in ("be_b1", "be_tod3", "be_tod4", "be_kid5"): _edge("IS_PARENT_OF", pid, c)
    _edge("SPOKE_WITH", pid, "be_mom")
    roster = [{"cid": c, "name": c, "age": a, "is_placeholder": False, "roles": ["Resident"], "traits": {"Ambitious"}}
              for c, a in (("be_b1", 0), ("be_tod3", 3), ("be_tod4", 4), ("be_kid5", 5), ("be_mom", 26))]
    noon_min = (now_min // 1440) * 1440 + 12 * 60
    pq_ids = {x[1]["cid"] for x in idle_engine.priority_queue(conn, "be_fort", roster, pid, locs, noon_min)}
    check("3a Toddler autonomy gate: ages 0-4 excluded from priority_queue; 5+ eligible",
          not ({"be_b1", "be_tod3", "be_tod4"} & pq_ids) and "be_kid5" in pq_ids, f"pq_ids={pq_ids}")

    conn.execute("MATCH (c:Character {id: 'be_b2'})-[r:LOCATED_IN]->() DELETE r")
    conn.execute("MATCH (c:Character {id: 'be_b2'}), (k:LocationNode {id: 'be_keep'}) CREATE (c)-[:LOCATED_IN]->(k)")
    ret_g, ret_c = noble_travel._retinue("be_lord", "be_fort", 2, "be_trip1")
    ret_all = set(ret_g or []) | set(ret_c or [])
    sc_roster = [("be_b1", "Aldith", ["Resident"], False), ("be_b2", "Wulf", ["Resident"], False), ("be_mom", "Eleanor", ["Resident", "Lady"], False)]
    sc_ids = {x["id"] for x in travel_api._seat_companions(player_api, "be_lord", sc_roster)}
    check("4a noble_travel._retinue & travel_api._seat_companions bar infants < 2",
          not ({"be_b1", "be_b2"} & ret_all) and not ({"be_b1", "be_b2"} & sc_ids) and "be_mom" in sc_ids, f"ret={ret_all} sc={sc_ids}")


def section_5_lifecycle_rites(today, day_ord, pid):
    print("\n5. Birth, B6 no-omniscience HAS_MET/pending_namings, baptism_rite & godparent")
    _soul("be_wife_p", "Matilda of Beckenham", _dob(today, 25), roles=["Resident", "Lady"], room_id="be_solar", sleep_room="be_solar", home_id="be_fort", faith="rel_catholic")
    _edge("MARRIED_TO", pid, "be_wife_p"); locs[pid] = "be_hall"
    conn.execute("MATCH (c:Character {id: 'be_wife_p'}) SET c.pregnant_due = $d, c.pregnant_by = $p, c.pregnant_since = $s",
                 {"d": today, "p": pid, "s": today - datetime.timedelta(days=280)})
    before = {r[0] for r in _rows("MATCH (m:Character {id: 'be_wife_p'})-[:IS_PARENT_OF]->(k:Character) RETURN k.id")}
    lc._give_birth(conn, {"cid": "be_wife_p", "name": "Matilda of Beckenham", "noble": True, "dob": _dob(today, 25),
                          "gender": "Female", "health": 80, "placeholder": False, "roles": ["Resident", "Lady"],
                          "due": today, "by": pid, "hidden_traits": [], "visible_traits": [], "vampire": False}, day_ord, [], {})
    after = [r[0] for r in _rows("MATCH (m:Character {id: 'be_wife_p'})-[:IS_PARENT_OF]->(k:Character) RETURN k.id ORDER BY k.id") if r[0] not in before]
    nb_id = after[0] if after else ""
    nb_home = (_one("MATCH (c:Character {id: $i}) RETURN coalesce(c.home_id, '')", {"i": nb_id}) or [""])[0] if nb_id else ""
    met_absent = bool(nb_id and _one("MATCH (:Character {id: $p})-[:HAS_MET]-(:Character {id: $k}) RETURN 1", {"p": pid, "k": nb_id}))
    unheard = [x["child_id"] for x in lc.list_pending_namings(conn, heard_only=True)]
    all_pn = [x["child_id"] for x in lc.list_pending_namings(conn, heard_only=False)]
    word._birth_word_heard(conn, {"kind": "birth", "subjects": [nb_id]})
    heard = [x["child_id"] for x in lc.list_pending_namings(conn, heard_only=True)]
    named = lc.complete_naming(conn, nb_id, "Aelred") if nb_id else {}
    met_after = bool(nb_id and _one("MATCH (:Character {id: $p})-[:HAS_MET]-(:Character {id: $k}) RETURN 1", {"p": pid, "k": nb_id}))
    deed_ok = bool(nb_id and _one("MATCH (d:Deed)<-[:INVOLVED_IN]-(c:Character {id: $k}) WHERE d.kind = 'naming' RETURN d.id ORDER BY d.id LIMIT 1", {"k": nb_id}))
    check("5a Birth home_id, B6 zero-oracle absent HAS_MET/heard -> word -> complete_naming + deed",
          bool(nb_id) and bool(nb_home) and not met_absent and nb_id not in unheard and nb_id in all_pn
          and nb_id in heard and named.get("ok") and str(named.get("name", "")).startswith("Aelred") and met_after and deed_ok,
          f"nb={nb_id} home={nb_home} met0={met_absent} met1={met_after} unheard={nb_id in unheard} heard={nb_id in heard} deed={deed_ok}")

    _soul("be_bap", "Cuthbert of Beckenham", today - datetime.timedelta(days=7), gender="Male", room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    _edge("IS_PARENT_OF", "be_lord", "be_bap"); _edge("IS_PARENT_OF", "be_mom", "be_bap")
    religion_engine._run_day(conn, day_ord, True, [], {})
    ev = _one("MATCH (e:EventNode) WHERE e.template_key = 'baptism_rite' AND e.detail CONTAINS 'be_bap' RETURN e.id ORDER BY e.id LIMIT 1")
    gp1 = rc.set_baptism_godparent(conn, "be_bap", "be_chap")
    _soul("be_bap2", "Hilda of Beckenham", today - datetime.timedelta(days=30), room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    gp2 = rc.set_baptism_godparent(conn, "be_bap2", "be_chap")
    gcs, gps = [x["id"] for x in town_rites.godchildren_of(conn, "be_chap")], town_rites.godparents_of(conn, "be_bap2")
    check("5b 2-hop baptism_rite scheduled, set_baptism_godparent & OI-1096 godchildren_of",
          bool(ev) and gp1.get("ok") and gp2.get("ok") and "be_bap2" in gcs and "be_chap" in gps,
          f"ev={bool(ev)} gp1={gp1} gp2={gp2} gcs={gcs} gps={gps}")


def section_6_graduation_traits(today, day_ord, now_min):
    print("\n6. Age-2 graduation (incl B8 in-nursery bed check) & OI-3236/OI-4727 adult traits")
    _soul("be_grad", "Leofric of Beckenham", _dob(today, INFANT_AGE), gender="Male", room_id="be_solar", sleep_room="be_solar", home_id="be_fort", faith="rel_catholic")
    ic.pick_up(conn, "be_mom", "be_grad", "be_solar", day=day_ord, minute=540)
    pose_book.claim(conn, "be_grad", "be_solar", {"id": "be_bed_s", "name": "Lord's Bed"}, "lie", now_min, minutes=120, src=pose_book.INFANT_SRC)
    level_up.level_up_child(conn, "be_grad", day_ord=day_ord, dress=False)
    slp = (_one("MATCH (:Character {id: 'be_grad'})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1") or [""])[0]
    conn.execute("MATCH (:LocationNode {id: 'be_nursery'})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' AND a.name <> 'Cradle' DETACH DELETE a")
    _soul("be_grad_n", "Nursery Two", _dob(today, INFANT_AGE), room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    level_up.level_up_child(conn, "be_grad_n", day_ord=day_ord, dress=False)
    nurs_beds = len(_rows("MATCH (:LocationNode {id: 'be_nursery'})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' AND a.name IN ['Bed', 'Trundle Bed'] RETURN a.id"))
    check("6a Age-2 level_up_child clears carry/cradle, moves SLEEPS_AT & B8 places nursery bed",
          ic.carrier_of(conn, "be_grad") is None and pose_book.peek(conn, "be_grad", now_min) is None
          and slp == "be_nursery" and nurs_beds >= 1, f"slp={slp} nurs_beds={nurs_beds}")

    _soul("be_y13", "Youth 13", _dob(today, CHILD_AGE), sexuality="Asexual / Undeveloped", visible=["Kind", "Honest"], room_id="be_hall", home_id="be_fort")
    _soul("be_y16", "Youth 16", _dob(today, ADULT_AGE), sexuality="Asexual / Undeveloped", visible=["Brave", "Honest"], placeholder=True, soul_str="old bio", room_id="be_hall", home_id="be_fort")
    by_cid = {
        "be_y13": {"cid": "be_y13", "dob": _dob(today, CHILD_AGE), "gender": "Female", "placeholder": False, "visible_traits": ["Kind", "Honest"], "hidden_traits": [], "sexuality": "Asexual / Undeveloped"},
        "be_y16": {"cid": "be_y16", "dob": _dob(today, ADULT_AGE), "gender": "Male", "placeholder": True, "visible_traits": ["Brave", "Honest"], "hidden_traits": [], "sexuality": "Asexual / Undeveloped"},
    }
    lc._coming_of_age_traits(conn, by_cid, day_ord)
    s13 = (_one("MATCH (c:Character {id: 'be_y13'}) RETURN c.sexuality") or [""])[0]
    r16 = _one("MATCH (c:Character {id: 'be_y16'}) RETURN c.visible_traits, c.sexuality, c.soul")
    _soul("be_enr16", "Enrich 16", _dob(today, ADULT_AGE), sexuality="Asexual / Undeveloped", visible=["Kind", "Honest", "Brave"], placeholder=True, room_id="be_hall", home_id="be_fort")
    enr_ctx = main._ondemand_context(conn, "be_enr16")
    enr_m = enr_ctx["mock"] if isinstance(enr_ctx, dict) else None
    check("6b Age-13 sexuality, Age-16 adult traits (incl placeholder) & OI-4727 enrichment preservation",
          bool(s13) and "undeveloped" not in s13.lower() and r16 and len(r16[0] or []) >= generator.ADULT_TRAIT_AXES
          and "undeveloped" not in (r16[1] or "").lower() and (r16[2] or "") == ""
          and enr_m is not None and len(enr_m.visible_traits or []) >= generator.ADULT_TRAIT_AXES
          and "undeveloped" not in (enr_m.sexuality or "").lower(),
          f"s13={s13} r16={r16} enr={(enr_m.visible_traits, enr_m.sexuality) if enr_m else None}")


def section_7_pregnancy_bump(today):
    print("\n7. Fortnightly 14-day pregnancy bump (OI-4773)")
    sys.path.insert(0, os.path.join(REPO, "spikes", "mannequin", "gamemap"))
    import adapter  # noqa: E402
    sample = _one("MATCH (c:Character) WHERE c.gender = 'Female' AND c.outfit IS NOT NULL AND c.outfit <> '' "
                  "AND c.physique IS NOT NULL AND c.physique <> '' RETURN c.physique, c.outfit ORDER BY c.id LIMIT 1")
    phys_s = sample[0] if sample else json.dumps({"height_cm": 165, "complexion": "fair", "hair_colour": "brown"})
    outf_s = sample[1] if sample else json.dumps({"worn": {"gown": "linen_gown"}, "band": "noble"})
    _soul("be_preg_01", "Pregnant Lady", _dob(today, 24), room_id="be_solar", home_id="be_fort", physique=phys_s, outfit=outf_s)
    s0 = body_bake.snapshot(conn, "be_preg_01")
    has_p0 = bool(s0) and any(isinstance(x, list) and x and x[0] == "pregnant" for x in body_bake._body_fields(s0))
    vals, sn_126 = [], None
    for dg in (100, 112, 125, 126, 280):
        conn.execute("MATCH (c:Character {id: 'be_preg_01'}) SET c.pregnant_since = $s, c.pregnant_due = $d",
                     {"s": today - datetime.timedelta(days=dg), "d": today + datetime.timedelta(days=280 - dg)})
        sn = body_bake.snapshot(conn, "be_preg_01")
        if dg == 126: sn_126 = sn
        vals.append((dg, sn["pregnant"], body_bake._hash16(body_bake._body_fields(sn))))
    ad_126 = adapter.adapt(sn_126)["soul"]
    check("7a Non-pregnant zero cache churn, 14-day quantized bump & adapter continuous float",
          bool(s0) and s0["pregnant"] == 0.0 and not has_p0 and vals[0][1] == 0.0
          and vals[1][1] == vals[2][1] == round(1 / 12, 3) and vals[1][2] == vals[2][2]
          and vals[3][1] == round(2 / 12, 3) and vals[3][2] != vals[2][2] and vals[4][1] == 1.0
          and ad_126["pregnant"] == round(2 / 12, 3), f"vals={vals} ad={ad_126.get('pregnant')}")


def section_9_parley_card(today, day_ord, pid):
    print("\n9. Parley LLM grounding, deed_menu baby acts & CharacterCard guards")
    locs["be_mom"] = locs["be_b1"] = locs[pid] = "be_nursery"
    ic.clear_infant_state(conn, "be_b1")
    speaker = {"id": "be_mom", "name": "Eleanor of Beckenham", "gender": "Female", "age": 26, "roles": ["Resident", "Lady"], "visible_traits": [], "hidden_traits": []}
    player = {"id": pid, "name": "Lord Player", "gender": "Male", "age": 30, "roles": ["Player"]}
    b1 = {"id": "be_b1", "name": "Aldith of Beckenham", "gender": "Female", "age": 0, "is_dead": False, "roles": ["Resident"], "visible_traits": [], "hidden_traits": [], "spouse": None}
    facts = main.get_known_facts_about_others(conn, speaker, [player], "")
    in_absent = "SECTION 3: ABSENT PEOPLE" in facts and "Aldith of Beckenham" in facts.split("SECTION 3: ABSENT PEOPLE", 1)[1]
    bline = infant_api.build_babes_prompt_line(conn, speaker, player, locs).strip()
    sents = len([s for s in re.split(r"[.!?]+", bline) if s.strip()])
    check("9a Present infant excluded from ABSENT PEOPLE & compact DYN_INFANTS_IN_ROOM <= 2 sentences",
          not in_absent and "Aldith of Beckenham" in bline and 1 <= sents <= 2, f"in_absent={in_absent} sents={sents} bline={bline!r}")

    if not _one("MATCH (:LocationNode {id: 'be_nursery'})-[:CONTAINS]->(a:LocationNode) WHERE a.name = 'Cradle' RETURN a.id"):
        _loc("be_cradle_9", "Cradle", "AssetPoint", {"facing": 0.0}, parent="be_nursery", x=1.5, y=1.5)
    acts1 = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(deed_menu.build_deed_menu(conn, speaker, [speaker, player, b1], locations=locs))}
    ic.pick_up(conn, "be_mom", "be_b1", "be_nursery", day=day_ord, minute=540)
    acts2 = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(deed_menu.build_deed_menu(conn, speaker, [speaker, player, b1], locations=locs))}
    ic.clear_infant_state(conn, "be_b1")
    check("9b deed_menu exposes take_infant/rock_cradle in cradle & lay_infant/hand_infant when carried",
          {"take_infant", "rock_cradle"} <= acts1 and {"lay_infant", "hand_infant"} <= acts2, f"acts1={acts1} acts2={acts2}")

    dos = player_api._character_dossier_impl("be_bap2")
    cc_src = open(os.path.join(REPO, "game", "src", "ui", "CharacterCard.ts"), encoding="utf-8").read()
    check("9c Dossier & CharacterCard infant guards (no Marital/skills/jealousy, godparents present)",
          dos.get("infant") is True and dos.get("marital") is None and dos.get("skills") == []
          and dos.get("jealousy") is None and any(g["id"] == "be_chap" for g in dos.get("godparents") or []) and "!d.infant" in cc_src,
          f"inf={dos.get('infant')} mar={dos.get('marital')} sk={dos.get('skills')} gp={dos.get('godparents')}")


def section_8_chunked_span(today):
    print("\n8. Chunked span_engine.run_to_birthday (OI-2156)")
    _soul("be_heir", "Heir Babe", _dob(today, INFANT_AGE, days_offset=2), gender="Male", room_id="be_nursery", sleep_room="be_nursery", home_id="be_fort", faith="rel_catholic")
    c1 = span_engine.run_to_birthday(conn, "be_heir", age=INFANT_AGE, max_days_chunk=1)
    c2 = span_engine.run_to_birthday(conn, "be_heir", age=INFANT_AGE, max_days_chunk=14)
    check("8a run_to_birthday(max_days_chunk=1 then 14) returns incremental chunk then completes",
          c1.get("ok") and c1.get("done") is False and int(c1) == 1 and 0 < float(c1.get("progress_pct", 0)) < 100
          and c2.get("ok") and c2.get("done") is True and (c2.get("age") or 0) >= INFANT_AGE and float(c2.get("progress_pct", 0)) == 100.0,
          f"c1={dict(c1)} c2={dict(c2)}")


def main_run():
    ic.ensure_schema(conn); lc.configure(conn)
    row = _one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    today = row[0] if (row and row[0]) else datetime.date(1066, 6, 1)
    day_ord = today.toordinal()
    now_min = day_ord * 1440 + int((row[1] if row else 540) or 540)
    pid = _one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    _setup_fort(today)
    section_1_infant_care(today, day_ord, now_min, pid)
    section_2_carers_nurseries(today)
    section_3_4_autonomy_travel(today, now_min, pid)
    section_5_lifecycle_rites(today, day_ord, pid)
    section_6_graduation_traits(today, day_ord, now_min)
    section_7_pregnancy_bump(today)
    section_9_parley_card(today, day_ord, pid)
    section_8_chunked_span(today)
    print(f"\nSUMMARY: {PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main_run()
