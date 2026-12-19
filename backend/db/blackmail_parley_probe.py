"""Offline probe for Epic C7 part 3 - FACE-TO-FACE BLACKMAIL in the parley, both ways
(`deed_menu.py`, `dialogue_actions.py`, `parley_turn.py`, `justice_api.py`).

The player blackmails an NPC (the demand stands in the ledger; the NPC answers by its OWN `comply` / `refuse`
act, never by a line alone: no act leaves the demand open), and an NPC blackmails the player (a holder's
reminder in its menu; the player answers by settle_response, the door the chips call). A demand put aloud with
ears present is the deed "extorted"; a whisper keeps it close; an insolvent soul can only refuse.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe blackmail_parley_probe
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
    blackmail,
    deed_menu,
    deeds,
    drama_engine,
    name_knowledge,
    purse,
    word,
)
import dialogue_actions as dax  # noqa: E402
import justice_api  # noqa: E402
import move_engine  # noqa: E402
import parley_session  # noqa: E402
import parley_turn  # noqa: E402
from db import acquaintance  # noqa: E402
from db import noble_travel  # noqa: E402

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)
blackmail.ensure_schema(conn)

fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail else ""))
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
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))

        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _structured(acts=(), speech="Hear my answer.", voice="normal"):
    return {"thought": "t", "acts": list(acts), "voice": voice, "speech": speech, "beat": "",
            "feelings": [], "mood": None, "leave_room": False, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None, "stated_facts": {}}


def _knows(cid, did):
    return bool(word._one(conn, "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1",
                          {"c": cid, "d": did}))


def _bal(cid):
    return int(purse.balance(conn, ("char", cid)))


saved_members = set(main.active_parley_members)
saved_whisper = main.is_whispering
saved_pwhisper = main.player_whispering
saved_locs = dict(main.character_locations)
saved_env = os.environ.get("SOVEREIGN_NO_LLM")

try:
    now = drama_engine.now_abs(conn)
    pid = word._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    fort_id = noble_travel._fort_of(pid)
    keep_rows = word._rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
              "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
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
    S, B1, B2, V1, V2, H = [r[0] for r in _grown[:6]]
    S_NAME = _grown[0][1] or S
    for _c in (S, B1, B2, H):
        move_engine._write_both(_c, room_id)
    player, _npcs = main.fetch_characters(conn, scene_ids=[pid, S, B1, B2, H])
    _by_id = {n["id"]: n for n in _npcs}
    for cid in (S, pid, B1, B2, H):
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": cid})
    acquaintance.ensure_has_met(conn, S, pid)
    acquaintance.ensure_has_met(conn, H, pid)
    for viewer in (pid, S, H):
        for target in (S, B1, B2, V1, V2, H, pid):
            if viewer != target:
                name_knowledge.ensure_knows_name(conn, viewer, target, "met", now - 100)

    speaker, byst1, byst2, holder = _by_id[S], _by_id[B1], _by_id[B2], _by_id[H]
    all_chars = [player, speaker, byst1, byst2, holder]
    locs = {c["id"]: room_id for c in all_chars}
    main.character_locations.update(locs)
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S, B1])
    main.is_whispering = False
    main.player_whispering = False

    WANT_KEYS = ["thought", "acts", "voice", "speech", "beat", "feelings", "mood", "leave_room",
                 "new_purpose", "resolve", "order_response", "note_to_self"]

    def mint_secret(doer, partner, age_min):
        did = deeds.record(conn, "intimacy", doer, partner_ids=[partner], facts=["married_other"],
                           minute=now - age_min)
        return did

    def turn(fake, sess, source="Well?", chars=None, spk=None):
        spk = spk or speaker
        return parley_turn.resolve_turn(
            main, conn, fake, player, [spk, byst1, byst2], {c["id"]: c for c in (spk, byst1, byst2)},
            chars or all_chars, spk, {"bid": 10, "interrupt": False, "motive": "x"},
            actor=player, source_text=source, trade_side_effects=False, full_brackets=True,
            sess=sess, tag="probe")

    def fresh_sess(members, whisper=False):
        s = parley_session.PlayerParley(main, pid)
        main.active_parley_members.clear()
        main.active_parley_members.update(members)
        main.is_whispering = bool(whisper)
        return s

    # A secret the LORD holds on S (S the doer; V1 the partner)
    d1 = mint_secret(S, V1, 4000)
    deeds.learn(conn, pid, d1, "told", now - 3000, feel=False, queue=False)
    purse.transfer(conn, None, ("char", S), 500, "probe_seed")
    purse.transfer(conn, None, ("char", pid), 500, "probe_seed")
    held = [h for h in blackmail.blackmailable_deeds(conn, pid, S) if h["deed_id"] == d1]
    check("(0) the lord's known secret is leverage on S", bool(held), str(held))

    # ---- (1) the menu of the PRESSED soul: x1, comply + refuse, the volatile note, the schema untouched
    print("\n=== (1) the pressed soul's menu ===")
    r1 = blackmail.open_demand(conn, pid, S, d1, "coin", via="in_person", now_min=now, amount=40)
    check("(1.0) the lord's coin demand opens in the ledger", r1.get("ok"), str(r1))
    bm1 = r1["demand"]["id"]
    sess1 = fresh_sess({pid, S, B1})
    menu_s = deed_menu.build_deed_menu(conn, speaker, all_chars, sess1, locations=locs, now_min=now, room_id=room_id)
    menu_b = deed_menu.build_deed_menu(conn, byst1, all_chars, sess1, locations=locs, now_min=now, room_id=room_id)
    vs = deed_menu.act_variants(menu_s)
    verbs_s = {v["properties"]["verb"].get("const"): v for v in vs}
    lines_s = deed_menu.menu_prompt_lines(menu_s)
    check("(1.1) the pressed soul's menu holds the demand as x1",
          (menu_s.get("blackmail_put") or {}).get("id") == bm1 and deed_menu.alias_for(menu_s, bm1) == "x1",
          str(menu_s.get("blackmail_put")))
    check("(1.2) comply and refuse are offered, each naming the demand x1",
          "comply" in verbs_s and "refuse" in verbs_s
          and verbs_s["comply"]["properties"]["demand"].get("enum") == ["x1"]
          and verbs_s["refuse"]["properties"]["demand"].get("enum") == ["x1"])
    check("(1.3) the act glossary and the volatile note are said",
          deed_menu.BLACKMAIL_ACT_LINE.format(demand_id="x1") in lines_s["people"]
          and "demands 40 pence for their silence." in lines_s["blackmail_put"]
          and "Whether you yield or defy them is yours to decide" in lines_s["blackmail_put"]
          and "this is the" not in lines_s["blackmail_put"],
          lines_s["blackmail_put"])
    check("(1.4) a bystander is offered no such acts and no note",
          menu_b.get("blackmail_put") is None and "comply" not in {
              v["properties"]["verb"].get("const") for v in deed_menu.act_variants(menu_b)}
          and deed_menu.menu_prompt_lines(menu_b)["blackmail_put"] == "")
    check("(1.5) the turn schema keys are exactly deed_channel_probe's",
          list(deed_menu.turn_schema(menu_s)["properties"]) == WANT_KEYS
          and deed_menu.turn_schema(menu_s)["required"] == WANT_KEYS)
    check("(1.6) the executor takes comply x1 and drops a stranger's id",
          dax.execute_structured(conn, speaker, {"acts": [{"verb": "comply", "demand": "x1"}]}, menu_s,
                                 tag="probe") == [{"verb": "comply", "blackmail_id": bm1}]
          and dax.execute_structured(conn, speaker, {"acts": [{"verb": "refuse", "demand": "x9"}]}, menu_s,
                                     tag="probe") == [])

    # ---- (2) NO ACT -> the demand stays open (with a model); the ledger carries it across turns
    print("\n=== (2) no act: still open ===")
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    t2 = turn(_Fake(_structured(speech="What is this you say to me?")), sess1)
    st2 = blackmail.get_demand(conn, bm1)
    check("(2.1) a line with no act does not settle (never auto-refuse an ambiguous line)",
          st2["status"] == "open", str(st2["status"]))
    menu_s2 = deed_menu.build_deed_menu(conn, speaker, all_chars, sess1, locations=locs, now_min=now,
                                        room_id=room_id)
    check("(2.2) the next turn's menu still carries the open demand",
          (menu_s2.get("blackmail_put") or {}).get("id") == bm1)
    # a bystander speaking does not touch it either
    turn(_Fake(_structured(acts=[{"verb": "refuse", "demand": "x1"}], speech="Not mine to say.")), sess1,
         spk=byst1)
    check("(2.3) a bystander speaking does not settle it", blackmail.get_demand(conn, bm1)["status"] == "open")

    # ---- (3) overheard: B1/B2 stood by -> the extorted deed, learned by those present
    print("\n=== (3) overheard ===")
    st3 = blackmail.get_demand(conn, bm1)
    ext = st3.get("extorted_deed_id") or ""
    check("(3.1) the demand put before bystanders is the deed 'extorted'",
          bool(ext) and (deeds.get(conn, ext) or {}).get("kind") == "extorted", str(ext))
    check("(3.2) the ones present learned it; the lord's blackmailing is known to those who heard",
          _knows(B2, ext) and _knows(B1, ext), f"B1={_knows(B1, ext)} B2={_knows(B2, ext)}")

    # ---- (4) COMPLY: the pressed soul's act -> exact pence through the purse, secret kept
    print("\n=== (4) comply ===")
    ps, pp = _bal(S), _bal(pid)
    t4 = turn(_Fake(_structured(acts=[{"verb": "comply", "demand": "x1"}], speech="Take it, then.")), sess1)
    check("(4.1) comply settles and the coin moved exactly",
          blackmail.get_demand(conn, bm1)["status"] == "complied" and _bal(S) == ps - 40 and _bal(pid) == pp + 40,
          f"S {ps}->{_bal(S)} pid {pp}->{_bal(pid)}")
    check("(4.2) the settled demand is told on the turn's deeds, by the instrument's terms",
          any(x.get("who") == S and x.get("style") == "done" and "yields to the demand" in (x.get("text") or "")
              for x in (t4.get("deeds") or [])), str(t4.get("deeds")))
    check("(4.3) paying does not erase the secret", _knows(pid, d1))

    # ---- (5) REFUSE: whispered, so no ears -> no extorted deed; the demand is refused by the act
    print("\n=== (5) refuse, in a whisper ===")
    r5 = blackmail.open_demand(conn, pid, S, d1, "coin", via="in_person", now_min=now + 50, amount=25)
    check("(5.0) a repeat demand is allowed and counted", r5.get("ok") and r5["demand"]["extort_n"] == 2, str(r5))
    bm5 = r5["demand"]["id"]
    sess5 = fresh_sess({pid, S}, whisper=True)
    menu5 = deed_menu.build_deed_menu(conn, speaker, all_chars, sess5, locations=locs, now_min=now, room_id=room_id)
    check("(5.1) a repeat demand says so in the note",
          "this is the second time" in deed_menu.menu_prompt_lines(menu5)["blackmail_put"])
    _ext_b2 = lambda: {r[0] for r in word._rows(
        conn, "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = 'extorted' RETURN d.id", {"c": B2})}
    ext_before = _ext_b2()
    turn(_Fake(_structured(acts=[{"verb": "refuse", "demand": "x1"}], speech="No.", voice="whisper")), sess5)
    st5 = blackmail.get_demand(conn, bm5)
    check("(5.2) refuse settles the demand as refused", st5["status"] == "refused", str(st5["status"]))
    check("(5.3) a whisper kept the demand close: no extorted deed, nobody else heard",
          not st5.get("extorted_deed_id") and _ext_b2() == ext_before,
          str(st5.get("extorted_deed_id")))

    # ---- (6) INSOLVENT: refuse only
    print("\n=== (6) insolvent ===")
    # Section 5's refusal exposed d1 (hurt_most_of + WORD_EXPOSE_SEEDS can push knowers past
    # SECRET_MAX_KNOWERS so d1 is no longer a secret); stage a fresh secret for the insolvency check.
    d6 = mint_secret(S, V2, 3700)
    deeds.learn(conn, pid, d6, "told", now - 2950, feel=False, queue=False)
    purse.transfer(conn, ("char", S), ("char", B2), _bal(S), "probe_drain")
    _s_tid = blackmail._top_tid(conn, S)
    if _s_tid:
        _tbal = int(purse.balance(conn, ("title", _s_tid)) or 0)
        if _tbal > 0:
            purse.transfer(conn, ("title", _s_tid), ("char", B2), _tbal, "probe_drain")
    check("(6.0a) S is broke", _bal(S) == 0 and blackmail._liquid(conn, S) <= 0,
          f"char={_bal(S)} liquid={blackmail._liquid(conn, S)}")
    r6 = blackmail.open_demand(conn, pid, S, d6, "coin", via="in_person", now_min=now + 100, amount=100)
    bm6 = r6["demand"]["id"] if r6.get("ok") else ""
    check("(6.0) a demand a broke soul cannot meet still opens", bool(bm6), str(r6))
    menu6 = deed_menu.build_deed_menu(conn, speaker, all_chars, fresh_sess({pid, S}), locations=locs, now_min=now,
                                      room_id=room_id)
    check("(6.0b) the menu knows he cannot comply", (menu6.get("blackmail_put") or {}).get("can_comply") is False,
          str(menu6.get("blackmail_put")))
    verbs6 = {v["properties"]["verb"].get("const") for v in deed_menu.act_variants(menu6)}
    note6 = deed_menu.menu_prompt_lines(menu6)["blackmail_put"]
    check("(6.1) a soul who cannot pay is offered refuse only",
          "refuse" in verbs6 and "comply" not in verbs6, str(verbs6))
    check("(6.2) and is told why refusing is the only road",
          "You could not meet it if you would: You lack the coin demanded." in note6
          and "Refusing is the only road open to you." in note6, note6)
    check("(6.3) the executor drops a comply it was not offered",
          dax.execute_structured(conn, speaker, {"acts": [{"verb": "comply", "demand": "x1"}]}, menu6,
                                 tag="probe") == [])
    blackmail.settle_response(conn, bm6, "refuse", now + 101)

    # ---- (7) NO MODEL: the keyed rule speaks for the pressed soul on his turn
    print("\n=== (7) no model: keyed answer ===")
    d7 = mint_secret(S, V2, 3500)
    deeds.learn(conn, pid, d7, "told", now - 2900, feel=False, queue=False)
    r7 = blackmail.open_demand(conn, pid, S, d7, "coin", via="in_person", now_min=now + 200, amount=10)
    check("(7.0) a demand opens after a refused one", r7.get("ok"), str(r7))
    bm7 = r7["demand"]["id"]
    os.environ["SOVEREIGN_NO_LLM"] = "1"
    turn(_Fake(_structured(speech="...")), fresh_sess({pid, S}))
    check("(7.1) with no model the demand is answered (comply or refuse) rather than left hanging",
          blackmail.get_demand(conn, bm7)["status"] in ("complied", "refused"),
          str(blackmail.get_demand(conn, bm7)["status"]))

    # ---- (8) the other way: an NPC blackmails the LORD
    print("\n=== (8) an NPC blackmails the lord ===")
    d8 = mint_secret(pid, V2, 4000)
    deeds.learn(conn, H, d8, "told", now - 3000, feel=False, queue=False)
    r8 = blackmail.open_demand(conn, H, pid, d8, "coin", via="in_person", now_min=now + 300, amount=30,
                               status="approaching")
    check("(8.0) the holder's walk-up demand stands 'approaching'", r8.get("ok") and r8["demand"]["status"] == "approaching",
          str(r8))
    bm8 = r8["demand"]["id"]
    check("(8.1) it has not reached the lord yet: not on his docket",
          not blackmail.open_demands_on_player_in_parley(conn, pid, {H}))
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    sess8 = fresh_sess({pid, H})
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, H])
    turn(_Fake(_structured(speech="I have a matter for you.")), sess8, spk=holder)
    check("(8.2) face to face the walk-up opens at the parley turn",
          blackmail.get_demand(conn, bm8)["status"] == "open", blackmail.get_demand(conn, bm8)["status"])
    menu_h = deed_menu.build_deed_menu(conn, holder, all_chars, sess8, locations=locs, now_min=now, room_id=room_id)
    lines_h = deed_menu.menu_prompt_lines(menu_h)
    verbs_h = {v["properties"]["verb"].get("const") for v in deed_menu.act_variants(menu_h)}
    check("(8.3) the holder is reminded of his demand and offered no comply/refuse",
          (menu_h.get("blackmail_pressing") or {}).get("id") == bm8 and menu_h.get("blackmail_put") is None
          and f"You have put a demand to {player['name']} in this talk: 30 pence" in lines_h["blackmail_put"]
          and "extorted" in lines_h["blackmail_put"]
          and not ({"comply", "refuse"} & verbs_h), lines_h["blackmail_put"])
    d9 = mint_secret(S, V1, 2500)
    deeds.learn(conn, pid, d9, "told", now - 2400, feel=False, queue=False)
    lev = justice_api.blackmailable_for_parley(conn, pid, {H, S})
    check("(8.4) the leverage read lists the demand on the lord and the secrets he holds",
          [d["id"] for d in lev["demands_on_you"]] == [bm8]
          and {t["target_cid"] for t in lev["targets"]} == {H, S}
          and lev["demands_on_you"][0]["can_comply"] is True
          and any(d["deed_id"] == d9 and "coin" in d["options"] for t in lev["targets"] if t["target_cid"] == S
                  for d in t["deeds"]), str(lev)[:300])
    ph0, pp0 = _bal(H), _bal(pid)
    out8 = blackmail.settle_response(conn, bm8, "comply", now + 310)
    check("(8.5) the lord's Comply (the chip's door) moves the pence exactly",
          out8.get("ok") and out8["status"] == "complied" and _bal(H) == ph0 + 30 and _bal(pid) == pp0 - 30,
          str(out8))
    check("(8.6) the extorted deed was minted when the bystanders were in the room",
          bool(blackmail.get_demand(conn, bm8).get("extorted_deed_id")))
except Exception:
    traceback.print_exc()
    check("uncaught exception", False, "probe crashed")
finally:
    if saved_env is None:
        os.environ.pop("SOVEREIGN_NO_LLM", None)
    else:
        os.environ["SOVEREIGN_NO_LLM"] = saved_env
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
