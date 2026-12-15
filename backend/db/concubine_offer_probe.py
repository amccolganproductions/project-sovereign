"""concubine_offer_probe.py — Regression probe for concubine offer 4-bug chain,
parley offer_concubine + consider/daily/withdraw flow, and Bug #6 fair filter.

Run via runner (pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe concubine_offer_probe
"""
import datetime, json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import kuzu  # noqa: E402
import justice_api  # noqa: E402
from db import (contracts, deeds, deed_menu, diplomacy as dp, matters, name_knowledge as nk, offers,  # noqa: E402
                religion, religion_mechanics as rm, world_paths)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"PASS {name}")
    else:
        FAIL += 1; print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _mk_woman(conn, cid, name, dob, loc, faith="rel_norse"):
    insert_placeholder_char(conn, cid, name, dob, "Female", is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.visible_traits = ['Content']", {"c": cid})
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
    religion.follow(conn, cid, faith)


def _is_concubine(conn, woman_id, patron_id):
    return _one(conn, "MATCH (w:Character {id: $w})-[:CONCUBINE_OF]->(p:Character {id: $p}) RETURN w.id",
                {"w": woman_id, "p": patron_id}) is not None


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        rm.ensure_schema(conn); deeds.configure(conn)
        r0 = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = r0[0] if (r0 and r0[0]) else datetime.date(1066, 10, 14)
        day_ord = today.toordinal()
        dob = datetime.date(today.year - 23, 5, 1)

        pid = dp.player_id(conn)
        check("S0 active player exists", bool(pid))
        if not pid:
            return
        ploc_r = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                            "RETURN l.id, l.name ORDER BY l.id LIMIT 1", {"p": pid})
        ploc = ploc_r[0] if ploc_r else ""
        ploc_name = ploc_r[1] if ploc_r else "Vows Hall"
        # Ensure player is male, Norse (allows concubines), has clean concubine slots, and is married
        # (so a betrothal-lane leak would trigger already_wed!)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gender = 'Male'", {"p": pid})
        conn.execute("MATCH (w:Character)-[r:CONCUBINE_OF]->(p:Character {id: $p}) DELETE r", {"p": pid})
        religion.follow(conn, pid, "rel_norse")
        if not _one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]->(s:Character) WHERE s.is_dead = false RETURN s.id", {"p": pid}):
            _mk_woman(conn, "cp_wife", "Astrid Wife", dob, ploc, "rel_norse")
            conn.execute("MATCH (p:Character {id: $p}), (w:Character {id: 'cp_wife'}) "
                         "CREATE (p)-[:MARRIED_TO]->(w), (w)-[:MARRIED_TO]->(p)", {"p": pid})

        for _w, _wn in (("cp_w1", "Dagny One"), ("cp_w2", "Sigrid Two"), ("cp_w3", "Freya Three"), ("cp_w4", "Helga Four")):
            _mk_woman(conn, _w, _wn, dob, ploc)
            nk.ensure_knows_name(conn, pid, _w, "met", day_ord * 1440)

        # C1: Pure Bug 1 (no betrothal-lane leak on _ask_mind / immediate=True) + Pure Bug 3 (no phantom letter)
        check("C1a _ask_mind fails closed on unsaved/non-betrothal contract_kind",
              not contracts._ask_mind(conn, "cp_w1", "proposal", {"iid": "unsaved_id"})
              and not contracts._ask_mind(conn, "cp_w1", "proposal", {"iid": "unsaved_id", "contract_kind": "concubinage"}))
        st_before = dp.load_state(conn)
        out_before = sum(1 for x in (st_before.get("letters") or []) if x.get("deliver") == "out" and x.get("to_cid") == "cp_w4")
        ep_before = matters.epoch()
        mk_res = offers.make(conn, pid, "cp_w4", "concubine", channel="parley", day=today)
        st_after = dp.load_state(conn)
        out_after = sum(1 for x in (st_after.get("letters") or []) if x.get("deliver") == "out" and x.get("to_cid") == "cp_w4")
        check("C1b offers.make(concubine, parley) succeeds without marriage void, bumps epoch, emits NO outbox letter",
              mk_res.get("ok") and matters.epoch() > ep_before and out_after == out_before,
              f"res={mk_res}, out={out_before}->{out_after}")
        # Free the concubine slot from C1b so subsequent parley tests never hit faith cap
        conn.execute("MATCH (w:Character {id: 'cp_w4'})-[r:CONCUBINE_OF]->(p:Character {id: $p}) DELETE r", {"p": pid})

        # C2: deed_menu schema for concubine_ask (fresh vs already considering)
        s_fresh = deed_menu.turn_schema({"people": [], "doors": [], "offer_to_me": {"kind": "concubine_ask", "can_consider": True}})
        s_retry = deed_menu.turn_schema({"people": [], "doors": [], "offer_to_me": {"kind": "concubine_ask", "can_consider": False}})
        enum_fresh = s_fresh["properties"]["reply_to_offer"]["enum"]
        enum_retry = s_retry["properties"]["reply_to_offer"]["enum"]
        check("C2 turn_schema reply_to_offer enum supports consider when fresh, accept/decline on follow-up",
              enum_fresh == ["accept", "decline", "consider"] and enum_retry == ["accept", "decline"],
              f"fresh={enum_fresh}, retry={enum_retry}")

        # C3: parley offer_concubine decline & immediate accept
        r_dec = offers.settle_parley_concubine(conn, pid, "cp_w1", "decline", day_ord=day_ord)
        check("C3a parley decline leaves no CONCUBINE_OF edge",
              r_dec.get("ok") and r_dec.get("verdict") == "decline" and not _is_concubine(conn, "cp_w1", pid), str(r_dec))
        r_acc = offers.settle_parley_concubine(conn, pid, "cp_w1", "accept", day_ord=day_ord)
        check("C3b parley accept immediately seals CONCUBINE_OF",
              r_acc.get("ok") and r_acc.get("sealed") and _is_concubine(conn, "cp_w1", pid), str(r_acc))

        # C4: consider -> matters epoch bump, NOT counted in waiting_on_you, withdraw_offer verb present, daily resolves in 1-3d
        matters.view(conn, pid)  # settle any baseline sync before measuring count delta
        sum_before = matters.summary(conn, pid)["count"]
        ep0 = matters.epoch()
        r_cons = offers.settle_parley_concubine(conn, pid, "cp_w2", "consider", day_ord=day_ord)
        iid2, _, c2 = contracts.open_considering_concubinage(conn, pid, "cp_w2")
        due2 = int((c2 or {}).get("consider_due_day") or 0)
        mv = matters.view(conn, pid)
        card2 = next((m for m in mv.get("matters", []) if m.get("id") == f"contract:{iid2}"), None)
        v_ids2 = [v.get("id") for v in (card2 or {}).get("verbs", [])]
        sum_after = matters.summary(conn, pid)["count"]
        check("C4a consider opens contract (1-3d due), bumps epoch, shows withdraw_offer, does NOT inflate waiting_on_you",
              r_cons.get("ok") and bool(iid2) and day_ord + 1 <= due2 <= day_ord + 3
              and matters.epoch() > ep0 and card2 is not None
              and card2["ref"].get("considering") is True and card2["ref"].get("outgoing_wait") is True
              and "withdraw_offer" in v_ids2 and sum_after == sum_before,
              f"iid={iid2}, due_d={due2 - day_ord}, ep={ep0}->{matters.epoch()}, card={bool(card2)}, ref={(card2 or {}).get('ref')}, v={v_ids2}, sum={sum_before}->{sum_after}")

        contracts.daily(conn, due2 - 1)
        still_open = contracts.open_considering_concubinage(conn, pid, "cp_w2")[0]
        ep1 = matters.epoch()
        d_lines = contracts.daily(conn, due2)
        after_open = contracts.open_considering_concubinage(conn, pid, "cp_w2")[0]
        check("C4b contracts.daily holds until due_day and resolves cleanly on due_day",
              still_open == iid2 and after_open is None and matters.epoch() > ep1
              and any("Sigrid" in l for l in (d_lines or [])),
              f"still={still_open}, after={after_open}, lines={d_lines}")

        # C5: consider -> withdraw_offer via matters.act(by_letter=True) bypasses letter gate & closes contract
        r_c3 = offers.settle_parley_concubine(conn, pid, "cp_w3", "consider", day_ord=day_ord)
        iid3 = r_c3.get("iid") or ""
        w_res = matters.act(conn, pid, f"contract:{iid3}", "withdraw_offer", by_letter=True)
        check("C5 withdraw_offer closes open considering offer without letter gate",
              w_res.get("ok") and contracts.open_considering_concubinage(conn, pid, "cp_w3")[0] is None, str(w_res))

        # C6: Bug #6 — fair template includes attendee+place; talk_deeds hides mundane worldgen gatherings by default
        fid = deeds.record(conn, "fair", "", place_id=ploc, minute=(day_ord - 10) * 1440,
                           facts=["what:the Michaelmas fair"], origin="annals",
                           roles={"cp_w1": "attendee"}, teach_doers=False)
        deeds.learn(conn, pid, fid, "worldgen")
        td_def = justice_api.talk_deeds(conn, pid, ["cp_w1"], include_gatherings=False)
        td_all = justice_api.talk_deeds(conn, pid, ["cp_w1"], include_gatherings=True)
        def_ids = {d["id"] for d in td_def.get("deeds", [])}
        all_map = {d["id"]: d for d in td_all.get("deeds", [])}
        f_txt = (all_map.get(fid) or {}).get("text") or (all_map.get(fid) or {}).get("line") or ""
        check("C6 fair template names attendee+place and talk_deeds hides mundane gatherings by default",
              "Dagny" in f_txt and ploc_name in f_txt and fid not in def_ids
              and fid in all_map and all_map[fid].get("mundane_gathering") is True,
              f"txt={f_txt!r}, row={all_map.get(fid)}, in_def={fid in def_ids}, in_all={fid in all_map}")

        # C7 (Blocker #8 regression): ineligible-at-due-day considering offer voids cleanly, bumps epoch, emits player line
        _mk_woman(conn, "cp_w5", "Ingrid Five", dob, ploc)
        nk.ensure_knows_name(conn, pid, "cp_w5", "met", day_ord * 1440)
        r_c5 = offers.settle_parley_concubine(conn, pid, "cp_w5", "consider", day_ord=day_ord)
        iid5, _, c5 = contracts.open_considering_concubinage(conn, pid, "cp_w5")
        due5 = int((c5 or {}).get("consider_due_day") or (day_ord + 2))
        conn.execute("MATCH (c:Character {id: 'cp_w5'}) SET c.is_dead = true")
        ep5 = matters.epoch()
        void_lines = contracts.daily(conn, due5)
        st5 = dp.load_state(conn)
        inst5 = (st5.get("instruments") or {}).get(iid5) or {}
        check("C7 ineligible-at-due-day considering concubinage voids, bumps epoch, and emits player line",
              r_c5.get("ok") and bool(iid5) and contracts.open_considering_concubinage(conn, pid, "cp_w5")[0] is None
              and inst5.get("state") == "void" and matters.epoch() > ep5
              and any("Ingrid" in l and "lapsed" in l for l in (void_lines or [])),
              f"iid={iid5}, state={inst5.get('state')}, ep={ep5}->{matters.epoch()}, lines={void_lines}")

        # C8 (Blocker #1 regression): _deed_chips emits out["concubine_ask"] and main.py wires it to direct_engage_id + cleanup
        _mk_woman(conn, "cp_w6", "Solveig Six", dob, ploc)
        nk.ensure_knows_name(conn, pid, "cp_w6", "met", day_ord * 1440)
    finally:
        conn.close(); db.close()

    import inspect
    import main as _m
    _prev_members = set(_m.active_parley_members)
    try:
        _m.active_parley_members = {"cp_w6"}
        _chip_out = {}
        _m._deed_chips(
            _m.conn, {"id": pid, "name": "Lord"},
            [{"id": "cp_w6", "name": "Solveig Six"}],
            [{"verb": "offer_concubine", "target_cid": "cp_w6"}],
            "", day_ord * 1440, out=_chip_out,
        )
        _src = inspect.getsource(_m.post_chat_turn)
        check("C8 _deed_chips emits concubine_ask & post_chat_turn wires direct_engage_id + clears parley_concubine_ask",
              (_chip_out.get("concubine_ask") or {}).get("to") == "cp_w6"
              and (_m.parley_concubine_ask or {}).get("to") == "cp_w6"
              and '_chip_out.get("concubine_ask")' in _src
              and 'direct_engage_id = _cac["to"]' in _src
              and 'globals()["parley_concubine_ask"] = None' in _src,
              f"out={_chip_out.get('concubine_ask')}, glob={getattr(_m, 'parley_concubine_ask', None)}")
    finally:
        _m.active_parley_members = _prev_members
        _m.parley_concubine_ask = None
    print(f"\nSUMMARY: {PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
