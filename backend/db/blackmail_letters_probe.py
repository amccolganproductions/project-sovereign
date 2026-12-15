"""Offline probe for Epic C Phase C7 Part 4: the SPEED OF WORD for blackmail (post_engine, post_api, council_division,
matters, statecraft_api's Letters Book). A demand by letter is invisible to the lord until its seal is broken (docket,
Letters Book, chips); read, it opens and joins the docket as a Comply / Refuse card (Comply disabled with the reason when
he cannot pay); comply or refuse rides back as a reply letter and moves NOTHING until it reaches the blackmailer; a
refusal exposes the deed (by letter / word); a purloined demand teaches its snooper the secret AND the extortion; an NPC
addressee answers by letter on arrival by the keyed rule (no generic reply); a returned letter lapses the demand; a bound
vote bends a councillor's division on the matching motion and is spent when the motion settles; 'blackmail' is barred from
the parley's matter chips. Fixtures of its own on a pristine world copy. SOVEREIGN_NO_LLM=1."""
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


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def run_probe() -> None:
    from db import blackmail, deeds, drama_engine, matters, plots, purse, council_division as cdiv
    from db import post_engine as pe
    from db import placeholder_generator as pg
    from db import probe_harness as ph
    import post_api
    import statecraft_api as sa

    work = tempfile.mkdtemp(prefix="blackmail_letters_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "blackmail_letters_probe"))
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        pe.ensure_schema(conn)
        blackmail.ensure_schema(conn)
        ph.assert_single_identity()

        prow = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        if not prow:
            check("world has a player", False)
            return
        P = str(prow[0][0])
        forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                                  "RETURN f.id ORDER BY f.id ASC LIMIT 3")]
        if len(forts) < 2:
            check("world has two forts", False, str(forts))
            return
        A, B = forts[0], forts[1]
        g_date, _ = drama_engine.game_clock(conn)
        yr = int((g_date or datetime.date(1066, 9, 15)).year)
        adult = datetime.date(yr - 30, 3, 3)
        t0 = drama_engine.now_abs(conn) or 561_000_000
        names = {"f": "Farholder", "x": "Lover", "sp": "Spouse", "r": "Reeve", "s": "Snooper", "v": "Voter"}
        ids = {k: f"ch_bml_{k}" for k in names}
        pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult,
                                            "gender": "Female" if k in ("x", "sp") else "Male",
                                            "roles": ["Courtier"]} for k, n in names.items()])
        for k in ids:
            _place(conn, ids[k], B if k == "f" else A)
        _place(conn, P, A)
        F, X, SP, R, S, V = ids["f"], ids["x"], ids["sp"], ids["r"], ids["s"], ids["v"]
        for k in ids:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                         {"a": P, "b": ids[k]})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": P, "b": SP})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": SP, "b": P})
        purse.transfer(conn, None, ("char", P), 600, "probe_seed")
        purse.transfer(conn, None, ("char", R), 400, "probe_seed")
        purse.transfer(conn, None, ("char", F), 50, "probe_seed")
        desk = pe.desk_room_of(conn, P)
        post_api.configure(conn, get_room=lambda cid: desk)

        def bal(c):
            return int(purse.balance(conn, ("char", c)))

        def mint_to_desk(rec, now):
            lid = blackmail.send_demand_letter(conn, rec, now)
            pe._place_item(conn, lid, desk)
            pe.set_state(conn, pe.load_letter(conn, lid), "delivered_room", drop_room=desk, delivered_minute=now)
            return lid

        def card_ids():
            return [m["id"] for m in matters.build(conn, P)[0] if m.get("source") == "blackmail"]

        # ============================================================== A. a sealed demand is invisible; the seal broken opens it
        d1 = deeds.record(conn, "intimacy", P, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        deeds.learn(conn, F, d1, "told", t0 - 4000, queue=False)
        res = blackmail.open_demand(conn, F, P, d1, "coin", via="letter", now_min=t0, amount=70, status="in_flight")
        check("a letter demand to the lord stands in flight", res.get("ok") and res["demand"]["status"] == "in_flight", str(res))
        bm1 = res["demand"]["id"]
        lid1 = mint_to_desk(res["demand"], t0)
        lt = pe.load_letter(conn, lid1)
        check("the demand letter is signed, tagged, and a blackmail letter",
              lt["signed"] and lt["blackmail_demand"] == bm1 and pe.is_blackmail_mail(lt), str(lt)[:200])
        check("sealed on his desk: no docket card, no open demand", card_ids() == [] and not blackmail.open_demands_on(conn, P))
        book = sa.build_letters_book(conn)
        ent = next((e for th in book["threads"] for e in th["letters"] if e["id"] == lid1), None)
        check("the Letters Book shows NOTHING of the sealed demand (no body, no purpose)",
              ent is not None and ent.get("unread") and not ent.get("body") and ent.get("intent") == "news", str(ent))
        check("a sealed demand makes nothing known to the lord", pe.made_known_lines(conn, lt, P) == [])
        got = post_api.read_letter(lid1)
        bmv = got.get("blackmail") or {}
        check("breaking the seal returns the demand card (kind demand, comply possible)",
              bmv.get("kind") == "demand" and bmv.get("bm_id") == bm1 and bmv.get("status") == "open" and bmv.get("can_comply")
              and bmv.get("matter_id") == f"blackmail:{bm1}", str(bmv))
        check("read, the demand is OPEN with its due day", blackmail.get_demand(conn, bm1)["status"] == "open"
              and blackmail.get_demand(conn, bm1)["due_day"] > t0 // 1440)
        cards = [m for m in matters.build(conn, P)[0] if m.get("source") == "blackmail"]
        check("a docket card now stands: Comply / Refuse, about the blackmailer, no table, no decree",
              len(cards) == 1 and cards[0]["id"] == f"blackmail:{bm1}" and cards[0]["about"] == [F]
              and {v["id"] for v in cards[0]["verbs"]} >= {"comply", "refuse"}
              and next(v for v in cards[0]["verbs"] if v["id"] == "comply")["enabled"]
              and not any(v["id"] == "decree" for v in cards[0]["verbs"])
              and next(v for v in cards[0]["verbs"] if v["id"] == "table")["enabled"] is False
              and cards[0]["glyph"] == "dagger" and cards[0]["source_label"] == "Word from afar", str(cards[:1]))
        in_talk = [x["id"] for x in matters.for_members(conn, P, [F], fresh=True)]
        check("the parley never offers the letter demand's chips twice ('blackmail' is skipped)",
              f"blackmail:{bm1}" not in in_talk and "blackmail" in matters._PARLEY_SKIP, str(in_talk))

        # ---- Comply disabled with the reason when he cannot pay
        real_liquid = blackmail._liquid
        blackmail._liquid = lambda c, cid: 0
        try:
            card0 = next(m for m in matters.build(conn, P)[0] if m["id"] == f"blackmail:{bm1}")
        finally:
            blackmail._liquid = real_liquid
        cv = next(v for v in card0["verbs"] if v["id"] == "comply")
        check("a lord who cannot pay finds Comply disabled with why_cannot; Refuse still open",
              cv["enabled"] is False and cv["why_not"] and next(v for v in card0["verbs"] if v["id"] == "refuse")["enabled"], str(cv))

        # ---- comply: nothing moves until the reply reaches him
        p0, f0 = bal(P), bal(F)
        r = matters.act(conn, P, f"blackmail:{bm1}", "comply")
        d = blackmail.get_demand(conn, bm1)
        check("comply from afar seals a reply and moves NO coin before it arrives",
              r.get("ok") and d["status"] == "reply_in_flight" and d["reply_letter_id"] and bal(P) == p0 and bal(F) == f0, str(r) + str(d))
        check("the answered card leaves the docket", card_ids() == [])
        rl = pe.load_letter(conn, d["reply_letter_id"])
        check("the reply is a signed blackmail_reply letter, not held for the model",
              rl["signed"] and rl["blackmail_reply"] == bm1 and not pe.unwritten(conn, rl) and rl["recipient_cid"] == F)
        check("an NPC blackmailer's unanswered-mail lane never takes it", F not in pe.souls_with_unanswered_mail(conn))
        pe._made_known_to(conn, rl, F, t0 + 4000)
        check("the coin lands when the reply reaches the blackmailer (through the purse), and the letter is spent",
              blackmail.get_demand(conn, bm1)["status"] == "complied" and bal(P) == p0 - 70 and bal(F) == f0 + 70
              and pe.load_letter(conn, rl["id"])["state"] == "read" and F not in pe.souls_with_unanswered_mail(conn),
              f"{blackmail.get_demand(conn, bm1)['status']} {bal(P)} {bal(F)}")
        check("the secret is still known to him (paying erases nothing)", _knows(conn, F, d1))

        # ============================================================== B. refuse: exposed once the refusal arrives
        res2 = blackmail.open_demand(conn, F, P, d1, "coin", via="letter", now_min=t0 + 5000, amount=70, status="in_flight")
        check("a repeat demand by letter is allowed", res2.get("ok") and res2["demand"]["extort_n"] == 2, str(res2))
        bm2 = res2["demand"]["id"]
        lid2 = mint_to_desk(res2["demand"], t0 + 5000)
        post_api.read_letter(lid2)
        check("the second demand is on the docket", card_ids() == [f"blackmail:{bm2}"])
        r2 = matters.act(conn, P, f"blackmail:{bm2}", "refuse")
        d2 = blackmail.get_demand(conn, bm2)
        check("refusing from afar rides back; nothing is exposed yet",
              r2.get("ok") and d2["status"] == "reply_in_flight" and not _knows(conn, SP, d1), str(r2) + str(d2))
        n_ltr = len(pe.all_letters(conn))
        pe._made_known_to(conn, pe.load_letter(conn, d2["reply_letter_id"]), F, t0 + 9000)
        check("the refusal reaching him carries out the threat: the betrayed spouse is told (by word or letter)",
              blackmail.get_demand(conn, bm2)["status"] == "refused"
              and (_knows(conn, SP, d1) or any(l.get("blackmail_exposure") for l in pe.all_letters(conn))
                   or len(pe.all_letters(conn)) > n_ltr
                   or ph.rows(conn, "MATCH (e:EventNode) WHERE e.detail CONTAINS $d RETURN e.id LIMIT 1", {"d": d1})),
              str(blackmail.get_demand(conn, bm2)))

        # ============================================================== C. a purloined demand teaches the snooper
        d3 = deeds.record(conn, "intimacy", R, partner_ids=[X], facts=["married_other"], minute=t0 - 4500)
        deeds.learn(conn, F, d3, "told", t0 + 9100, queue=False)
        res3 = blackmail.open_demand(conn, F, R, d3, "coin", via="letter", now_min=t0 + 9200, amount=40, status="in_flight")
        check("a demand on the reeve stands", res3.get("ok"), str(res3))
        bm3 = res3["demand"]["id"]
        lid3 = blackmail.send_demand_letter(conn, res3["demand"], t0 + 9200)
        lt3 = pe.load_letter(conn, lid3)
        # it lies at a drop the reeve never reaches: another took it first -> purloined
        pe._place_item(conn, lid3, desk)
        pe.set_state(conn, lt3, "delivered_room", drop_room="loc_nowhere_probe", delivered_minute=t0 + 9200)
        pe._collect(conn, pe.load_letter(conn, lid3), t0 + 9300)
        check("a demand stolen off the furniture is purloined and the demand does not hang",
              pe.load_letter(conn, lid3)["state"] == "purloined" and blackmail.get_demand(conn, bm3)["status"] == "lapsed",
              f"{pe.load_letter(conn, lid3)['state']} {blackmail.get_demand(conn, bm3)['status']}")
        check("the lord knows nothing of the secret yet", not _knows(conn, P, d3))
        pe._give_item(conn, lid3, P)
        got3 = post_api.read_letter(lid3)
        e3 = blackmail.get_demand(conn, bm3).get("extorted_deed_id") or ""
        ex = [r[0] for r in ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'extorted' RETURN d.id")]
        check("the snooper who reads it learns the victim's SECRET", _knows(conn, P, d3))
        check("...and the extortion itself: the 'extorted' deed is recorded and known to him",
              bool(ex) and any(_knows(conn, P, x) for x in ex), str(ex))
        check("a snooper is shown no Comply card (the letter is not his)", not (got3.get("blackmail") or {}))

        # ============================================================== D. an NPC addressee answers by letter, once
        d4 = deeds.record(conn, "intimacy", R, partner_ids=[S], facts=["married_other"], minute=t0 - 4000)
        deeds.learn(conn, F, d4, "told", t0 + 9400, queue=False)
        res4 = blackmail.open_demand(conn, F, R, d4, "coin", via="letter", now_min=t0 + 9500, amount=40, status="in_flight")
        check("a demand on the reeve (second secret) stands", res4.get("ok"), str(res4))
        bm4 = res4["demand"]["id"]
        lid4 = blackmail.send_demand_letter(conn, res4["demand"], t0 + 9500)
        real_dec = blackmail.npc_decide_response
        blackmail.npc_decide_response = lambda c, r: "comply"
        r0, f4 = bal(R), bal(F)
        try:
            pe._made_known_to(conn, pe.load_letter(conn, lid4), R, t0 + 9600)
        finally:
            blackmail.npc_decide_response = real_dec
        d4r = blackmail.get_demand(conn, bm4)
        check("the NPC addressee answers on arrival: the reply rides, no coin yet, the letter is spent, no generic reply",
              d4r["status"] == "reply_in_flight" and d4r["reply_letter_id"] and bal(R) == r0 and bal(F) == f4
              and pe.load_letter(conn, lid4)["state"] in ("read", "replied") and R not in pe.souls_with_unanswered_mail(conn), str(d4r))
        pe._made_known_to(conn, pe.load_letter(conn, d4r["reply_letter_id"]), F, t0 + 12000)
        check("the reply reaching the NPC blackmailer lands the coin through the purse",
              blackmail.get_demand(conn, bm4)["status"] == "complied" and bal(R) == r0 - 40 and bal(F) == f4 + 40)

        # ============================================================== E. a returned letter lapses the demand
        d5 = deeds.record(conn, "intimacy", S, partner_ids=[X], facts=["married_other"], minute=t0 - 3000)
        deeds.learn(conn, F, d5, "told", t0 + 12100, queue=False)
        res5 = blackmail.open_demand(conn, F, S, d5, "coin", via="letter", now_min=t0 + 12200, amount=20, status="in_flight")
        check("a demand on the snooper stands", res5.get("ok"), str(res5))
        lid5 = blackmail.send_demand_letter(conn, res5["demand"], t0 + 12200)
        lt5 = pe.load_letter(conn, lid5)
        lt5["returned"] = True
        pe.save_letter(conn, lt5)
        out5 = pe._blackmail_letter_event(conn, pe.load_letter(conn, lid5), F, t0 + 12300)
        check("a returned (undeliverable) demand lapses",
              (out5 or {}).get("event") == "lapsed" and blackmail.get_demand(conn, res5["demand"]["id"])["status"] == "lapsed", str(out5))

        # ============================================================== F. a bound vote bends the division, and is spent
        tid_rows = ph.rows(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id ASC LIMIT 1")
        title = str(tid_rows[0][0]) if tid_rows else "title_probe"
        spec = {"kind": "dismiss_officer", "args": {"office": "steward", "cid": "ch_nobody_bml"}}
        mkey = matters.motion_key(spec["kind"], spec["args"])
        before = cdiv.supporter_cast(conn, P, title, spec, V, seated=[V])
        st = blackmail.load_state(conn)
        st["votes"][f"{V}|{title}|{mkey}"] = {"bm_id": "bm_probe", "by": F, "voter": V, "title_id": title, "motion_key": mkey,
                                              "motion_line": "to put him out", "side": "against", "deed_id": d1, "day": t0 // 1440}
        blackmail.save_state(conn, st)
        after = cdiv.supporter_cast(conn, P, title, spec, V, seated=[V])
        other = cdiv.supporter_cast(conn, P, title, {"kind": "dismiss_officer", "args": {"office": "marshal", "cid": "ch_nobody_bml"}},
                                    V, seated=[V])
        check("a bound vote bends the councillor's division on the matching motion only",
              after == "against" and before != "against" and other != "against", f"{before} {after} {other}")
        check("the bind stands until the motion settles (supporter_cast does not spend it)",
              blackmail.bound_vote_of(conn, V, title, spec) == "against")
        cdiv.settle_fiscal_ex(conn, P, title, spec, False, "decree", seated=[V])
        check("settling the motion spends the vote bind", blackmail.bound_vote_of(conn, V, title, spec) is None
              and not [k for k in blackmail.load_state(conn)["votes"] if k.startswith(f"{V}|{title}|")])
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
