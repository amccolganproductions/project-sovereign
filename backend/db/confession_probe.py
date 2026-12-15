"""confession_probe.py — Confession, Sacramental Seal, Multi-Faith Atonement & Wave 1 Faith Acts.

Run via: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe confession_probe
"""
import json, os, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py"); sys.exit(2)

import kuzu  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
from db import church_court as cc, confession as cf, deed_menu as dm, deed_witness as dw  # noqa: E402
from db import deeds, heir_session as hs, outfit_store, pilgrimage_vows as pv, purse  # noqa: E402
from db import religion, religion_mechanics as rm, testimony, town_services as ts  # noqa: E402
from db import word_spread as ws, world_paths  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")
def _rows(conn, q, p=None):
    r, out = conn.execute(q, p or {}), []
    while r.has_next(): out.append(r.get_next())
    return out
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _set_faith(conn, cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})
def _move(conn, cid, lid):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": lid})
def _set_opinion(conn, a, b, score):
    if _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": a, "b": b}):
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = $s", {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": a, "b": b, "s": int(score)})
def _find_holy_and_plain(conn):
    holy, plain = "", ""
    for lid, in _rows(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Room', 'Structure'] RETURN l.id ORDER BY l.id"):
        if not holy and ts.alms_place(conn, lid): holy = lid
        elif not plain and not ts.alms_place(conn, lid): plain = lid
        if holy and plain: break
    return holy, plain

def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        religion.ensure_religions(conn); rm.ensure_schema(conn); deeds.configure(conn); pv.configure(conn)
        day = cf._today_ord(conn); now_min = day * 1440 + 600
        living = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 12")]
        player_r = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        pid = player_r[0] if player_r else living[0]
        npcs = [c for c in living if c != pid]
        priest, bystander, guest, victim, deceit_pr, other = npcs[:6]
        holy, plain = _find_holy_and_plain(conn)
        check("fixture has holy and plain locations", bool(holy and plain), f"holy={holy} plain={plain}")

        # 1. All 10 faiths map cleanly
        expected_modes = {"rel_catholic": "cleric_confession", "rel_orthodox": "cleric_fast", "rel_sunni": "law_amends",
                          "rel_jewish": "law_amends", "rel_matriarchal": "vigil_offering", "rel_cathar": "consolamentum",
                          "rel_norse": "none", "rel_tengri": "none", "rel_slavic": "none", "rel_atheism": "none"}
        bad = []
        for fid, exp in expected_modes.items():
            _set_faith(conn, other, fid)
            got = cf.faith_mode_of(conn, other)
            if got != exp: bad.append((fid, got, exp))
        check("faith_mode_of covers all 10 faiths", not bad, str(bad))

        # Setup Catholic penitent (guest != fort lord), Catholic priest, bystander
        _set_faith(conn, guest, "rel_catholic"); _set_faith(conn, priest, "rel_catholic")
        _set_faith(conn, deceit_pr, "rel_catholic"); _set_faith(conn, bystander, "rel_catholic")
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Priest'], c.visible_traits = ['Zealous']", {"c": priest})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Priest'], c.visible_traits = ['Deceitful']", {"c": deceit_pr})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Courtier'], c.visible_traits = ['Honest']", {"c": bystander})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 2000, c.stress = 40", {"c": guest})
        _move(conn, guest, holy); _move(conn, priest, holy); _move(conn, bystander, holy)

        # 2. eligible_sins includes BOTH secret and public unabsolved sins
        d_sec = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 50, deed_id="deed_conf_sec_1")
        d_pub = deeds.record(conn, "adultery", guest, partner_ids=[other], place_id=plain, minute=now_min - 40, facts=["married_other"], deed_id="deed_conf_pub_1")
        deeds.learn(conn, bystander, d_pub, "moot", minute=now_min - 30, feel=False, queue=False)
        sins = cf.eligible_sins(conn, guest, priest_id=priest)
        by_id = {s["deed_id"]: s for s in sins}
        check("eligible_sins returns both secret & public sins", d_sec in by_id and d_pub in by_id
              and by_id[d_sec]["secret"] is True and by_id[d_pub]["secret"] is False, str(by_id.keys()))

        # 3. Earshot helper + whisper vs loud confession + holy place & clergy guards
        ears = cf.bystanders_in_earshot(conn, holy, guest, priest)
        check("bystanders_in_earshot lists non-clergy bystander only",
              any(b["id"] == bystander for b in ears) and all(b["id"] not in (guest, priest) for b in ears), str(ears))
        _move(conn, guest, plain)
        check("start_confession rejects non-holy place", not cf.start_confession(conn, guest, priest, d_sec, room_id=plain, day=day)["ok"])
        _move(conn, guest, holy)
        check("start_confession rejects non-clergy", not cf.start_confession(conn, guest, bystander, d_sec, room_id=holy, day=day)["ok"])
        r_wh = cf.start_confession(conn, guest, priest, d_sec, room_id=holy, whispering=True, day=day)
        hrow = _one(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via, r.hushed_by, r.hush_how", {"p": priest, "d": d_sec})
        check("whispering confession seals priest & hides from bystander",
              r_wh["ok"] and r_wh["overheard_by"] == [] and hrow == ["confessed", guest, "seal"]
              and not _one(conn, "MATCH (c:Character {id: $b})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via", {"b": bystander, "d": d_sec}), str((r_wh, hrow)))
        r_loud = cf.start_confession(conn, guest, priest, d_pub, room_id=holy, whispering=False, day=day)
        brow = _one(conn, "MATCH (c:Character {id: $b})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(r.hushed_by, '')", {"b": bystander, "d": d_pub})
        check("non-whisper confession overheard unsealed by bystander",
              r_loud["ok"] and bystander in r_loud["overheard_by"] and brow == [""], str((r_loud, brow)))

        # 4. Penance propose/decline (seal intact) + accept coin (zero mint/burn) + excommunication reconciliation
        wh_res = cf.propose_penance(conn, guest, priest, d_sec, withhold=True, day=day)
        check("propose_penance supports withhold", wh_res["ok"] and wh_res["withhold"] and wh_res["offer"] is None)
        prop = cf.propose_penance(conn, guest, priest, d_sec, kind="coin", fee_d=120, day=day)
        check("propose_penance returns setOffer-compatible payload",
              prop["ok"] and prop["offer"]["what"] == "penance" and prop["offer"]["from_cid"] == priest and prop["offer"]["can_cover"] is True, str(prop))
        dec = cf.answer_penance(conn, guest, priest, d_sec, False, day=day)
        h_still = _one(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.hushed_by, r.hush_how", {"p": priest, "d": d_sec})
        check("declined penance leaves deed unabsolved & seal intact",
              dec["ok"] and not dec["absolved"] and dec["seal_intact"] and h_still == [guest, "seal"] and not deeds.get(conn, d_sec)["absolved"])
        # Excommunicate guest, then accept coin penance -> coin conserved, deed absolved, excommunication lifted, stress eased
        rm.excommunicate(conn, guest, day)
        cf.propose_penance(conn, guest, priest, d_sec, kind="coin", fee_d=120, day=day)
        county = cf._county_of_char(conn, guest, priest)
        g0 = purse.balance(conn, (purse.CHAR, guest))
        ch0 = purse.balance(conn, (purse.CHURCH, county)) if county else purse.balance(conn, (purse.CHAR, priest))
        acc = cf.answer_penance(conn, guest, priest, d_sec, True, day=day)
        g1 = purse.balance(conn, (purse.CHAR, guest))
        ch1 = purse.balance(conn, (purse.CHURCH, county)) if county else purse.balance(conn, (purse.CHAR, priest))
        ex_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.excommunicated, false)", {"c": guest})[0]
        check("accepted coin penance conserves coin, absolves & lifts excommunication",
              acc["ok"] and acc["absolved"] and g0 - g1 == 120 and ch1 - ch0 == 120
              and deeds.get(conn, d_sec)["absolved"] and acc["excommunication_lifted"] and not ex_after and acc["stress_delta"] < 0, str(acc))

        # 5. Orthodox timed fast persisted in GameState.religion_state["penance_fasts"] -> absolves in daily_tick
        _set_faith(conn, guest, "rel_orthodox"); _set_faith(conn, priest, "rel_orthodox")
        d_orth = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 20, deed_id="deed_conf_orth_1")
        cf.start_confession(conn, guest, priest, d_orth, room_id=holy, whispering=True, day=day)
        cf.propose_penance(conn, guest, priest, d_orth, kind="fast", fast_days=5, day=day)
        af = cf.answer_penance(conn, guest, priest, d_orth, True, day=day)
        mid = cf.daily_tick(conn, day + 2)
        not_yet = deeds.get(conn, d_orth)["absolved"]
        fin = cf.daily_tick(conn, day + 5)
        check("Orthodox fast stays unabsolved mid-fast and absolves on daily_tick end_day",
              af["ok"] and not af["absolved"] and af["fast_end_day"] == day + 5 and not not_yet
              and fin["fasts_completed"] >= 1 and deeds.get(conn, d_orth)["absolved"], str((af, mid, fin)))

        # 6. Stricter Sacramental Seal across ALL 6 hush sites
        _set_faith(conn, guest, "rel_catholic"); _set_faith(conn, priest, "rel_catholic")
        _set_opinion(conn, priest, guest, -100)
        ws.lapse_hushes(conn, day + 1)
        hs._lapse_hushes(conn, guest)
        h_post = _one(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.hushed_by, r.hush_how", {"p": priest, "d": d_sec})
        check("seal never lapses in word_spread.lapse_hushes (-100 op) or heir_session._lapse_hushes",
              h_post == [guest, "seal"] and ws.tell_odds(conn, priest, bystander, d_sec, now_min) == 0.0, str(h_post))
        check("testimony._HUSH_HOLDING & deed_witness.worth_queuing respect seal",
              "seal" in testimony._HUSH_HOLDING and not dw.worth_queuing(conn, priest, d_sec))
        klines = deeds.known_lines(conn, priest, [guest], now=now_min)
        seal_snip = ddx.DYN_DEED_HUSH_SEAL.split("{who}")[-1].strip()
        check("deeds.known_lines renders DYN_DEED_HUSH_SEAL", any(seal_snip in ln for ln in klines), str(klines))
        # deed_menu non-leak even under info_open == full
        sess = types.SimpleNamespace(info_open={("person", guest): "full"}, interrogation=False)
        sp_dict = {"id": priest, "name": "Father", "traits": ["Zealous"], "gold": 100}
        pl_dict = {"id": pid, "name": "Lord", "roles": ["Player"]}
        m_safe = dm.build_deed_menu(conn, sp_dict, [sp_dict, pl_dict], sess=sess, now_min=now_min, room_id=holy)
        check("deed_menu never leaks sealed deed in tellable_deeds even with full info_open",
              all(t["id"] != d_sec for t in m_safe.get("tellable_deeds") or ()), str(m_safe.get("tellable_deeds")))

        # try_break_seal: refuses non-Deceitful, refuses Cynical, refuses Deceitful+hostility; succeeds Deceitful+bribe -> broken_vow + church case
        d_brk = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 15, deed_id="deed_conf_brk_1")
        _move(conn, deceit_pr, holy)
        cf.start_confession(conn, guest, deceit_pr, d_brk, room_id=holy, whispering=True, day=day)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cynical']", {"c": priest})
        check("try_break_seal refuses Cynical-only priest & hostility reason",
              not cf.try_break_seal(conn, priest, d_sec, bystander, reason="bribe", day=day)["ok"]
              and not cf.try_break_seal(conn, deceit_pr, d_brk, bystander, reason="hostility", day=day)["ok"])
        brk = cf.try_break_seal(conn, deceit_pr, d_brk, bystander, reason="bribe", day=day)
        has_head = bool(county and cc.head_of(conn, county))
        check("try_break_seal succeeds ONLY for Deceitful+bribe, mints broken_vow, spreads deed & presses church case",
              brk["ok"] and bool(deeds.get(conn, brk["broken_vow_deed_id"]))
              and bool(_one(conn, "MATCH (c:Character {id: $b})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"b": bystander, "d": d_brk}))
              and (not has_head or bool(brk.get("case_id"))), str((brk, has_head)))

        # 7. Multi-faith non-cleric atonement (Sunni amends/alms, Sisters vigil, Cathar consolamentum, Norse refusal)
        _set_faith(conn, guest, "rel_sunni")
        d_am = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 10, deed_id="deed_conf_am_1")
        g0, v0 = purse.balance(conn, (purse.CHAR, guest)), purse.balance(conn, (purse.CHAR, victim))
        ram = cf.perform_noncleric_atonement(conn, guest, d_am, mode="amends", victim_id=victim, coin_d=72, day=day)
        check("Sunni amends conserves coin to victim & absolves",
              ram["ok"] and ram["absolved"] and g0 - purse.balance(conn, (purse.CHAR, guest)) == 72
              and purse.balance(conn, (purse.CHAR, victim)) - v0 == 72, str(ram))
        _set_faith(conn, guest, "rel_matriarchal")
        d_sis = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 9, deed_id="deed_conf_sis_1")
        check("Sisters vigil_offering absolves", cf.perform_noncleric_atonement(conn, guest, d_sis, mode="vigil_offering", day=day)["ok"])
        _set_faith(conn, guest, "rel_cathar")
        d_cat = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 8, deed_id="deed_conf_cat_1")
        check("Cathar consolamentum absolves", cf.perform_noncleric_atonement(conn, guest, d_cat, mode="consolamentum", day=day)["ok"])
        _set_faith(conn, guest, "rel_norse")
        d_nor = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 7, deed_id="deed_conf_nor_1")
        check("Norse faith refused cleanly", not cf.perform_noncleric_atonement(conn, guest, d_nor, mode="alms", day=day)["ok"])

        # 8. Captive parity: barred from altar walkup unless clergy visits in cell
        _set_faith(conn, guest, "rel_catholic"); _move(conn, guest, plain); _move(conn, priest, holy)
        if outfit_store.has_column(conn, "Character", "gaoled_until_day"):
            conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d", {"c": guest, "d": day + 10})
            d_cap = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 6, deed_id="deed_conf_cap_1")
            c_bar = cf.start_confession(conn, guest, priest, d_cap, room_id=holy, day=day)
            _move(conn, priest, plain)
            c_vis = cf.start_confession(conn, guest, priest, d_cap, room_id=plain, day=day)
            conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": guest})
            check("captive barred from altar walkup, allowed when clergy visits cell",
                  (not c_bar["ok"] and c_bar["reason"] == "captive_barred") and c_vis["ok"], str((c_bar, c_vis)))

        # 9. Chapel beat + deed_menu Wave 1 structured acts (incl. break_seal for Deceitful under pressure only)
        _move(conn, guest, holy); _move(conn, priest, holy)
        d_bt = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 5, deed_id="deed_conf_beat_1")
        beat = cf.chapel_confession_beat(conn, holy, day + 10, hour=10)
        check("chapel_confession_beat stages NPC confession during chaplain hours", bool(beat and beat["ok"] and beat["deed_id"]), str(beat))
        d_sb2 = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 4, deed_id="deed_conf_sb2")
        cf.start_confession(conn, guest, deceit_pr, d_sb2, room_id=holy, whispering=True, day=day)
        m_acts = dm.build_deed_menu(
            conn, {"id": deceit_pr, "name": "Deceit", "visible_traits": ["Deceitful"], "gold": 500},
            [{"id": deceit_pr, "name": "Deceit"}, pl_dict],
            sess=types.SimpleNamespace(interrogation=True), now_min=now_min, room_id=holy,
            confession_pending={"deed_id": d_bt, "priest_id": deceit_pr},
            vows_offer={"target_cid": deceit_pr}, amends_offer={"target_cid": deceit_pr}, amends_targets=[pid])
        verbs = {((v.get("properties") or {}).get("verb") or {}).get("const") for v in dm.act_variants(m_acts)}
        check("deed_menu registers name_penance, break_seal, accept_vows/refuse_vows, offer_amends/accept_amends",
              {"name_penance", "break_seal", "accept_vows", "refuse_vows", "offer_amends", "accept_amends"}.issubset(verbs)
              and "break_seal" not in {((v.get("properties") or {}).get("verb") or {}).get("const") for v in dm.act_variants(m_safe)}
              and dm.act_allowed(m_acts, {"verb": "name_penance", "kind": "coin", "fee_d": 72, "fast_days": None})
              and dm.act_allowed(m_acts, {"verb": "break_seal", "deed": d_sb2, "target": pid})
              and dm.act_allowed(m_acts, {"verb": "accept_vows"}), str(sorted(verbs)))

        # 10. Wave 1 verifier regression pins:
        # (a) dialogue_actions.execute_structured runs all 6 faith acts & unaliases break_seal/offer_amends
        import dialogue_actions as dax
        z_alias = dm.alias_for(m_acts, d_sb2)
        p_alias = dm.alias_for(m_acts, pid)
        sp_deceit = {"id": deceit_pr, "name": "Deceit", "visible_traits": ["Deceitful"], "gold": 500}
        ex_acts = dax.execute_structured(
            conn, sp_deceit,
            {"acts": [{"verb": "name_penance", "kind": "coin", "fee_d": 72, "fast_days": None},
                      {"verb": "break_seal", "deed": z_alias, "target": p_alias},
                      {"verb": "accept_vows"}]},
            m_acts, names={deceit_pr: "Deceit", pid: "Lord"})
        ex_wh = dax.execute_structured(
            conn, sp_deceit,
            {"acts": [{"verb": "name_penance", "kind": "withhold", "fee_d": None, "fast_days": None},
                      {"verb": "offer_amends", "target": p_alias, "amount": 18},
                      {"verb": "accept_amends"}]},
            m_acts, names={deceit_pr: "Deceit", pid: "Lord"})
        by_v = {a["verb"]: a for a in ex_acts + ex_wh}
        check("regression: execute_structured preserves & unaliases all 6 Wave 1 faith LLM acts",
              by_v.get("name_penance", {}).get("withhold") is True
              and any(a.get("verb") == "name_penance" and a.get("penance_kind") == "coin" and a.get("fee_d") == 72 for a in ex_acts)
              and by_v.get("break_seal", {}).get("deed_id") == d_sb2 and by_v.get("break_seal", {}).get("target_id") == pid
              and by_v.get("accept_vows", {}).get("ok") is True and by_v.get("accept_amends", {}).get("ok") is True
              and by_v.get("offer_amends", {}).get("target_id") == pid and by_v.get("offer_amends", {}).get("amount") == 18,
              str((ex_acts, ex_wh)))
        # (b) eyewitness-silencing exploit closed: priest who already SAW a deed is NOT sealed by later confession
        d_eye = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 3, deed_id="deed_conf_eye_1")
        deeds.learn(conn, priest, d_eye, "saw", minute=now_min - 2, feel=False, queue=False)
        _set_faith(conn, guest, "rel_catholic"); _set_faith(conn, priest, "rel_catholic")
        cf.start_confession(conn, guest, priest, d_eye, room_id=holy, whispering=True, day=day)
        eye_h = _one(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via, coalesce(r.hush_how, '')", {"p": priest, "d": d_eye})
        check("regression: confessing a deed priest already SAW never seals his eyewitness edge",
              eye_h == ["saw", ""], str(eye_h))
        # (c) law_amends mode normalization in perform_noncleric_atonement
        _set_faith(conn, guest, "rel_sunni")
        d_la = deeds.record(conn, "theft", guest, victim_id=victim, place_id=plain, minute=now_min - 2, deed_id="deed_conf_la_1")
        r_la = cf.perform_noncleric_atonement(conn, guest, d_la, mode="law_amends", victim_id=victim, coin_d=60, day=day)
        check("regression: mode='law_amends' normalizes cleanly to victim amends",
              r_la.get("ok") and r_la.get("mode") == "amends" and r_la.get("paid_d") == 60, str(r_la))
        print(f"\nconfession_probe: {PASS} passed, {FAIL} failed")
    finally:
        conn.close(); db.close()
    sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()
