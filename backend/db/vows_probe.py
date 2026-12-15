"""vows_probe.py — Live Religious Vows, Celibacy, Succession & Non-Death Abdication (OI-4680).

Run via runner (pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe vows_probe
"""
import datetime, json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import kuzu  # noqa: E402
from db import (death_engine as dth, deeds, drama_engine as de, matters, monastery_life as ml,  # noqa: E402
                offers, petitions, purse, religion, religion_mechanics as rm, religious_vows as rv,
                workplace, world_paths)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"PASS {name}")
    else:
        FAIL += 1; print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next(): out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _mk_loc(conn, lid, name, ltype, blob=None, parent=None):
    conn.execute("CREATE (l:LocationNode {id: $id, name: $n, type: $t, polygon: '', footprint: '', blob: $b, "
                 "visual_buildings: '', visual_roads: '', title: ''})",
                 {"id": lid, "n": name, "t": ltype, "b": json.dumps(blob or {})})
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})


def _mk_soul(conn, cid, name, *, dob, gender="Male", roles=None, traits=None, loc="", faith="rel_catholic", noble=False):
    insert_placeholder_char(conn, cid, name, dob, gender, is_noble=noble, roles=list(roles or ["Resident"]))
    if traits:
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": cid, "t": list(traits)})
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
    if faith:
        religion.follow(conn, cid, faith)


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        dth.ensure_schema(conn); rm.ensure_schema(conn); de.ensure_schema(conn); deeds.configure(conn); ml.configure(conn)
        r0 = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = r0[0] if (r0 and r0[0]) else datetime.date(1066, 10, 14)
        day_ord = today.toordinal()
        dob_a = datetime.date(today.year - 25, 4, 1)
        dob_m = datetime.date(today.year - 9, 4, 1)

        # Build isolated county + monastery + hermitage + titles so probe works on ANY world
        _mk_loc(conn, "vp_co", "Vows Shire", "County")
        _mk_loc(conn, "vp_mon", "St Jude Abbey", "Structure", {"kind": "Monastery"}, parent="vp_co")
        _mk_loc(conn, "vp_chap", "Abbey Chapel", "Room", {"kind": "Chapel"}, parent="vp_mon")
        _mk_loc(conn, "vp_herm", "Cliff Hermitage", "Structure", {"kind": "Hermitage"}, parent="vp_co")
        _mk_loc(conn, "vp_hcell", "Hermit's Cell", "Room", {"kind": "Cell"}, parent="vp_herm")
        _mk_loc(conn, "vp_keep", "Vows Keep", "Fortification", parent="vp_co")
        _mk_loc(conn, "vp_hall", "Vows Hall", "Room", parent="vp_keep")
        conn.execute("CREATE (t:TitleNode {id: 'vp_tid', name: 'County of Vows', tier: 'Count', gold: 0, military_strength: 0, succession_law: 'primogeniture', polygon: '', arms: ''})")
        conn.execute("MATCH (t:TitleNode {id: 'vp_tid'}), (c:LocationNode {id: 'vp_co'}) CREATE (t)-[:CAPITAL_LOCATION]->(c)")
        conn.execute("MATCH (t:TitleNode {id: 'vp_tid'}), (r:ReligionNode {id: 'rel_catholic'}) CREATE (t)-[:STATE_RELIGION]->(r)")

        _mk_soul(conn, "vp_abbot", "Brother Bede", dob=dob_a, roles=["Abbot"], loc="vp_chap")
        workplace.set_workplace(conn, "vp_abbot", "vp_mon", role="Abbot")
        _mk_soul(conn, "vp_hermit", "Brother Giles", dob=dob_a, roles=["Hermit"], loc="vp_hcell")
        workplace.set_workplace(conn, "vp_hermit", "vp_herm", role="Hermit")
        _mk_soul(conn, "vp_lord", "Count Hugh", dob=datetime.date(today.year - 45, 1, 1), roles=["Ruler", "Count"], loc="vp_hall", noble=True)
        conn.execute("MATCH (c:Character {id: 'vp_lord'}), (t:TitleNode {id: 'vp_tid'}) CREATE (c)-[:HOLDS_TITLE]->(t)")

        # A. can_take_vows eligibility gates
        _mk_soul(conn, "vp_ok_m", "Young Anselm", dob=dob_a, gender="Male", traits=["Zealous"], loc="vp_hall")
        _mk_soul(conn, "vp_ok_f", "Lady Hilda", dob=dob_a, gender="Female", traits=["Content"], loc="vp_hall")
        _mk_soul(conn, "vp_wed_m", "Married Leo", dob=dob_a, gender="Male", loc="vp_hall")
        _mk_soul(conn, "vp_wed_f", "Wife Emma", dob=dob_a, gender="Female", loc="vp_hall")
        conn.execute("MATCH (a:Character {id: 'vp_wed_m'}), (b:Character {id: 'vp_wed_f'}) CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
        _mk_soul(conn, "vp_wid_f", "Widow Edith", dob=dob_a, gender="Female", loc="vp_hall")
        _mk_soul(conn, "vp_dead_h", "Dead Ivo", dob=dob_a, gender="Male", loc="vp_hall")
        conn.execute("MATCH (c:Character {id: 'vp_dead_h'}) SET c.is_dead = true")
        conn.execute("MATCH (a:Character {id: 'vp_wid_f'}), (b:Character {id: 'vp_dead_h'}) CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
        _mk_soul(conn, "vp_minor", "Boy Tom", dob=dob_m, gender="Male", loc="vp_hall")
        _mk_soul(conn, "vp_capt", "Captive Guy", dob=dob_a, gender="Male", loc="vp_hall")
        conn.execute("MATCH (c:Character {id: 'vp_capt'}) SET c.gaoled_until_day = $d", {"d": day_ord + 20})
        _mk_soul(conn, "vp_ath", "Doubter Reyn", dob=dob_a, gender="Male", loc="vp_hall", faith="rel_atheism")
        _mk_soul(conn, "vp_sun_f", "Amina", dob=dob_a, gender="Female", loc="vp_hall", faith="rel_sunni")
        _mk_soul(conn, "vp_norse_f", "Dagny Norse", dob=dob_a, gender="Female", loc="vp_hall", faith="rel_norse")
        _mk_soul(conn, "vp_stranger", "Passing Walter", dob=dob_a, gender="Male", loc="vp_hall", faith="rel_catholic")
        check("A1 eligible adult male/female & widow pass can_take_vows",
              rv.can_take_vows(conn, "vp_ok_m")[0] and rv.can_take_vows(conn, "vp_ok_f")[0] and rv.can_take_vows(conn, "vp_wid_f")[0])
        check("A2 married/minor/captive/vowed/ruler/atheist/wrong-sex/Norse-pagan fail can_take_vows",
              all(not rv.can_take_vows(conn, c)[0] for c in ("vp_wed_m", "vp_minor", "vp_capt", "vp_abbot", "vp_lord", "vp_ath", "vp_sun_f", "vp_norse_f")))
        check("A3 can_offer_vows rejects unrelated stranger and Norse pagan",
              not rv.can_offer_vows(conn, "vp_lord", "vp_stranger")[0] and not rv.can_offer_vows(conn, "vp_lord", "vp_norse_f")[0])
        # A3b (Blocker #9 regression): keep-resident courtier (via home_id or SLEEPS_AT) in lord's primary/secondary keep passes even if proposer.home_id == ''
        _mk_loc(conn, "vp_co_sec", "Second Vows Shire", "County")
        _mk_loc(conn, "vp_keep_sec", "Second Vows Keep", "Fortification", parent="vp_co_sec")
        _mk_loc(conn, "vp_hall_sec", "Second Keep Hall", "Room", parent="vp_keep_sec")
        conn.execute("CREATE (t:TitleNode {id: 'vp_tid_sec', name: 'County of Second Vows', tier: 'Count', gold: 0, military_strength: 0, succession_law: 'primogeniture', polygon: '', arms: ''})")
        conn.execute("MATCH (t:TitleNode {id: 'vp_tid_sec'}), (c:LocationNode {id: 'vp_co_sec'}) CREATE (t)-[:CAPITAL_LOCATION]->(c)")
        conn.execute("MATCH (c:Character {id: 'vp_lord'}), (t:TitleNode {id: 'vp_tid_sec'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
        _mk_soul(conn, "vp_sec_res", "Courtier Giles", dob=dob_a, gender="Male", loc="vp_hall_sec", faith="rel_catholic")
        conn.execute("MATCH (c:Character {id: 'vp_sec_res'}) SET c.home_id = 'vp_keep_sec'")
        _mk_soul(conn, "vp_bed_res", "Courtier Agnes", dob=dob_a, gender="Female", loc="vp_hall_sec", faith="rel_catholic")
        conn.execute("MATCH (c:Character {id: 'vp_bed_res'}), (r:LocationNode {id: 'vp_hall_sec'}) CREATE (c)-[:SLEEPS_AT]->(r)")
        conn.execute("MATCH (c:Character {id: 'vp_lord'}) SET c.home_id = ''")
        ok_sec_h, why_sec_h = rv.can_offer_vows(conn, "vp_lord", "vp_sec_res")
        ok_sec_b, why_sec_b = rv.can_offer_vows(conn, "vp_lord", "vp_bed_res")
        conn.execute("MATCH (c:Character {id: 'vp_lord'}) SET c.home_id = 'vp_keep'")
        ok_other_h, why_other_h = rv.can_offer_vows(conn, "vp_lord", "vp_sec_res")
        check("A3b can_offer_vows accepts secondary-keep resident (home_id & SLEEPS_AT) with empty or other proposer.home_id",
              ok_sec_h and ok_sec_b and ok_other_h and not rv.can_offer_vows(conn, "vp_lord", "vp_stranger")[0],
              f"sec_h={(ok_sec_h, why_sec_h)} sec_b={(ok_sec_b, why_sec_b)} other_h={(ok_other_h, why_other_h)}")

        # B. propose_vows dual-control (deterministic + llm_verdict + hard eligibility)
        _mk_soul(conn, "vp_amb", "Ambitious Odo", dob=datetime.date(today.year - 24, 1, 1), gender="Male", traits=["Ambitious"], loc="vp_hall")
        _mk_soul(conn, "vp_heir1", "Firstborn Rolf", dob=datetime.date(today.year - 27, 1, 1), gender="Male", loc="vp_hall")
        for kid in ("vp_heir1", "vp_ok_m", "vp_amb"):
            conn.execute("MATCH (p:Character {id: 'vp_lord'}), (k:Character {id: $k}) CREATE (p)-[:IS_PARENT_OF]->(k)", {"k": kid})
        dth.refresh_heirs(conn, "vp_tid")
        p_amb = rv.propose_vows(conn, "vp_lord", "vp_amb", house_id="vp_mon", day=day_ord)
        op_amb = _one(conn, "MATCH (a:Character {id: 'vp_amb'})-[r:OPINION_OF]->(b:Character {id: 'vp_lord'}) RETURN r.score")
        p_llm_no = rv.propose_vows(conn, "vp_lord", "vp_ok_m", house_id="vp_mon", llm_verdict="refuse", day=day_ord)
        p_llm_bad = rv.propose_vows(conn, "vp_lord", "vp_wed_m", house_id="vp_mon", llm_verdict="accept", day=day_ord)
        p_yes = rv.propose_vows(conn, "vp_lord", "vp_ok_m", house_id="vp_mon", day=day_ord)
        ev_strs = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.description, e.type, e.fort_id, e.room_id, e.room_name, e.subject_id, e.target_id, e.thread_id, e.template_key, e.state, e.detail", {"id": p_yes["event_id"]})
        check("B1 Ambitious refuses + loses opinion; LLM refuse overrides; LLM accept still blocks married",
              p_amb["ok"] and not p_amb["accepted"] and op_amb and op_amb[0] < 0 and not p_llm_no["accepted"] and not p_llm_bad["ok"])
        check("B2 Zealous kin accepts -> vows_rite EventNode minted with ALL non-NULL strings (Kuzu Law #10)",
              p_yes["ok"] and p_yes["accepted"] and bool(p_yes["event_id"]) and ev_strs is not None and all(x is not None for x in ev_strs))

        # C. resolve_vows_rite + permanent succession exclusion across refresh_heirs
        p_h1 = rv.propose_vows(conn, "vp_lord", "vp_heir1", house_id="vp_mon", llm_verdict="accept", day=day_ord)
        res_h1 = rv.resolve_vows_rite(conn, p_h1["event_id"], attended=True, day=day_ord + 2)
        res_h1_dup = rv.resolve_vows_rite(conn, p_h1["event_id"], attended=True, day=day_ord + 2)
        dth.refresh_heirs(conn, "vp_tid")  # Re-run refresh_heirs to prove exclusion STICKS!
        heirs_after = [r[0] for r in _rows(conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode {id: 'vp_tid'}) RETURN c.id ORDER BY r.line_of_succession, c.id")]
        h1_roles = _one(conn, "MATCH (c:Character {id: 'vp_heir1'}) RETURN c.roles")[0]
        vdeed = deeds.get(conn, res_h1["deed_id"])
        check("C1 resolve_vows_rite mints public vows deed, anchors workplace, sets Monk & is idempotent",
              res_h1["ok"] and res_h1_dup.get("already") and vdeed and vdeed.get("kind") == "vows" and not vdeed.get("rumour")
              and "Monk" in h1_roles and "Heir" not in h1_roles and workplace.workplace_of(conn, "vp_heir1") == "vp_mon")
        check("C2 death_engine.refresh_heirs NEVER re-adds vowed soul to HEIR_TO (OI-4680 bug fix)",
              "vp_heir1" not in heirs_after and "vp_heir1" not in dth.line_of_succession(conn, "vp_lord", "primogeniture")
              and heirs_after and heirs_after[0] == "vp_ok_m", f"heirs={heirs_after}")

        # D. Systemic celibacy (Catholic + Orthodox monastic vs secular priest) & excommunication marriage gate
        _mk_soul(conn, "vp_orth_monk", "Brother Cyril", dob=dob_a, gender="Male", roles=["Monk"], loc="vp_hall", faith="rel_orthodox")
        _mk_soul(conn, "vp_orth_pr", "Father Nikita", dob=dob_a, gender="Male", roles=["Priest"], loc="vp_hall", faith="rel_orthodox")
        _mk_soul(conn, "vp_orth_w", "Olga", dob=dob_a, gender="Female", loc="vp_hall", faith="rel_orthodox")
        _mk_soul(conn, "vp_cath_pr", "Father Martin", dob=dob_a, gender="Male", roles=["Priest"], loc="vp_hall", faith="rel_catholic")
        _mk_soul(conn, "vp_excom_m", "Accursed Rolf", dob=dob_a, gender="Male", loc="vp_hall", faith="rel_catholic")
        rm.excommunicate(conn, "vp_excom_m", day_ord)
        ok_cm, why_cm = rm.can_marry(conn, "vp_heir1", "vp_ok_f")
        ok_cp, why_cp = rm.can_marry(conn, "vp_cath_pr", "vp_ok_f")
        ok_om, why_om = rm.can_marry(conn, "vp_orth_monk", "vp_orth_w")
        ok_op, why_op = rm.can_marry(conn, "vp_orth_pr", "vp_orth_w")
        ok_ex, why_ex = rm.can_marry(conn, "vp_excom_m", "vp_ok_f")
        check("D1 celibacy blocks Catholic priest/monk & Orthodox monk while allowing Orthodox secular priest",
              not ok_cm and why_cm == "bound by holy vows" and not ok_cp and not ok_om and why_om == "bound by holy vows" and ok_op,
              f"cm={why_cm} cp={why_cp} om={why_om} op={ok_op}/{why_op}")
        check("D2 excommunicated Catholic soul blocked from church marriage", not ok_ex and why_ex == "cast out of the church", f"{ok_ex}/{why_ex}")

        # E. Non-death player_abdicate_to_vows (no heir refused, married refused, valid heir succeeds cleanly)
        orig_p = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        if orig_p:
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": orig_p[0], "r": [x for x in (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": orig_p[0]})[0] or []) if x != "Player"]})
        conn.execute("CREATE (t:TitleNode {id: 'vp_solo_t', name: 'Barony Solo', tier: 'Baron', gold: 0, military_strength: 0, succession_law: 'primogeniture', polygon: '', arms: ''})")
        _mk_soul(conn, "vp_solo_p", "Baron Alaric", dob=dob_a, roles=["Player", "Ruler", "Baron"], loc="vp_hall", noble=True)
        conn.execute("MATCH (c:Character {id: 'vp_solo_p'}), (t:TitleNode {id: 'vp_solo_t'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
        abd_noheir = rv.player_abdicate_to_vows(conn, "vp_solo_p", house_id="vp_mon", day=day_ord)
        conn.execute("MATCH (c:Character {id: 'vp_solo_p'}) SET c.roles = ['Ruler', 'Baron']")
        conn.execute("MATCH (c:Character {id: 'vp_lord'}) SET c.roles = ['Player', 'Ruler', 'Count']")
        abd_ok = rv.player_abdicate_to_vows(conn, "vp_lord", house_id="vp_mon", day=day_ord)
        lord_post = _one(conn, "MATCH (c:Character {id: 'vp_lord'}) RETURN coalesce(c.is_dead, false), c.roles")
        new_p_post = _one(conn, "MATCH (c:Character {id: 'vp_ok_m'})-[:HOLDS_TITLE]->(t:TitleNode {id: 'vp_tid'}) RETURN c.roles, coalesce(c.is_placeholder, true)")
        funerals = _rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = 'vp_lord' AND e.template_key = 'funeral_beat' RETURN e.id")
        heirs_post = [r[0] for r in _rows(conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode {id: 'vp_tid'}) RETURN c.id ORDER BY r.line_of_succession")]
        check("E1 heirless player abdication refused cleanly (never silent game over)", not abd_noheir["ok"] and "heir" in abd_noheir["reason"].lower())
        check("E2 non-death player abdication transfers seat & Player to heir; former lord alive monk in monastery, zero funeral",
              abd_ok["ok"] and abd_ok["new_player_id"] == "vp_ok_m" and abd_ok.get("heir_name") == "Young Anselm" and not lord_post[0] and "Monk" in lord_post[1]
              and "Player" not in lord_post[1] and workplace.workplace_of(conn, "vp_lord") == "vp_mon"
              and "vp_lord" not in heirs_post and new_p_post and "Player" in new_p_post[0] and not new_p_post[1] and not funerals,
              f"abd={abd_ok} lord={lord_post} new_p={new_p_post} fun={funerals}")

        # F. daily_vows_tick overdue resolution (day-of preserved, overdue resolved) + monthly roll
        s_due = rv.schedule_vows_rite(conn, "vp_ok_f", house_id="vp_mon", sponsor_id="vp_ok_m", day=day_ord + 2)
        t_same = rv.daily_vows_tick(conn, day_ord + 2)
        t_over = rv.daily_vows_tick(conn, day_ord + 3)
        t_mon = rv.daily_vows_tick(conn, day_ord + (23 - day_ord % 30) % 30)
        f_roles = _one(conn, "MATCH (c:Character {id: 'vp_ok_f'}) RETURN c.roles")[0]
        check("F1 daily_vows_tick holds day-of rite for live attendance, resolves overdue headlessly, monthly roll clean",
              s_due["event_id"] not in t_same["resolved"] and s_due["event_id"] in t_over["resolved"]
              and "Nun" in f_roles and isinstance(t_mon["scheduled"], list), f"same={t_same} over={t_over}")

        # G. offers (take_vows + amends), petitions (vows_leave), monastery_life (consent + hermitage deed_id)
        _mk_soul(conn, "vp_kin_ok", "Sister Maeve", dob=dob_a, gender="Female", traits=["Zealous"], loc="vp_hall")
        conn.execute("MATCH (p:Character {id: 'vp_ok_m'}), (k:Character {id: 'vp_kin_ok'}) CREATE (p)-[:IS_PARENT_OF]->(k)")
        el = {r["kind"] for r in offers.eligible_for(conn, "vp_ok_m", "vp_kin_ok", channel="parley")}
        mk_v = offers.make(conn, "vp_ok_m", "vp_kin_ok", "take_vows", detail={"house_id": "vp_mon"}, channel="parley", day=today)
        deeds.record(conn, "theft", "vp_ok_m", victim_id="vp_amb", place_id="vp_hall", county_id="vp_co", minute=day_ord * 1440 + 5, deed_id="vp_wrong_1")
        conn.execute("MATCH (c:Character {id: 'vp_ok_m'}) SET c.gold = 50")
        a0, v0 = purse.balance(conn, (purse.CHAR, "vp_ok_m")), purse.balance(conn, (purse.CHAR, "vp_amb"))
        mk_am = offers.make(conn, "vp_ok_m", "vp_amb", "amends", detail={"deed_id": "vp_wrong_1", "coin_d": 20}, channel="parley", day=today)
        pet = petitions.open_petition(conn, "vows_leave", "vp_wid_f", day_ord, pid="vp_ok_m")
        pet_ans = petitions.answer(conn, "vp_ok_m", pet["id"], "grant") if pet else {}
        deeds.record(conn, "fornication", "vp_ok_m", place_id="vp_hall", county_id="vp_co", minute=day_ord * 1440 + 6, deed_id="vp_sin_h")
        conn.execute("MATCH (d:Deed {id: 'vp_sin_h'}) SET d.severity = 2, d.forum = 'church', d.absolved = false, d.rumour = false")
        h_conf = ml.hermitage_act(conn, "vp_ok_m", "vp_herm", "confession", deed_id="vp_sin_h", day_ord=day_ord, locations={"vp_ok_m": "vp_hcell"})
        _mk_soul(conn, "vp_amb_k", "Ambitious Kin", dob=dob_a, gender="Male", traits=["Ambitious"], loc="vp_hall")
        conn.execute("MATCH (p:Character {id: 'vp_ok_m'}), (k:Character {id: 'vp_amb_k'}) CREATE (p)-[:IS_PARENT_OF]->(k)")
        ml_ref = ml.send_kin_to_vows(conn, "vp_ok_m", "vp_amb_k", "vp_mon", day_ord=day_ord, locations={"vp_ok_m": "vp_chap"})
        check("G1 offers take_vows & amends (coin conserved + absolved), petitions vows_leave, ml consent & hermitage(deed_id)",
              "take_vows" in el and mk_v.get("ok") and mk_v.get("sealed")
              and mk_am.get("ok") and mk_am.get("sealed") and a0 - purse.balance(conn, (purse.CHAR, "vp_ok_m")) == 20
              and purse.balance(conn, (purse.CHAR, "vp_amb")) - v0 == 20 and bool(deeds.get(conn, "vp_wrong_1").get("absolved"))
              and pet and pet_ans.get("ok") and not ml_ref.get("ok") and ml_ref.get("accepted") is False
              and h_conf.get("ok") and h_conf.get("absolved_deed_id") == "vp_sin_h",
              f"el={el} mk_v={mk_v} mk_am={mk_am} pet={pet_ans} ml_ref={ml_ref} h={h_conf}")

        # H. Wave 1 verifier regression pins: 2-hop Settlement-nested _find_house + hermitage non-doer guard
        _mk_loc(conn, "vp_co2", "Town Shire", "County")
        _mk_loc(conn, "vp_town2", "Bury Town", "Settlement", parent="vp_co2")
        _mk_loc(conn, "vp_abb2", "Bury Abbey", "Structure", {"charter_subcategory": "Monastery"}, parent="vp_town2")
        _mk_loc(conn, "vp_room2", "Bury Hall", "Room", parent="vp_town2")
        _mk_soul(conn, "vp_town_s", "Town Brother", dob=dob_a, loc="vp_room2")
        found_2hop = rv._find_house(conn, "vp_town_s")
        deeds.record(conn, "theft", "vp_amb", victim_id="vp_ok_m", place_id="vp_hall", county_id="vp_co", minute=day_ord * 1440 + 7, deed_id="vp_other_sin")
        h_bad = ml.hermitage_act(conn, "vp_ok_m", "vp_herm", "confession", deed_id="vp_other_sin", day_ord=day_ord + 1, locations={"vp_ok_m": "vp_hcell"})
        check("H1 regression: _find_house locates 2-hop Settlement-nested monastery & hermitage rejects non-doer sin",
              found_2hop == "vp_abb2" and not h_bad.get("ok") and not deeds.get(conn, "vp_other_sin").get("absolved"),
              f"found={found_2hop} h_bad={h_bad}")
    finally:
        conn.close(); db.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
