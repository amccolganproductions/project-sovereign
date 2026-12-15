"""Offline probe for Epic C phase C5 Part C - THE PARLEY PROPOSITION: the lord puts his plot to a soul
(plot_recruit / plot_support chips) and the soul answers on its OWN structured turn (reply_to_offer
accept | decline | report), settled by plot_schemes.apply_parley_verdict -> C2's door.
(deed_menu.py, dialogue_actions.py, parley_turn.py, main.py).

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe plot_parley_probe
"""
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import (  # noqa: E402
    acquaintance,
    deed_menu,
    deeds,
    drama_engine,
    name_knowledge,
    noble_travel,
    plot_schemes,
    plots,
    word,
)
import dialogue_actions as dax  # noqa: E402
import move_engine  # noqa: E402
import parley_session  # noqa: E402
import parley_turn  # noqa: E402

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)
plots.ensure_schema(conn)
plot_schemes.ensure_schema(conn)

fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))

        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _structured(verdict, speech="My answer, my lord."):
    return {"thought": "t", "reply_to_offer": verdict, "acts": [], "voice": "normal", "speech": speech,
            "beat": "", "feelings": [], "mood": None, "leave_room": False, "order": None,
            "resolve": None, "order_response": None, "note_to_self": None, "stated_facts": {}}


def _kinds_known(cid, kind):
    rows = word._rows(
        conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = $k RETURN d.id ORDER BY d.id",
        {"c": cid, "k": kind})
    return [r[0] for r in rows]


def _in_plot(cid, plot_id):
    return bool(word._rows(conn, "MATCH (c:Character {id: $c})-[:IN_PLOT]->(p:PlotNode {id: $p}) RETURN p.id",
                           {"c": cid, "p": plot_id}))


def _knows_deed(cid, did):
    return bool(word._rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                           {"c": cid, "d": did}))


WANT_KEYS = ["thought", "acts", "voice", "speech", "beat", "feelings", "mood", "leave_room",
             "new_purpose", "resolve", "order_response", "note_to_self"]

saved_members = set(main.active_parley_members)
saved_whisper = main.is_whispering
saved_pwhisper = main.player_whispering
saved_locs = dict(main.character_locations)
saved_formal = parley_session.formal_state

try:
    now = drama_engine.now_abs(conn)
    pid = word._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    fort_id = noble_travel._fort_of(pid)
    keep_rows = word._rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' "
        "RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
    keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0] if keep_rows else None)
    main.travel_to_room(main.TravelRequest(room_id=keep_id))
    room_id = main.character_locations.get(pid)
    assert room_id, "the player stands nowhere"

    _today = word._one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    _grown = word._rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
        "RETURN c.id, c.name, c.dob ORDER BY c.id")
    _grown = [r for r in _grown if (_today - r[2]).days >= 20 * 365]
    assert len(_grown) >= 6, f"need >=6 grown NPCs, got {len(_grown)}"
    S, B1, B2, TGT, OUT = [r[0] for r in _grown[:5]]
    for _c in (S, B1, B2):
        move_engine._write_both(_c, room_id)

    for viewer in (pid, S, B1, B2):
        for target in (pid, S, B1, B2, TGT):
            if viewer != target:
                name_knowledge.ensure_knows_name(conn, viewer, target, "met", now - 100)
    for _c in (S, B1, B2):
        acquaintance.ensure_has_met(conn, _c, pid)
    for _c in (S, B1, B2, pid):
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": _c})
    for r in word._rows(conn, "MATCH (p:PlotNode) WHERE p.leader_id = $p AND p.state IN ['brewing','ripe'] "
                              "RETURN p.id", {"p": pid}):
        plots.set_state(conn, str(r[0]), "abandoned", now_min=now)

    player, _npcs = main.fetch_characters(conn, scene_ids=[pid, S, B1, B2])
    by_id = {n["id"]: n for n in _npcs}
    all_chars = [player, by_id[S], by_id[B1], by_id[B2]]
    locs = {c["id"]: room_id for c in all_chars}
    main.character_locations.update(locs)
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S, B1, B2])
    main.is_whispering = False
    main.player_whispering = False
    main.active_parley_members.update([pid, S, B1, B2])

    st = plot_schemes.start_plot(conn, pid, TGT, "kill", "poison", now_min=now)
    PLOT = st.get("plot_id", "")
    check("(0) the lord began a plot against the quarry", st.get("ok") and PLOT, str(st))

    # ------------------------------------------------------------------ 1. the schema
    print("\n=== 1. turn_schema: every other turn exactly as before; plot_ask adds report ===")
    sess0 = type("S", (), {"members": {pid, S, B1, B2}, "put_to": None, "ask_about": None})()
    menu_plain = deed_menu.build_deed_menu(conn, by_id[S], all_chars, sess0, locations=locs, now_min=now,
                                           room_id=room_id)
    keys_plain = list(deed_menu.turn_schema(menu_plain)["properties"])
    check("(1.1) no offer: exactly the 13 pinned keys, no reply_to_offer", keys_plain == WANT_KEYS, str(keys_plain))
    menu_reach = deed_menu.build_deed_menu(conn, by_id[S], all_chars, sess0, locations=locs, now_min=now,
                                           room_id=room_id, offer={"from": pid, "what": "hug"})
    sch_reach = deed_menu.turn_schema(menu_reach)
    check("(1.2) a bodily reach: reply_to_offer is [accept, decline]",
          sch_reach["properties"]["reply_to_offer"].get("enum") == ["accept", "decline"],
          str(sch_reach["properties"].get("reply_to_offer")))
    ask_rec = {"from": pid, "to": S, "kind": "plot_ask", "what": "plot_recruit", "verb": "plot_recruit",
               "plot_id": PLOT, "role": "recruit", "job": "food", "whispered": False, "earshot_cids": [B1]}
    menu_ask = deed_menu.build_deed_menu(conn, by_id[S], all_chars, sess0, locations=locs, now_min=now,
                                         room_id=room_id, offer=dict(ask_rec))
    sch_ask = deed_menu.turn_schema(menu_ask)
    check("(1.3) plot_ask: reply_to_offer is [accept, decline, report], after thought and before acts",
          sch_ask["properties"]["reply_to_offer"].get("enum") == ["accept", "decline", "report"]
          and list(sch_ask["properties"])[:3] == ["thought", "reply_to_offer", "acts"]
          and "reply_to_offer" in sch_ask["required"])

    # ------------------------------------------------------------------ 2. dialogue_actions
    print("\n=== 2. dialogue_actions: a plot verdict is plot_answer, never a hand-hold ===")
    for v in ("accept", "decline", "report"):
        res = dax.execute_structured(conn, by_id[S], {"reply_to_offer": v, "acts": []}, menu_ask, tag="probe")
        pa = [r for r in res if r.get("kind") == "plot_answer"]
        check(f"(2.{v}) {v} -> one plot_answer carrying the ask, no pose_answer / pose_release",
              len(pa) == 1 and pa[0]["verdict"] == v and pa[0]["plot_id"] == PLOT and pa[0]["role"] == "recruit"
              and pa[0]["job"] == "food" and pa[0]["asker_id"] == pid
              and not any(r.get("kind") in ("pose_answer", "pose_release") for r in res), str(res))
    res_reach = dax.execute_structured(conn, by_id[S], {"reply_to_offer": "accept", "acts": []}, menu_reach,
                                       tag="probe")
    check("(2.reach) a bodily reach still settles as pose_answer",
          any(r.get("kind") == "pose_answer" for r in res_reach)
          and not any(r.get("kind") == "plot_answer" for r in res_reach))

    # ------------------------------------------------------------------ 3. the chips
    print("\n=== 3. chips: chip_menu plot_asks, validation, formal refusal ===")
    cm = main.chip_menu_payload(pid)
    asks = cm.get("plot_asks") or {}
    check("(3.1) chip_menu lists plot_asks for the souls of the talk (not the quarry)",
          set(asks) >= {S, B1, B2} and asks[S]["plot_id"] == PLOT and asks[S]["can_recruit"]
          and TGT not in asks and "invitable" in cm and "debts_to" in cm, str(list(asks)))
    out0 = {}
    _a, _c, v_bad = main._deed_chips(conn, player, [by_id[S]],
                                     [{"verb": "plot_recruit", "target_cid": S, "plot_id": "nope", "job": "food"}],
                                     "", now, out=out0)
    check("(3.2) a wrong plot id is refused and arms nothing",
          len(v_bad) == 1 and v_bad[0]["outcome"] == "impossible" and not out0.get("plot_ask")
          and getattr(main, "parley_plot_ask", None) is None, str(v_bad))
    _a, _c, v_job = main._deed_chips(conn, player, [by_id[S]],
                                     [{"verb": "plot_recruit", "target_cid": S, "plot_id": PLOT, "job": "zzz"}],
                                     "", now, out={})
    check("(3.3) a task the scheme lacks is refused", len(v_job) == 1 and v_job[0]["outcome"] == "impossible")
    parley_session.formal_state = lambda: {"live": True}
    out_f = {}
    _a, _c, v_f = main._deed_chips(conn, player, [by_id[S]],
                                   [{"verb": "plot_support", "target_cid": S, "plot_id": PLOT}],
                                   "", now, out=out_f)
    parley_session.formal_state = saved_formal
    check("(3.4) refused in a formal sitting, in the sitting's own words",
          len(v_f) == 1 and v_f[0]["outcome"] == "impossible"
          and v_f[0]["line"] == "*A sitting has its own business before it.*" and not out_f.get("plot_ask"))
    check("(3.5) neither token is a body move", not main._is_body_move({"verb": "plot_recruit"})
          and not main._is_body_move({"verb": "plot_support"}))

    # ------------------------------------------------------------------ 4. whispered decline
    # P3.1 G#30: a whispered ask reaches the talk's circle only; test 1-on-1 ({pid, B1})
    # with S and B2 standing by in the room so neither bystander overhears.
    print("\n=== 4. a whispered ask: nobody else learns; decline leaves no deed ===")
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, B1])
    main.player_whispering = True
    out_w = {}
    _a, _c, v_w = main._deed_chips(conn, player, [by_id[B1]],
                                   [{"verb": "plot_support", "target_cid": B1, "plot_id": PLOT}],
                                   "", now, out=out_w)
    ask_w = getattr(main, "parley_plot_ask", None) or {}
    check("(4.1) armed: supporter ask, whispered, no earshot",
          v_w and v_w[0]["outcome"] == "done" and ask_w.get("kind") == "plot_ask" and ask_w.get("role") == "supporter"
          and ask_w.get("whispered") is True and not ask_w.get("earshot_cids") and ask_w.get("to") == B1, str(ask_w))
    fake_dec = _Fake(_structured("decline"))
    sess_p = parley_session.PlayerParley(main, pid)
    turn_dec = parley_turn.resolve_turn(
        main, conn, fake_dec, player, [by_id[S], by_id[B1], by_id[B2]], by_id, all_chars, by_id[B1],
        {"bid": 10, "interrupt": False, "motive": "x"}, actor=player, source_text="", trade_side_effects=False,
        full_brackets=True, sess=sess_p, tag="probe")
    prompt_txt = json.dumps(fake_dec.calls[-1].get("messages") if fake_dec.calls else "")
    schema_sent = json.dumps(fake_dec.calls[-1].get("response_format") if fake_dec.calls else "")
    check("(4.2) the asked soul's own turn offered 'report' (the plot grammar)", '"report"' in schema_sent)
    check("(4.3) the volatile note named the whisper and no one else heard",
          "spoke low; no one else heard" in prompt_txt)
    check("(4.4) decline: not in the plot, no pledge, the soul keeps its own speech",
          not _in_plot(B1, PLOT) and not _kinds_known(B1, "pledged") and (turn_dec.get("speech") or "") != "",
          str(turn_dec.get("speech")))
    check("(4.5) whispered: neither bystander learned the plot", not _knows_deed(S, plot_schemes.begun_deed_id(PLOT))
          and not _knows_deed(B2, plot_schemes.begun_deed_id(PLOT)))
    check("(4.6) the ask is spent; the refuser is not asked again",
          getattr(main, "parley_plot_ask", None) is None
          and B1 not in (main.chip_menu_payload(pid).get("plot_asks") or {}))
    main.player_whispering = False
    main.active_parley_members.update([pid, S, B1, B2])

    # ------------------------------------------------------------------ 5. open accept
    print("\n=== 5. an open ask, accepted: joined, and the room overhears ===")
    out_o = {}
    _a, _c, v_o = main._deed_chips(conn, player, [by_id[S]],
                                   [{"verb": "plot_recruit", "target_cid": S, "plot_id": PLOT, "job": "food"}],
                                   "", now, out=out_o)
    ask_o = getattr(main, "parley_plot_ask", None) or {}
    check("(5.1) armed un-whispered: the awake souls in the room are earshot",
          ask_o.get("whispered") is False and set(ask_o.get("earshot_cids") or []) >= {B1, B2}
          and S not in (ask_o.get("earshot_cids") or []), str(ask_o))
    fake_acc = _Fake(_structured("accept", "Count me in."))
    parley_turn.resolve_turn(
        main, conn, fake_acc, player, [by_id[S], by_id[B1], by_id[B2]], by_id, all_chars, by_id[S],
        {"bid": 10, "interrupt": False, "motive": "x"}, actor=player, source_text="", trade_side_effects=False,
        full_brackets=True, sess=parley_session.PlayerParley(main, pid), tag="probe")
    ptxt = json.dumps(fake_acc.calls[-1].get("messages") if fake_acc.calls else "")
    check("(5.2) the note named who was within earshot", "Others are within earshot" in ptxt)
    check("(5.3) accept: IN_PLOT as a recruit with the conspired deed",
          _in_plot(S, PLOT) and bool(_kinds_known(S, "conspired")))
    begun = plot_schemes.begun_deed_id(PLOT)
    check("(5.4) the bystanders who heard it learn the plot (overheard)", _knows_deed(B1, begun) and _knows_deed(B2, begun))
    check("(5.5) the ask is spent", getattr(main, "parley_plot_ask", None) is None)

    # ------------------------------------------------------------------ 6. report
    print("\n=== 6. a report: refused AND informed; the warning is armed ===")
    informed_before = len(word._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' RETURN d.id"))
    out_r = {}
    main._deed_chips(conn, player, [by_id[B2]],
                     [{"verb": "plot_support", "target_cid": B2, "plot_id": PLOT}], "", now, out=out_r)
    fake_rep = _Fake(_structured("report", "I cannot stay silent."))
    parley_turn.resolve_turn(
        main, conn, fake_rep, player, [by_id[S], by_id[B1], by_id[B2]], by_id, all_chars, by_id[B2],
        {"bid": 10, "interrupt": False, "motive": "x"}, actor=player, source_text="", trade_side_effects=False,
        full_brackets=True, sess=parley_session.PlayerParley(main, pid), tag="probe")
    plot_now = plots.get_plot(conn, PLOT) or {}
    inv = ((plot_now.get("detail_obj") or {}).get("invites") or {}).get(B2) or {}
    informed_after = len(word._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' RETURN d.id"))
    check("(6.1) the reporter is not in the plot and the ledger says reported",
          not _in_plot(B2, PLOT) and inv.get("state") == "reported", str(inv))
    check("(6.2) an informed deed was recorded (the warning walks)", informed_after > informed_before,
          f"{informed_before}->{informed_after}")

    # ------------------------------------------------------------------ 7. no answer
    print("\n=== 7. a stale / foreign ask settles nothing ===")
    main.parley_plot_ask = {"from": pid, "to": B1, "kind": "plot_ask", "plot_id": PLOT, "role": "supporter",
                            "job": "", "whispered": True, "earshot_cids": []}
    check("(7.1) menu without a plot ask never yields plot_answer",
          not [r for r in dax.execute_structured(conn, by_id[S], {"reply_to_offer": "accept", "acts": []},
                                                 menu_plain, tag="probe") if r.get("kind") == "plot_answer"])
    main.parley_plot_ask = None
except Exception:
    traceback.print_exc()
    check("uncaught exception", False, "probe crashed")
finally:
    parley_session.formal_state = saved_formal
    main.parley_plot_ask = None
    main.active_parley_members.clear()
    main.active_parley_members.update(saved_members)
    main.is_whispering = saved_whisper
    main.player_whispering = saved_pwhisper
    main.character_locations.clear()
    main.character_locations.update(saved_locs)

print(f"{TOTAL - len(fails)} passed, {len(fails)} failed")
if fails:
    print(f"FAILED: {fails}")
    sys.exit(1)
