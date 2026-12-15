"""
look_into_probe.py - THE WORD W6b2: the spymaster looks into it; since cases C5g-1
the court tries a pressed rumour by proof like any matter.

Tests:
  (a) no spymaster -> refused; a held, uncertain deed -> started with a due day;
      a second start for the same deed -> refused; already-certain or unheld
      deed -> refused;
  (b) on due_day a TRUE deed leaves the lord 'certain' and a word report is
      queued with the 'holds' fact and the spymaster as bearer;
  (c) a planted / invented rumour leaves him 'disbelieved', mints ONE slander
      deed naming its starter, and he learns it via 'told' with
      source = spymaster;
  (d) a garbled rumour: 'disbelieved', no slander;
  (e) pressing a rumour opens a case marked rumour_deed; the moot decides it
      by PROOF like any matter (cases C5g-1: no dismissal for want of proof):
      acquitted, the court's audience disbelieves; convicted, the record
      stands; a bare acquittal mints no slander (only an exposed lie does);
  (f) nothing settles before due_day.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe look_into_probe
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _belief(conn, cid, deed_id):
    from db import deeds
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN coalesce(r.via, ''), coalesce(r.belief, ''), coalesce(r.source, '')",
        {"c": cid, "d": deed_id},
    )
    if not row:
        return "", "", ""
    return deeds.belief_of(row[0] or "", row[1] or ""), (row[0] or ""), (row[2] or "")


def _word_reports(conn, bearer, deed_id=None):
    """Queued look_into words: [(ev_id, rec)], newest id last."""
    from db import word
    out = []
    for (ev_id,) in _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.template_key = 'word_look_into' "
            "RETURN e.id ORDER BY e.id"):
        rec = (word._load(conn, ev_id) or {}).get("word") or {}
        if rec.get("bearer") != bearer:
            continue
        if deed_id and rec.get("deed_id") != deed_id:
            continue
        out.append((ev_id, rec))
    return out


def _deliver(conn, pid, spymaster, rec, minute):
    """The way word_probe/war_news_probe deliver a queued word."""
    from db import word
    return word._learn_reported_deed(conn, pid, rec, minute, source=spymaster)


def main_():
    import main as m
    conn = m.conn
    import deeds_api
    import justice_api
    from fastapi.testclient import TestClient
    from db import (
        deeds,
        finance_engine as fe,
        justice_engine as je,
        name_knowledge as nk,
        officer_missions as om,
        rumours,
    )

    deeds.configure(conn)
    justice_api.configure(conn)
    # the routes are justice_api's own (main mounts its router): no hook
    client = TestClient(m.app)
    r_kinds = client.get("/api/deeds/kinds")
    kinds = (r_kinds.json() or {}).get("kinds") or [] if r_kinds.status_code == 200 else []
    by_kind = {k["kind"]: k for k in kinds}
    check("GET /api/deeds/kinds: mounted, theft against a victim, trespass alone",
          r_kinds.status_code == 200
          and by_kind.get("theft", {}).get("second_role") == "victim"
          and by_kind.get("trespass", {}).get("second_role") == ""
          and kinds and kinds[0]["shame"],
          f"status={r_kinds.status_code}, n={len(kinds)}")

    pid = om._player_id(conn)
    spymaster = om.seat_holder(conn, pid, "spymaster")
    check("setup: player and seated spymaster exist", bool(pid and spymaster),
          f"pid={pid}, spymaster={spymaster}")

    fort_id = om._fort_of(conn, spymaster) or om._seat_fort(conn, pid)
    place_row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": spymaster},
    )
    place_id = (place_row[0] if place_row else "") or fort_id
    cands = [
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND c.id <> $p AND c.id <> $s "
            "AND (coalesce(c.council_of, '') = '' OR c.council_of <> $p) "
            "RETURN c.id ORDER BY c.id LIMIT 12",
            {"p": pid, "s": spymaster},
        )
    ]
    actor_a, victim_b, slanderer_c, hearer_d = cands[0], cands[1], cands[2], cands[3]
    today = om._today(conn)
    minute = today * 1440 + 600

    # Clear any pre-existing active mission on the spymaster for a clean slate.
    state = fe._load_state(conn)
    state["missions"] = [
        x for x in (state.get("missions") or [])
        if x.get("officer_cid") != spymaster
    ]
    fe._save_state(conn, state)

    # ------------------------------------------------------------------
    # (a) Start & refusal gates + POST /api/deeds/look_into
    # ------------------------------------------------------------------
    # crime-flow C1: look_into is belief-blind on the lord's own ground - a crime he holds there becomes
    # THE inquiry (belief_probe H1/H2, case_orders_probe). The spymaster's truth check (look_into, a
    # view, never 'certain') now runs only on a matter OUTSIDE his lands, so sections (a)-(d) lay their
    # deeds at a keep he does not hold.
    _pl, _co = justice_api._player_counties(pid, conn)
    away_fort = next((r[0] for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
              "AND NOT l.id IN $own RETURN l.id ORDER BY l.id LIMIT 1",
        {"own": list(_pl) + list(_co)})), "")
    check("setup: a keep outside his lands", bool(away_fort), str(away_fort))
    true_did = deeds.record(
        conn, "theft", actor_a, victim_id=victim_b,
        place_id=away_fort, fort_id=away_fort, minute=minute,
    )
    unheld_did = deeds.record(
        conn, "assault", actor_a, victim_id=victim_b,
        place_id=away_fort, fort_id=away_fort, minute=minute + 1,
    )
    certain_did = deeds.record(
        conn, "poaching", actor_a,
        place_id=away_fort, fort_id=away_fort, minute=minute + 2,
    )
    # Remove any auto-learned edges on pid, then teach true_did as 'told' ('heard')
    # and certain_did as 'saw' ('certain'), leaving unheld_did unheld by pid.
    for did_ in (true_did, unheld_did, certain_did):
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
            {"c": pid, "d": did_},
        )
    deeds.learn(conn, pid, true_did, "told", minute, feel=False, queue=False,
                belief="heard")
    deeds.learn(conn, pid, certain_did, "saw", minute, feel=False, queue=False,
                belief="certain")

    # 1. No spymaster -> refused
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.council_of = ''",
        {"c": spymaster},
    )
    try:
        r_nospy = client.post("/api/deeds/look_into", json={"deed_id": true_did})
        check("(a.1) no spymaster -> refused (HTTP 400)",
              r_nospy.status_code == 400, f"got {r_nospy.status_code}: {r_nospy.text}")
    finally:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.council_of = $p",
            {"c": spymaster, "p": pid},
        )

    # 2. Unheld deed -> refused
    r_unheld = client.post("/api/deeds/look_into", json={"deed_id": unheld_did})
    check("(a.2) unheld deed -> refused (HTTP 400)",
          r_unheld.status_code == 400, f"got {r_unheld.status_code}: {r_unheld.text}")

    # 3. Already-certain deed -> refused
    r_cert = client.post("/api/deeds/look_into", json={"deed_id": certain_did})
    check("(a.3) already-certain deed -> refused (HTTP 400)",
          r_cert.status_code == 400, f"got {r_cert.status_code}: {r_cert.text}")

    # THE ORDER TRAVELS (P8a, user 11-26): the route acts at once only when the spymaster stands in
    # the lord's room (or nobody carries and he is at home); elsewhere it answers by_letter. The
    # checks below that test the MISSION stage him face to face; this one pins the new answer.
    from db import matter_post
    locs_ = m.character_locations
    here_ = matter_post._room_of(conn, pid, locs_) or place_id
    other_ = next((r[0] for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE l.id <> $h RETURN l.id ORDER BY l.id", {"h": here_})), "")
    old_p, old_s = locs_.get(pid), locs_.get(spymaster)
    locs_[pid] = here_
    locs_[spymaster] = other_
    r_far = client.post("/api/deeds/look_into", json={"deed_id": true_did})
    bf = r_far.json() if r_far.status_code == 200 else {}
    # crime-flow C2.5 (PLAN §11 Q2): an officer elsewhere in the SAME keep gets the order by the lord's
    # page (sealed, walked to him, acting on the page's arrival) - never at once; away from the keep it
    # is still a letter (order_post_probe). Either way nothing starts now.
    _okey = (bf.get("order") or {}).get("key") or ""
    check("(a.3b) spymaster elsewhere in the keep -> the route answers by_page (his page carries it), starts nothing",
          bool(other_) and bf.get("ok") is True and bf.get("reason") == "by_page"
          and bool(bf.get("line")) and (matter_post.riding_orders(conn).get(_okey) or {}).get("to") == spymaster
          and not any(x.get("officer_cid") == spymaster for x in (fe._load_state(conn).get("missions") or [])),
          f"status={r_far.status_code}, body={r_far.text[:300]}")
    # the page's sealed order is withdrawn (its arrival then acts nothing: page_order_arrived needs the record)
    _orecs = matter_post.riding_orders(conn)
    _orecs.pop(_okey, None)
    matter_post._save_omap(conn, matter_post.ORDER_KEY, _orecs, matter_post.RECORDS_BOUND, "sealed_min")
    locs_[spymaster] = here_       # face to face: the order is the lord's to speak, and acts at once

    # 4. Held, uncertain deed -> started with a due day (3..6 days)
    r_start = client.post("/api/deeds/look_into", json={"deed_id": true_did})
    body_start = r_start.json() if r_start.status_code == 200 else {}
    mid_true = body_start.get("id") or body_start.get("mission_id") or ""
    due_true = int(body_start.get("due_day") or 0)
    check("(a.4) held uncertain deed -> started with mission id and due_day (3..6 days)",
          r_start.status_code == 200 and bool(mid_true)
          and (today + 3 <= due_true <= today + 6),
          f"status={r_start.status_code}, body={body_start}, today={today}")

    # 5. Second start for the same deed -> refused
    r_dup = client.post("/api/deeds/look_into", json={"deed_id": true_did})
    check("(a.5) second start for the same deed -> refused (HTTP 400)",
          r_dup.status_code == 400, f"got {r_dup.status_code}: {r_dup.text}")

    for k_, v_ in ((pid, old_p), (spymaster, old_s)):   # leave the room map as it was
        if v_ is None:
            locs_.pop(k_, None)
        else:
            locs_[k_] = v_

    # ------------------------------------------------------------------
    # (f) Nothing settles before due_day
    # ------------------------------------------------------------------
    state = fe._load_state(conn)
    step_early = om.daily_step(conn, state, due_true - 1)
    fe._save_state(conn, state)
    bel_early, _, _ = _belief(conn, pid, true_did)
    m_early = next((x for x in state.get("missions", []) if x.get("id") == mid_true), {})
    check("(f.1) nothing settles before due_day (mission still running)",
          m_early.get("state") == "running" and not step_early.get("events"),
          f"m={m_early}, events={step_early.get('events')}")
    check("(f.2) belief unchanged before due_day",
          bel_early == "heard", f"got {bel_early}")

    # ------------------------------------------------------------------
    # (b) On due_day a TRUE deed settles; the spymaster's word is queued with
    #     his view ('believed' or 'heard', NEVER 'certain'); the lord's mind
    #     changes only when the word is DELIVERED (user's rule, WP-TRUTH)
    # ------------------------------------------------------------------
    state = fe._load_state(conn)
    step_due = om.daily_step(conn, state, due_true)
    fe._save_state(conn, state)
    m_true = next((x for x in fe._load_state(conn).get("missions", [])
                   if x.get("id") == mid_true), {})
    view_true = m_true.get("result") or ""
    check("(b.1) on due_day the mission settles done with view 'believed' or 'heard' (never 'certain'/'true')",
          m_true.get("state") == "done" and view_true in ("believed", "heard"),
          f"m={m_true}, events={step_due.get('events')}")
    bel_pre, _, _ = _belief(conn, pid, true_did)
    check("(b.2) the lord's belief has NOT changed before the word is told",
          bel_pre == "heard", f"got {bel_pre}")
    w_true = _word_reports(conn, spymaster, true_did)
    rec_true = w_true[0][1] if w_true else {}
    check("(b.3) word queued: spymaster bearer, deed_id, view belief (never 'certain'), facts",
          bool(w_true) and bool(rec_true.get("facts"))
          and rec_true.get("deed_id") == true_did
          and rec_true.get("belief") == {true_did: view_true}
          and rec_true.get("state") == "pending",
          f"view={view_true!r}, got={w_true}")
    if rec_true:
        _deliver(conn, pid, spymaster, rec_true, due_true * 1440 + 700)
    bel_after, _, _ = _belief(conn, pid, true_did)
    check("(b.4) once the word is delivered the lord holds the officer's view (never 'certain')",
          bel_after == view_true and bel_after != "certain", f"got {bel_after}, view={view_true}")

    # ------------------------------------------------------------------
    # (c) A planted rumour: user's rule (WP-TRUTH) — look_into reads only
    #     observable witnesses, NEVER mints slander from hidden truth, and
    #     sets the officer's view ('believed' or 'heard', never 'disbelieved')
    # ------------------------------------------------------------------
    nk.ensure_knows_name(conn, pid, slanderer_c, "met", minute)
    day_c = due_true + 1
    min_c = day_c * 1440 + 600
    planted_did = rumours.mint(
        conn, "theft", [(actor_a, "actor"), (victim_b, "victim")],
        origin="planted", by=slanderer_c, minute=min_c,
        place_id=away_fort, fort_id=away_fort,      # (outside his lands: see (a))
    )
    deeds.learn(conn, pid, planted_did, "told", min_c, feel=False, queue=False,
                belief="heard")
    res_c = deeds_api.look_into(conn, pid, planted_did, day_ord=day_c)
    check("(c.1) look_into started on planted rumour",
          bool(res_c.get("ok")), f"res={res_c}")
    due_c = int(res_c["due_day"])
    mid_c = res_c.get("id") or res_c.get("mission_id") or ""
    state = fe._load_state(conn)
    om.daily_step(conn, state, due_c)
    fe._save_state(conn, state)
    m_c = next((x for x in fe._load_state(conn).get("missions", [])
                if x.get("id") == mid_c), {})
    view_c = m_c.get("result") or ""

    bel_c0, _, _ = _belief(conn, pid, planted_did)
    check("(c.2) the lord still holds the rumour as heard before the word",
          bel_c0 == "heard", f"got {bel_c0}")

    slander_rows = _rows(
        conn,
        "MATCH (s:Character {id: $by})-[:INVOLVED_IN {role: 'actor'}]->"
        "(d:Deed {kind: 'slander'}) "
        "WHERE d.victim_id = $v RETURN d.id ORDER BY d.id",
        {"by": slanderer_c, "v": actor_a},
    )
    check("(c.3) look_into mints no slander from hidden truth (user's rule)",
          len(slander_rows) == 0, f"got {slander_rows}")

    w_planted = _word_reports(conn, spymaster, planted_did)
    rec_pl = w_planted[0][1] if w_planted else {}
    check("(c.5) word queued: bearer, deed_id, view belief ('believed'/'heard'), facts",
          bool(w_planted) and bool(rec_pl.get("facts"))
          and rec_pl.get("deed_id") == planted_did
          and view_c in ("believed", "heard")
          and rec_pl.get("belief") == {planted_did: view_c},
          f"view={view_c!r}, got={w_planted}")
    if rec_pl:
        _deliver(conn, pid, spymaster, rec_pl, due_c * 1440 + 700)
    bel_c, _, _ = _belief(conn, pid, planted_did)
    check("(c.6) once told, the lord holds the officer's view on the planted rumour",
          bel_c == view_c and bel_c in ("believed", "heard"), f"got {bel_c}")

    # ------------------------------------------------------------------
    # (d) A garbled rumour: no slander; word queued with officer's view
    # ------------------------------------------------------------------
    day_d = due_c + 1
    min_d = day_d * 1440 + 600
    garbled_did = rumours.mint(
        conn, "theft", [(victim_b, "actor")],
        origin="garbled", by=slanderer_c, rumour_of=true_did,
        minute=min_d, place_id=away_fort, fort_id=away_fort,      # (outside his lands: see (a))
    )
    deeds.learn(conn, pid, garbled_did, "told", min_d, feel=False, queue=False,
                belief="heard")
    slander_count_before = len(_rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    res_d = deeds_api.look_into(conn, pid, garbled_did, day_ord=day_d)
    check("(d.1) look_into started on garbled rumour",
          bool(res_d.get("ok")), f"res={res_d}")
    due_d = int(res_d["due_day"])
    mid_d = res_d.get("id") or res_d.get("mission_id") or ""
    state = fe._load_state(conn)
    om.daily_step(conn, state, due_d)
    fe._save_state(conn, state)
    m_d = next((x for x in fe._load_state(conn).get("missions", [])
                if x.get("id") == mid_d), {})
    view_d = m_d.get("result") or ""

    slander_count_after = len(_rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    check("(d.2) garbled rumour mints no slander",
          slander_count_after == slander_count_before,
          f"before={slander_count_before}, after={slander_count_after}")
    w_garbled = _word_reports(conn, spymaster, garbled_did)
    rec_g = w_garbled[0][1] if w_garbled else {}
    check("(d.3) word queued: officer's view ('believed'/'heard'), facts",
          bool(w_garbled) and bool(rec_g.get("facts"))
          and view_d in ("believed", "heard")
          and rec_g.get("belief") == {garbled_did: view_d},
          f"view={view_d!r}, got={w_garbled}")
    bel_d0, _, _ = _belief(conn, pid, garbled_did)
    if rec_g:
        _deliver(conn, pid, spymaster, rec_g, due_d * 1440 + 700)
    bel_d, _, _ = _belief(conn, pid, garbled_did)
    check("(d.4) belief unchanged until told, then holds officer's view",
          bel_d0 == "heard" and bel_d == view_d,
          f"before={bel_d0}, after={bel_d}, view={view_d}")

    # ------------------------------------------------------------------
    # (e) Pressing a rumour opens a case marked rumour_deed and resolving it
    #     convicts no one and leaves the hearers disbelieving
    # ------------------------------------------------------------------
    day_e = due_d + 1
    min_e = day_e * 1440 + 600
    court_rumour_did = rumours.mint(
        conn, "theft", [(actor_a, "actor"), (victim_b, "victim")],
        origin="invented", by=slanderer_c, minute=min_e,
        place_id=place_id, fort_id=fort_id,
    )
    deeds.learn(conn, hearer_d, court_rumour_did, "told", min_e,
                feel=False, queue=False, belief="believed")
    deeds.learn(conn, victim_b, court_rumour_did, "told", min_e,
                feel=False, queue=False, belief="believed")

    outsider_e = cands[-1]
    deeds.learn(conn, outsider_e, court_rumour_did, "told", min_e,
                feel=False, queue=False, belief="believed")

    case_id = deeds.press(conn, hearer_d, court_rumour_did, minute=min_e + 5)
    kase = je.case_of(conn, case_id) if case_id else None
    check("(e.1) pressing a rumour opens a case against the alleged actor",
          bool(kase) and kase.get("accused_id") == actor_a
          and kase.get("accuser_id") == hearer_d,
          f"case={kase}")
    check("(e.2) pressed rumour case is marked rumour_deed = True in detail",
          bool(kase) and bool((kase.get("detail_obj") or {}).get("rumour_deed")),
          f"detail={(kase or {}).get('detail_obj')}")

    before_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.gold, 0), coalesce(c.oft_guilty, 0)",
        {"c": actor_a},
    )
    gold_before = int(before_row[0] or 0) if before_row else 0
    guilty_before = int(before_row[1] or 0) if before_row else 0

    # Fixture: the pressed case sits on the moot's docket ('accused').
    je._set_case(conn, case_id, state="accused")
    kase = je.case_of(conn, case_id)
    from db import justice_model as jm
    # what the court has before it (proof_of is a pure reader); the player
    # judges, so no judge's regard moves the die
    _sw, w_e, seen_e = je.proof_of(conn, kase)
    p_e = je.clear_floor(conn, kase, jm.oath_clear_p(w_e, je.oaths_needed(kase), seen_e, 0))
    clears_e = je.h01(f"{case_id}|sitting") < p_e

    def _starter_slander():
        return _rows(
            conn,
            "MATCH (s:Character {id: $s})-[:INVOLVED_IN {role: 'actor'}]->"
            "(d:Deed {kind: 'slander'}) WHERE d.victim_id = $v RETURN d.id",
            {"s": slanderer_c, "v": actor_a})
    slander_before_e = len(_starter_slander())
    doom = je.doom_at_sitting(conn, kase, pid, day_e + 1, [])
    kase_after = je.case_of(conn, case_id)
    after_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.gold, 0), coalesce(c.oft_guilty, 0), "
        "coalesce(c.gaoled_until_day, 0)",
        {"c": actor_a},
    )
    gold_after = int(after_row[0] or 0) if after_row else 0
    guilty_after = int(after_row[1] or 0) if after_row else 0
    gaoled_after = int(after_row[2] or 0) if after_row else 0

    kind_e = doom.get("kind") or ""
    acquitted_e = kind_e == "acquitted"
    check("(e.3) a rumour case is decided by proof (C5g-1): settled, never 'dismissed', "
          "the keyed die against p_clear decides; acquitted it lays no punishment, "
          "convicted it stands (oft_guilty +1)",
          bool(kase_after) and kase_after.get("state") == "settled"
          and not doom.get("dismissed") and acquitted_e == clears_e
          and (gold_after == gold_before and guilty_after == guilty_before
               and gaoled_after == 0 if acquitted_e
               else guilty_after == guilty_before + 1),
          f"doom={doom}, p_clear={p_e:.3f}, seen={seen_e}, clears={clears_e}, "
          f"state={(kase_after or {}).get('state')}, "
          f"gold={gold_before}->{gold_after}, guilty={guilty_before}->{guilty_after}")

    bel_hearer, _, _ = _belief(conn, hearer_d, court_rumour_did)
    bel_victim, _, _ = _belief(conn, victim_b, court_rumour_did)
    bel_accused, _, _ = _belief(conn, actor_a, court_rumour_did)
    bel_outsider, _, _ = _belief(conn, outsider_e, court_rumour_did)
    # User's rule (WP-TRUTH): acquittal leaves hearsay audience doubting ('heard'),
    # identically for true deeds and tales; outsiders are untouched.
    check("(e.4) acquitted, the court's audience doubts ('heard') (convicted, the tale "
          "stands with them); an outsider who holds the tale still believes it",
          ((bel_hearer == "heard" and bel_victim == "heard")
           if acquitted_e else bel_hearer != "disbelieved")
          and bel_outsider == "believed",
          f"kind={kind_e}, hearer={bel_hearer}, victim={bel_victim}, "
          f"outsider={bel_outsider}, accused={bel_accused!r}")

    presser_slander = _rows(
        conn,
        "MATCH (p:Character {id: $p})-[:INVOLVED_IN {role: 'actor'}]->"
        "(d:Deed {kind: 'slander'}) RETURN d.id",
        {"p": hearer_d},
    )
    starter_slander = _starter_slander()
    check("(e.5) no lie was exposed: the verdict mints no slander, against the "
          "presser or the tale's maker (C5g-1)",
          not presser_slander and len(starter_slander) == slander_before_e
          and not doom.get("slander_id"),
          f"presser_slander={presser_slander}, starter_slander="
          f"{slander_before_e}->{len(starter_slander)}, doom={doom}")

    # ------------------------------------------------------------------
    # (g) FIX-A: worldgen/'certain' knowers are witnesses, not doubters; a lord
    #     who holds the deed without its doer is never taught the doer by a
    #     finding that named no witness who knows him. The find roll is forced
    #     (h01 -> 0: every knower is found) so the buckets are what is tested.
    # ------------------------------------------------------------------
    g_wits = [c for c in cands[4:10] if c]
    if len(g_wits) >= 2:
        real_h01 = om.h01
        om.h01 = lambda key: 0.0
        try:
            def _g_deed(off):
                gd = deeds.record(conn, "theft", actor_a, victim_id=victim_b,
                                  place_id=place_id, fort_id=fort_id,
                                  minute=minute + off)
                conn.execute("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                             "WHERE c.id <> $a DELETE r", {"d": gd, "a": actor_a})
                return gd

            def _g_run(gd):
                mg = {"id": f"g_{gd}", "kind": "look_into", "owner_pid": pid,
                      "officer_cid": spymaster, "deed_id": gd,
                      "start_belief": "heard", "state": "running"}
                om._resolve_look_into(conn, fe._load_state(conn), mg, today + 1)
                recs = [r for _e, r in _word_reports(conn, spymaster)
                        if gd in (r.get("belief") or {})]
                return mg, (recs[-1] if recs else {})

            g1 = _g_deed(40)
            deeds.learn(conn, pid, g1, "told", minute, feel=False, queue=False,
                        belief="heard")
            for w_ in g_wits:
                deeds.learn(conn, w_, g1, "worldgen", minute, feel=False, queue=False)
            mg1, _r1 = _g_run(g1)
            check("(g.1) worldgen knowers are found as witnesses (they were doubters)",
                  bool(mg1.get("witnesses_found"))
                  and set(mg1["witnesses_found"]) <= set(g_wits),
                  f"m={mg1}")

            g2 = _g_deed(41)
            deeds.learn(conn, pid, g2, "saw_unknown", minute, feel=False, queue=False,
                        belief="heard")
            for w_ in g_wits:
                deeds.learn(conn, w_, g2, "saw_unknown", minute, feel=False, queue=False)
            mg2, r2 = _g_run(g2)
            if r2:
                _deliver(conn, pid, spymaster, r2, (today + 1) * 1440 + 700)
            _bel2, via2, _s2 = _belief(conn, pid, g2)
            check("(g.2) a finding naming no witness who knows the doer never names "
                  "him to a lord who holds it without (no deed on the word, "
                  "the lord's edge stays saw_unknown)",
                  not mg2.get("witnesses_found") and bool(r2)
                  and not r2.get("deed_id") and via2 == "saw_unknown"
                  and actor_a not in (r2.get("subjects") or []),
                  f"m={mg2}, rec={r2}, via={via2}")
        finally:
            om.h01 = real_h01


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        traceback.print_exc()
        check("crashed", False)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
