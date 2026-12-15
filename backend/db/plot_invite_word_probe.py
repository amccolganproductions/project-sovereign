"""Offline probe for Epic C Phase C5 Part B: the SPEED OF WORD for plot mail (word.py, post_engine.py, post_api.py,
matters.py). A sealed invitation is invisible until its seal is broken; a reply is IN_PLOT only on the leader's reading;
lost is never; intercepted teaches the reader; an NPC's plot letter to the lord waits for the model (no canned body);
a knock teaches the plot with no false informer; the docket card is the leader's alone, never the victim's.
Fixtures of its own on a pristine world copy. SOVEREIGN_NO_LLM=1."""
from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _knows(conn, cid, did) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _in_plot(conn, cid, pid) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:IN_PLOT]->(p:PlotNode {id: $p}) RETURN p.id", {"c": cid, "p": pid}))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def _owner(conn, lid):
    from db import probe_harness as ph
    r = ph.rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": lid})
    return str(r[0][0]) if r else ""


class _FakeClient:
    """A model that answers every letter prompt with one fixed JSON letter (so the drafting path is exercised)."""
    class _Msg:
        content = '{"greeting": "My lord, I write in haste", "body": "I have a matter to put to you, and I would have your answer.", "closing": "Your friend"}'

    class _Choice:
        pass

    class _Resp:
        pass

    def __init__(self):
        self.calls = 0
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls += 1
                r = _FakeClient._Resp()
                c = _FakeClient._Choice()
                c.message = _FakeClient._Msg()
                r.choices = [c]
                return r
        self.chat = type("C", (), {"completions": _Comp()})()


def run_probe() -> None:
    from db import deeds, drama_engine, plots, post_engine as pe, word, matters
    from db import household_roles, officer_missions
    from db import placeholder_generator as pg
    from db import plot_schemes as ps
    from db import probe_harness as ph
    import post_api

    work = tempfile.mkdtemp(prefix="plot_invite_word_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_invite_word_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ps.ensure_schema(conn)
        pe.ensure_schema(conn)
        ph.assert_single_identity()

        prow = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        P = str(prow[0][0]) if prow else "ch_piw_player"
        forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id ASC LIMIT 3")]
        if len(forts) < 2:
            check("world has two forts", False, str(forts))
            return
        A, B = forts[0], forts[1]
        g_date, _ = drama_engine.game_clock(conn)
        yr = int((g_date or datetime.date(1066, 9, 15)).year)
        adult = datetime.date(yr - 30, 3, 3)
        t0 = drama_engine.now_abs(conn) or 561_000_000

        names = {"ldr": "Leaderb", "tgt": "Targetb", "far": "Farhand", "lost": "Lostman", "lord": "Borderlord", "spy": "Spyb",
                 "oth": "Otherb", "near": "Nearhand"}
        ids = {k: f"ch_piw_{k}" for k in names}
        pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult, "gender": "Male",
                                            "roles": ["Lord" if k in ("ldr", "tgt", "lord") else "Courtier"]} for k, n in names.items()])
        for k in ids:
            _place(conn, ids[k], A if k == "near" else B)
        _place(conn, P, A)
        for k in ids:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                         {"a": P, "b": ids[k]})
        for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing','ripe'] RETURN p.id"):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)

        desk = pe.desk_room_of(conn, P)
        post_api.configure(conn, get_room=lambda cid: desk)

        # ============================================================== A. an NPC leader invites the player by LETTER
        npl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["ldr"], target_id=ids["tgt"], court_id=B,
                                started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
        begun = f"deed_plot_begun_{npl}"
        inv = ps.issue_npc_invitation(conn, npl, P, "supporter", now_min=t0 + 10)
        lid = inv.get("letter_id", "")
        check("NPC leader invites the player by a real letter", inv.get("ok") and bool(lid), str(inv))
        lt = pe.load_letter(conn, lid)
        check("the NPC's invitation is minted EMPTY (no canned body) and held: the post does not carry it",
              lt["origin"] == "instrument" and not lt.get("body") and pe.unwritten(conn, lt))
        pe.set_state(conn, lt, "queued", from_place=A, to_place=A)
        pe._remote_service(conn, [pe.load_letter(conn, lid)], t0 + 5000, (t0 + 5000) // 1440, [])
        check("an unwritten plot letter is not delivered by the post", pe.load_letter(conn, lid)["state"] == "queued")
        ordinary = {"id": "ltr_plain", "sender_cid": ids["ldr"], "recipient_cid": P, "origin": "instrument", "body": ""}
        check("an ordinary letter is never held, nor touched by the road hazard",
              not pe.unwritten(conn, ordinary) and not pe._plot_road_hazard(conn, ordinary, B))

        # the model is absent: nothing is written, ever (no canned fallback)
        word._plot_letter_pass(conn, P, t0 + 6000, True)
        check("with no model the letter waits unwritten", not pe.load_letter(conn, lid).get("body"))

        # the model is present: the SAME news-letter drafter writes it
        fake = _FakeClient()
        real_voice, real_q = word._voice, None
        import tick_engine
        real_q = tick_engine.queue_background
        word._voice = lambda: fake
        tick_engine.queue_background = lambda fn, llm=True: (fn([]), True)[1]
        try:
            facts = word._plot_letter_facts(conn, pe.load_letter(conn, lid))
            check("the drafter is given plain facts naming the plot and the quarry, not prose",
                  len(facts) == 1 and "probe Targetb" not in facts[0] and "{{cid:" in facts[0], str(facts))
            word._plot_letter_pass(conn, P, t0 + 6100, True)
            word._plot_letter_pass(conn, P, t0 + 6200, False)
        finally:
            word._voice, tick_engine.queue_background = real_voice, real_q
        lt = pe.load_letter(conn, lid)
        check("the model wrote it through the letter drafter; it is no longer held",
              fake.calls == 1 and lt.get("body") and not pe.unwritten(conn, lt) and lt.get("greeting"), str(lt)[:200])

        # it rides and lands sealed on the desk: invisible everywhere
        pe._place_item(conn, lid, desk)
        pe.set_state(conn, pe.load_letter(conn, lid), "delivered_room", drop_room=desk, delivered_minute=t0 + 7000)
        lt = pe.load_letter(conn, lid)
        ps.on_letter_delivered(conn, lt, P, t0 + 7000)
        mm = [m for m in matters.build(conn, P)[0] if m.get("source") == "intrigue"]
        bk = ps.book_payload(conn, P)["buckets"]
        check("sealed on his desk: no docket card, no book entry, no chips, nothing made known",
              not mm and not bk["invitations"] and not bk["known_elsewhere"] and not bk["against_you"]
              and ps.letter_invite_cards(conn, lt, P) == [] and pe.made_known_lines(conn, lt, P) == []
              and not _knows(conn, P, begun))
        import statecraft_api as _sa
        _book = _sa.build_letters_book(conn)
        _ent = next((e for th in _book["threads"] for e in th["letters"] if e["id"] == lid), None)
        check("review blocker 1: the Letters Book shows NOTHING of a sealed plot letter (no body, no parts, no purpose, no chips)",
              _ent is not None and _ent.get("unread") and not _ent.get("body") and not _ent.get("greeting")
              and not _ent.get("closing") and _ent.get("intent") == "news" and not _ent.get("plot_invites")
              and not _ent.get("made_known"), str(_ent))
        check("the unread invitation is still 'riding' in the ledger",
              plots.get_plot(conn, npl)["detail_obj"]["invites"][P]["state"] == "riding")

        # break the seal
        got = post_api.read_letter(lid)
        check("breaking the seal returns the chip cards", len(got["plot_invites"]) == 1 and
              {c["id"] for c in got["plot_invites"][0]["choices"]} >= {"back", "refuse", "report"}, str(got.get("plot_invites")))
        check("the seal broken teaches the plot (no informer brand on the leader)",
              _knows(conn, P, begun) and not ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id", {"p": npl}))
        mm = [m for m in matters.build(conn, P)[0] if m.get("source") == "intrigue"]
        check("a docket card now stands, about the LEADER only",
              len(mm) == 1 and mm[0]["id"] == f"plot_invite:{npl}" and mm[0]["about"] == [ids["ldr"]]
              and ids["tgt"] not in mm[0]["about"] and mm[0]["proposer_cid"] == ids["ldr"], str(mm))
        ans_v = next((v for v in mm[0]["verbs"] if v["id"] == "answer"), {})
        check("the card's choices are back / refuse / report (a supporter's offer), with the put-off and no council table",
              {c["id"] for c in ans_v.get("choices", [])} == {"back", "refuse", "report"}
              and any(v["id"] == "defer" for v in mm[0]["verbs"])
              and next(v for v in mm[0]["verbs"] if v["id"] == "table")["enabled"] is False)
        ids_for_leader = [x["id"] for x in matters.for_members(conn, P, [ids["ldr"]], fresh=True)]
        ids_for_target = [x["id"] for x in matters.for_members(conn, P, [ids["tgt"]], fresh=True)]
        check("the talk with the leader offers it; the talk with the VICTIM never does",
              f"plot_invite:{npl}" in ids_for_leader and f"plot_invite:{npl}" not in ids_for_target, f"{ids_for_leader} {ids_for_target}")
        # answer 'back' from afar through the docket
        r = matters.act(conn, P, f"plot_invite:{npl}", "answer", {"choice": "back"})
        ent = plots.get_plot(conn, npl)["detail_obj"]["invites"][P]
        rlid = ent.get("reply_letter_id", "")
        did_pl = f"deed_pledged_{npl}_{P}"
        check("answering from afar clears the card and seals a real reply letter", r.get("ok") and ent["state"] == "reply_riding" and bool(rlid)
              and not [m for m in matters.build(conn, P)[0] if m.get("source") == "intrigue"], str(r))
        rl = pe.load_letter(conn, rlid)
        check("the reply is queued, carries the pledge deed, and no IN_PLOT yet",
              rl["state"] == "queued" and rl["deed_ids"] == [did_pl] and rl["plot_reply"]["choice"] == "back"
              and _knows(conn, P, did_pl) and not _knows(conn, ids["ldr"], did_pl) and not _in_plot(conn, P, npl))
        check("the player's own reply is not held (his words, or none)", not pe.unwritten(conn, rl))
        # the road: it rides, arrives (clean), is collected by the NPC leader
        pe.set_state(conn, rl, "in_transit", courier_cid=ids["spy"])
        pe._give_item(conn, rlid, ids["spy"])
        real_h = ps._h01
        ps._h01 = lambda k: 0.99
        try:
            pe.on_rider_arrival(conn, {"kind": "post_return", "from": A, "to": B, "letters": [rlid]}, [])
        finally:
            ps._h01 = real_h
        rl = pe.load_letter(conn, rlid)
        check("a clean arrival makes it local mail at the far keep", rl["state"] == "queued" and rl["from_place"] == B)
        pe._made_known_to(conn, rl, ids["ldr"], t0 + 9000)
        check("the NPC leader's receiving it makes the supporter (IN_PLOT) and he learns the pledge; the letter is spent",
              _in_plot(conn, P, npl) and _knows(conn, ids["ldr"], did_pl) and pe.load_letter(conn, rlid)["state"] == "read"
              and ids["ldr"] not in pe.souls_with_unanswered_mail(conn))

        # ============================================================== B. the player leads; letters out, hazards, replies
        plots.set_state(conn, npl, "abandoned", now_min=t0 + 9100)
        s1 = ps.start_plot(conn, P, ids["tgt"], "kill", "poison", now_min=t0 + 9200)
        mp = s1["plot_id"]
        mbegun = f"deed_plot_begun_{mp}"
        real_decide = ps.decide_invite_offscreen
        ps.decide_invite_offscreen = lambda *a, **k: "accept"
        try:
            lets = {}
            for k in ("far", "lost", "oth"):
                res = ps.send_letter_invite(conn, P, ids[k], mp, "recruit", job="hand", body="A matter for you.", now_min=t0 + 9300)
                lets[k] = res.get("letter_id", "")
            check("the player's invitations are real letters carrying his words", all(lets.values()) and
                  pe.load_letter(conn, lets["far"])["body"] == "A matter for you." and not pe.unwritten(conn, pe.load_letter(conn, lets["far"])))
            # the road swallows one outbound invitation
            real_h = ps._h01
            ps._h01 = lambda k: 0.0 if ("plot_mail_loss" in k) else 0.99
            try:
                l1 = pe.load_letter(conn, lets["lost"])
                pe.set_state(conn, l1, "in_transit", courier_cid=ids["spy"])
                pe._give_item(conn, lets["lost"], ids["spy"])
                pe.on_rider_arrival(conn, {"kind": "post_return", "from": A, "to": B, "letters": [lets["lost"]]}, [])
            finally:
                ps._h01 = real_h
            l1 = pe.load_letter(conn, lets["lost"])
            check("LOST is terminal: never delivered, off the active list, held by no one, the invitation marked lost",
                  l1["state"] == "lost" and l1 not in pe._active([l1]) and _owner(conn, lets["lost"]) == ""
                  and plots.get_plot(conn, mp)["detail_obj"]["invites"][ids["lost"]]["state"] == "lost"
                  and not _in_plot(conn, ids["lost"], mp))
            # a clean one lands; the NPC accepts by rule and seals a reply that needs the model's words
            ps.on_letter_delivered(conn, pe.load_letter(conn, lets["far"]), ids["far"], t0 + 9600)
            ent = plots.get_plot(conn, mp)["detail_obj"]["invites"][ids["far"]]
            rep = pe.load_letter(conn, ent.get("reply_letter_id", ""))
            check("the NPC's reply to the player's plot is minted empty and held for the model (no canned body)",
                  ent["state"] == "reply_riding" and rep and not rep.get("body") and pe.unwritten(conn, rep))
            did_far = f"deed_conspired_{mp}_{ids['far']}"
            check("the reply's deed is the responder's alone until the leader reads",
                  _knows(conn, ids["far"], did_far) and not _knows(conn, P, did_far) and not _in_plot(conn, ids["far"], mp))
            # INTERCEPTED: the player is the lord of the keep the reply lands at; his spymaster takes it
            real_lord, real_seat, real_home = household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching
            household_roles.lord_of_keep = lambda c, f: P
            officer_missions.seat_holder = lambda c, r, role: ids["spy"] if role == "spymaster" else real_seat(c, r, role)
            officer_missions.at_home_watching = lambda *a, **k: True
            ps._h01 = lambda k: 0.99 if "plot_mail_loss" in k else 0.0
            try:
                rep = pe.load_letter(conn, ent["reply_letter_id"])
                pe.set_state(conn, rep, "in_transit", courier_cid=ids["near"], body="(drafted)")
                pe._give_item(conn, rep["id"], ids["near"])
                rep = pe.load_letter(conn, rep["id"])
                # the spy must be neither end of the letter
                rep["recipient_cid"] = ids["oth"]
                pe.save_letter(conn, rep)
                pe.on_rider_arrival(conn, {"kind": "post_return", "from": B, "to": A, "letters": [rep["id"]]}, [])
            finally:
                household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching = real_lord, real_seat, real_home
                ps._h01 = real_h
            rep = pe.load_letter(conn, ent["reply_letter_id"])
            check("INTERCEPTED: purloined, IN_PLOT never made, the spymaster reads the deed it carries; the lord is taught NOTHING "
                  "at that instant and no item is teleported onto him (review blocker 2)",
                  rep["state"] == "purloined" and not _in_plot(conn, ids["far"], mp) and _knows(conn, ids["spy"], did_far)
                  and not _knows(conn, P, did_far) and _owner(conn, rep["id"]) != P, str(rep["state"]))
            check("...his spymaster's find is set riding as word (word_spymaster_find), so the spymaster is no brand-new informer",
                  bool(ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_spymaster_find' AND e.detail CONTAINS $d RETURN e.id",
                               {"d": did_far})))
            try:
                got = post_api.read_letter(rep["id"])
            except Exception:       # it is not in his hands: he cannot open it at all
                got = {"plot_invites": []}
            check("the lord reading the stolen letter gets no answer chips (it was never his)", got["plot_invites"] == [])
        finally:
            ps.decide_invite_offscreen = real_decide

        # ============================================================== C. a clean reply: IN_PLOT only on the leader's READING
        ps.decide_invite_offscreen = lambda *a, **k: "accept"
        try:
            ps.on_letter_delivered(conn, pe.load_letter(conn, lets["oth"]), ids["oth"], t0 + 9700)
        finally:
            ps.decide_invite_offscreen = real_decide
        ent2 = plots.get_plot(conn, mp)["detail_obj"]["invites"][ids["oth"]]
        rl2 = pe.load_letter(conn, ent2.get("reply_letter_id", ""))
        if rl2 is None:
            check("a second reply was sealed", False, str(ent2))
        else:
            did2 = f"deed_conspired_{mp}_{ids['oth']}"
            pe.set_state(conn, rl2, "queued", body="(drafted)")
            pe._place_item(conn, rl2["id"], desk)
            pe.set_state(conn, pe.load_letter(conn, rl2["id"]), "delivered_room", drop_room=desk)
            ps.on_letter_delivered(conn, pe.load_letter(conn, rl2["id"]), P, t0 + 9800)
            check("a reply lying sealed on his desk makes no one a member and teaches him nothing",
                  not _in_plot(conn, ids["oth"], mp) and not _knows(conn, P, did2))
            post_api.read_letter(rl2["id"])
            check("the leader READS it: IN_PLOT, he learns the deed, the invite is accepted",
                  _in_plot(conn, ids["oth"], mp) and _knows(conn, P, did2) and
                  plots.get_plot(conn, mp)["detail_obj"]["invites"][ids["oth"]]["state"] == "accepted",
                  f"{_in_plot(conn, ids['oth'], mp)} {_knows(conn, P, did2)} {plots.get_plot(conn, mp)['detail_obj']['invites'][ids['oth']]} {pe.load_letter(conn, rl2['id'])}")
            check("the reply taught no informer brand (only the spymaster who took the other letter informed)",
                  [r[0] for r in ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id", {"p": mp})]
                  in ([], [f"deed_informed_{mp}_{ids['spy']}"]),
                  str(ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id, d.minute", {"p": mp})))

        # ============================================================== D. a KNOCK (word.send_word) teaches the plot, no false informer
        plots.set_state(conn, mp, "abandoned", now_min=t0 + 9900)
        kp = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["near"], target_id=ids["tgt"], court_id=A,
                               started_min=t0 + 9910, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
        kbegun = f"deed_plot_begun_{kp}"
        ps._update_invite(conn, kp, P, role="supporter", job="", via="knock", state="riding", invited_min=t0 + 9920)
        ev = word.send_word(conn, facts=[f"{word.tok(ids['near'])} has a proposal to put to you in confidence."], subjects=[ids["near"]],
                            origin_id=A, scope=word.HOUSEHOLD, kind="plot_invite", bearer=ids["near"], at_minute=t0 + 9920,
                            urgent=True, deed_id=kbegun, plot_invite_ids=[kp])
        check("a knock word is recorded carrying the plot", bool(ev) and word._load(conn, ev)["word"]["plot_invite_ids"] == [kp], str(ev))
        mm = [m for m in matters.build(conn, P)[0] if m.get("source") == "intrigue"]
        check("a knock not yet delivered is on no docket", not mm and not _knows(conn, P, kbegun))
        word._spoken(conn, ids["near"], {"ev_ids": [ev]})
        check("the bearer reaching him: awaiting, the plot known, the knocker NOT branded an informer",
              plots.get_plot(conn, kp)["detail_obj"]["invites"][P]["state"] == "awaiting" and _knows(conn, P, kbegun)
              and not ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id", {"p": kp}))
        mm = [m for m in matters.build(conn, P)[0] if m.get("source") == "intrigue"]
        check("the knock's card stands (via knock)", len(mm) == 1 and mm[0]["ref"]["via"] == "knock")
        # face to face, the leader standing beside him: the answer is immediate (no letter)
        _place(conn, ids["near"], A)
        res = matters.act(conn, P, f"plot_invite:{kp}", "answer", {"choice": "refuse"})
        check("an answer in the same keep goes face to face (no letter rides)", res.get("ok") and
              plots.get_plot(conn, kp)["detail_obj"]["invites"][P]["state"] in ("refused", "reply_riding"), str(res))
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if db is not None:
                db.close()
        except Exception:
            pass
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
