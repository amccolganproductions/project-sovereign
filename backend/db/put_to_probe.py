"""Offline probe for W6b1 — THE WORD: "Put it to them" — the accused owns it
or denies it (`deed_menu.py`, `dialogue_actions.py`, `parley_turn.py`, `main.py`).

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe put_to_probe
"""
import json
import os
import sys
import traceback
import types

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
    rumours,
    word,
)
import dialogue_actions as dax  # noqa: E402
import justice_api  # noqa: E402
import move_engine  # noqa: E402
import parley_session  # noqa: E402
import parley_turn  # noqa: E402

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)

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


def _structured(acts=(), speech="Hear my answer.", beat="", feelings=(),
                mood=None, voice="normal"):
    return {
        "thought": "t",
        "acts": list(acts),
        "voice": voice,
        "speech": speech,
        "beat": beat,
        "feelings": list(feelings),
        "mood": mood,
        "leave_room": False,
        "order": None,
        "resolve": None,
        "order_response": None,
        "note_to_self": None,
        "stated_facts": {},
    }


def _holds(cid, did):
    r = word._one(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
        "RETURN r.via, coalesce(r.source, ''), coalesce(r.belief, '')",
        {"c": cid, "d": did})
    if not r:
        return ("", "", "")
    via = r[0] or ""
    src = r[1] or ""
    bel = deeds.belief_of(via, r[2] or "")
    return (via, src, bel)


saved_members = set(main.active_parley_members)
saved_whisper = main.is_whispering
saved_pwhisper = main.player_whispering
saved_locs = dict(main.character_locations)

try:
    now = drama_engine.now_abs(conn)

    pid = word._one(
        conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
        "ORDER BY c.id LIMIT 1")[0]
    fort_id = noble_travel._fort_of(pid)
    keep_rows = word._rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
        {"f": fort_id})
    keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
                   keep_rows[0][0] if keep_rows else None)
    main.travel_to_room(main.TravelRequest(room_id=keep_id))
    room_id = main.character_locations.get(pid)
    assert room_id, "the player stands nowhere"

    crow = word._one(
        conn,
        "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
        "(f:LocationNode {id: $f}) RETURN co.id ORDER BY co.id LIMIT 1",
        {"f": fort_id})
    county_id = crow[0] if crow else ""

    _today = word._one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    _grown = word._rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
        "RETURN c.id, c.name, c.dob ORDER BY c.id")
    _grown = [r for r in _grown if (_today - r[2]).days >= 20 * 365]
    assert len(_grown) >= 8, f"need >=8 grown NPCs, got {len(_grown)}"
    S, B1, B2, D1, D2, V1, V2, UNK = [r[0] for r in _grown[:8]]
    for _c in (S, B1, B2):
        move_engine._write_both(_c, room_id)

    player, _npcs = main.fetch_characters(conn, scene_ids=[pid, S, B1, B2])
    _by_id = {n["id"]: n for n in _npcs}
    S_NAME = _grown[0][1] or S

    for cid in (S, pid, B1, B2):
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
            {"c": cid})

    acquaintance.ensure_has_met(conn, S, pid)
    for viewer in (pid, S):
        for target in (S, B1, B2, D1, D2, V1, V2):
            if viewer != target:
                name_knowledge.ensure_knows_name(
                    conn, viewer, target, "met", now - 100)

    speaker = _by_id[S]
    byst1 = _by_id[B1]
    byst2 = _by_id[B2]
    all_chars = [player, speaker, byst1, byst2]
    locs = {c["id"]: room_id for c in all_chars}
    main.character_locations.update(locs)
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S, B1])
    main.is_whispering = False
    main.player_whispering = False

    # True deed where S is actor (INVOLVED_IN), held by pid as 'heard'
    d_true = deeds.record(
        conn, "theft", S, victim_id=V1, fort_id=fort_id,
        county_id=county_id, minute=now - 30, deed_id="pt_true",
        teach_doers=True)
    deeds.learn(conn, pid, d_true, "told", now - 20, feel=False, queue=False,
                source=D1, belief="heard")

    # True deed that pid does NOT hold
    d_unheld = deeds.record(
        conn, "officer_dismissed", S, victim_id=V1, fort_id=fort_id,
        county_id=county_id, minute=now - 25, deed_id="pt_unheld",
        teach_doers=True)

    # True deed that pid holds as 'disbelieved'
    d_disb = deeds.record(
        conn, "prisoner_banished", S, victim_id=V1, fort_id=fort_id,
        county_id=county_id, minute=now - 22, deed_id="pt_disb",
        teach_doers=True)
    deeds.learn(conn, pid, d_disb, "told", now - 18, feel=False, queue=False,
                source=D1, belief="disbelieved")

    # Rumour (false deed) where S is in ALLEGED_IN as actor, held by pid as 'heard'
    d_false = rumours.mint(
        conn, "theft", [(S, "actor"), (V2, "victim")],
        origin="invented", by=D1, minute=now - 15,
        place_id=room_id, fort_id=fort_id)
    deeds.learn(conn, pid, d_false, "told", now - 10, feel=False, queue=False,
                source=D1, belief="heard")

    # -----------------------------------------------------------------------
    # (a) _deed_chips put_to: refused vs accepted with verbatim verdict
    # -----------------------------------------------------------------------
    print("\n=== (a) _deed_chips put_to validation and verbatim verdicts ===")
    out_unheld = {}
    _a, _c, v_unheld = main._deed_chips(
        conn, player, [speaker, byst1],
        [{"verb": "put_to", "deed_id": d_unheld, "target_cid": S}],
        "", now, out=out_unheld)
    check("(a.1) put_to refused for a deed the lord does not hold",
          len(v_unheld) == 1
          and v_unheld[0]["verb"] == "put_to"
          and v_unheld[0]["outcome"] == "impossible"
          and v_unheld[0]["line"] == "*You hold no such charge against them.*"
          and getattr(main, "parley_put_to", None) is None,
          f"v_unheld={v_unheld}")

    out_disb = {}
    _a, _c, v_disb = main._deed_chips(
        conn, player, [speaker, byst1],
        [{"verb": "put_to", "deed_id": d_disb, "target_cid": S}],
        "", now, out=out_disb)
    check("(a.2) put_to refused for a disbelieved deed",
          len(v_disb) == 1
          and v_disb[0]["outcome"] == "impossible"
          and v_disb[0]["line"] == "*You hold no such charge against them.*"
          and getattr(main, "parley_put_to", None) is None,
          f"v_disb={v_disb}")

    out_notcast = {}
    _a, _c, v_notcast = main._deed_chips(
        conn, player, [speaker, byst1],
        [{"verb": "put_to", "deed_id": d_true, "target_cid": B1}],
        "", now, out=out_notcast)
    check("(a.3) put_to refused for a target not in the deed's cast as actor/partner",
          len(v_notcast) == 1
          and v_notcast[0]["outcome"] == "impossible"
          and v_notcast[0]["line"] == "*You hold no such charge against them.*"
          and getattr(main, "parley_put_to", None) is None,
          f"v_notcast={v_notcast}")

    exp_true_line = justice_api.deed_sentence(
        conn, d_true, pid, now).strip().rstrip(".")
    out_ok = {}
    _a, _c, v_ok = main._deed_chips(
        conn, player, [speaker, byst1],
        [{"verb": "put_to", "deed_id": d_true, "target_cid": S}],
        "", now, out=out_ok)
    check("(a.4) put_to accepted on a held true deed with verbatim verdict",
          len(v_ok) == 1
          and v_ok[0]["verb"] == "put_to"
          and v_ok[0]["outcome"] == "done"
          and v_ok[0]["line"] == f"*You put it to {S_NAME}: {exp_true_line}.*"
          and getattr(main, "parley_put_to", None) == {
              "deed_id": d_true, "target_cid": S},
          f"v_ok={v_ok}")

    exp_false_line = justice_api.deed_sentence(
        conn, d_false, pid, now).strip().rstrip(".")
    out_fok = {}
    _a, _c, v_fok = main._deed_chips(
        conn, player, [speaker, byst1],
        [{"verb": "put_to", "deed_id": d_false, "target_cid": S}],
        "", now, out=out_fok)
    check("(a.5) put_to accepted on a held rumour (ALLEGED_IN) with verbatim verdict",
          len(v_fok) == 1
          and v_fok[0]["verb"] == "put_to"
          and v_fok[0]["outcome"] == "done"
          and v_fok[0]["line"] == f"*You put it to {S_NAME}: {exp_false_line}.*"
          and getattr(main, "parley_put_to", None) == {
              "deed_id": d_false, "target_cid": S},
          f"v_fok={v_fok}")
    main.parley_put_to = None

    # -----------------------------------------------------------------------
    # (b) build_deed_menu, act_variants, turn_schema, menu_prompt_lines
    # -----------------------------------------------------------------------
    print("\n=== (b) Menu, q1 alias, admit/deny acts, true/false prompt, schema ===")
    WANT_KEYS = [
        "thought", "acts", "voice", "speech", "beat", "feelings", "mood",
        "leave_room", "new_purpose", "resolve", "order_response",
        "note_to_self",
    ]
    sess_true = types.SimpleNamespace(
        members={pid, S, B1},
        put_to={"deed_id": d_true, "target_cid": S})
    menu_other = deed_menu.build_deed_menu(
        conn, byst1, all_chars, sess_true, locations=locs, now_min=now,
        room_id=room_id)
    vars_other = deed_menu.act_variants(menu_other)
    lines_other = deed_menu.menu_prompt_lines(menu_other)
    check("(b.1) speaker not named in put_to does not get admit/deny or prompt section",
          menu_other["put_to"] is None
          and not any(v["properties"]["verb"].get("const") in ("admit", "deny")
                      for v in vars_other)
          and lines_other.get("put_to", "") == ""
          and deed_menu.PUT_TO_ACT_LINE not in lines_other["people"])

    menu_true = deed_menu.build_deed_menu(
        conn, speaker, all_chars, sess_true, locations=locs, now_min=now,
        room_id=room_id)
    vars_true = deed_menu.act_variants(menu_true)
    admit_v = next((v for v in vars_true
                    if v["properties"]["verb"].get("const") == "admit"), None)
    deny_v = next((v for v in vars_true
                   if v["properties"]["verb"].get("const") == "deny"), None)
    schema_true = deed_menu.turn_schema(menu_true)
    lines_true = deed_menu.menu_prompt_lines(menu_true)
    check("(b.2) named speaker on INVOLVED_IN deed gets put_to with true=True and q1 alias",
          menu_true["put_to"] == {
              "id": d_true, "line": exp_true_line, "true": True}
          and deed_menu.alias_for(menu_true, d_true) == "q1"
          and deed_menu.real_id(menu_true, "q1") == d_true,
          f"put_to={menu_true['put_to']}")
    check("(b.3) act_variants offers admit and deny with enum ['q1']",
          admit_v is not None
          and admit_v["properties"]["deed"].get("enum") == ["q1"]
          and deny_v is not None
          and deny_v["properties"]["deed"].get("enum") == ["q1"])
    check("(b.4) turn_schema top-level keys equal deed_channel_probe's WANT",
          list(schema_true["properties"]) == WANT_KEYS
          and schema_true["required"] == WANT_KEYS)
    check("(b.5) prompt lines include PUT_TO_ACT_LINE and the verbatim true section",
          deed_menu.PUT_TO_ACT_LINE in lines_true["people"]
          and lines_true["put_to"] == (
              "WHAT YOU ARE ACCUSED OF — the lord puts this to you:\n"
              f"- q1: {exp_true_line}\n"
              "It is true: you did it. Whether you own it, deny it or turn it "
              "aside is yours to choose, as the person you are.\n"),
          f"put_to_lines={lines_true['put_to']!r}")

    sess_false = types.SimpleNamespace(
        members={pid, S, B1},
        put_to={"deed_id": d_false, "target_cid": S})
    menu_false = deed_menu.build_deed_menu(
        conn, speaker, all_chars, sess_false, locations=locs, now_min=now,
        room_id=room_id)
    schema_false = deed_menu.turn_schema(menu_false)
    lines_false = deed_menu.menu_prompt_lines(menu_false)
    check("(b.6) named speaker on ALLEGED_IN rumour gets put_to with true=False and verbatim false line",
          menu_false["put_to"] == {
              "id": d_false, "line": exp_false_line, "true": False}
          and deed_menu.alias_for(menu_false, d_false) == "q1"
          and list(schema_false["properties"]) == WANT_KEYS
          and lines_false["put_to"] == (
              "WHAT YOU ARE ACCUSED OF — the lord puts this to you:\n"
              f"- q1: {exp_false_line}\n"
              "It is false: you did no such thing, and you know it.\n"),
          f"put_to={menu_false['put_to']} lines={lines_false['put_to']!r}")

    # -----------------------------------------------------------------------
    # (c) & (f) admit of a true deed: lord -> certain, earshot -> confessed,
    #           narration, and put_to cleared after one NPC turn
    # -----------------------------------------------------------------------
    print("\n=== (c) & (f) Admit of a true deed and one-turn clearing ===")
    res_admit_ok = dax.execute_structured(
        conn, speaker, {"acts": [{"verb": "admit", "deed": "q1"}]},
        menu_true, tag="probe")
    check("(c.0) execute_structured resolves admit q1 on a true deed",
          res_admit_ok == [{"verb": "admit", "deed_id": d_true}],
          f"got {res_admit_ok}")

    conn.execute(
        "MATCH (:Character {id: $b})-[r:KNOWS_NAME]->(:Character {id: $v}) DELETE r",
        {"b": B1, "v": V1})
    sess_c = parley_session.PlayerParley(main, pid)
    sess_c.put_to = {"deed_id": d_true, "target_cid": S}
    main.parley_put_to = {"deed_id": d_true, "target_cid": S}
    fake_admit = _Fake(_structured(
        acts=[{"verb": "admit", "deed": "q1"}],
        speech="It was my hand that took it.",
        voice="normal"))
    turn_admit = parley_turn.resolve_turn(
        main, conn, fake_admit, player, [speaker, byst1, byst2],
        {c["id"]: c for c in (speaker, byst1, byst2)},
        all_chars, speaker, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Did you do this?", trade_side_effects=False,
        full_brackets=True, sess=sess_c, tag="probe")

    check("(c.1) admit makes the lord's belief 'certain'",
          _holds(pid, d_true)[2] == "certain",
          f"pid holds {_holds(pid, d_true)}")
    check("(c.2) admit teaches earshot bystander via 'confessed' with source=S and belief='certain'",
          _holds(B1, d_true) == ("confessed", S, "certain")
          and _holds(B2, d_true) == ("confessed", S, "certain"),
          f"B1={_holds(B1, d_true)} B2={_holds(B2, d_true)}")
    b1_knows_v1 = bool(word._one(
        conn,
        "MATCH (:Character {id: $b})-[:KNOWS_NAME]->(:Character {id: $v}) RETURN 1",
        {"b": B1, "v": V1}))
    check("(c.3) cast names travel to earshot hearers on admit", b1_knows_v1)
    deeds_admit = turn_admit.get("deeds") or []
    check("(c.4) admit emits verbatim narration on turn['deeds']",
          any(x.get("who") == S and x.get("style") == "done"
              and x.get("text") == f"{S_NAME} owns it."
              for x in deeds_admit),
          f"deeds={deeds_admit}")
    check("(f.1) put_to is cleared after one NPC turn",
          getattr(sess_c, "put_to", None) is None
          and getattr(main, "parley_put_to", None) is None)

    # -----------------------------------------------------------------------
    # (d) admit of a false (rumour) charge is dropped
    # -----------------------------------------------------------------------
    print("\n=== (d) Admit of a false (rumour) charge is dropped ===")
    res_false_admit = dax.execute_structured(
        conn, speaker,
        {"acts": [{"verb": "admit", "deed": "q1"},
                  {"verb": "admit", "deed": "q99"}]},
        menu_false, tag="probe")
    check("(d.1) execute_structured drops admit of a false charge and unknown alias",
          res_false_admit == [], f"got {res_false_admit}")

    sess_c.put_to = {"deed_id": d_false, "target_cid": S}
    main.parley_put_to = {"deed_id": d_false, "target_cid": S}
    fake_fadmit = _Fake(_structured(
        acts=[{"verb": "admit", "deed": "q1"}],
        speech="I never touched it.",
        voice="normal"))
    turn_fadmit = parley_turn.resolve_turn(
        main, conn, fake_fadmit, player, [speaker, byst1, byst2],
        {c["id"]: c for c in (speaker, byst1, byst2)},
        all_chars, speaker, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Put it to you.", trade_side_effects=False,
        full_brackets=True, sess=sess_c, tag="probe")
    check("(d.2) dropped false admit leaves lord's belief 'heard' and teaches no bystander",
          _holds(pid, d_false)[2] == "heard"
          and _holds(B1, d_false) == ("", "", "")
          and not any(x.get("text") == f"{S_NAME} owns it."
                      for x in (turn_fadmit.get("deeds") or [])),
          f"pid={_holds(pid, d_false)} B1={_holds(B1, d_false)}")

    # -----------------------------------------------------------------------
    # (e) deny changes nothing and yields the narration
    # -----------------------------------------------------------------------
    print("\n=== (e) Deny changes nothing in the world and yields narration ===")
    res_deny_ok = dax.execute_structured(
        conn, speaker, {"acts": [{"verb": "deny", "deed": "q1"}]},
        menu_false, tag="probe")
    check("(e.1) execute_structured resolves deny q1",
          res_deny_ok == [{"verb": "deny", "deed_id": d_false}],
          f"got {res_deny_ok}")

    sess_c.put_to = {"deed_id": d_false, "target_cid": S}
    main.parley_put_to = {"deed_id": d_false, "target_cid": S}
    fake_deny = _Fake(_structured(
        acts=[{"verb": "deny", "deed": "q1"}],
        speech="It is a lie.",
        voice="normal"))
    turn_deny = parley_turn.resolve_turn(
        main, conn, fake_deny, player, [speaker, byst1, byst2],
        {c["id"]: c for c in (speaker, byst1, byst2)},
        all_chars, speaker, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="What say you?", trade_side_effects=False,
        full_brackets=True, sess=sess_c, tag="probe")
    deeds_deny = turn_deny.get("deeds") or []
    check("(e.2) deny leaves lord's belief 'heard' and teaches no bystander",
          _holds(pid, d_false)[2] == "heard"
          and _holds(B1, d_false) == ("", "", ""),
          f"pid={_holds(pid, d_false)} B1={_holds(B1, d_false)}")
    check("(e.3) deny emits verbatim narration on turn['deeds']",
          any(x.get("who") == S and x.get("style") == "done"
              and x.get("text") == f"{S_NAME} denies it."
              for x in deeds_deny),
          f"deeds={deeds_deny}")
    check("(f.2) put_to is cleared after the deny turn",
          getattr(sess_c, "put_to", None) is None
          and getattr(main, "parley_put_to", None) is None)
except Exception:
    traceback.print_exc()
    check("uncaught exception", False, "probe crashed")
finally:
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
