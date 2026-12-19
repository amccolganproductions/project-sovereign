"""
Headless word-of-mouth probe (2026-09-23) — the ONE door news comes through.

THE RULE: the lord never "just knows" what happens out of his sight. News
reaches him by a servant's mouth, by a letter the post carries, or not at all,
and never in canned words. db/word.py is the door; this probe drives it
offline, on a COPY of the world, with the clock frozen where it says so:

  1. HOUSEHOLD  a servant under the lord's roof falls ill: no toast in the
                feed; the sickbed's own node carries the word (household,
                pending); a servant of the house (page first) sets out to
                find him on PULSES ALONE (the clock never moves), with the
                facts as `why` and no opening of his own; the walk-up is
                staged with the word flag; when the line is spoken the lord
                has seen the event and his journal holds the fact.
  2. FAR, NO TIE a far noble with no tie to the lord falls ill: no word goes,
                and the node remembers it (untold) so no pass asks again.
  3. FAR, TIE   a far noble who has met him and likes him falls ill: the
                word waits a day for the sender to sit down; under NO_LLM no
                letter is written (never a canned body); with a (stubbed)
                voice the letter is minted at the ORIGIN, from the tied
                sender, carrying the event; reading it pins the event.
  4. AWAY       household word waits while the lord is away from his seat,
                and past three days his steward writes instead.
  5. DEATH      a death under his roof is word, not a banner; a death in
                the lord's own room is SEEN (eyewitness pin, no messenger).
  6. LEGACY     the old news passes return no lines.

    backend\\.venv\\Scripts\\python.exe backend\\db\\word_probe.py
"""
import os
import sys
import tempfile
import time

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _detail(conn, ev_id):
    import json
    r = ph.rows(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                {"id": ev_id})
    if not r:
        return None
    try:
        return json.loads(r[0][0] or "{}")
    except (TypeError, ValueError):
        return {}


def _pinned(conn, pid, ev_id):
    from db import drama_engine as de
    if de.event_seen(conn, pid, ev_id):
        return True
    if (ev_id or "").startswith("ev_death_"):
        from db import deeds
        return bool(deeds.via_of(conn, pid, deeds.death_id(ev_id[len("ev_death_"):])))
    return False


def _journal(conn, pid):
    return [str(r[0]) for r in ph.rows(
        conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.memory_type = 'journal' RETURN m.subjective_summary",
        {"id": pid}) if r[0]]


def _age(dob, today):
    return today.year - dob.year - ((today.month, today.day)
                                    < (dob.month, dob.day))


def run():
    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="word_probe_")
    print(f"source world: {src}")
    db = conn = None
    from db import opening_pace as _op0
    _gate0 = _op0.gate                  # restored in the finally: a probe never leaves the gate patched
    try:
        dst = ph.fresh_world(os.path.join(base, "word_probe_tmp"), src, "word")
        db, conn = ph.open_world(dst)
        locations = ph.wire(conn)
        from db import drama_engine as de
        from db import idle_engine as ie
        from db import errand_engine as ee
        from db import lifecycle_engine as le
        from db import post_engine as pe
        from db import word
        from db.household_generator import ensure_page
        ee.configure(conn)
        le.configure(conn) if hasattr(le, "configure") else None
        de.ensure_schema(conn)
        pe.ensure_schema(conn)

        pid, seat = ph.world_ids(conn)
        check("world: the lord has a seat", bool(seat))
        if not seat:
            return
        chain = ph.fort_room_chain(conn, seat, want=4)
        check("world: a chain of four rooms at the seat", bool(chain))
        if not chain:
            return
        R0 = chain[0]
        pg = ensure_page(conn, seat, pid)
        roster = de._load_roster(conn, seat)
        rmap = {m["cid"]: m for m in roster}
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day = today.toordinal()
        ph.set_clock(conn, 10 * 60)

        # A servant of the house to fall ill: named, adult, not the page.
        sick = next((m for m in sorted(roster, key=lambda m: m["cid"])
                     if m["cid"] not in (pid, pg) and m.get("role_key")
                     and not m.get("is_placeholder")
                     and (m.get("age") or 0) >= 16), None)
        if sick is None:
            sick = next((m for m in sorted(roster, key=lambda m: m["cid"])
                         if m["cid"] not in (pid, pg)
                         and (m.get("age") or 0) >= 16), None)
        check("world: a soul of the household to fall ill", sick is not None)
        if sick is None:
            return
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = "
                     "false", {"id": sick["cid"]})

        # --- 1. HOUSEHOLD -------------------------------------------------
        ie._notes.clear()
        ie._live_approaches.clear()
        ee._errands.clear()
        locations.clear()
        locations[pid] = R0
        locations[pg] = chain[2]           # two rooms off: a real walk
        ie._note_sighting(pg, pid, R0, de.now_abs(conn))
        events = []
        le.take_ill(conn, sick["cid"], day, "probe", events)
        check("household: no toast rides the feed",
              not any("ill" in e and "fever takes you" not in e.lower()
                      for e in events), str(events))
        ev_sick = f"evs_{sick['cid']}_{day}"
        det = _detail(conn, ev_sick) or {}
        w = det.get("word") or {}
        check("household: the sickbed's own node carries the word",
              w.get("scope") == "household" and w.get("state") == "pending",
              str(w))
        check("household: the fact is data with a name slot, not a line",
              any("{{cid:" in f for f in w.get("facts") or []))

        clock0 = de.now_abs(conn)
        pulse_events = []
        word.deliver_pass(conn, events=pulse_events, locations=locations,
                          clock=False)
        carrying = word.carrying_state()
        bearer = next(iter(carrying), None)
        check("household: a servant of the house sets out with it",
              bool(bearer) and ev_sick in carrying.get(bearer, []),
              str(carrying))
        check("household: the page is the first asked", bearer == pg,
              f"bearer={bearer} page={pg}")
        s = (ie._notes.get(bearer) or {}).get("search") or {}
        true_name = rmap[sick["cid"]]["name"]
        check("household: he carries the FACT as why, no opening of his own",
              s.get("is_player") is True and not s.get("opening")
              and true_name in (s.get("why") or ""), str(s.get("why")))
        check("household: the record reads carrying",
              ((_detail(conn, ev_sick) or {}).get("word") or {}).get("state")
              == "carrying")
        check("household: no toast on the pass either",
              not any("ill" in e for e in pulse_events), str(pulse_events))

        # Pulses alone: the tick metronome, never the clock.
        staged = False
        for _i in range(20):
            ie._pulse_tick["n"] += 1
            ie._advance_searches(conn, seat, locations, roster, pid,
                                 pulse_events, clock0)
            if any(r.get("cid") == bearer
                   for r in ie._live_approaches.values()):
                staged = True
                break
        check("household: the walk-up is staged on pulses alone", staged)
        check("household: not one game minute passed",
              de.now_abs(conn) == clock0)
        beat = ph.rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = $c AND "
                             "e.template_key = 'approach_beat' AND "
                             "e.detail CONTAINS $n RETURN e.detail "
                             "ORDER BY e.abs_minute DESC, e.id DESC",
                       {"c": bearer, "n": ev_sick})
        import json
        bdet = json.loads(beat[0][0] or "{}") if beat else {}
        check("household: the beat carries the word flag",
              ev_sick in ((bdet.get("flags") or {}).get("word") or []),
              str(bdet.get("flags")))
        check("household: the beat holds no canned opening",
              "opening" not in bdet)
        check("household: nothing is known before it is spoken",
              not _pinned(conn, pid, ev_sick))
        told = word.on_opening_delivered(conn, bearer,
                                         "(the bearer's own words)")
        check("household: the spoken line delivers the word", told is True)
        check("household: the lord has seen the event",
              _pinned(conn, pid, ev_sick))
        jl = [j for j in _journal(conn, pid) if "brought me word" in j]
        check("household: his journal holds the fact",
              any("gravely ill" in j for j in jl), str(jl[-2:]))
        check("household: the record reads delivered",
              ((_detail(conn, ev_sick) or {}).get("word") or {}).get("state")
              == "delivered")
        bmem = [str(r[0]) for r in ph.rows(
            conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode)"
                  " RETURN m.subjective_summary", {"id": bearer})]
        # 79addba6 (no canned first-person memories): the bearer keeps the
        # telling as a third-person FACT (idle_engine._write_event_memory,
        # "<her name> brought the lord word: <what>"), never "I brought my
        # lord word" in her voice. Same row, same fact.
        check("household: the bearer remembers telling him",
              any("brought the lord word" in m and "gravely ill" in m
                  for m in bmem), str(bmem[-3:]))
        check("household: a second opening delivers nothing twice",
              word.on_opening_delivered(conn, bearer, "again") is False)

        # --- 2 & 3. FAR ---------------------------------------------------
        nobles = ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_noble,"
                               " false) AND coalesce(c.is_dead, false) = false "
                               "AND c.dob IS NOT NULL AND NOT 'Player' IN c.roles"
                               " RETURN c.id, c.dob ORDER BY c.id")
        far = []
        for cid, dob in nobles:
            if _age(dob, today) < 18:
                continue
            place = pe.place_of_char(conn, cid)
            if not place or place == seat:
                continue
            far.append((cid, place))
        untied = next(((c, p) for c, p in far
                       if word.far_sender(conn, pid, [c], p) is None), None)
        check("world: a far noble with no tie to the lord", untied is not None)
        tied = next(((c, p) for c, p in far
                     if untied is None or c != untied[0]), None)
        if untied:
            n0 = len(word.debug_state(conn)["items"])
            ev0 = []
            le.take_ill(conn, untied[0], day, "probe", ev0)
            items = [i for i in word.debug_state(conn)["items"]
                     if untied[0] in (i.get("subjects") or [])]
            check("far/no tie: no toast", not any("ill" in e for e in ev0))
            check("far/no tie: no word travels",
                  not any(i["state"] in ("pending", "carrying", "lettered")
                          for i in items), str(items))
        if tied:
            t_cid, t_place = tied
            for table in ("OPINION_OF",):
                conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                             f"(b:Character {{id: $b}}) DELETE r",
                             {"a": t_cid, "b": pid})
                conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character "
                             f"{{id: $b}}) CREATE (a)-[:{table} {{score: 50}}]"
                             f"->(b)", {"a": t_cid, "b": pid})
            if not ph.rows(conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-"
                                 "(b:Character {id: $b}) RETURN b.id",
                           {"a": t_cid, "b": pid}):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character "
                             "{id: $b}) CREATE (a)-[:HAS_MET]->(b)",
                             {"a": t_cid, "b": pid})
            want_sender = word.far_sender(conn, pid, [t_cid], t_place)
            check("far/tie: the tie finds a writer in the house",
                  bool(want_sender))
            ev1 = []
            le.take_ill(conn, t_cid, day, "probe", ev1)
            items = [i for i in word.debug_state(conn)["items"]
                     if t_cid in (i.get("subjects") or [])
                     and i.get("kind") == "illness"]
            it = items[0] if items else {}
            check("far/tie: no toast", not any("ill" in e for e in ev1))
            check("far/tie: the word waits for a letter from the house",
                  it.get("scope") == "far" and it.get("state") == "pending"
                  and it.get("sender") == want_sender, str(it))
            f_ev = it.get("ev_id")
            letters0 = {l["id"] for l in pe.all_letters(conn)}
            # A day on: the sender sits down to write.
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": today.fromordinal(day + 2)})
            now2 = de.now_abs(conn)
            word._far_last["min"] = -10 ** 9
            word._far_pass(conn, pid, now2)
            time.sleep(0.2)
            word._far_last["min"] = -10 ** 9
            word._far_pass(conn, pid, now2)
            new = [l for l in pe.all_letters(conn) if l["id"] not in letters0]
            check("far/tie: under NO_LLM no letter is written (no canned "
                  "body)", not new, str(new))
            # A (stubbed) voice: the drafter writes; the letter is minted.
            orig_voice, orig_draft = word._voice, word._draft_letter
            seen = {}

            def _stub_draft(client, payload):
                seen["payload"] = payload
                return "A stub letter body for the probe."
            word._voice = lambda: object()
            word._draft_letter = _stub_draft
            try:
                word._far_last["min"] = -10 ** 9
                word._far_pass(conn, pid, now2)
                for _i in range(50):
                    if word._drafts:
                        break
                    time.sleep(0.1)
                word._far_last["min"] = -10 ** 9
                word._far_pass(conn, pid, now2)
            finally:
                word._voice, word._draft_letter = orig_voice, orig_draft
            new = [l for l in pe.all_letters(conn) if l["id"] not in letters0]
            lt = new[0] if new else {}
            check("far/tie: the drafter was handed the facts in the sender's "
                  "names", bool(seen.get("payload"))
                  and any(rmap.get(t_cid, {}).get("name", "@@") in f
                          or "gravely ill" in f
                          for f in seen["payload"].get("facts") or []),
                  str(seen.get("payload")))
            check("far/tie: one news letter is minted",
                  len(new) == 1 and lt.get("intent") == "news", str(new))
            check("far/tie: from the house's writer to the lord",
                  lt.get("sender_cid") == want_sender
                  and lt.get("recipient_cid") == pid)
            check("far/tie: minted at the writer's hall (the post carries it)",
                  lt.get("from_place") == pe.place_of_char(conn, want_sender)
                  and lt.get("from_place") != seat
                  and lt.get("state") == "queued")
            check("far/tie: the letter carries its event",
                  f_ev in (lt.get("word_events") or []))
            check("far/tie: the record reads lettered",
                  ((_detail(conn, f_ev) or {}).get("word") or {}).get("state")
                  == "lettered")
            check("far/tie: not known before it is read",
                  not _pinned(conn, pid, f_ev))
            if lt:
                word.on_letter_read(conn, lt, pid, now2)
                check("far/tie: reading the letter pins the event",
                      _pinned(conn, pid, f_ev))

        # --- 4. AWAY --------------------------------------------------------
        conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                     {"d": today})
        ph.set_clock(conn, 10 * 60)
        ie._notes.clear()
        ie._live_approaches.clear()
        word._carrying.clear()
        locations.clear()
        far_place = tied[1] if tied else None
        far_room = None
        if far_place:
            fr = ph.rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->"
                               "(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
                               " WHERE r.type = 'Room' RETURN r.id ORDER BY "
                               "r.id LIMIT 1", {"p": far_place})
            far_room = fr[0][0] if fr else None
        if far_room:
            locations[pid] = far_room
            away_ev = word.send_word(
                conn, facts=["A probe matter at the seat."], subjects=[],
                origin_id=seat, scope=word.HOUSEHOLD, kind="probe_away")
            word.deliver_pass(conn, events=[], locations=locations)
            check("away: household word waits while he is away",
                  not word.carrying_state()
                  and ((_detail(conn, away_ev) or {}).get("word") or {})
                  .get("state") == "pending")
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": today.fromordinal(day + 4)})
            word.deliver_pass(conn, events=[], locations=locations)
            aw = (_detail(conn, away_ev) or {}).get("word") or {}
            stw = word.steward_of(conn, seat)
            from db import deeds, dungeon, officer_missions as om
            _free = lambda c: bool(c) and c != pid and not dungeon.edge_of(conn, c)  # noqa: E731
            offs = [c for r in ("chancellor", "marshal", "spymaster", "steward")
                    if _free(c := om.seat_holder(conn, pid, r))]
            exp_aw = stw if _free(stw) else (offs[0] if offs else None)
            check("away: past three days his steward writes instead",
                  (aw.get("scope") == "far" and aw.get("sender") == exp_aw
                   and aw.get("by_letter")) if exp_aw else aw.get("state") == "lapsed", str(aw))
            t_old = de.now_abs(conn) - word.AWAY_LETTER_MIN - 60
            _mk = lambda did, act, ps=(): deeds.record(conn, "theft", act, partner_ids=ps, fort_id=seat, minute=t_old, deed_id=did, crime_key="", teach_doers=False)  # noqa: E731
            ids = [m["cid"] for m in sorted(roster, key=lambda m: m["cid"]) if _free(m["cid"])]
            spy = next((c for c in [om.seat_holder(conn, pid, "spymaster")] + ids if _free(c) and c != stw), "")
            li_act = stw if (stw and stw != spy) else next((c for c in ids if c != spy), "")
            li_ev = (word.send_word(conn, facts=["Your spymaster looked into it."], subjects=[], origin_id=seat, scope=word.HOUSEHOLD, kind="look_into", bearer=spy, deed_id=_mk("wp_g_li", li_act), at_minute=t_old) if spy and li_act else None)
            ev_stw = (word.send_word(conn, facts=["A deed by the steward."], subjects=[exp_aw], origin_id=seat, scope=word.HOUSEHOLD, kind="deed_report", deed_id=_mk("wp_g_stw", exp_aw), at_minute=t_old) if exp_aw else None)
            word.deliver_pass(conn, events=[], locations=locations)
            if li_ev:
                lw = (_detail(conn, li_ev) or {}).get("word") or {}
                check("away/look_into: spymaster writes his own report, not his own deed",
                      lw.get("scope") == "far" and lw.get("sender") == spy and lw.get("by_letter")
                      and word._away_writer(conn, {"kind": "look_into", "bearer": spy, "deed_id": _mk("wp_g_spy", spy)}, seat) is None, str(lw))
            if ev_stw:
                sw = (_detail(conn, ev_stw) or {}).get("word") or {}
                nxt = next((c for c in offs if c != exp_aw), None)
                d_all = _mk("wp_g_all", exp_aw, [c for c in dict.fromkeys(offs) if c != exp_aw])
                check("away/party: next non-party officer writes; lapses when none left",
                      ((sw.get("scope") == "far" and sw.get("sender") == nxt and sw.get("sender") != exp_aw and sw.get("by_letter")) if nxt else sw.get("state") == "lapsed")
                      and word._away_writer(conn, {"kind": "deed_report", "deed_id": d_all}, seat) is None, f"sw={sw} nxt={nxt}")
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": today})

        # --- 5. DEATH -------------------------------------------------------
        from db import death_engine
        ie._notes.clear()
        ie._live_approaches.clear()
        word._carrying.clear()
        locations.clear()
        locations[pid] = R0
        roster = de._load_roster(conn, seat)
        victims = [m for m in sorted(roster, key=lambda m: m["cid"])
                   if m["cid"] not in (pid, pg, sick["cid"])
                   and not m.get("is_placeholder")
                   and (m.get("age") or 0) >= 16]
        if len(victims) >= 2:
            v1, v2 = victims[0], victims[1]
            locations[v1["cid"]] = chain[3]
            # The lord must NOT stand in the room the death happens in (the
            # dead's bed) — that is the "seen" case, tested next.
            v1_bed = ph.rows(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]"
                                   "->(r:LocationNode) RETURN r.id",
                             {"id": v1["cid"]})
            v1_bed = v1_bed[0][0] if v1_bed else None
            locations[pid] = next(r for r in chain if r != v1_bed)
            ev_d = []
            r1 = death_engine.kill(conn, v1["cid"], "illness",
                                   at_minute=de.now_abs(conn),
                                   locations=locations, events_out=ev_d)
            check("death: no banner in the feed",
                  not any("is dead" in e or "succeeds" in e for e in ev_d),
                  str(ev_d))
            dw = ((_detail(conn, (r1 or {}).get("event_id") or "") or {})
                  .get("word") or {})
            check("death: under his roof, the death is household word",
                  dw.get("scope") == "household"
                  and dw.get("state") == "pending", f"{dw} r1={r1}")
            # A death in the lord's own room is SEEN, not told.
            conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                         "(:LocationNode) DELETE r", {"id": v2["cid"]})
            conn.execute("MATCH (c:Character {id: $id}), (r:LocationNode "
                         "{id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                         {"id": v2["cid"], "r": R0})
            locations[v2["cid"]] = R0
            locations[pid] = R0
            r2 = death_engine.kill(conn, v2["cid"], "illness",
                                   at_minute=de.now_abs(conn),
                                   locations=locations, events_out=[])
            e2 = (r2 or {}).get("event_id") or ""
            d2 = (_detail(conn, e2) or {})
            check("death: in his own room it is seen — pinned, no messenger",
                  _pinned(conn, pid, e2)
                  and not isinstance(d2.get("word"), dict),
                  str(d2.get("word")))

        # --- 5b. A STUCK SECRET WORD DOES NOT BLOCK THE QUEUE (C3 review) ----
        # A plot report's named bearer who has left the keep (alive, not in
        # the roster) used to hold the whole household queue behind him.
        word._carrying.clear()
        word._hold.update({"min": -10 ** 9, "tick": -10 ** 9})
        locations.clear()
        locations[pid] = R0
        locations[pg] = chain[2]
        ie._notes.clear()
        ie._live_approaches.clear()
        # CONTRACT CHANGE (opening pace, user 11-24, db/opening_pace.py; deliberate): on the world's
        # first days a plain household word waits for its paced visit (opening_pace_probe tests
        # that). This section is about the queue, not the pace: the gate stands open here.
        from db import opening_pace as _op
        _op.gate = lambda *a, **k: True
        now_q = de.now_abs(conn)
        in_keep = {m["cid"] for m in de._load_roster(conn, seat)}
        away_row = ph.rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                                 "NOT coalesce(c.is_dead, false) "
                                 "RETURN c.id ORDER BY c.id", {"p": pid})
        away_c = next((r[0] for r in away_row if r[0] not in in_keep), None)
        check("stuck: a living soul outside the keep to stand as the bearer",
              away_c is not None)
        if away_c:
            ev_strict = word.send_word(
                conn, facts=["A thing was found out in the keep."],
                subjects=[], origin_id=seat, scope=word.HOUSEHOLD,
                kind="spymaster_find", bearer=away_c, urgent=True,
                at_minute=now_q - 400)
            ev_plain = word.send_word(
                conn, facts=["The cellar door was found unbarred."],
                subjects=[], origin_id=seat, scope=word.HOUSEHOLD,
                # was kind="look_into": WP-G made look_into a strict (named-bearer) kind on purpose
                # (the spymaster's own report), so the PLAIN word of this check needs a plain kind
                kind="probe_plain", bearer="", at_minute=now_q - 300)
            word.deliver_pass(conn, events=[], locations=locations,
                              clock=False)
            ws = ((_detail(conn, ev_strict) or {}).get("word") or {})
            wp = ((_detail(conn, ev_plain) or {}).get("word") or {})
            check("stuck: the absent bearer's word goes far as a letter HE "
                  "writes", ws.get("scope") == "far"
                  and ws.get("sender") == away_c, str(ws))
            check("stuck: the next word in the queue is carried at once",
                  wp.get("state") == "carrying", str(wp))
            word._carrying.clear()
            ie._notes.clear()
            ie._live_approaches.clear()

        # --- 5b. PER-ITEM PARTIES (WP-WORD 11-29) ---------------------------
        # A party to ONE deed no longer bars a bearer from the rest of the batch: the bearer is
        # found for the first item (its parties barred), and only the word he is no party to
        # rides with it. Pure logic: the house and the cascade are stubbed, nothing is sent.
        from db import opening_pace as _op5
        _names = ("send_by_mouth", "bearer_cascade", "deed_parties", "_lord_knows",
                  "seat_of", "lord_place", "_lord_travelling", "_lord_in_talk",
                  "_retry_due", "_set_state")
        _saved = {n: getattr(word, n) for n in _names}
        _saved_active, _saved_roster = _op5.active, de._load_roster
        _saved_hold = dict(word._hold)
        _calls = []
        try:
            word.seat_of = lambda c, p: "SEAT"
            word.lord_place = lambda c, p, l=None: "SEAT"
            word._lord_travelling = lambda c, p: False
            word._lord_in_talk = lambda p: False
            word._retry_due = lambda e, w, n: True
            word._lord_knows = lambda c, p, e, w=None: False
            word._set_state = lambda *a, **k: None
            _op5.active = lambda n: False
            de._load_roster = lambda c, f: []
            word.deed_parties = lambda c, ids: ({"pi_S"} if "pi_dB" in (ids or ()) else set())
            word.bearer_cascade = lambda c, p, f, r, n, prefer=(), **k: (
                "pi_S" if "pi_S" not in set(k.get("exclude") or ()) else "pi_P")

            def _fake_send(c, p, why, **k):
                _calls.append(dict(k, why=why))
                return None
            word.send_by_mouth = _fake_send
            word._hold.update({"min": -10 ** 9, "tick": -10 ** 9})
            word._carrying.clear()
            _items = [(f"pi_e{x}", {"news_at": 0},
                       {"state": "pending", "scope": word.HOUSEHOLD, "deed_id": f"pi_d{x}",
                        "facts": [f"fact {x}"], "kind": "deed_report"}) for x in ("A", "B")]
            word._household_pass(conn, pid, _items, [], {}, 10 ** 6)
        finally:
            for n, f in _saved.items():
                setattr(word, n, f)
            _op5.active, de._load_roster = _saved_active, _saved_roster
            word._hold.clear()
            word._hold.update(_saved_hold)
        _c0 = _calls[0] if _calls else {}
        check("per-item: the first item's bearer is not barred by another item's party",
              (_c0.get("flags") or {}).get("word") == ["pi_eA"]
              and "pi_S" not in set(_c0.get("exclude") or ()), str(_calls))
        check("per-item: the item he is a party to does not ride with him (it waits its turn, "
              "and its own try bars him)", len(_calls) >= 2
              and (_calls[1].get("flags") or {}).get("word") == ["pi_eB"]
              and "pi_S" in set(_calls[1].get("exclude") or ()), str(_calls))

        # --- 6. LEGACY ------------------------------------------------------
        from db import death_narrative, war_engine
        check("legacy: the death news pass returns no lines",
              death_narrative.world_news_for_player(conn) == [])
        check("legacy: the war news pass returns no lines",
              war_engine.news_for_player(conn) == [])

        # --- 7. REGRESSIONS: extra 'the', village written_at, report variety -
        place_rows = ph.rows(
            conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                  "RETURN l.id, l.name ORDER BY l.id")
        prop = next(((lid, nm) for lid, nm in place_rows
                     if nm and len(nm) >= 4 and nm[0].isupper() and not nm.lower().startswith("the ")), None)
        if prop:
            v_id, v_nm = prop
            check("article: strips duplicated 'the ' before proper settlement name",
                  word.strip_place_article(conn, f"He was seen in the {v_nm}.") == f"He was seen in {v_nm}."
                  and word.render(conn, f"Word arrived from the {v_nm} on Sunday.") == f"Word arrived from {v_nm} on Sunday.")
            check("article: keeps legitimate 'the ' phrases intact",
                  word.strip_place_article(conn, f"Met the {v_nm} bailiff in the Great Hall.")
                  == f"Met the {v_nm} bailiff in the Great Hall."
                  and word.strip_place_article(conn, "The the castle gate stood shut.") == "The castle gate stood shut.")
            from db import probe_fixtures
            v_sender = "probe_word_villager"
            v_cot = "probe_word_cottage"
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": v_sender})
            conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": v_cot})
            probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: 'Aldwin Reeve'})", {"id": v_sender})
            conn.execute(
                "CREATE (b:LocationNode {id: $id, name: 'Reeve Cottage', type: 'Structure', x: 0.0, y: 0.0, "
                "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 8.0, height: 8.0, z_level: 0, "
                "polygon: '', footprint: '', blob: '{}', visual_buildings: '', visual_roads: '', title: ''})",
                {"id": v_cot})
            conn.execute("MATCH (v:LocationNode {id: $v}), (b:LocationNode {id: $b}) CREATE (v)-[:CONTAINS]->(b)",
                         {"v": v_id, "b": v_cot})
            conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) CREATE (c)-[:LOCATED_IN]->(b)",
                         {"c": v_sender, "b": v_cot})
            pay = word._letter_payload(conn, v_sender, pid, ["A village matter."], None)
            d_pay = word._draft_payload(conn, pid, {"id": "probe_lt_v", "sender_cid": v_sender,
                                                    "recipient_cid": pid, "from_place": v_cot,
                                                    "draft": {"facts": ["A village matter."]}})
            check("written_at: resolves sender's actual origin village/settlement (never 'their own hall')",
                  pay.get("written_at") == v_nm and d_pay.get("written_at") == v_nm,
                  f"pay={pay.get('written_at')!r} d_pay={d_pay.get('written_at')!r} want={v_nm!r}")
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": v_sender})
            conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": v_cot})
        j_vars = {word._format_report_line("osric", "A secret.", "spymaster_find", f"ev_{i}") for i in range(20)}
        s_vars = {word._format_report_line("osric", "A secret.", "carrier_report", f"ev_{i}", span=True) for i in range(20)}
        check("informant report variety: deterministic, >=2 templates, preserves core phrases",
              len(j_vars) >= 2 and len(s_vars) >= 2
              and all("brought me word" in x for x in j_vars)
              and all("brings you word" in x for x in s_vars)
              and word._format_report_line("osric", "A secret.", "spymaster_find", "ev_7")
              == word._format_report_line("osric", "A secret.", "spymaster_find", "ev_7"),
              f"j={j_vars} s={s_vars}")
        ph.assert_single_identity()
    finally:
        _op0.gate = _gate0
        if conn is not None:
            ph.close_world(db, conn)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
