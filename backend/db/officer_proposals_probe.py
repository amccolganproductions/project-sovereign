"""Probe for batched Steward & Marshal proposals, 3-tier delivery, and ruler veto."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"): print("REFUSING to run: SOVEREIGN_WORLD_DIR unset"); sys.exit(2)
for _k, _v in (("SOVEREIGN_NO_LLM", "1"), ("SOVEREIGN_ACCOST_P", "0"), ("SOVEREIGN_INTRO_DONE", "1")): os.environ.setdefault(_k, _v)
PASSED, FAILED = [], []
def check(name, cond, detail=""): (PASSED if cond else FAILED).append(name); print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)
def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out
def run():
    import main as m
    from fastapi.testclient import TestClient
    from db import captain, council_engine as ce, drama_engine as de, errand_engine as ee, finance_engine as fe, lieges, matter_post as mp, name_knowledge as nk, officer_missions as om, officer_proposals as op, post_engine as pe, word
    conn, client, locs = m.conn, TestClient(m.app), m.character_locations
    pid = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    ce.ensure_player_council(conn); tid, stw, mar, seat = lieges.top_title(conn, pid), om.seat_holder(conn, pid, "steward"), om.seat_holder(conn, pid, "marshal"), word.seat_of(conn, pid)
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")
    home_rooms, away_room = [], ""
    for (rid,) in _rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id ORDER BY l.id"):
        pl = word.place_of(conn, rid)
        if pl and pl == seat and len(home_rooms) < 2: home_rooms.append(rid)
        elif pl and pl != seat and not mp._at_home(conn, pid, {pid: rid}) and not away_room: away_room = rid
    r0, r1 = home_rooms[0], (home_rooms[1] if len(home_rooms) > 1 else home_rooms[0])
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 9000", {"t": tid}); conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 16, c.visible_traits = ['Diligent'], c.hidden_traits = []", {"c": stw})
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 15, c.visible_traits = ['Brave'], c.hidden_traits = []", {"c": mar}); locs[pid] = locs[stw] = locs[mar] = r0
    r_tc = client.get(f"/api/finance/treasury_chest?room_id={r0}").json()
    check("treasury_chest endpoint works standalone", r_tc.get("ok") is True and "has_treasury_chest" in r_tc, str(r_tc))
    ra = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "set_tax", "label": "Customary tax", "args": {"title_id": tid, "rate": "customary"}}]}).json()
    check("steward in_room safe batch accepted", ra.get("delivery") == "in_room" and ra.get("status") == "accepted" and ra.get("applied") == 1, str(ra))
    rm = client.post("/api/military/propose_batch", json={"title_id": tid, "ops": [{"kind": "drill", "label": "Some drill", "args": {"title_id": tid, "drill": "some"}}]}).json()
    check("marshal in_room safe batch accepted", rm.get("delivery") == "in_room" and rm.get("status") == "accepted", str(rm))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 300", {"t": tid}); st = fe._load_state(conn); (st.get("policy_next") or {}).pop(tid, None); fe._save_state(conn, st)
    rp = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "policy", "label": "Lordly table", "args": {"title_id": tid, "changes": {"table": "lordly"}}}]}).json()
    check("high-skill deficit pushback holds batch in GameState.order_post without mutating", rp.get("status") == "pushed_back" and ((fe._load_state(conn).get("policy_next") or {}).get(tid) or {}).get("table") != "lordly" and len(client.get("/api/finance/pending_proposals").json().get("batches") or []) == 1 and "officer_batches" in _rows(conn, "MATCH (g:GameState) RETURN g.order_post")[0][0], str(rp))
    client.post("/api/finance/withdraw_batch", json={"batch_id": rp["batch"]["batch_id"]}); conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 4", {"c": stw})
    rl = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "policy", "label": "Lordly table", "args": {"title_id": tid, "changes": {"table": "lordly"}}}]}).json()
    check("low-skill steward blindspot waves deficit through", rl.get("status") == "accepted" and ((fe._load_state(conn).get("policy_next") or {}).get(tid) or {}).get("table") == "lordly", str(rl))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 12000", {"t": tid}); conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 16, c.visible_traits = ['Greedy']", {"c": stw})
    de._bump_edge(conn, stw, pid, "OPINION_OF", 0); op_b = int((_rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": stw, "b": pid}) or [[0]])[0][0] or 0)
    rg = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "policy", "label": "Lean table", "args": {"title_id": tid, "changes": {"table": "lean"}}}]}).json()
    check("greedy steward pushes back on lean table despite rich chest", rg.get("status") == "pushed_back" and ((fe._load_state(conn).get("policy_next") or {}).get(tid) or {}).get("table") != "lean", str(rg))
    rov = client.post("/api/finance/overrule_batch", json={"batch_id": rg["batch"]["batch_id"]}).json()
    op_a = int(_rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": stw, "b": pid})[0][0])
    check("overrule_batch applies order unconditionally, clears pending, bumps opinion -3", rov.get("status") == "overruled" and ((fe._load_state(conn).get("policy_next") or {}).get(tid) or {}).get("table") == "lean" and op_a == op_b - 3 and not client.get("/api/finance/pending_proposals").json()["batches"], str(rov))
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Craven']", {"c": mar}); captain.set_watch(conn, tid, "steady")
    rmp = client.post("/api/military/propose_batch", json={"title_id": tid, "ops": [{"kind": "knight_watch", "label": "Lax watch", "args": {"title_id": tid, "level": "lax"}}]}).json()
    rw = client.post("/api/military/withdraw_batch", json={"batch_id": rmp["batch"]["batch_id"]}).json()
    check("craven marshal pushes back on lax watch and withdraw_batch discards cleanly", rmp.get("status") == "pushed_back" and rw.get("status") == "withdrawn" and (captain.captain_summary(conn, title_id=tid) or {}).get("watch") == "steady" and not client.get("/api/military/pending_proposals").json()["batches"], str(rmp))
    conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 16, c.visible_traits = ['Diligent']", {"c": stw}); ee.configure(conn)
    for (pcid,) in _rows(conn, "MATCH (c:Character) WHERE 'Page' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id"): locs[pcid] = r0
    locs[pid], locs[stw] = r0, r1
    rpg = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "set_tax", "label": "Light tax", "args": {"title_id": tid, "rate": "light"}}]}).json()
    check("same keep different room dispatches by_page in_transit without immediate mutation", rpg.get("delivery") == "by_page" and rpg.get("status") == "in_transit" and (fe._load_state(conn).get("tax_next") or {}).get(tid) != "light", str(rpg))
    b_id = rpg["batch"]["batch_id"]; okey = f"order:officer_batch:{b_id}"; eid = mp.riding_orders(conn)[okey]["letter_id"][len(mp.PAGE_LID):]
    mp.page_order_arrived(conn, {"id": eid, "principal": pid, "target": stw, "order": {"key": okey}}, pe._now_abs(conn))
    check("page arrival evaluates and applies accepted batch", (fe._load_state(conn).get("tax_next") or {}).get(tid) == "light" and not op.load_batches(conn).get(b_id), str(fe._load_state(conn).get("tax_next")))
    locs[pid], locs[stw] = away_room, r1
    rlt = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "set_tax", "label": "Customary tax", "args": {"title_id": tid, "rate": "customary"}}]}).json()
    check("away from keep returns by_letter orderByLetter payload", rlt.get("ok") is False and rlt.get("reason") == "by_letter" and rlt.get("delivery") == "by_letter" and isinstance(rlt.get("prefill"), str) and bool((rlt.get("order") or {}).get("key")), str(rlt))
    nk.ensure_knows_name(conn, pid, stw, "court", 0); rs = client.post("/api/letter/send", json={"recipient_cid": stw, "body": rlt["prefill"], "orders": [rlt["order"]]}).json(); lid = rs.get("letter_id") or ""
    check("sealed batch letter leaves tax untouched while riding", bool(lid) and (fe._load_state(conn).get("tax_next") or {}).get(tid) == "light", str(rs))
    mp.on_delivered(conn, pe.load_letter(conn, lid), stw, pe._now_abs(conn) + 60); replies = [l for l in pe.all_letters(conn) if l.get("sender_cid") == stw and l.get("recipient_cid") == pid and l.get("reply_to") == lid]
    check("rider arrival evaluates batch, applies order, and sends reply letter", (fe._load_state(conn).get("tax_next") or {}).get(tid) == "customary" and len(replies) == 1, f"replies={len(replies)}")
    r_sc = client.post("/api/statecraft/act", json={"action": "dismiss", "seat": "steward"}).json()
    check("non-batch council dismiss routes through order_gate by_letter when away", r_sc.get("ok") is False and r_sc.get("reason") == "by_letter", str(r_sc))
    _nl, _mc, _rd = pe.no_llm, pe.model_client, mp._riders
    try:
        pe.no_llm, pe.model_client = (lambda: False), (lambda: type("C", (), {"chat": type("H", (), {"completions": type("P", (), {"create": staticmethod(lambda **kw: type("R", (), {"choices": [type("X", (), {"message": type("M", (), {"content": '{"decision":"push_back","reply":"Hold fast, my lord."}'})()})()]})())})()})()})())
        ldec, lrep, _ = op.evaluate_batch(conn, pid, "steward", tid, [{"kind": "set_tax", "label": "Customary tax", "args": {"title_id": tid, "rate": "customary"}}])
        check("evaluate_batch honours LLM decision override", ldec == "push_back" and lrep == "Hold fast, my lord.", f"{ldec}:{lrep}")
        pe.no_llm, pe.model_client, locs[pid], locs[stw], mp._riders = _nl, _mc, r0, away_room, (lambda c, cache=None: {stw: "j1"})
        rah = client.post("/api/finance/propose_batch", json={"title_id": tid, "ops": [{"kind": "set_tax", "label": "Light tax", "args": {"title_id": tid, "rate": "light"}}]}).json()
        rsh = client.post("/api/letter/send", json={"recipient_cid": stw, "body": rah.get("prefill") or "", "orders": [rah["order"]]}).json() if rah.get("order") else {}
        check("home player with away officer seals officer_batch by_letter cleanly", rah.get("reason") == "by_letter" and bool(rsh.get("letter_id")), f"{rah} / {rsh}")
    finally: pe.no_llm, pe.model_client, mp._riders = _nl, _mc, _rd
run(); print(f"{len(PASSED)} passed, {len(FAILED)} failed"); sys.exit(1 if FAILED else 0)
