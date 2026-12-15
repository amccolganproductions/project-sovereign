"""
carriers_probe.py - Epic C6: the ONE carrier pipeline (db/carriers.py). A report is
HELD by a bearer, rides the road, is DELIVERED through word, and only then is KNOWN.

  A. NPC PARITY + THE ROAD: arrive_day = sent_day + courier_days; nothing is
     known the day before; on the arrival day the NPC viewer's realm_knowledge
     (known, report, intent with provenance) and KNOWS_DEED are written; ten days
     stepped one at a time equal one jump of ten.
  B. AT HOME: the player's councillor HOLDS the report - not known, the tidings
     badge shows, word.pending_for_bearer offers it ('Hear his news') - and
     deliver_for_bearer + on_word_delivered makes it known (deeds 'told').
  C. AWAY: the player is off his seat on the arrival day - the councillor writes
     it as a LETTER (word far, the carrier-letter frame leading the facts); with
     NO model it waits (no letter, nothing known); a letter written and a
     SNOOPER reading it first learns the deeds, not the lord's realm_knowledge;
     the lord's own reading commits.
  D. A held report is FORWARDED as a letter the day the lord is found away.
  E. A DIRECT LETTER (kin writing the lord himself) is sealed into word at once.
  F. An informer's report forwarded by the spymaster is framed 'his spymaster'.

Fixtures are built here on a pristine world copy. Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe carriers_probe
"""
import datetime
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _knows(conn, cid, did):
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                        {"c": cid, "d": did}))


def _via(conn, cid, did):
    r = ph.rows(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via", {"c": cid, "d": did})
    return str(r[0][0]) if r else ""


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": loc})


def run():
    from db import (carriers, deeds, diplomacy, drama_engine, plots, post_engine as pe, realm_knowledge as rk,
                    word, war_engine as we)
    from db import placeholder_generator as pg

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="carriers_probe_")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "carriers_tmp"), src, "carriers")
        db, conn = ph.open_world(dst)
        ph.wire(conn)
        drama_engine.ensure_schema(conn)
        pe.ensure_schema(conn)
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        rk.ensure_schema(conn)
        we.configure(conn)
        P, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(P and seat))
        if not P:
            return
        conn.execute("MATCH (w:WarNode) DETACH DELETE w")
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()
        today = rk.today_ord(conn)
        forts = [str(r[0]) for r in ph.rows(
            conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
        far = [f for f in forts if f != seat]
        check("world: a second fort", bool(far))
        if not far:
            return
        A, B = seat, far[0]
        road = diplomacy.courier_days(conn, B, A)
        check("world: the road B->A takes at least a day", road >= 1, str(road))

        sv = rk.Survey(conn, P)
        mine = sorted(sv.held.get(P) or [])
        serves = set()
        for t in mine:
            serves.update(sv.chain_up(t))
        tops = [t for t in sorted(sv.tier_name) if sv.realm_top(t) == t and t not in mine and t not in serves
                and sv.holder.get(t) and sv.tier(t) == rk.UNKNOWN]
        check("world: three realms the lord knows nothing of", len(tops) >= 3, str(tops))
        if len(tops) < 3:
            return
        npc_top, sub1, sub2 = tops[0], tops[1], tops[2]
        npc = sv.holder[npc_top]

        yr = int((drama_engine.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
        adult = datetime.date(yr - 30, 3, 3)
        names = {"src": "Srcman", "cnl": "Counciller", "lead": "Leadera", "tgt": "Targeta", "snoop": "Snooper",
                 "kin": "Kinabroad", "spy": "Spymast"}
        ids = {k: f"ch_car_{k}" for k in names}
        pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult, "gender": "Male",
                                            "roles": ["Courtier"]} for k, n in names.items()])
        for k in ("src", "kin"):
            _place(conn, ids[k], B)
        for k in ("cnl", "snoop", "spy", "lead", "tgt"):
            _place(conn, ids[k], A)
        # the forwarder is SEATED as the lord's spymaster (a forwarding steward is framed otherwise)
        from db import officer_missions as _om
        _old_spy = _om.seat_holder(conn, P, "spymaster")
        if _old_spy and _old_spy != ids["spy"]:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": _old_spy})
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = ['Spymaster']",
                     {"c": ids["spy"], "p": P})
        for k in ids:
            for a, b in ((P, ids[k]), (ids[k], P)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": a, "b": b})
        t0 = drama_engine.now_abs(conn)
        for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing','ripe'] RETURN p.id"):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)

        def mkdeed(tag):
            ldr = f"ch_car_ldr_{tag}"       # a fresh leader each time: the plot id is made of its leader and target
            pg.insert_placeholder_chars(conn, [{"char_id": ldr, "name": f"probe leader {tag}", "dob": adult,
                                                "gender": "Male", "roles": ["Courtier"]}])
            _place(conn, ldr, A)
            pl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ldr, target_id=ids["tgt"],
                                   court_id=B, started_min=t0 + len(tag), ripe_min=t0 + 99999,
                                   detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
            return f"deed_plot_begun_{pl}"

        def payload(sub, mil, tag="x", level="sure", deeds_=()):
            return {"known": True, "figures": {"mil": mil, "gold": 50}, "deed_ids": list(deeds_),
                    "intent": {"level": level, "attacker_top": sub, "target_top": npc_top, "stage": "ready",
                               "cause": "claim", "signs": ["chest"]},
                    "facts": [f"{word.tok(ids['src'])} saw the host muster at the court ({tag})."]}

        # ================================================================ A. the road, NPC parity, catch-up
        d1 = mkdeed("a1")
        it1 = carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=ids["src"],
                                       viewer_cid=npc, recipient_cid=npc, from_fort=B, to_fort=A, sent_day=today,
                                       subject_top=sub1, payload=payload(sub1, 11, deeds_=[d1]))
        it2 = carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=ids["src"],
                                       viewer_cid=npc, recipient_cid=npc, from_fort=B, to_fort=A, sent_day=today,
                                       subject_top=sub2, payload=payload(sub2, 22))
        check("A.1 arrive_day is sent_day + courier_days", it1["arrive_day"] == today + road and it1["state"] == "riding",
              str((it1["arrive_day"], today, road)))
        arrive = it1["arrive_day"]
        carriers.daily_step(conn, arrive - 1)
        check("A.2 the day before it arrives NOTHING is known (no report, no intent, no deed)",
              rk.report_of(conn, npc, sub1, arrive) is None and rk.intent_of(conn, npc, sub1, arrive) is None
              and not _knows(conn, npc, d1) and carriers.get(conn, it1["id"])["state"] == "riding")
        # item 1 stepped one day at a time, item 2 jumped straight to the arrival day
        for d in range(arrive - 1, arrive + 1):
            carriers.daily_step(conn, d)
        r1 = rk.report_of(conn, npc, sub1, arrive)
        i1 = rk.intent_of(conn, npc, sub1, arrive)
        check("A.3 on the arrival day the NPC viewer has the report, the intent and the deed",
              r1 and r1["figures"].get("mil") == 11 and i1 and i1["level"] == "sure" and i1["target_top"] == npc_top
              and _via(conn, npc, d1) == "letter" and carriers.get(conn, it1["id"])["state"] == "committed",
              str((r1, i1, _via(conn, npc, d1))))
        pv = rk.prov_of(conn, npc, sub1, "r")
        check("A.4 provenance: who saw it, who brought it, how, seen and reached",
              pv.get("source_cid") == ids["src"] and pv.get("source_kind") == "envoy" and pv.get("carrier") == "letter"
              and pv.get("seen_day") == today and pv.get("reached_day") == arrive, str(pv))
        r2 = rk.report_of(conn, npc, sub2, arrive)
        pv2 = rk.prov_of(conn, npc, sub2, "r")
        check("A.5 catch-up: one jump to the arrival day equals the days played one by one (same reached day)",
              r2 and r2["figures"].get("mil") == 22 and pv2.get("reached_day") == pv.get("reached_day")
              and rk.intent_of(conn, npc, sub2, arrive)["reached_day"] == i1["reached_day"], str((r2, pv2)))
        again = carriers.daily_step(conn, arrive + 5)
        check("A.6 a committed item is not committed twice", again["committed"] == 0 and again["arrived"] == 0, str(again))

        # ================================================================ B. at home: held, asked, heard
        _place(conn, P, A)
        check("B.0 the lord's seat is where he stands", word.seat_of(conn, P) == A and word.lord_place(conn, P) == A)
        d2 = mkdeed("b1")
        itb = carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=ids["src"],
                                       viewer_cid=P, recipient_cid=ids["cnl"], from_fort=B, to_fort=A, sent_day=today,
                                       subject_top=sub1, payload=payload(sub1, 33, "home", deeds_=[d2]))
        carriers.daily_step(conn, itb["arrive_day"] - 1)
        check("B.1 riding: nothing held, nothing known", carriers.get(conn, itb["id"])["state"] == "riding"
              and not carriers.tidings_for(conn, P))
        carriers.daily_step(conn, itb["arrive_day"])
        cb = carriers.get(conn, itb["id"])
        check("B.2 arrived at home: the councillor HOLDS it for the lord to ask (state staged, a word event)",
              cb["state"] == "staged" and bool(cb["word_id"]), str(cb))
        check("B.3 the lord knows NOTHING yet (no report, no intent, no deed on him)",
              rk.report_of(conn, P, sub1, itb["arrive_day"]) is None and rk.intent_of(conn, P, sub1, itb["arrive_day"]) is None
              and not _knows(conn, P, d2))
        badge = carriers.tidings_for(conn, P)
        check("B.4 the tidings badge shows the councillor holds one", badge.get(ids["cnl"], {}).get("count") == 1, str(badge))
        check("B.5 'Hear his news' would offer it (word.pending_for_bearer)",
              bool(word.pending_for_bearer(conn, P, ids["cnl"])))
        res = word.deliver_for_bearer(conn, P, ids["cnl"], now_min=word._now(conn) + 5)
        check("B.6 asked, the councillor hands over the facts", res.get("ok") and res.get("facts"), str(res))
        out = carriers.on_word_delivered(conn, res.get("ev_ids"), now_min=word._now(conn))
        check("B.7 once told, the lord KNOWS it: the report, the intent, the deed ('told') and the provenance",
              rk.report_of(conn, P, sub1, itb["arrive_day"] + 1)["figures"].get("mil") == 33
              and rk.intent_of(conn, P, sub1, itb["arrive_day"] + 1)["level"] == "sure"
              and _via(conn, P, d2) == "told" and carriers.get(conn, itb["id"])["state"] == "committed"
              and rk.prov_of(conn, P, sub1, "r").get("who_reached") == ids["cnl"], str(out))
        check("B.8 the badge is gone", not carriers.tidings_for(conn, P))

        # ================================================================ C. away: a letter, no model -> it waits
        _place(conn, P, B)
        away_seat_same = word.seat_of(conn, P) == A
        check("C.0 the lord is away from his seat (bed unchanged)", away_seat_same and word.lord_place(conn, P) == B,
              str((word.seat_of(conn, P), word.lord_place(conn, P))))
        d3 = mkdeed("c1")
        itc = carriers.dispatch_report(conn, kind="spy_report", source_kind="agent", source_cid=ids["src"],
                                       viewer_cid=P, recipient_cid=ids["spy"], from_fort=B, to_fort=A, sent_day=today + 20,
                                       subject_top=sub2, payload=payload(sub2, 44, "away", "signs", deeds_=[d3]))
        carriers.daily_step(conn, itc["arrive_day"])
        cc = carriers.get(conn, itc["id"])
        wd = word._load(conn, cc["word_id"]) if cc["word_id"] else None
        w = (wd or {}).get("word") or {}
        check("C.1 away on the arrival day: it goes as a LETTER by the spymaster who holds it (word far, sender him)",
              cc["state"] == "letter" and w.get("scope") == word.FAR and w.get("sender") == ids["spy"], str((cc, w)))
        check("C.2 the carrier frame is its own field: 'his man in that place' becomes 'his spymaster' for the forwarder",
              "his spymaster" in (w.get("frame") or "") and w.get("facts") and "{{cid:" in w["facts"][0] and "his spymaster" not in w["facts"][0], str(w))
        now_min = word._now(conn)
        word._far_scan(conn, P, now_min + 10 * 1440)
        lets = [lt for lt in pe.all_letters(conn) if cc["word_id"] in (lt.get("word_events") or [])]
        check("C.3 with NO model the letter WAITS: no letter, nothing known, no canned body",
              not lets and rk.report_of(conn, P, sub2, itc["arrive_day"]) is None
              and rk.intent_of(conn, P, sub2, itc["arrive_day"]) is None and not _knows(conn, P, d3))
        lid = word._post_letter(conn, ids["spy"], P, {"greeting": "My lord", "body": "I write of what I learned.",
                                                      "closing": "Your man"}, [cc["word_id"]], now_min)
        letter = pe.load_letter(conn, lid) if lid else None
        check("C.4 the model's letter is sealed for the post (the probe stands in for the drafter)", bool(letter))
        sn = carriers.on_letter_read(conn, letter, ids["snoop"], now_min=now_min + 1440)
        check("C.5 a SNOOPER who reads it first learns the deed - and the lord's realm_knowledge is untouched",
              _knows(conn, ids["snoop"], d3) and not _knows(conn, P, d3)
              and rk.report_of(conn, P, sub2, itc["arrive_day"] + 3) is None and sn and not sn[0]["committed"], str(sn))
        rd = carriers.on_letter_read(conn, letter, P, now_min=(itc["arrive_day"] + 3) * 1440)
        check("C.6 the lord's own reading commits: report, intent at its level (signs: no aim), deed ('letter')",
              rd and rd[0]["committed"] and rk.report_of(conn, P, sub2, itc["arrive_day"] + 3)["figures"].get("mil") == 44
              and rk.intent_of(conn, P, sub2, itc["arrive_day"] + 3)["level"] == "signs"
              and rk.intent_of(conn, P, sub2, itc["arrive_day"] + 3)["target_top"] == ""
              and _via(conn, P, d3) == "letter", str(rd))
        again = carriers.on_letter_read(conn, letter, P, now_min=(itc["arrive_day"] + 4) * 1440)
        check("C.7 reading it again commits nothing twice", again and again[0]["already"] and not again[0]["committed"], str(again))

        # ================================================================ D. held at home, then he rides out: forwarded
        _place(conn, P, A)
        itd = carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=ids["src"],
                                       viewer_cid=P, recipient_cid=ids["cnl"], from_fort=B, to_fort=A, sent_day=today + 40,
                                       subject_top=sub1, payload=payload(sub1, 55, "fwd"))
        carriers.daily_step(conn, itd["arrive_day"])
        held = carriers.get(conn, itd["id"])["state"] == "staged"
        _place(conn, P, B)
        s = carriers.daily_step(conn, itd["arrive_day"] + 1)
        cd = carriers.get(conn, itd["id"])
        wd2 = ((word._load(conn, cd["word_id"]) or {}).get("word")) or {}
        check("D.1 held while he was home; once he is found away it is forwarded by letter from its keeper",
              held and s["forwarded"] == 1 and cd["state"] == "letter" and wd2.get("scope") == word.FAR
              and wd2.get("sender") == ids["cnl"] and "his envoy at that court" in (wd2.get("frame") or ""), str((held, s, wd2)))

        # ================================================================ E. a direct letter from kin
        itk = carriers.dispatch_report(conn, kind="kin_report", source_kind="kin_abroad", source_cid=ids["kin"],
                                       viewer_cid=P, recipient_cid=P, from_fort=B, to_fort=A, sent_day=today + 60,
                                       subject_top=sub2, payload={"known": True, "facts": [
                                           f"{word.tok(ids['kin'])} writes that the house is quiet."]})
        ck = carriers.get(conn, itk["id"])
        wk = ((word._load(conn, ck["word_id"]) or {}).get("word")) or {} if ck["word_id"] else {}
        check("E.1 kin writing the lord himself is sealed into word at once (far, sender the kinsman), and unknown till read",
              ck["state"] == "letter" and wk.get("scope") == word.FAR and wk.get("sender") == ids["kin"]
              and "of his own blood" in (wk.get("frame") or "")
              and carriers.get(conn, itk["id"])["state"] != "committed", str((ck, wk)))

        # ================================================================ G. forwarding when the lord leaves (finding 3)
        # a report whose recipient IS the lord, held at home by its source (the kinsman at his seat); the lord
        # then rides out a month later. The forward must be a letter by the HOLDER (never the lord himself),
        # dated now (not lapsed as a month-old dispatch), and the badge must name the real holder.
        _place(conn, P, A)
        _place(conn, ids["snoop"], A)
        itg = carriers.dispatch_report(conn, kind="kin_report", source_kind="kin_abroad", source_cid=ids["snoop"],
                                       viewer_cid=P, recipient_cid=P, from_fort=A, to_fort=A, sent_day=today + 100,
                                       subject_top=sub1, payload={"known": True, "facts": [
                                           f"{word.tok(ids['snoop'])} has news of the house."]})
        cg = carriers.get(conn, itg["id"])
        check("G.1 a report for the lord, its source at his seat: HELD by the source (staged), the badge names him",
              cg["state"] == "staged" and cg.get("holder") == ids["snoop"]
              and carriers.tidings_for(conn, P).get(ids["snoop"], {}).get("count") == 1
              and carriers.held_by(conn, ids["snoop"], P), str((cg, carriers.tidings_for(conn, P))))
        _place(conn, P, B)
        late = itg["arrive_day"] + 40            # held more than the 30-day lookback before he rode out
        sg = carriers.daily_step(conn, late)
        cg = carriers.get(conn, itg["id"])
        wg = ((word._load(conn, cg["word_id"]) or {}).get("word")) or {}
        detg = word._load(conn, cg["word_id"]) or {}
        check("G.2 away: forwarded as a LETTER by the holder - never by the lord himself (sender != P)",
              sg["forwarded"] == 1 and cg["state"] == "letter" and wg.get("scope") == word.FAR
              and wg.get("sender") == ids["snoop"] and wg.get("sender") != P, str((sg, cg["state"], wg)))
        check("G.3 the forward is dated NOW, so word does not lapse it as a month-old dispatch",
              int(detg.get("news_at") or 0) == late * 1440 + carriers.WRITE_HOUR_MIN, str(detg.get("news_at")))
        word._far_scan(conn, P, late * 1440 + carriers.WRITE_HOUR_MIN + 60)
        check("G.4 and word's far scan leaves it pending (not lapsed)",
              ((word._load(conn, cg["word_id"]) or {}).get("word") or {}).get("state") == "pending")
        # a prisoner holder never sends the forward: the lord's own tie is sought (sender None -> far_sender)
        _place(conn, P, A)
        _place(conn, ids["kin"], A)
        ith = carriers.dispatch_report(conn, kind="kin_report", source_kind="kin_abroad", source_cid=ids["kin"],
                                       viewer_cid=P, recipient_cid=P, from_fort=A, to_fort=A, sent_day=today + 200,
                                       subject_top=sub2, payload={"known": True, "facts": [
                                           f"{word.tok(ids['kin'])} writes of the house."]})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: 0, ransom: 0}]->(t)",
                     {"c": ids["kin"], "t": sub1})
        _place(conn, P, B)
        carriers.daily_step(conn, ith["arrive_day"] + 1)
        wh = ((word._load(conn, carriers.get(conn, ith["id"])["word_id"]) or {}).get("word")) or {}
        check("G.5 a holder who is now a PRISONER does not write the forward", wh.get("sender") != ids["kin"]
              and wh.get("sender") != P, str(wh))

        # ================================================================ H. catch-up: tick order (finding 7)
        import re as _re
        _src = open(os.path.join(_BACKEND, "tick_engine.py"), encoding="utf-8").read()
        _i_fin = _src.find("finance_engine.daily_pass(_conn, day_ord, events)")
        _i_late = _src.find("_carriers_late.daily_step(_conn, day_ord)")
        _i_kin = _src.find("kin_abroad.daily_step(_conn, day_ord)")
        _i_dip = _src.find("diplomacy.daily_step(_conn, day_ord, events)")
        check("H.1 carriers run again AFTER kin abroad and the finance pass (spy staff) replay the missed days",
              0 < _i_dip < _i_kin < _i_fin < _i_late, str((_i_dip, _i_kin, _i_fin, _i_late)))
        # a report dispatched while days are replayed (sent_day well before the final day) lands on its OWN
        # arrive_day in one late step, as it would stepped day by day
        itj = carriers.dispatch_report(conn, kind="envoy_report", source_kind="envoy", source_cid=ids["src"],
                                       viewer_cid=npc, recipient_cid=npc, from_fort=B, to_fort=A, sent_day=today + 300,
                                       subject_top=sub1, payload=payload(sub1, 66, "jump"))
        carriers.daily_step(conn, itj["arrive_day"] + 6)
        pvj = rk.prov_of(conn, npc, sub1, "r")
        check("H.2 a late single step lands the report on its arrive_day, not on the stepping day",
              pvj.get("reached_day") == itj["arrive_day"], str((pvj, itj["arrive_day"])))

        # ================================================================ F. bad calls
        bad = carriers.dispatch_report(conn, kind="nonsense", source_kind="agent", source_cid=ids["src"], viewer_cid=P,
                                       recipient_cid=P, from_fort=B, to_fort=A, sent_day=today, payload={})
        check("F.1 an unknown kind is refused, nothing stored", bad.get("ok") is False)
        check("F.2 a dead or unknown viewer's item is voided, not invented",
              carriers.dispatch_report(conn, kind="spy_report", source_kind="agent", source_cid=ids["src"],
                                       viewer_cid="ch_nobody", recipient_cid="ch_nobody", from_fort=B, to_fort=A,
                                       sent_day=today, subject_top=sub1,
                                       payload={"known": True})["state"] == "riding"
              and carriers.daily_step(conn, today + 90)["void"] >= 1)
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


if __name__ == "__main__":
    run()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
