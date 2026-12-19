"""
opening_pace_probe.py - the opening days breathe (db/opening_pace.py, user 11-24: 'I am getting
bombarded with various accusations as soon as the game starts').

Offline, on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe opening_pace_probe

THE LAW UNDER TEST (nothing is cut, only spaced; a record keeps its own date)
-----------------------------------------------------------------------------
  A  THE CLOCK     day 1 is closed to news until day 2, 09:00; days 2-4 take ONE paced visit a day
                   (one persisted counter); day 5 is the normal rhythm; far dates are untouched
  B  THE HOUSEHOLD four household words dated day one, run through the REAL word door at every
                   half hour of days 1-5: not one visit on day 1 (an urgent word still goes at
                   once), none before 09:00 on day 2, the steward's books first on day 2, then
                   exactly one visit a day on days 3 and 4, the rest on day 5 - all four told,
                   none lapsed, each still dated day one
  C  THE ANCHORS   the January letter / the elbow's hold / the walk-up hold / the evening digest
                   run from day 2 at 09:00 (their own length added), not from the strike
  D  THE CARDS     a day-one hall case or reported deed (not the opening hook's own) stays out of
                   the Matters list until its bearer tells the lord, or the pace ends
  E  THE DAILY WORD  one pass at a time (an overlapping pulse skips); nothing is sent, and the
                   day is not marked spent, while the news is closed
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


def run():
    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="opening_pace_")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "opening_pace_tmp"), src, "pace")
        db, conn = ph.open_world(dst)
        locations = ph.wire(conn)
        from db import bearer, daily_word, finance_elbow, matters, opening_pace, word
        from db import drama_engine as de
        from db import idle_engine as ie
        from db import errand_engine as ee
        from db import post_engine as pe
        from db.household_generator import ensure_page
        from db.world_start import START_DATE
        ee.configure(conn)
        de.ensure_schema(conn)
        pe.ensure_schema(conn)
        pid, seat = ph.world_ids(conn)
        if not seat:
            print("SKIP: the lord has no seat")
            return
        D1 = START_DATE.toordinal()

        def at(day, hh=0, mm=0):
            """absolute minute of day index `day` (0 = day one) at hh:mm"""
            return (D1 + day) * 1440 + hh * 60 + mm

        def set_now(minute):
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": datetime.date.fromordinal(minute // 1440), "t": minute % 1440})

        # ===== A  THE CLOCK ======================================================
        print("\n--- A: the clock ---")
        set_now(at(0, 14))
        check("A day one, 14:00: the news is closed", opening_pace.closed(at(0, 14))
              and not opening_pace.gate(conn, at(0, 14)))
        check("A day two, 08:59: still closed", opening_pace.closed(at(1, 8, 59)))
        check("A day two, 09:00: the news opens", not opening_pace.closed(at(1, 9))
              and opening_pace.news_open() == at(1, 9))
        check("A anchor: a hold minted on day one runs from day 2, 09:00",
              opening_pace.anchor(at(0, 14)) == at(1, 9) and opening_pace.anchor(at(2, 10)) == at(2, 10))
        check("A a date far past the pace is untouched (no read, no gate)",
              opening_pace.gate(conn, at(200, 3)) and not opening_pace.active(at(200, 3))
              and not opening_pace.closed(at(200, 3)))
        set_now(at(2, 8))
        opening_pace.made(conn, at(2, 8))
        check("A one visit a day: spent on day 3, free on day 4 and on day 5",
              not opening_pace.gate(conn, at(2, 9)) and opening_pace.gate(conn, at(3, 9))
              and opening_pace.gate(conn, at(4, 9)))
        ms = matters.load_matters_state(conn)
        check("A the counter persists in matters_state['opening_pace']",
              ms.get("opening_pace") == {"day": 2, "n": 1}, str(ms.get("opening_pace")))
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)

        # ===== B  THE HOUSEHOLD, days 1-5 ===========================================
        print("\n--- B: the household, days 1-5 ---")
        set_now(at(0, 14))
        pg = ensure_page(conn, seat, pid)
        roster = de._load_roster(conn, seat)
        servants = [m["cid"] for m in sorted(roster, key=lambda m: m["cid"])
                    if m["cid"] not in (pid, pg) and (m.get("age") or 0) >= 16][:4]
        chain = ph.fort_room_chain(conn, seat, want=4)
        if len(servants) < 4 or not chain:
            print("SKIP: no household to carry the words")
            return
        ie._notes.clear()
        ie._live_approaches.clear()
        ee._errands.clear()
        word._carrying.clear()
        locations.clear()
        locations[pid] = chain[0]
        for i, cid in enumerate([pg] + servants):
            locations[cid] = chain[min(2, 1 + i % 2)]
        mine = []
        for i, cid in enumerate(servants):
            ev = word.send_word(conn, facts=[f"A matter of the household, number {i}."],
                                subjects=[], origin_id=seat, scope=word.HOUSEHOLD,
                                kind=("render_kept_back" if i == 0 else "daily_word"),
                                bearer=cid, at_minute=at(0, 8))
            if ev:
                mine.append(ev)
        urgent = word.send_word(conn, facts=["The gate is afire."], subjects=[], origin_id=seat,
                                scope=word.HOUSEHOLD, kind="alarm", bearer=pg, urgent=True,
                                at_minute=at(0, 15))
        check("B five words are queued, all dated day one", len(mine) == 4 and bool(urgent),
              str((mine, urgent)))
        if len(mine) < 4 or not urgent:
            return
        visits = {d: [] for d in range(5)}        # day -> [(hh:mm, ev ids)]
        steward_came = []
        for day in range(5):
            for step in range(12 * 2 + 1):            # 06:00 .. 18:00, every half hour
                now = at(day, 6) + step * 30
                set_now(now)
                if day == 1:                           # the steward's books are awaited on day 2
                    if now < at(1, 10):
                        finance_elbow._OPENING_WAIT["until"] = at(1, 15)
                    elif not steward_came:
                        steward_came.append(now)       # he walks up at 10:00: today's one visit
                        opening_pace.made(conn, now)
                        finance_elbow._OPENING_WAIT["until"] = 0
                word._hold["min"], word._hold["tick"] = -10 ** 9, -10 ** 9
                ie._pulse_tick["n"] += 1
                word.deliver_pass(conn, events=[], locations=locations, clock=False)
                got = {e for ids in word.carrying_state().values() for e in ids}
                if got:
                    visits[day].append((f"{step // 2 + 6:02d}:{(step % 2) * 30:02d}", sorted(got)))
                    for bearer_cid, rec in list(word._carrying.items()):
                        word._spoken(conn, bearer_cid, dict(rec))      # he has told the lord
        paced = {d: [v for v in vs if any(e in mine for e in v[1])] for d, vs in visits.items()}
        urgent_seen = {d: [v for v in vs if urgent in v[1]] for d, vs in visits.items()}
        print(f"(paced household visits by day: {[(d + 1, [v[0] for v in vs]) for d, vs in paced.items()]})")
        check("B day 1: not one household visit (the account strikes silently)", not paced[0],
              str(paced[0]))
        check("B day 1: an urgent word is never held", len(urgent_seen[0]) == 1,
              str(urgent_seen))
        check("B day 2: none before 09:00, none while the steward's books are awaited, and he "
              "spent the day's one visit", not paced[1] and steward_came and steward_came[0] >= at(1, 9),
              str((paced[1], steward_came)))
        check("B days 3 and 4: exactly one visit each", len(paced[2]) == 1 and len(paced[3]) == 1,
              str((paced[2], paced[3])))
        check("B day 5: the normal rhythm (the rest, no cap)", len(paced[4]) >= 1,
              str(paced[4]))
        told = [e for d in range(5) for v in paced[d] for e in v[1]]
        states = {}
        for ev in mine:
            det = word._load(conn, ev) or {}
            states[ev] = ((det.get("word") or {}).get("state"), int(det.get("news_at") or 0))
        check("B nothing is dropped: all four told, none lapsed", sorted(set(told)) == sorted(mine)
              and all(s[0] == "delivered" for s in states.values()), str(states))
        check("B every word keeps its own date (day one, 08:00)",
              all(s[1] == at(0, 8) for s in states.values()), str(states))

        # ===== C  THE ANCHORS ======================================================
        print("\n--- C: the anchors ---")
        st = {"steward": {"T1": {"cid": "a_steward"}}}
        finance_elbow.mint_holds(None, st, "T1", {}, {"steward": {"kind": "set_tax", "args": {}}},
                                 at(0, 14))
        h = (((st.get("elbow_holds") or {}).get("T1") or {}).get("steward") or {})
        check("C the elbow's six hours count from day 2, 09:00 (a hold minted on day one)",
              h.get("until_min") == at(1, 9) + finance_elbow.HOLD_MIN, str(h))
        st = {"steward": {"T1": {"cid": "a_steward"}}}
        finance_elbow.mint_holds(None, st, "T1", {}, {"steward": {"kind": "set_tax", "args": {}}},
                                 at(2, 10))
        check("C past the pace a hold runs from now",
              st["elbow_holds"]["T1"]["steward"]["until_min"] == at(2, 10) + finance_elbow.HOLD_MIN)
        e_sl = bearer._digest_slot(conn, {"digests": {}}, "nobody", D1, at(0, 14), ["a fact"])
        check("C day one's 17:00 officer digest is written on day 2, from 09:00",
              e_sl[1] == at(1, 9) and e_sl[2] == "", str(e_sl))
        e_sl2 = bearer._digest_slot(conn, {"digests": {}}, "nobody", D1 + 2, at(2, 14), ["a fact"])
        check("C past the pace the evening digest is unchanged (17:00)", e_sl2[1] == at(2, 17),
              str(e_sl2))

        # ===== D  THE CARDS ========================================================
        print("\n--- D: the Matters cards ---")
        set_now(at(0, 15))
        mts = [{"id": "case:pace_a", "kind": "hall_case", "raised_day": D1, "ref": {}, "due_day": 0},
               {"id": "deed:pace_b", "kind": "reported_deed", "raised_day": D1 - 3,
                "ref": {"via": "told"}, "due_day": 0},
               {"id": "deed:pace_open", "kind": "reported_deed", "raised_day": D1,
                "ref": {"via": "opening"}, "due_day": 0},
               {"id": "case:pace_late", "kind": "hall_case", "raised_day": D1 + 2, "ref": {},
                "due_day": 0}]
        bearer.sweep(conn, pid, mts, today=D1, now_min=at(0, 15))
        seen = {m["id"] for m in bearer.visible(conn, mts)}
        check("D day one: a hall case and a told deed stay out of the list (and the badge)",
              "case:pace_a" not in seen and "deed:pace_b" not in seen, str(seen))
        check("D the opening hook's own deed and a card minted later are shown",
              "deed:pace_open" in seen and "case:pace_late" in seen, str(seen))
        word._release_paced(conn, ["deed:pace_b", "case:nothing_held"])
        seen = {m["id"] for m in bearer.visible(conn, mts)}
        check("D its bearer tells the lord: the card joins his docket, the other still waits",
              "deed:pace_b" in seen and "case:pace_a" not in seen, str(seen))
        bearer.sweep(conn, pid, mts, today=D1 + 1, now_min=at(1, 10))
        check("D mid-pace the other still waits", "case:pace_a" not in
              {m["id"] for m in bearer.visible(conn, mts)})
        bearer.sweep(conn, pid, mts, today=D1 + 4, now_min=at(4, 0))
        check("D day 5: the pace is over, the card is released (never lost)",
              "case:pace_a" in {m["id"] for m in bearer.visible(conn, mts)})

        hook = {"id": "deed:pace_hook", "kind": "reported_deed", "raised_day": D1,
                "ref": {"opening_hook": True, "via": "told"}, "due_day": 0}
        bearer.sweep(conn, pid, [hook], today=D1, now_min=at(0, 16))
        check("D the opening hook's own card (ref.opening_hook, via 'told') is visible on day 1",
              "deed:pace_hook" in {m["id"] for m in bearer.visible(conn, [hook])})
        late = {"id": "deed:pace_new", "kind": "reported_deed", "raised_day": D1 - 2,
                "ref": {"via": "told"}, "due_day": 0}
        word._release_paced(conn, ["deed:pace_new"])      # told BEFORE it stood on the docket
        bearer.sweep(conn, pid, [hook, late], today=D1 + 1, now_min=at(1, 11))
        bearer.sweep(conn, pid, [hook, late], today=D1 + 1, now_min=at(1, 11, 30))
        check("D a delivered day-1 card is never re-held on the next pulse",
              "deed:pace_new" in {m["id"] for m in bearer.visible(conn, [hook, late])})
        saw = {"id": "deed:pace_saw", "kind": "reported_deed", "raised_day": D1,
               "ref": {"via": "saw"}, "due_day": 0}
        bearer.sweep(conn, pid, [saw], today=D1, now_min=at(0, 17))
        check("D a deed he saw himself is not held", "deed:pace_saw" in
              {m["id"] for m in bearer.visible(conn, [saw])})

        # ===== E  THE DAILY WORD ==================================================
        print("\n--- E: the daily word ---")
        set_now(at(0, 15))
        ms = matters.load_matters_state(conn)
        ms["daily_word_day"] = 0
        matters.save_matters_state(conn, ms)
        daily_word._last_check["min"] = -10 ** 9
        r_closed = daily_word.pass_(conn, [], at(0, 15))
        check("E closed news: no word is sent and the day is not marked spent",
              r_closed is None and not int(matters.load_matters_state(conn).get("daily_word_day") or 0))
        daily_word._PASS_LOCK.acquire()
        try:
            r_over = daily_word.pass_(conn, [], at(2, 12))
        finally:
            daily_word._PASS_LOCK.release()
        check("E an overlapping pulse skips (no second word for the same day)", r_over is None)
        check("E the lock is released after a pass",
              daily_word._PASS_LOCK.acquire(blocking=False) and not daily_word._PASS_LOCK.release())

        # ===== F  CARRIED, RELOADED, NOT TWICE, NOT THE GUESTS =====================
        print("\n--- F: carried, reloaded, not twice, live arrivals ---")
        from db import finance_engine as fe
        from db import justice_engine as je
        import justice_api
        justice_api.configure(conn)
        ms = matters.load_matters_state(conn)
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)
        opening_pace._STAGED.update(day=-1, until=0)
        # F1 the marshal's ask: the day's one visit is spent, so its hold is CARRIED to day 3
        st = fe._load_state(conn)
        st["elbow_holds"] = {"T9": {"marshal": {"sig": ["set_tax", {}], "until_min": at(1, 15),
                                                "raised": False}}}
        fe._save_state(conn, st)
        set_now(at(1, 10))
        opening_pace.made(conn, at(1, 10))
        finance_elbow._LAPSE.update(next=None, booted=True)
        finance_elbow.sweep_holds(conn, at(1, 15, 1))
        h = fe._load_state(conn)["elbow_holds"]["T9"]["marshal"]
        check("F the marshal's ask, gated out on a spent day, is carried to day 3 (not lapsed)",
              not h.get("raised") and h.get("until_min") == at(2, 9) + finance_elbow.HOLD_MIN, str(h))
        finance_elbow._LAPSE["next"] = None
        finance_elbow.sweep_holds(conn, at(2, 15, 1))
        h = fe._load_state(conn)["elbow_holds"]["T9"]["marshal"]
        check("F on a day whose visit was free it lapses to the docket as ever",
              h.get("raised") and h.get("lapsed"), str(h))
        st = fe._load_state(conn)
        st["elbow_holds"] = {}
        fe._save_state(conn, st)
        # F2 a reload on day 2: the held letter still makes the steward go first, on the very first pulse
        stw = servants[0]
        st = fe._load_state(conn)
        st["steward"] = {"T9": {"cid": stw}}
        fe._save_state(conn, st)
        lid = pe.create_letter(conn, stw, pid, "", intent="news", signed=True, origin="instrument",
                               draft={"purpose": "officer_digest", "facts": []})
        letter = pe.load_letter(conn, lid)
        letter["held_for"], letter["held_until"] = stw, at(1, 15)
        pe.save_letter(conn, letter)
        ms = matters.load_matters_state(conn)
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)
        finance_elbow._OPENING_WAIT["until"] = 0
        finance_elbow._LAPSE.update(next=None, booted=False)
        set_now(at(1, 10))
        check("F reloaded on day 2: the first household pulse is held for the steward's books",
              not opening_pace.gate(conn, at(1, 10)) and opening_pace.gate(conn, at(1, 10), "elbow"))
        # F3 a pre-pace save loaded on day one: its hold and letter are re-anchored to day 2, 09:00
        letter = pe.load_letter(conn, lid)
        letter["held_until"] = at(0, 20)
        pe.save_letter(conn, letter)
        st = fe._load_state(conn)
        st["elbow_holds"] = {"T9": {"marshal": {"sig": ["x", {}], "until_min": at(0, 20), "raised": False}}}
        fe._save_state(conn, st)
        finance_elbow._OPENING_WAIT["until"] = 0
        finance_elbow._LAPSE.update(next=None, booted=False)
        finance_elbow.sweep_holds(conn, at(0, 15))
        check("F a day-one save: the held letter and the unraised hold run from day 2, 09:00",
              pe.load_letter(conn, lid)["held_until"] == at(1, 9) + finance_elbow.HOLD_MIN
              and fe._load_state(conn)["elbow_holds"]["T9"]["marshal"]["until_min"]
              == at(1, 9) + finance_elbow.HOLD_MIN)
        # F4 a spent day carries a held letter too (a second title's books)
        opening_pace.made(conn, at(1, 10))
        finance_elbow._LAPSE_LETTER["next"] = 0
        finance_elbow._carry_letters(conn, at(1, 14, 30))
        check("F a held letter running out on a spent day is carried to the next paced day",
              pe.load_letter(conn, lid)["held_until"] == at(2, 9) + finance_elbow.HOLD_MIN)
        # F4b R4-P8: a 13:30 -> 15:30 jump on the spent day: the POST's tick runs before the lord's pass,
        # so a second title's held letter is carried by the post's own tick, never dropped to the desk
        lid2 = pe.create_letter(conn, stw, pid, "", intent="news", signed=True, origin="instrument",
                                draft={"purpose": "officer_digest", "facts": []})
        l2 = pe.load_letter(conn, lid2)
        l2["held_for"], l2["held_until"] = stw, at(1, 15)
        pe.save_letter(conn, l2)
        opening_pace.made(conn, at(1, 10))
        finance_elbow._LAPSE_LETTER["next"] = 0
        set_now(at(1, 15, 30))
        pe._round_state["last"] = -10 ** 9
        pe.on_tick(conn, pe._bubble_fort(), locations, [])
        l2 = pe.load_letter(conn, lid2)
        check("F a held letter whose hold ran out in a time jump is carried by post_engine.on_tick first",
              l2["held_until"] == at(2, 9) + finance_elbow.HOLD_MIN and l2.get("state") == "queued",
              f"{l2.get('held_until')} {l2.get('state')}")
        st = fe._load_state(conn)
        st["elbow_holds"], st["steward"] = {}, {}
        fe._save_state(conn, st)
        ms = matters.load_matters_state(conn)
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)
        finance_elbow._OPENING_WAIT["until"] = 0
        # F5 no second daily word for cases an open one already carries
        real = (daily_word._open_cases, daily_word._case_fact, je.lord_told, je.case_of,
                je._save_case_detail, word.lord_place, word._lord_travelling)
        fake = {"id": "pace_case", "accused_id": servants[1], "accuser_id": "", "detail_obj": {}}
        try:
            daily_word._open_cases = lambda c, p, g: [fake]
            daily_word._case_fact = lambda c, case, p="": "A charge is laid."
            je.lord_told = lambda c, p, case: False
            je.case_of = lambda c, i: fake
            je._save_case_detail = lambda c, case: None
            word.lord_place = lambda c, p, locations=None: seat
            word._lord_travelling = lambda c, p: False
            outs = []
            for day_ in (2, 3):
                ms = matters.load_matters_state(conn)
                ms["daily_word_day"] = -1
                ms["told_seeded"] = 1
                matters.save_matters_state(conn, ms)
                daily_word._last_check["min"] = -10 ** 9
                outs.append(daily_word.pass_(conn, [], at(day_, 10)))
            check("F one daily_word for the case; the next day mints no second for it",
                  bool(outs[0]) and outs[1] is None, str(outs))
            check("F word.open_case_ids names what an open word carries",
                  "pace_case" in word.open_case_ids(conn))
        finally:
            (daily_word._open_cases, daily_word._case_fact, je.lord_told, je.case_of,
             je._save_case_detail, word.lord_place, word._lord_travelling) = real
        # F6 a live arrival is announced on day one: never paced, and it spends no visit
        word._carrying.clear()
        word._hold.update({"min": -10 ** 9, "tick": -10 ** 9})
        set_now(at(0, 14))
        ev_g = word.send_word(conn, facts=["A guest rides in at the gate."], subjects=[], origin_id=seat,
                              scope=word.HOUSEHOLD, kind="guest_arrived", bearer=servants[2],
                              at_minute=at(0, 13))
        word.deliver_pass(conn, events=[], locations=locations, clock=False)
        got = {e for ids in word.carrying_state().values() for e in ids}
        check("F a guest's arrival is announced on day one", ev_g in got, str(got))
        for bearer_cid, rec in list(word._carrying.items()):
            word._spoken(conn, bearer_cid, dict(rec))
        check("F ...and it spent no paced visit", not (matters.load_matters_state(conn).get("opening_pace") or {}))
        # ===== G  R3-P8: THE ELBOW KEEPS THE DAY'S ONE VISIT; TOLD IN PLAY IS NEVER PACE-HELD ==
        print("\n--- G: one visit for the elbow too; told in play; carried in a jump ---")
        ms = matters.load_matters_state(conn)
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)
        finance_elbow._OPENING_WAIT["until"] = 0
        opening_pace._STAGED.update(day=-1, until=0)
        set_now(at(3, 10))
        first = opening_pace.gate(conn, at(3, 10), "elbow")
        opening_pace.staged(at(3, 10))          # the first officer's ask walks up
        check("G day 4: the first officer's walk-up may set out", first)
        check("G ...and a second officer's ask does NOT walk up behind it (nor a word or petition)",
              not opening_pace.gate(conn, at(3, 10, 30), "elbow")
              and not opening_pace.gate(conn, at(3, 10, 30)))
        check("G a staged walk-up that never came frees the day after STAGE_MIN",
              opening_pace.gate(conn, at(3, 10) + opening_pace.STAGE_MIN + 1, "elbow"))
        opening_pace._STAGED.update(day=-1, until=0)
        # day 2: the steward's books are the opening_waiting guard, not a _STAGED bypass
        finance_elbow._OPENING_WAIT["until"] = at(1, 15)
        check("G day 2: while the books are awaited a word waits, the steward (elbow) goes",
              not opening_pace.gate(conn, at(1, 10)) and opening_pace.gate(conn, at(1, 10), "elbow"))
        opening_pace.staged(at(1, 10))
        check("G day 2: the steward's walk-up in flight holds the elbow door too",
              not opening_pace.gate(conn, at(1, 10, 20), "elbow"))
        # carried while the day's visit is in flight / the books are awaited (nothing spent yet)
        hold = 360
        check("G a hold running out while a visit is IN FLIGHT is carried to the next day's 09:00",
              opening_pace.carry_to(conn, at(1, 11), hold) == at(2, 9) + hold)
        opening_pace._STAGED.update(day=-1, until=0)
        check("G ...while the steward's books are awaited (day 2) it is carried too",
              opening_pace.carry_to(conn, at(1, 14), hold) == at(2, 9) + hold)
        check("G ...but not for the held letter itself (the wait IS that letter)",
              opening_pace.carry_to(conn, at(1, 14), hold, waiting=False) is None)
        finance_elbow._OPENING_WAIT["until"] = 0
        check("G a free day carries nothing", opening_pace.carry_to(conn, at(2, 15), hold) is None)
        # a held letter whose hold ran out in a TIME JUMP on a spent day is still carried
        opening_pace.made(conn, at(1, 10))
        letter = pe.load_letter(conn, lid)
        letter["held_for"], letter["held_until"], letter["state"] = stw, at(1, 15), "queued"
        pe.save_letter(conn, letter)
        finance_elbow._LAPSE_LETTER["next"] = 0
        finance_elbow._carry_letters(conn, at(1, 15, 30))        # a 2-hour wait skipped 14:00..16:00
        check("G a held letter whose hold ran out in a time jump on a spent day is carried",
              pe.load_letter(conn, lid)["held_until"] == at(2, 9) + finance_elbow.HOLD_MIN,
              str(pe.load_letter(conn, lid)["held_until"]))
        ms = matters.load_matters_state(conn)
        ms["opening_pace"] = {}
        matters.save_matters_state(conn, ms)
        # a deed the lord learns IN PERSON on day one (a parley tell, gossip) is never pace-held
        from db import deeds
        from db import justice_engine as je2
        did = deeds.record(conn, "intimacy", servants[0], partner_ids=[servants[1]],
                           facts=["married_other"], minute=at(0, 12))
        cid_ = None
        try:
            cid_ = je2.mint_case(conn, "pace_ev_g", "theft", servants[1], deed_id=did or "",
                                 minted_minute=at(0, 12))
        except Exception as exc:
            print(f"(case not minted: {exc})")
        check("G a deed and the hall case that carries it are minted", bool(did) and bool(cid_),
              str((did, cid_)))
        cards = [{"id": f"deed:{did}", "kind": "reported_deed", "raised_day": D1,
                  "ref": {"via": "told"}, "due_day": 0}]
        if cid_:
            cards.append({"id": f"case:{cid_}", "kind": "hall_case", "raised_day": D1, "ref": {},
                          "due_day": 0})
        set_now(at(0, 15))
        bearer.sweep(conn, pid, cards, today=D1, now_min=at(0, 15))
        held_ = {m["id"] for m in bearer.visible(conn, cards)}
        check("G day one: the deed card (and its case) are pace-held for their bearer",
              not held_, str(held_))
        deeds.learn(conn, pid, did, "told", at(0, 15), queue=False, source=servants[0])   # the parley 'tell'
        shown = {m["id"] for m in bearer.visible(conn, cards)}
        check("G a deed the lord is told IN PERSON joins the docket at once, its case with it",
              {c["id"] for c in cards} <= shown, str(shown))
        bearer.sweep(conn, pid, cards, today=D1, now_min=at(0, 16))
        check("G ...and is not re-held on the next pulse",
              {c["id"] for c in cards} <= {m["id"] for m in bearer.visible(conn, cards)})
        did2 = deeds.record(conn, "intimacy", servants[1], partner_ids=[servants[2]],
                            facts=["married_other"], minute=at(0, 13))
        deeds.learn(conn, pid, did2, "told", at(0, 15, 30), queue=False, source=servants[1])
        c2 = [{"id": f"deed:{did2}", "kind": "reported_deed", "raised_day": D1, "ref": {"via": "told"},
               "due_day": 0}]
        bearer.sweep(conn, pid, c2, today=D1, now_min=at(0, 16))
        check("G told in person BEFORE the card first stood on the docket: never held",
              f"deed:{did2}" in {m["id"] for m in bearer.visible(conn, c2)})

        # ===== H  REGRESSION: Day-1 opening_works variety & Steward stance =========
        print("\n--- H: Day-1 opening works variety & Steward stance ---")
        from db import opening_works as ow
        tid_ow, cid_ow = ow._seat(conn, pid)
        if tid_ow and cid_ow:
            cands = [("mill", 100.0, 500), ("stables", 0.0, 600), ("toll_house", 0.0, 450),
                     ("muster_yard", 0.0, 640), ("granary", 80.0, 550)]
            picks = {ow._choose_work(cands, f"lord_{i}", cid_ow) for i in range(24)}
            check("H opening_works varies beyond always-a-mill deterministically by lord",
                  len(picks) >= 3 and ow._choose_work(cands, "lord_7", cid_ow) == ow._choose_work(cands, "lord_7", cid_ow),
                  str(picks))
            st_cid, _st_nm = ow.steward(conn, pid)
            if st_cid:
                orig_tr = (ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, [])", {"c": st_cid}) or [[[]]])[0][0]
                orig_op_r = ph.rows(conn, "MATCH (s:Character {id: $s})-[e:OPINION_OF]->(p:Character {id: $p}) RETURN e.score", {"s": st_cid, "p": pid})
                orig_op = orig_op_r[0][0] if orig_op_r else None
                def _set_st(op_val, traits_val):
                    conn.execute("MATCH (s:Character {id: $s})-[e:OPINION_OF]->(p:Character {id: $p}) DELETE e", {"s": st_cid, "p": pid})
                    conn.execute("MATCH (s:Character {id: $s}), (p:Character {id: $p}) CREATE (s)-[:OPINION_OF {score: $sc}]->(p)",
                                 {"s": st_cid, "p": pid, "sc": int(op_val)})
                    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": st_cid, "t": list(traits_val)})
                try:
                    _set_st(-30, ["Cynical"])
                    st_rel = ow.steward_stance(conn, pid, st_cid)
                    _set_st(0, ["Greedy"])
                    st_cau = ow.steward_stance(conn, pid, st_cid)
                    _set_st(35, ["Diligent"])
                    st_eag = ow.steward_stance(conn, pid, st_cid)
                    _set_st(5, [])
                    st_mea = ow.steward_stance(conn, pid, st_cid)
                    check("H steward stance follows actual opinion and traits (reluctant/cautious/eager/measured)",
                          st_rel["stance"] == "reluctant" and st_cau["stance"] == "cautious"
                          and st_eag["stance"] == "eager" and st_mea["stance"] == "measured"
                          and len({st_rel["line"], st_cau["line"], st_eag["line"], st_mea["line"]}) == 4,
                          str((st_rel["stance"], st_cau["stance"], st_eag["stance"], st_mea["stance"])))
                    set_now(at(0, 10))
                    rec_h = ow.ensure(conn, pid, D1) or ow.live(conn, pid)
                    if rec_h and rec_h.get("key"):
                        _set_st(35, ["Diligent"])
                        f_h = ow.facts(conn, pid, rec_h)
                        check("H opening_works.facts includes live steward stance line",
                              ow.steward_stance(conn, pid, st_cid, rec_h)["line"] in f_h, str(f_h))
                finally:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": st_cid, "t": list(orig_tr or [])})
                    conn.execute("MATCH (s:Character {id: $s})-[e:OPINION_OF]->(p:Character {id: $p}) DELETE e", {"s": st_cid, "p": pid})
                    if orig_op is not None:
                        conn.execute("MATCH (s:Character {id: $s}), (p:Character {id: $p}) CREATE (s)-[:OPINION_OF {score: $sc}]->(p)",
                                     {"s": st_cid, "p": pid, "sc": orig_op})
        ph.assert_single_identity()
    finally:
        if conn is not None:
            ph.close_world(db, conn)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
