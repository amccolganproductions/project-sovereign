"""wedding_ceremony_probe.py - Wave 2 Slice 2A verification (OI-1090, OI-1093, OI-1095).
Run: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wedding_ceremony_probe"""
import datetime, json, os, sys
from types import SimpleNamespace

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import kuzu
import dialogue_actions as da, dialogue_dynamic_ext as ddx, parley_session as ps
from db import (
    church_court as cc, church_session as cs, deed_menu as dm, drama_engine as de,
    justice_engine as je, life_deeds, matchmaking as mm, posture, probe_fixtures,
    religion as rel, religion_mechanics as rm, schema, wedding_ceremony as wc, word,
)

PASSED, FAILED = [], []
def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name if ok else f"{name} ({detail})")
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail and not ok else ""))

def _one(conn, q, p=None):
    r = conn.execute(q, p or {})
    return r.get_next() if r.has_next() else None

def _rows(conn, q, p=None):
    r, out = conn.execute(q, p or {}), []
    while r.has_next(): out.append(r.get_next())
    return out

def _set_clock(conn, d_ord, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t, g.span_state = ''",
                 {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})

def _mk_char(conn, cid, name, gender, dob, *, roles=("Resident",), is_noble=False, piety=60, gold=500, loc=""):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $n, gender: $g, gold: $au})",
                                 {"id": cid, "n": name, "g": gender, "au": int(gold)})
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $dob, c.is_noble = $nb, c.roles = $r, "
                 "c.is_dead = false, c.piety = $p, c.stress = 0, c.birth_status = 'legitimate'",
                 {"id": cid, "dob": dob, "nb": bool(is_noble), "r": list(roles), "p": int(piety)})
    rel.follow(conn, cid, "rel_catholic")
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})

def _mk_loc(conn, lid, name, ltype, parent="", blob="{}"):
    conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": lid})
    probe_fixtures.create_cypher(conn, "CREATE (l:LocationNode {id: $id, name: $n, type: $t, blob: $b})",
                                 {"id": lid, "n": name, "t": ltype, "b": blob})
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                     {"p": parent, "c": lid})

def _betroth(conn, a, b, wed_date):
    rm.betroth(conn, a, b, wed_date)

def main_():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("SKIP: SOVEREIGN_WORLD_DIR unset (run via run_probes.py)"); sys.exit(0)
    db = kuzu.Database(os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")); conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn); de.ensure_schema(conn); rm.ensure_schema(conn); je.ensure_schema(conn)
        pid = str((_one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0])
        seat = word.seat_of(conn, pid) or ""
        county = je.county_of(conn, seat) if seat else ""
        c_seat = cc.seat_of(conn, county) if county else None
        from db import faith_policy
        if not c_seat or not c_seat.get("head_id") or not c_seat.get("structure_id") or not faith_policy.church_court_sits(conn, county):
            for (co_id,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id"):
                s = cc.seat_of(conn, co_id)
                if s and s.get("head_id") and s.get("settlement_id") and faith_policy.church_court_sits(conn, co_id):
                    county, c_seat = co_id, s; break
        cur_d = (_one(conn, "MATCH (g:GameState) RETURN g.current_date") or [datetime.date(1067, 5, 1)])[0]
        D0 = (cur_d.date() if hasattr(cur_d, "date") else cur_d).toordinal()
        dob_adult = datetime.date.fromordinal(D0 - 9000)

        print("\nA. Nave seating, officiant & posture (OI-1093)")
        town_id = (c_seat or {}).get("settlement_id") or seat
        _mk_loc(conn, "wc_ch", "St. Jude Church", "Structure", town_id, json.dumps({"charter_subcategory": "Church"}))
        _mk_loc(conn, "wc_narthex", "Narthex", "Room", "wc_ch", json.dumps({"room_role": "entrance"}))
        _mk_loc(conn, "wc_nave", "Church Nave", "Room", "wc_ch", json.dumps({"room_role": "sanctuary"}))
        _mk_char(conn, "wc_priest", "Father Oswin", "Male", dob_adult, roles=("Priest",), loc="wc_nave")
        check("A1 nave_room_of prefers sanctuary Nave over Narthex", wc.nave_room_of(conn, "wc_ch") == "wc_nave")
        check("A2 officiant_for_church finds church Priest", wc.officiant_for_church(conn, "wc_ch", town_id) == "wc_priest")
        check("A3 posture matches seat for rite activities",
              all(posture.stance_for_activity(a) == "seat" for a in ("wedding rite", "baptism", "funeral rite", "standing at the rites", "at the ceremony", "oaths")))

        print("\nB. Live-vow deferral, Kuzu Law #10, altar objection & morning-after echo (OI-1090)")
        for cid, nm, g in (("wc_g1", "Aldric", "Male"), ("wc_b1", "Edith", "Female"),
                           ("wc_lover", "Aelith", "Female"), ("wc_guest", "Godwin", "Male")):
            _mk_char(conn, cid, nm, g, dob_adult, loc="wc_nave")
        conn.execute("MATCH (a:Character {id: 'wc_lover'}), (b:Character {id: 'wc_g1'}) CREATE (a)-[:IS_LOVER]->(b)")
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: 'wc_g1'}) CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid})
        d1 = D0 + 2; _betroth(conn, "wc_g1", "wc_b1", datetime.date.fromordinal(d1)); _set_clock(conn, d1, 480)
        check("B1 is_live_wedding True for player kin on wedding day before 12:15", wc.is_live_wedding(conn, "wc_g1", "wc_b1", d1))
        mm._wedding_scan(conn, d1, [], {})
        ev1 = wc.event_id("wc_g1", "wc_b1", d1)
        check("B2 _wedding_scan defers rm.wed and stages wedding_ceremony EventNode",
              not wc._married(conn, "wc_g1", "wc_b1") and wc.state(conn, ev1)["phase"] == "scheduled")
        scols = [r[1] for r in _rows(conn, "CALL TABLE_INFO('EventNode') RETURN *") if r[2] == "STRING"]
        erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN " + ", ".join(f"e.{c}" for c in scols), {"id": ev1})
        check("B3 wedding EventNode has zero NULL STRING cols (Kuzu Law #10)", erow is not None and all(v is not None for v in erow))
        r_ev1 = wc.state(conn, ev1)["room_id"] or "wc_nave"
        off = wc.offer_for(conn, r_ev1, pid, now_min=d1 * 1440 + 660)
        check("B4 offer_for returns live contract in ceremony window", bool(off) and off["ev_id"] == ev1 and off["can_convene"], str(off))
        conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = $d", {"p": pid, "d": d1 + 5})
        check("B5 captive bystander barred from offer_for and convene",
              wc.offer_for(conn, r_ev1, pid, now_min=d1 * 1440 + 660) is None and not wc.convene(conn, ev1, pid=pid, now_min=d1 * 1440 + 660)["ok"])
        conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = 0", {"p": pid})
        locs = {c: r_ev1 for c in (pid, "wc_g1", "wc_b1", "wc_lover", "wc_guest", "wc_priest")}
        c1 = wc.convene(conn, ev1, pid=pid, room_id=r_ev1, locations=locs, now_min=d1 * 1440 + 660)
        p1 = wc.proceed(conn, ev1, pid=pid, locations=locs, now_min=d1 * 1440 + 662)
        check("B6 convene + proceed triggers altar objection from present lover",
              c1["ok"] and p1["phase"] == "objection" and (p1.get("objector") or {}).get("cid") == "wc_lover", str(p1))
        a1 = wc.answer(conn, ev1, "overrule", pid=pid, now_min=d1 * 1440 + 664, locations=locs)
        r1 = wc.proceed(conn, ev1, pid=pid, locations=locs, now_min=d1 * 1440 + 665)
        wit_knows = bool(_one(conn, "MATCH (c:Character {id: 'wc_guest'})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"d": life_deeds.wedding_id("wc_g1", "wc_b1")}))
        check("B7 overrule + proceed weds pair and broadcasts morning-after witness deed",
              a1["phase"] == "vows" and r1["verdict"] == "wed" and wc._married(conn, "wc_g1", "wc_b1") and wit_knows, str(r1))

        print("\nC. Sustained objection halt & +30d delay")
        for cid, nm, g in (("wc_g2", "Leofric", "Male"), ("wc_b2", "Hilda", "Female"), ("wc_g3", "Wulf", "Male"), ("wc_b3", "Gyda", "Female")):
            _mk_char(conn, cid, nm, g, dob_adult, loc="wc_nave")
        _betroth(conn, "wc_g2", "wc_b2", datetime.date.fromordinal(d1))
        ev2 = wc.stage_wedding(conn, "wc_g2", "wc_b2", d1, church_id="wc_ch", room_id="wc_nave", attendees=["wc_guest"])
        wc.convene(conn, ev2, pid=pid, room_id="wc_nave", locations=locs, now_min=d1 * 1440 + 660)
        p2 = wc.proceed(conn, ev2, pid=pid, objector_act={"cid": "wc_guest", "reason": "enmity"}, locations=locs, now_min=d1 * 1440 + 661)
        h2 = wc.answer(conn, ev2, "halt", pid=pid, locations=locs, now_min=d1 * 1440 + 662)
        check("C1 LLM object_wedding + halt breaks betrothal",
              p2["phase"] == "objection" and h2["verdict"] == "halted"
              and not _one(conn, "MATCH (a:Character {id: 'wc_g2'})-[:BETROTHED_TO]->(b:Character {id: 'wc_b2'}) RETURN a.id"), str(h2))
        _betroth(conn, "wc_g3", "wc_b3", datetime.date.fromordinal(d1))
        ev3 = wc.stage_wedding(conn, "wc_g3", "wc_b3", d1, church_id="wc_ch", room_id="wc_nave")
        wc.convene(conn, ev3, pid=pid, room_id="wc_nave", locations=locs, now_min=d1 * 1440 + 660)
        dl3 = wc.answer(conn, ev3, "delay", pid=pid, locations=locs, now_min=d1 * 1440 + 662)
        new_wd = (_one(conn, "MATCH (a:Character {id: 'wc_g3'})-[r:BETROTHED_TO]->(b:Character {id: 'wc_b3'}) RETURN r.wed_day") or [None])[0]
        check("C2 delay postpones betrothal by 30 days", dl3["halt_mode"] == "delayed" and new_wd == datetime.date.fromordinal(d1 + 30), str(new_wd))

        print("\nD. auto_settle_due & N daily passes == N-day jump parity")
        for cid, nm, g in (("wc_gp", "Osric", "Male"), ("wc_bp", "Ealdgyth", "Female"),
                           ("wc_gj", "Beorn", "Male"), ("wc_bj", "Mildred", "Female"),
                           ("wc_ga", "Siward", "Male"), ("wc_ba", "Wynflaed", "Female")):
            _mk_char(conn, cid, nm, g, dob_adult, loc="wc_nave")
        for g in ("wc_gp", "wc_gj"):
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $g}) CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid, "g": g})
        d_par = D0 + 5
        _betroth(conn, "wc_gp", "wc_bp", datetime.date.fromordinal(d_par))
        _set_clock(conn, d_par, 480); st_walk = {}
        mm._wedding_scan(conn, d_par, [], st_walk); staged_walk = not wc._married(conn, "wc_gp", "wc_bp")
        _set_clock(conn, d_par + 1, 480); mm._wedding_scan(conn, d_par + 1, [], st_walk)
        wd_walk = (_one(conn, "MATCH (a:Character {id: 'wc_gp'}) RETURN a.last_wed_day") or [None])[0]
        _betroth(conn, "wc_gj", "wc_bj", datetime.date.fromordinal(d_par))
        _set_clock(conn, d_par + 2, 480); st_jump = {}; mm._wedding_scan(conn, d_par, [], st_jump)
        wd_jump = (_one(conn, "MATCH (a:Character {id: 'wc_gj'}) RETURN a.last_wed_day") or [None])[0]
        check("D1 N daily passes == N-day jump (identical wed date & stats)",
              staged_walk and wd_walk == wd_jump == d_par
              and st_walk.get("stats", {}).get("weddings") == st_jump.get("stats", {}).get("weddings") == 1, f"{wd_walk}/{st_walk} vs {wd_jump}/{st_jump}")
        _betroth(conn, "wc_ga", "wc_ba", datetime.date.fromordinal(d_par))
        wc.stage_wedding(conn, "wc_ga", "wc_ba", d_par, church_id="wc_ch", room_id="wc_nave")
        check("D2 auto_settle_due auto-weds past 12:15", wc.auto_settle_due(conn, d_par * 1440 + 735) >= 1 and wc._married(conn, "wc_ga", "wc_ba"))

        print("\nE. Church Court Annulment Hearing (religion_mechanics + church_court + church_session)")
        c_seat = cc.seat_of(conn, county) or c_seat
        c_struct = (c_seat or {}).get("structure_id") or ""
        c_room = wc.nave_room_of(conn, c_struct) if c_struct else ""
        if c_struct and (not c_room or c_room == c_struct):
            c_room = "wc_ch_seat_nave"
            _mk_loc(conn, c_room, "Church Nave", "Room", c_struct, json.dumps({"room_role": "sanctuary"}))
        c_room = c_room or "wc_nave"
        p_gen = (_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.gender, 'Male')", {"p": pid}) or ["Male"])[0]
        _mk_char(conn, "wc_sp", "Beatrice", "Female" if p_gen == "Male" else "Male", dob_adult, loc=c_room)
        conn.execute("MATCH (p:Character {id: $p}) SET p.piety = 200, p.gold = 10000", {"p": pid})
        rel.follow(conn, pid, "rel_catholic")
        conn.execute("MATCH (p:Character {id: $p})-[r:LOCATED_IN]->() DELETE r", {"p": pid})
        conn.execute("MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (p)-[:LOCATED_IN]->(l)", {"p": pid, "l": c_room})
        rm.wed(conn, pid, "wc_sp", datetime.date.fromordinal(D0 - 30), deed=False)
        fri = next(D0 + k for k in range(1, 10) if datetime.date.fromordinal(D0 + k).weekday() == 4)
        sun = fri + 2; _set_clock(conn, fri, 540)
        pet = rm.petition(conn, pid, "annul", "wc_sp", via_letter=True)
        dup = rm.petition(conn, pid, "annul", "wc_sp", via_letter=True)
        check("E1 petition('annul') opens church annulment case + summons without instant divorce",
              pet.get("ok") and bool(pet.get("case_id")) and pet.get("sitting_day") == sun
              and "wc_sp" in rm.spouses_of(conn, pid) and not dup.get("ok") and dup.get("case_id") == pet["case_id"], str(pet))
        ps.set_formal(False); _set_clock(conn, sun, 660)
        conv = cs.convene(conn, pid, case_id=pet["case_id"], room_id=c_room, locations={pid: c_room}, now_min=sun * 1440 + 660)
        head_id = conv.get("chair_id") or c_seat["head_id"]
        h_menu = dm.build_deed_menu(conn, {"id": head_id, "name": "Archdeacon"}, [{"id": pid, "name": "Lord", "is_player": True}], room_id=c_room, now_min=sun * 1440 + 660)
        h_verbs = {v["properties"]["verb"]["const"] for v in dm.act_variants(h_menu) if "const" in (v.get("properties", {}).get("verb") or {})}
        check("E2 live Sunday annulment hearing auto-exposes grant_annulment / refuse_annulment",
              conv.get("ok") and {"grant_annulment", "refuse_annulment"}.issubset(h_verbs),
              f"conv={conv} head={head_id} f={ps.formal_state()} c={ps.court_state()} m={h_menu.get('annulment_hearing')}")
        res_g = cs.doom(conn, pid, pet["case_id"], llm_choice="granted", now_min=sun * 1440 + 670, locations={pid: c_room})
        has_former = bool(_one(conn, "MATCH (a:Character {id: $p})-[:FORMER_SPOUSE_OF]->(b:Character {id: 'wc_sp'}) RETURN a.id", {"p": pid}))
        check("E3 church_doom 'granted' executes marriage_end.dissolve",
              res_g.get("ok") and res_g.get("kind") == "granted" and "wc_sp" not in rm.spouses_of(conn, pid) and has_former, str(res_g))
        rm.wed(conn, pid, "wc_sp", datetime.date.fromordinal(sun + 1), deed=False); _set_clock(conn, sun + 2, 540)
        pet_r = rm.petition(conn, pid, "annul", "wc_sp", via_letter=True)
        res_r = cs.doom(conn, pid, pet_r["case_id"], llm_choice="refused", now_min=(sun + 7) * 1440 + 670, locations={pid: c_room})
        check("E4 'refused' keeps marriage intact & immediate=True fallback dissolves directly",
              res_r.get("ok") and "wc_sp" in rm.spouses_of(conn, pid)
              and rm.petition(conn, pid, "annul", "wc_sp", via_letter=True, immediate=True).get("ok")
              and "wc_sp" not in rm.spouses_of(conn, pid))

        print("\nF. All 7 Wave 2 LLM Acts & Dynamic Prompts")
        sp, pl = {"id": "wc_guest", "name": "Godwin", "age": 30}, [{"id": pid, "name": "Lord", "is_player": True, "age": 30}]
        sess = SimpleNamespace(wedding_objection={"groom": "Aldric", "bride": "Edith"}, wedding_vows=True,
                               vows_offer=True, homage_oath={"liege": "King William"}, case_kind="annulment")
        m_all = dm.build_deed_menu(conn, sp, pl, sess=sess, room_id="wc_nave", now_min=d1 * 1440 + 660)
        v_list = [v["properties"]["verb"]["const"] for v in dm.act_variants(m_all) if "const" in (v.get("properties", {}).get("verb") or {})]
        w2_verbs = {"object_wedding", "swear_vows", "refuse_vows", "swear_homage", "refuse_homage", "grant_annulment", "refuse_annulment"}
        check("F1 all 7 Wave 2 acts present in act_variants with zero duplicate refuse_vows",
              w2_verbs.issubset(v_list) and v_list.count("refuse_vows") == 1, str(v_list))
        plines = dm.menu_prompt_lines(m_all)["people"]
        check("F2 DYN_WEDDING_OBJECTION & DYN_HOMAGE_OATH render with filled slots",
              "Aldric" in plines and "Edith" in plines and "King William" in plines and ddx.DYN_WEDDING_OBJECTION.split("{")[0] in plines)
        ex = lambda menu, act: da.execute_structured(conn, sp, {"acts": [act], "grammar": "json_schema"}, menu, locations={pid: "wc_nave", "wc_guest": "wc_nave"})
        m_w1 = dm.build_deed_menu(conn, sp, pl, vows_offer=True, room_id="wc_nave", now_min=d1 * 1440 + 660)
        m_none = dm.build_deed_menu(conn, sp, pl, room_id="wc_nave", now_min=d1 * 1440 + 660)
        r_obj, r_swv, r_rfv = ex(m_all, {"verb": "object_wedding", "reason": "prior_bond"}), ex(m_all, {"verb": "swear_vows"}), ex(m_all, {"verb": "refuse_vows"})
        r_swh, r_rfh = ex(m_all, {"verb": "swear_homage"}), ex(m_all, {"verb": "refuse_homage"})
        r_gra, r_rfa = ex(m_all, {"verb": "grant_annulment"}), ex(m_all, {"verb": "refuse_annulment"})
        check("F3 execute_structured routes all 7 Wave 2 acts, preserves Wave 1 vows, & drops ungated acts",
              r_obj[0]["kind"] == "rite" and r_obj[0]["reason"] == "prior_bond" and r_swv[0]["kind"] == "rite"
              and r_rfv[0]["kind"] == "rite" and ex(m_w1, {"verb": "refuse_vows"})[0]["kind"] == "faith"
              and r_swh[0]["kind"] == "rite" and r_rfh[0]["kind"] == "rite"
              and r_gra[0]["kind"] == "church_court" and r_gra[0]["verdict"] == "granted"
              and r_rfa[0]["verdict"] == "refused" and not ex(m_none, {"verb": "object_wedding", "reason": "enmity"}))

        print("\nG. Wave 2 Integration Regressions (rites_api flag cleanup, NPC jilter, annulment title)")
        import rites_api
        _mk_char(conn, "wc_g4", "Wulfric", "Male", dob_adult, loc="wc_nave")
        _mk_char(conn, "wc_b4", "Aelfgifu", "Female", dob_adult, loc="wc_nave")
        _betroth(conn, "wc_g4", "wc_b4", datetime.date.fromordinal(d1))
        ev4 = wc.stage_wedding(conn, "wc_g4", "wc_b4", d1, church_id="wc_ch", room_id="wc_nave", attendees=["wc_guest"])
        fake_m = SimpleNamespace(conn=conn, character_locations={pid: "wc_nave", "wc_g4": "wc_nave", "wc_b4": "wc_nave", "wc_guest": "wc_nave"},
                                 _moot_player_id=lambda: pid, parley_wedding_objection=None, parley_wedding_vows=None)
        old_m = sys.modules.get("main"); sys.modules["main"] = fake_m; rites_api.configure(conn)
        try:
            _set_clock(conn, d1, 660)
            rites_api.wedding_convene(rites_api.WeddingBody(ev_id=ev4))
            p4 = wc.proceed(conn, ev4, pid=pid, objector_act={"cid": "wc_guest", "reason": "enmity"}, locations=fake_m.character_locations, now_min=d1 * 1440 + 661)
            rites_api.wedding_state(ev4)
            obj_armed = isinstance(fake_m.parley_wedding_objection, dict) and fake_m.parley_wedding_objection.get("groom_name") == "Wulfric"
            rites_api.wedding_answer(rites_api.WeddingBody(ev_id=ev4, choice="overrule"))
            rites_api.wedding_answer(rites_api.WeddingBody(ev_id=ev4, choice="swear"))
            check("G1 rites_api populates groom/bride on objection and clears parley_wedding_* when done",
                  p4["phase"] == "objection" and obj_armed and fake_m.parley_wedding_objection is None and fake_m.parley_wedding_vows is None,
                  f"armed={obj_armed} obj={fake_m.parley_wedding_objection} vows={fake_m.parley_wedding_vows}")
        finally:
            if old_m is None: sys.modules.pop("main", None)
            else: sys.modules["main"] = old_m
        _mk_char(conn, "wc_g5", "Cerdic", "Male", dob_adult, loc="wc_nave")
        _mk_char(conn, "wc_b5", "Wynna", "Female", dob_adult, loc="wc_nave")
        _betroth(conn, "wc_g5", "wc_b5", datetime.date.fromordinal(d1))
        ev5 = wc.stage_wedding(conn, "wc_g5", "wc_b5", d1, church_id="wc_ch", room_id="wc_nave")
        wc.convene(conn, ev5, pid=pid, room_id="wc_nave", locations=locs, now_min=d1 * 1440 + 660)
        a5 = wc.answer(conn, ev5, "refuse", pid=pid, actor_cid="wc_b5", now_min=d1 * 1440 + 662, locations=locs)
        bd5 = _one(conn, "MATCH (c:Character {id: 'wc_b5'})-[r:INVOLVED_IN]->(d:Deed {kind: 'betrothal_broken'}) WHERE r.role = 'actor' RETURN d.id ORDER BY d.id LIMIT 1")
        check("G2 wedding_ceremony.answer(..., actor_cid=npc) attributes refusal jilter to NPC",
              a5.get("verdict") == "halted" and bool(bd5), f"a5={a5} bd5={bd5}")
        rm.wed(conn, pid, "wc_sp", datetime.date.fromordinal(sun + 8), deed=False); _set_clock(conn, sun + 9, 540)
        pet_t = wc.press_annulment_petition(conn, pid, "wc_sp", now_min=(sun + 9) * 1440 + 540, spend=False)
        sun_t = pet_t.get("sitting_day") or (sun + 14); _set_clock(conn, sun_t, 660); ps.set_formal(False)
        off_t = cs.offer_for(conn, c_room, pid, now_min=sun_t * 1440 + 660)
        check("G3 church_session.offer_for labels annulment sitting 'Church court: annulment'",
              bool(pet_t.get("ok")) and bool(off_t) and off_t.get("case_kind") == "annulment" and "annulment" in (off_t.get("title") or "").lower(),
              f"pet_t={pet_t} off_t={off_t}")
        if pet_t.get("case_id"):
            cs.doom(conn, pid, pet_t["case_id"], llm_choice="granted", now_min=sun_t * 1440 + 670, locations={pid: c_room})
    finally:
        ps.set_formal(False); conn.close(); db.close()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED: " + "; ".join(FAILED)); sys.exit(1)

if __name__ == "__main__":
    main_()
