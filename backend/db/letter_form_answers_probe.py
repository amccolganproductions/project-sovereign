"""letter_form_answers_probe.py — Regression probe for Bug 3b (letter-form response flows)."""
import json, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu
from fastapi import HTTPException
from db import deeds, diplomacy as dp, matters, plots, post_engine as pe, war_engine as we, war_warning, world_paths

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  ({detail})")

def rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out

def out_letters(conn, pid):
    return {l["id"]: l for l in pe.all_letters(conn) if l.get("sender_cid") == pid and l.get("state") != "ignored"}


def run(conn):
    import post_api, statecraft_api, tick_engine
    pid = dp.player_id(conn)
    seat = pe.place_of_char(conn, pid) if pid else ""
    desk = (pe.desk_room_of(conn, pid) or pe._bed_of(conn, pid)) if pid else ""
    cands = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                       "RETURN c.id, t.id ORDER BY c.id LIMIT 3", {"p": pid}) if pid else []
    check("fixture: player, desk, and 2 titled correspondents", bool(pid and seat and desk and len(cands) >= 2))
    if not (pid and seat and desk and len(cands) >= 2):
        return
    far, far_tid = cands[0][0], cands[0][1]
    far2, far2_tid = cands[1][0], cands[1][1]
    trow = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = trow[0][0].toordinal() if trow and trow[0][0] else 730000
    now = pe._now_abs(conn)
    locs = {pid: desk, far: "loc_far_away_room", far2: "loc_far_away_room_2"}
    tick_engine.configure(conn, None, lambda: locs)
    post_api.configure(conn, lambda c: locs.get(c))
    statecraft_api.configure(conn)

    # A: War Summons (answer_gate, matters.act gate, rollback on beg_off, composed reply)
    print("A. war summons letter-form gate, reply minting & rollback")
    wid, iid = "war_lf_probe", dp.SUMMONS_PREFIX + "war_lf_probe"
    sl = pe.create_letter(conn, far, pid, "Muster your banners.", intent="summons", signed=True, origin="instrument")
    pe.set_state(conn, pe.load_letter(conn, sl), "read", drop_room=desk)
    ptids = rows(conn, "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})
    my_tid = ptids[0][0] if ptids else "t_probe_my"
    det = {"summons": {"side": "attacker", "title": my_tid, "due": today + 15, "letter": sl},
           "atk_name": "ProbeLiege", "def_name": "ProbeEnemy", "cb_name": "a claim"}
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_claim', attacker_title: $at, defender_title: $dt, "
        "goal_title: '', claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'duchy', holy: false, detail: $det, private: false})",
        {"id": wid, "at": far_tid, "dt": far2_tid, "d": today, "det": json.dumps(det)})
    try:
        g = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="statecraft", ref_id=iid, choice="answer_call"))
        check("A.1 answer_gate returns by_letter for away summons",
              g.get("ok") is False and g.get("reason") == "by_letter"
              and (g.get("letter_to") or {}).get("cid") == far and g.get("in_reply_to") == sl, str(g))
        gm = matters.act(conn, pid, f"inst:{iid}", "answer", {"choice": "answer_call"}, by_letter=True)
        check("A.2 matters.act(by_letter=True) returns by_letter (never by_pending/instant)",
              gm.get("ok") is False and gm.get("reason") == "by_letter"
              and not (we.summons_state(conn) or {}).get("answer"), str(gm))
        old_gold = rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": my_tid})
        if old_gold:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": my_tid})
            before_rb, rb_err = set(out_letters(conn, pid)), ""
            try:
                post_api.send_letter(post_api.SendRequest(
                    recipient_cid=far, body="I send scutage.",
                    matters=[{"matter_id": g["matter_id"], "verb": "answer", "choice": "beg_off"}]))
            except HTTPException as exc:
                rb_err = f"{exc.status_code}:{exc.detail}"
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": my_tid, "g": int(old_gold[0][0] or 0)})
            check("A.3 failing beg_off returns 400 and leaves zero ghost letters",
                  rb_err.startswith("400:") and set(out_letters(conn, pid)) == before_rb, rb_err)
        before_s = set(out_letters(conn, pid))
        rs = post_api.send_letter(post_api.SendRequest(
            recipient_cid=far, body="My banners march at dawn.", in_reply_to=sl,
            matters=[{"matter_id": g["matter_id"], "verb": "answer", "choice": "answer_call"}]))
        added_s = [l for lid, l in out_letters(conn, pid).items() if lid not in before_s]
        check("A.4 send_letter mints ONE outgoing reply carrying player prose",
              rs.get("status") == "ok" and len(added_s) == 1
              and "My banners march at dawn." in (added_s[0].get("body") or "")
              and added_s[0].get("reply_to") == sl and added_s[0].get("instrument_id") == iid, str(added_s))
        check("A.5 war summons marked answered", (we.summons_state(conn) or {}).get("answer") == "answer_call")
        sent_e = {e["id"]: e for t in statecraft_api.build_letters_book(conn)["threads"] for e in t["letters"]}.get(rs["letter_id"]) or {}
        check("A.6 outgoing reply renders as composed letter (not instrumentLeaf)",
              "My banners march at dawn." in (sent_e.get("body") or "") and not sent_e.get("instrument_id")
              and sent_e.get("reply_instrument_id") == iid and bool(sent_e.get("matter_answers")), str(sent_e))
    finally:
        conn.execute("MATCH (w:WarNode {id: $id}) DETACH DELETE w", {"id": wid})

    # B: war_warning (no double-mint) + face-to-face direct
    print("B. war_warning single-letter reply & face-to-face direct")
    ww = dp.send(conn, war_warning.KIND, far, pid,
                 {"sender_top": far_tid, "target_top": my_tid, "ai_to_player": True, "cover": ""},
                 today, from_title=far_tid, to_title=my_tid, immediate=True)
    dp.after_commit(conn, ww.get("letters") or [])
    ww_id = ww["id"]
    ww_lid = (dp.load_state(conn)["instruments"].get(ww_id) or {}).get("letter_id") or ""
    if ww_lid:
        pe.set_state(conn, pe.load_letter(conn, ww_lid), "read", drop_room=desk)
    locs[far] = desk
    g_f2f = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="statecraft", ref_id=ww_id, choice="deny"))
    check("B.1 face-to-face in same room returns {ok: True, direct: True}",
          g_f2f.get("ok") is True and g_f2f.get("direct") is True, str(g_f2f))
    locs[far] = "loc_far_away_room"
    g_ww = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="statecraft", ref_id=ww_id, choice="deny"))
    check("B.2 away war_warning returns by_letter", g_ww.get("reason") == "by_letter", str(g_ww))
    before_w = set(out_letters(conn, pid))
    rw = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="We have no design upon your borders.",
        matters=[{"matter_id": g_ww["matter_id"], "verb": "answer", "choice": "deny"}]))
    added_w = [l for lid, l in out_letters(conn, pid).items() if lid not in before_w]
    check("B.3 war_warning reply mints EXACTLY ONE outgoing letter",
          rw.get("status") == "ok" and len(added_w) == 1
          and "We have no design upon your borders." in (added_w[0].get("body") or ""), str(added_w))

    # C: Captive price_demand exemption (create PRISONER_OF before sending demand)
    print("C. captive price_demand exemption")
    conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) "
                 "CREATE (p)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 50}]->(t)",
                 {"p": pid, "t": far_tid, "d": today})
    try:
        pd_inst = dp.send(conn, "price_demand", far, pid,
                          {"cid": pid, "captor_top": far_tid, "price_label": "fealty"},
                          today, from_title=far_tid, to_title=my_tid, immediate=True)
        dp.after_commit(conn, pd_inst.get("letters") or [])
        pd_id = pd_inst["id"]
        pd_lid = (dp.load_state(conn)["instruments"].get(pd_id) or {}).get("letter_id") or ""
        if pd_lid:
            pe.set_state(conn, pe.load_letter(conn, pd_lid), "read", drop_room=desk)
        blocked = 0
        try:
            post_api.send_letter(post_api.SendRequest(recipient_cid=far, body="Ordinary smuggled note."))
        except HTTPException as exc:
            blocked = exc.status_code
        check("C.1 ordinary letter while captive blocked with HTTP 423", blocked == 423, str(blocked))
        # B6: non-captor & piggybacked attachments must stay 423
        b_nc = b_pig = b_ba = 0
        try:
            post_api.send_letter(post_api.SendRequest(
                recipient_cid=far2, body="To non-captor.",
                matters=[{"matter_id": f"gate:statecraft:{pd_id}", "verb": "answer", "choice": "refuse"}]))
        except HTTPException as exc:
            b_nc = exc.status_code
        try:
            post_api.send_letter(post_api.SendRequest(
                recipient_cid=far, body="Piggyback orders.", orders=[{"kind": "watch", "args": {"cid": far2}}],
                matters=[{"matter_id": f"gate:statecraft:{pd_id}", "verb": "answer", "choice": "refuse"}]))
        except HTTPException as exc:
            b_pig = exc.status_code
        try:
            post_api.send_letter(post_api.SendRequest(
                recipient_cid=far, body="Piggyback betray.", betray_answer={"letter_id": "ltr_x", "answer": "spurn"},
                matters=[{"matter_id": f"gate:statecraft:{pd_id}", "verb": "answer", "choice": "refuse"}]))
        except HTTPException as exc:
            b_ba = exc.status_code
        check("C.1b captive non-captor & piggybacked orders/betray_answer stay 423 (B6)",
              b_nc == 423 and b_pig == 423 and b_ba == 423, f"{b_nc}/{b_pig}/{b_ba}")
        g_pd = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="statecraft", ref_id=pd_id, choice="refuse"))
        check("C.2 price_demand answer_gate sets allow_captive_reply=True",
              g_pd.get("reason") == "by_letter" and g_pd.get("allow_captive_reply") is True, str(g_pd))
        r_pd = post_api.send_letter(post_api.SendRequest(
            recipient_cid=far, body="I will not pay your price.",
            matters=[{"matter_id": g_pd.get("matter_id", ""), "verb": "answer", "choice": "refuse"}]))
        check("C.3 captive price_demand reply succeeds and mints reply letter",
              r_pd.get("status") == "ok" and bool(r_pd.get("letter_id")), str(r_pd))
        b_reuse = 0
        try:
            post_api.send_letter(post_api.SendRequest(
                recipient_cid=far, body="Reusing answered demand.",
                matters=[{"matter_id": g_pd.get("matter_id", ""), "verb": "answer", "choice": "refuse"}]))
        except HTTPException as exc:
            b_reuse = exc.status_code
        check("C.4 reusing already-answered price_demand rejected with 423 (B6)", b_reuse == 423, str(b_reuse))
    finally:
        conn.execute("MATCH (p:Character {id: $p})-[r:PRISONER_OF]->(t:TitleNode {id: $t}) DELETE r",
                     {"p": pid, "t": far_tid})

    # D: betray, blackmail_demand, intrigue:report
    print("D. betray offer, blackmail_demand, and intrigue report")
    bo_lid = pe.create_letter(conn, far, pid, "I can sell secrets.", intent="news", signed=True, origin="instrument")
    pe.set_state(conn, pe.load_letter(conn, bo_lid), "read", drop_room=desk)
    lt_bo = pe.load_letter(conn, bo_lid)
    lt_bo["betray_offer"] = {"plot_id": "", "seller_cid": far, "target_cid": far2, "target_tid": far2_tid,
                             "price_d": 40, "sold_deed_id": "deed_probe_sold", "secret_deed_ids": [], "preview_only": True}
    pe.save_letter(conn, lt_bo)
    g_bo = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="betray", ref_id=bo_lid, choice="spurn"))
    check("D.1 betray spurn answer_gate returns by_letter to seller",
          g_bo.get("reason") == "by_letter" and (g_bo.get("letter_to") or {}).get("cid") == far, str(g_bo))
    before_bo = set(out_letters(conn, pid))
    r_bo = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="Take your treachery elsewhere.",
        matters=[{"matter_id": g_bo["matter_id"], "verb": "answer", "choice": "spurn"}]))
    added_bo = [l for lid, l in out_letters(conn, pid).items() if lid not in before_bo]
    check("D.2 betray spurn mints ONE reply letter carrying prose & marks answered",
          r_bo.get("status") == "ok" and len(added_bo) == 1
          and "Take your treachery elsewhere." in (added_bo[0].get("body") or "")
          and pe.load_letter(conn, bo_lid).get("betray_answered") == "spurn", str(added_bo))

    did = deeds.record(conn, "intimacy", far, partner_ids=[far2], facts=["married_other"], minute=now - 5000)
    deeds.learn(conn, pid, did, "told", now - 4000, queue=False)
    # B2: composite price.key ("coin:10") must NOT clobber args["demand"] ("coin")
    g_bm = post_api.letter_answer_gate(post_api.AnswerGateRequest(
        source="blackmail_demand", ref_id=did, choice="coin:10", target_cid=far, args={"demand": "coin", "amount": 10}))
    check("D.3 blackmail_demand composite choice='coin:10' returns by_letter (B2)",
          g_bm.get("reason") == "by_letter" and (g_bm.get("letter_to") or {}).get("cid") == far, str(g_bm))
    before_bm = set(out_letters(conn, pid))
    r_bm = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="Pay ten pence or all the shire shall know.",
        matters=[{"matter_id": g_bm["matter_id"], "verb": "blackmail_demand", "choice": "coin:10", "args": g_bm["args"]}]))
    added_bm = [l for lid, l in out_letters(conn, pid).items() if lid not in before_bm]
    check("D.4 blackmail_demand mints ONE demand letter carrying prose & tag (B2)",
          r_bm.get("status") == "ok" and len(added_bm) == 1 and bool(added_bm[0].get("blackmail_demand"))
          and "Pay ten pence" in (added_bm[0].get("body") or ""), str(added_bm))

    plt_id = plots.create_plot(conn, kind="murder", aim="kill", leader_id=far, target_id=far2, court_id=seat, started_min=now)
    plt = plots.get_plot(conn, plt_id) if plt_id else None
    if plt:
        det_p = json.loads(plt.get("detail") or "{}") if isinstance(plt.get("detail"), str) else dict(plt.get("detail") or {})
        det_p.setdefault("invites", {})[pid] = {"role": "supporter", "state": "awaiting", "via": "letter", "invited_min": now}
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.detail = $d", {"id": plt_id, "d": json.dumps(det_p)})
        g_rep = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="intrigue", ref_id=plt_id, choice="report"))
        check("D.5 intrigue report answer_gate routes by_letter to target_id",
              g_rep.get("reason") == "by_letter" and (g_rep.get("letter_to") or {}).get("cid") == far2, str(g_rep))
        r_rep = post_api.send_letter(post_api.SendRequest(
            recipient_cid=far2, body="Guard yourself: a plot moves against your life.",
            matters=[{"matter_id": g_rep["matter_id"], "verb": "answer", "choice": "report"}]))
        check("D.6 intrigue report sealed via send_letter succeeds", r_rep.get("status") == "ok", str(r_rep))

    # E: B3 (kin_ask mode vs task), B4 (envoy_continue flat keys + Nit #1 order_note), B5 (moved/succession/game_over)
    print("E. kin_ask (B3), envoy_continue flat keys (B4), and moved/succession forwarding (B5)")
    from db import kin_abroad, officer_missions as om, purse
    far_fort = om._fort_of(conn, far) or pe.place_of_char(conn, far) or seat
    far2_fort = om._fort_of(conn, far2) or pe.place_of_char(conn, far2) or seat
    st_k = dp.load_state(conn)
    kin_abroad._kin_state(st_k)["recs"][far2] = {
        "cid": far2, "home_ruler": pid, "home_top": my_tid, "host_top": far_tid, "to_cid": far,
        "home_fort": seat, "dest_fort": far_fort, "state": "posted", "awaiting_continue": False, "task_pending": None}
    dp.save_state(conn, st_k)
    g_ks = post_api.letter_answer_gate(post_api.AnswerGateRequest(
        source="kin_ask", ref_id=far2, choice="spy_watch", target_cid=far2, args={"mode": "spy_work", "task": "spy_watch"}))
    r_ks = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far2, body="Keep a quiet eye on that court.",
        matters=[{"matter_id": g_ks["matter_id"], "verb": "kin_ask", "choice": "spy_watch", "args": g_ks["args"]}]))
    tp_s = (kin_abroad._kin_state(dp.load_state(conn))["recs"].get(far2) or {}).get("task_pending") or {}
    check("E.1 kin_ask spy_work/spy_watch succeeds with mode preserved (B3)",
          r_ks.get("status") == "ok" and tp_s.get("mode") == "spy_work" and tp_s.get("task") == "spy_watch", str(tp_s))
    st_k2 = dp.load_state(conn); kin_abroad._kin_state(st_k2)["recs"][far2]["task_pending"] = None; dp.save_state(conn, st_k2)
    g_ke = post_api.letter_answer_gate(post_api.AnswerGateRequest(
        source="kin_ask", ref_id=far2, choice="improve_relations", target_cid=far2, args={"mode": "envoy_task", "task": "improve_relations"}))
    r_ke = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far2, body="Speak well of our house.",
        matters=[{"matter_id": g_ke["matter_id"], "verb": "kin_ask", "choice": "improve_relations", "args": g_ke["args"]}]))
    tp_e = (kin_abroad._kin_state(dp.load_state(conn))["recs"].get(far2) or {}).get("task_pending") or {}
    check("E.2 kin_ask envoy_task/improve_relations succeeds (B3)",
          r_ke.get("status") == "ok" and tp_e.get("mode") == "envoy_task" and tp_e.get("task") == "improve_relations", str(tp_e))

    # B4: envoy_continue flat gift_d/gift_from + task_target + Nit #1 order_note
    gift_amt = max(120, int(getattr(dp, "GIFT_MIN_D", 120)))
    purse.transfer(conn, None, (purse.CHAR, pid), gift_amt + 50, "probe gift")
    eid = "env_lf_probe"
    st_e = dp.load_state(conn)
    dp._envoys(st_e)[eid] = {
        "id": eid, "by": pid, "cid": far, "to_cid": far, "to_top": far_tid, "by_top": my_tid,
        "home_fort": seat, "dest_fort": far2_fort, "state": "posted", "since": today - 10,
        "arrive_day": today - 5, "task": "carry_gifts", "awaiting_continue": True, "report_id": ""}
    dp.save_state(conn, st_e)
    g_eg = post_api.letter_answer_gate(post_api.AnswerGateRequest(
        source="envoy_continue", ref_id=eid, choice="carry_gifts",
        args={"continue_task": True, "task": "carry_gifts", "gift_d": gift_amt, "gift_from": "purse"}))
    r_eg = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="Bear these silver gifts to court.",
        matters=[{"matter_id": g_eg["matter_id"], "verb": "envoy_continue", "choice": "carry_gifts", "args": g_eg["args"]}]))
    ev_after = dp._envoys(dp.load_state(conn)).get(eid) or {}
    check("E.3 envoy_continue flat gift_d/gift_from succeeds & saves order_note (B4, Nit #1)",
          r_eg.get("status") == "ok" and not ev_after.get("awaiting_continue")
          and "silver gifts" in (ev_after.get("order_note") or ""), str(ev_after))
    st_e2 = dp.load_state(conn); dp._envoys(st_e2)[eid]["awaiting_continue"] = True; dp.save_state(conn, st_e2)
    g_eb = post_api.letter_answer_gate(post_api.AnswerGateRequest(
        source="envoy_continue", ref_id=eid, choice="befriend_courtier",
        args={"continue_task": False, "task": "befriend_courtier", "task_target": far2}))
    r_eb = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="Win over their courtier.",
        matters=[{"matter_id": g_eb["matter_id"], "verb": "envoy_continue", "choice": "befriend_courtier", "args": g_eb["args"]}]))
    ev_b = dp._envoys(dp.load_state(conn)).get(eid) or {}
    tgt_set = (ev_b.get("task_pending") or {}).get("target") or ev_b.get("task_target")
    check("E.4 envoy_continue flat task_target forwards to befriend_courtier (B4)",
          r_eb.get("status") == "ok" and tgt_set == far2, str(ev_b))

    # B5: send_letter forwards moved / succession / game_over from act_self
    dp.register_kind("lf_moved_probe", answers=("accept",),
                     on_answer=lambda c, i, ch, d: [{"line": "Released.", "moved": True, "succession": False, "game_over": False}],
                     narrate=lambda c, i: "A test instrument.")
    mv = dp.send(conn, "lf_moved_probe", far, pid, {}, today, immediate=True)
    dp.after_commit(conn, mv.get("letters") or [])
    mv_lid = (dp.load_state(conn)["instruments"].get(mv["id"]) or {}).get("letter_id") or ""
    if mv_lid: pe.set_state(conn, pe.load_letter(conn, mv_lid), "read", drop_room=desk)
    g_mv = post_api.letter_answer_gate(post_api.AnswerGateRequest(source="statecraft", ref_id=mv["id"], choice="accept"))
    r_mv = post_api.send_letter(post_api.SendRequest(
        recipient_cid=far, body="Agreed.",
        matters=[{"matter_id": g_mv["matter_id"], "verb": "answer", "choice": "accept"}]))
    check("E.5 send_letter forwards moved/succession/game_over from act_self (B5)",
          r_mv.get("moved") is True and r_mv.get("succession") is False and r_mv.get("game_over") is False, str(r_mv))


def main():
    print("=== letter form answers probe ===")
    db = kuzu.Database(world_paths.db_file()); conn = kuzu.Connection(db)
    try: run(conn)
    finally: conn.close(); db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ==="); sys.exit(0 if FAIL == 0 else 1)

if __name__ == "__main__": main()
