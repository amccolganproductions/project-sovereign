"""Retrenchment and the men who leave (macro-economy M1a) - ruler_ai.retrench_*, wages_pay.process_arrears_quits,
household_roles.release_role, seekers.leave_service, npc_debt's departure count.

Verifies, on a world COPY, with a real NPC lord, his real council and a real kinsman's page:
1. THE LADDER. A lord whose chest stays under his reserve is untouched for two months; the third opens
   state["retrenched"][top] and takes ONE step a month in the D3 order: (1) the attendants of kin other than
   his consort and heir are released (no replacement queued, the heir's page kept, each departure recorded by
   seekers.leave_service); (2) the kin portions are paid pro rata to the chest against the reserve; (3) the
   weakest NON-KIN councillor is unseated, never the steward. A fourth month takes no further step.
2. THE BILL FALLS (R5). wages_pay.read_book: the household bill after the council step is lower than before it.
3. NO REFILL WHILE RETRENCHED AND UNDER RESERVE (R6). fill_marshals, acute_reviews, ensure_council,
   ensure_noble_attendants and ensure_fort_household_roles all leave the empty seats and posts alone.
4. RECOVERY. A chest at reserve + 6 months of the bill for 3 months clears the record (and the departures are
   marked replaced); the empty seats are refilled or ensure_council fills them.
5. THE MAN'S CHOICE. An unpaid councillor owed 3 months at opinion <= -20 quits and leave_service records him;
   a man at -10, or owed only 2 months, stays.
6. npc_debt's `deserted` equals the real departure count once the seekers store exists; a world without the
   store keeps the legacy counter.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe retrench_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402,F401
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="retrench_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "retrench_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


# --------------------------------------------------------------------------- helpers

def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def set_chests(conn, tids, pence):
    for t in tids:
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": t, "g": int(pence)})


def set_opinion(conn, a, b, score):
    r = rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
             {"a": a, "b": b})
    if r:
        conn.execute("MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) SET o.score = $s",
                     {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": a, "b": b, "s": int(score)})


def role_state(conn, cid):
    r = rows(conn, "MATCH (c:Character {id: $i}) RETURN c.roles, coalesce(c.serves_cid, ''), "
                   "coalesce(c.council_of, '')", {"i": cid})
    return (list(r[0][0] or []), r[0][1], r[0][2]) if r else ([], "", "")


def month_date(d0, n):
    y, m = d0.year, d0.month + n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return datetime.date(y, m, 1)


def build_ctx(conn, fe, d, state):
    """The month's ctx as finance_engine._run_month hands it to the ruler AI (ruler_ai_probe's own)."""
    from db import finance_sweep as fsw
    titles, lieges, demesne = fe._bulk_world(conn)
    county_blobs = {}
    for tid, drow in demesne.items():
        if drow.get("county"):
            county_blobs[drow["county"]] = fsw._blob(drow)
    by_holder = {}
    for t in sorted(titles.values(), key=lambda t: t["id"]):
        if t["holder"]:
            by_holder.setdefault(t["holder"], []).append(t)
    for holder, held in by_holder.items():
        top = max(held, key=lambda t: fe._TIER_ORDER.get(t["tier"], 0))
        tier_n = fe.fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        wages, _heads = fe._wage_quota(tier_n)
        wages += fe.herald_wage(conn, holder)
        top["_wages"] = wages
        top["_lights"] = fe.fm.lighting_cost(tier_n, d.month)
    return {"titles": titles, "lieges": lieges, "demesne": demesne,
            "gold_delta": {tid: 0 for tid in titles}, "county_blobs": county_blobs,
            "module_stmts": [], "state": state, "day": d, "today_ord": d.toordinal()}


def pick_lord(conn, fe, ra, ce, om, hr, pid):
    """An NPC lord of one Count title with a seat fort, two non-kin lay councillors besides the steward,
    a living kinsman who is neither his consort nor his heir, and a free commoner to be that kinsman's page."""
    titles, _lieges, demesne = fe._bulk_world(conn)
    by_holder = {}
    for tid in sorted(titles):
        t = titles[tid]
        if t.get("holder") and not t.get("is_player") and t["holder"] != pid:
            by_holder.setdefault(t["holder"], []).append(t)
    tried = 0
    for holder in sorted(by_holder):
        held = by_holder[holder]
        if len(held) != 1 or held[0]["tier"] != "Count" or held[0]["id"] not in demesne:
            continue
        top = held[0]
        county = demesne[top["id"]].get("county")
        fort = ra._ruler_seat_fort(conn, holder, county)
        if not county or not fort:
            continue
        protected = ra._protected_attendant_charges(conn, holder, top["id"])
        kin = ra._ruler_kin_ids(conn, holder)
        charges = [c for c in sorted(kin - protected) if rows(
            conn, "MATCH (c:Character {id: $i}) WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"i": c})]
        if not charges:
            continue
        tried += 1
        if tried > 25:
            break
        ce.ensure_council(conn, holder)
        seated = {}
        for seat in ra.RETRENCH_COUNCIL_SEATS + ("steward",):
            c = om.seat_holder(conn, holder, seat)
            if c:
                seated[seat] = str(c)
        non_kin = [s for s in ra.RETRENCH_COUNCIL_SEATS if seated.get(s) and seated[s] not in kin]
        if len(non_kin) < 2 or not seated.get("steward") or seated["steward"] in kin:
            continue
        return holder, top, county, fort, charges, protected, kin
    return None


def run(conn):
    from db import council_engine as ce
    from db import death_engine as de
    from db import drama_engine as dr
    from db import econ, finance_engine as fe, household_generator as hg, household_roles as hr
    from db import lieges, npc_debt, officer_missions as om, portions as pt, seekers as sk, skills
    from db import ruler_ai as ra
    from db import wages_pay as wp

    ph.wire(conn)
    pid = lieges.player_id(conn)
    w_ord, w_date = econ.world_date(conn)
    hg._ensure_serves_column(conn)

    got = pick_lord(conn, fe, ra, ce, om, hr, pid)
    check("0 setup: the world offers an NPC Count with a council, a kinsman to attend and a free page", bool(got))
    if not got:
        return
    lord, top, county, fort, charges, protected, kin = got
    tid = top["id"]
    held_tids = [tid]
    kin_charge = charges[0]
    free = rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                      "AND coalesce(c.council_of, '') = '' AND coalesce(c.serves_cid, '') = '' "
                      "AND coalesce(c.is_noble, false) = false RETURN c.id ORDER BY c.id LIMIT 80")
    free = [r[0] for r in free if r[0] not in kin and r[0] != pid]
    page_kin, page_heir = free[0], free[1]
    heir = sorted(p for p in protected if p != lord and p not in hr._spouses_of(conn, lord))
    heir_cid = heir[0] if heir else None
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Household', 'Page'], c.serves_cid = $s",
                 {"c": page_kin, "s": kin_charge})
    if heir_cid:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Household', 'Page'], "
                     "c.serves_cid = $s", {"c": page_heir, "s": heir_cid})
    check("0 setup: the kinsman's page is in service and he is neither consort nor heir",
          role_state(conn, page_kin)[1] == kin_charge and kin_charge not in protected)

    # finding 4: a ruler's own kinsman serving as a page to another kinsman is not hired help
    kin_page = next((k for k in sorted(kin) if k not in (lord, kin_charge, pid, page_kin, page_heir)
                     and rows(conn, "MATCH (c:Character {id: $i}) WHERE coalesce(c.is_dead, false) = false "
                                    "AND NOT 'Player' IN c.roles RETURN c.id", {"i": k})), None)
    if kin_page:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Household', 'Page'], "
                     "c.serves_cid = $s", {"c": kin_page, "s": kin_charge})
    else:
        print("NOTE 1c2 will skip: this lord has no second kinsman to serve as a page")

    seated0 = {s: str(om.seat_holder(conn, lord, s) or "") for s in ra.RETRENCH_COUNCIL_SEATS + ("steward",)}
    steward0 = seated0["steward"]
    non_kin = [(s, seated0[s]) for s in ra.RETRENCH_COUNCIL_SEATS if seated0[s] and seated0[s] not in kin]
    csk = skills.skills_of(conn, [c for _s, c in non_kin])
    weakest = min(non_kin, key=lambda sc: (int((csk.get(sc[1]) or {}).get(skills.SEAT_SKILL[sc[0]], 0)), sc[0], sc[1]))

    st = {}
    d0 = month_date(w_date, 1)
    queue_len = lambda: len((dr._fort_blob(conn, fort).get("pending_hire_queue")) or [])  # noqa: E731
    q0 = queue_len()

    def run_month(n, pence):
        set_chests(conn, held_tids, pence)
        d = month_date(d0, n)
        ctx = build_ctx(conn, fe, d, st)
        res = ra.month(conn, ctx)
        descs = [x for x in res["descriptors"] if str(x.get("kind", "")).startswith("retrench")
                 and x.get("ruler") == lord]
        ra.after_commit(conn, st, {"descriptors": descs}, d)
        fe._save_state(conn, st)           # finance_engine saves the state after the AI's after-commit
        return d, descs

    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    spec = {"holder": lord, "title": tid, "is_player": False, "tier_n": fe.fm.HOUSEHOLD_TIER.get(top["tier"], 2),
            "seat": fort, "county": county, "line": {}, "knights_billed": False, "guard_delta": 0,
            "guard_quota": 0}

    def bill():
        p = wp.read_book(conn, st, est, [spec])[lord]
        return int(p["quota_base"]) + int(p["adjust"]), p

    # ---- 1 the ladder
    d, descs = run_month(0, 0)
    d, descs2 = run_month(1, 0)
    check("1a two months under the reserve open no record and release no one",
          not ra.is_retrenched(st, tid) and not descs and not descs2
          and role_state(conn, page_kin)[1] == kin_charge, str(st.get("retrenched")))
    bill0, plan0 = bill()
    d, descs = run_month(2, 0)
    rec = (st.get("retrenched") or {}).get(tid) or {}
    check("1b the third month under reserve opens state['retrenched'][top] with ONE step: the attendants",
          rec.get("steps") == ["attendants"] and rec.get("ruler") == lord and rec.get("under") is True
          and len(descs) == 1, str(rec))
    roles_p, serves_p, _co = role_state(conn, page_kin)
    check("1c the kinsman's page is released (no Page title, serves nobody) and no replacement hire is queued",
          "Page" not in roles_p and serves_p == "" and queue_len() == q0, f"{roles_p} {serves_p} q {q0}->{queue_len()}")
    if kin_page:
        r_kp = role_state(conn, kin_page)
        check("1c2 a ruler's own kinsman serving as a page is NOT released (kin are not hired help) "
              "and is not recorded as a seeker",
              "Page" in r_kp[0] and r_kp[1] == kin_charge and kin_page not in (st.get(sk.STORE_KEY) or {}),
              str(r_kp))
    if heir_cid:
        r_h = role_state(conn, page_heir)
        check("1d the heir's page is kept", "Page" in r_h[0] and r_h[1] == heir_cid, str(r_h))
    sk_rec = (st.get(sk.STORE_KEY) or {}).get(page_kin) or {}
    check("1e seekers.leave_service recorded the page against the lord's top title, why retrenched",
          sk_rec.get("lord") == lord and sk_rec.get("top") == tid and sk_rec.get("why") == "retrenched"
          and sk.departure_count(st, lord_cid=lord, top_tid=tid) >= 1, str(sk_rec))
    check("1f the council is untouched in step 1",
          all(str(om.seat_holder(conn, lord, s) or "") == c for s, c in seated0.items()))
    bill1, _p1 = bill()
    check("1g the household bill does not rise when the attendants go (R5)", bill1 <= bill0, f"{bill0} -> {bill1}")

    # portions: before step 2 the avail is untouched
    pbook = pt.read_book(conn, st, d)
    pplan = (pbook.get("plans") or {}).get(lord)
    reserve = int(rec.get("reserve") or 0)
    check("1h before step 2 the kin portions are paid from the chest as it stands",
          ra.retrenched_portions_avail(st, tid, 100) == 100 and reserve > 0, f"reserve {reserve}")

    d, descs = run_month(3, 0)
    rec = st["retrenched"][tid]
    check("1i the fourth month takes step 2: the portions", rec["steps"] == ["attendants", "portions"], str(rec))
    # the reserve is re-reckoned from the bill each month, so judge step 2 by the record as it now stands
    reserve = int(rec.get("reserve") or reserve)
    avail = max(2, min(reserve, 10 ** 6) // 2)
    want = avail * avail // reserve
    check("1j portions are paid pro rata to the chest against the reserve (avail^2 / reserve)",
          ra.retrenched_portions_avail(st, tid, avail) == want < avail
          and ra.retrenched_portions_avail(st, tid, reserve) == reserve
          and ra.retrenched_portions_avail(st, tid, 2 * reserve) == 2 * reserve,
          f"{ra.retrenched_portions_avail(st, tid, avail)} vs {want}")
    if pplan and pplan.get("kin"):
        due = pt.total_due(pplan, st)
        a2 = max(2, min(reserve, due) // 2)
        o1, o2 = pt.new_out(), pt.new_out()
        raw = pt.settle(pplan, a2, st, "2000-01", o1)
        cut = pt.settle(pplan, ra.retrenched_portions_avail(st, tid, a2), st, "2000-01", o2)
        check("1k the kin really receive less through portions.settle when the chest is short of the reserve",
              cut < raw and cut == sum(o2["credits"].values()), f"{raw} vs {cut}")
    else:
        print("NOTE 1k skipped: this lord has no kin on a portion")
    import inspect as _insp
    _src_fe = _insp.getsource(fe._run_month)
    _i_pt = _src_fe.find("_pt.settle(\n                    _pplan, _avail_pt")
    check("1k2 finance_engine._run_month passes an NPC head's portions avail through retrenched_portions_avail "
          "(the player's waterfall settles the exact debit and is left alone)",
          _i_pt > 0 and "retrenched_portions_avail(state, top[\"id\"]" in _src_fe[max(0, _i_pt - 400):_i_pt])

    d, descs = run_month(4, 0)
    rec = st["retrenched"][tid]
    gone_seat, gone_cid = weakest
    check("1l the fifth month takes step 3: the council", rec["steps"] == ["attendants", "portions", "council"], str(rec))
    check("1m the weakest NON-KIN councillor is unseated, by the existing door",
          not om.seat_holder(conn, lord, gone_seat) and role_state(conn, gone_cid)[2] != lord,
          f"{gone_seat} {gone_cid} -> {om.seat_holder(conn, lord, gone_seat)}")
    check("1n every other seat is as it was, and the STEWARD is never the one",
          om.seat_holder(conn, lord, "steward") == steward0
          and all(str(om.seat_holder(conn, lord, s) or "") == c
                  for s, c in seated0.items() if s != gone_seat), str(seated0))
    check("1o the unseated man is recorded as a departure (retrenched)",
          ((st.get(sk.STORE_KEY) or {}).get(gone_cid) or {}).get("why") == "retrenched")
    check("1o2 the seat step 3 cut is recorded on the retrenched record (recovery refills exactly it)",
          (st["retrenched"][tid].get("cut_seats") or []) == [gone_seat], str(st["retrenched"][tid]))
    bill3, _p3 = bill()
    check("1p the next month's household bill FALLS once the seat is empty (R5)", bill3 < bill1,
          f"{bill1} -> {bill3} (seat {gone_seat})")
    d, descs = run_month(5, 0)
    check("1q a sixth month under reserve takes no further step and unseats no one else",
          st["retrenched"][tid]["steps"] == ["attendants", "portions", "council"] and not descs,
          str(st["retrenched"][tid]))

    # ---- 3 no refill while retrenched and under reserve
    d_ord = d.toordinal()
    for seat in ("marshal", "steward"):
        h = om.seat_holder(conn, lord, seat)
        if h:
            ce.dismiss_officer(conn, lord, seat, cid=h, insult=False, grace=False, day=d_ord, state=st)
    check("3 setup: the marshal and steward seats are empty", not om.seat_holder(conn, lord, "marshal")
          and not om.seat_holder(conn, lord, "steward"))
    check("3a court_paused: retrenched and under reserve", ra.court_paused(conn, lord) and ra.fort_paused(conn, fort))
    ra.fill_marshals(conn, st, [{"ruler": lord, "top": tid}], d_ord)
    check("3b fill_marshals seats no marshal", not om.seat_holder(conn, lord, "marshal"))
    ra.acute_reviews(conn, st, [{"ruler": lord, "top": tid, "why": "probe"}], d_ord, budget=3)
    check("3c acute_reviews STILL seats a steward (the steward is never paused: he brings the chest back)",
          bool(om.seat_holder(conn, lord, "steward")))
    check("3d ensure_council seats no one else while paused (no marshal; the steward already sits)",
          not any("Marshal" in str(m) for m in (ce.ensure_council(conn, lord) or []))
          and not om.seat_holder(conn, lord, "marshal"))
    check("3e ensure_noble_attendants binds no page", hg.ensure_noble_attendants(conn, fort) == 0
          and role_state(conn, page_kin)[1] == "")
    check("3f ensure_fort_household_roles re-seats no attendant", hr.ensure_fort_household_roles(conn, fort) == 0
          and role_state(conn, page_kin)[1] == "")
    st["retrenched"][tid]["under"] = False
    fe._save_state(conn, st)
    check("3g ... the pause lifts the moment the chest is no longer under the reserve",
          not ra.court_paused(conn, lord) and not ra.fort_paused(conn, fort))
    st["retrenched"][tid]["under"] = True
    fe._save_state(conn, st)

    # ---- 4 recovery
    big = 10 ** 8
    d, descs = run_month(6, big)
    d, descs = run_month(7, big)
    check("4a two rich months do not clear the record", ra.is_retrenched(st, tid), str(st.get("retrenched")))
    d, descs = run_month(8, big)
    check("4b the third month at reserve + 6 months of the bill clears the record",
          not ra.is_retrenched(st, tid), str(st.get("retrenched")))
    check("4c the departures are marked replaced (the court took its people back)",
          sk.departure_count(st, lord_cid=lord, top_tid=tid) == 0)
    check("4c2 recovery itself refills the seat step 3 cut (no separate ensure pass needed)",
          bool(om.seat_holder(conn, lord, gone_seat)), gone_seat)
    # finding 3: chaplain / captain seats cut by retrenchment come back through recovery
    cut_extra = []
    for s_x in ("chaplain", "captain"):
        h_x = om.seat_holder(conn, lord, s_x)
        if h_x and str(h_x) not in kin:
            ce.dismiss_officer(conn, lord, s_x, cid=h_x, insult=False, grace=False, day=d.toordinal(), state=st)
            cut_extra.append(s_x)
    if cut_extra:
        st.setdefault("retrenched", {})[tid] = {"since": d.toordinal(), "steps": list(ra.RETRENCH_STEPS),
                                                "ruler": lord, "under": False, "reserve": 1,
                                                "cut_seats": list(cut_extra)}
        ra._refill_recovered_court(conn, st, lord, tid, county, d.toordinal())
        check("4c3 recovery refills the chaplain / captain seats that were cut",
              all(om.seat_holder(conn, lord, s_x) for s_x in cut_extra), str(cut_extra))
    else:
        print("NOTE 4c3 skipped: this lord has no non-kin chaplain or captain to cut")
    ce.ensure_council(conn, lord)
    check("4d the empty seats are filled again (from the court, or by the ensure path now unpaused)",
          bool(om.seat_holder(conn, lord, "marshal")) and bool(om.seat_holder(conn, lord, "steward")))

    # ---- 5 the man's choice
    d_ord = d.toordinal()
    _all_seats = ("chancellor", "marshal", "spymaster", "chaplain", "captain", "steward")
    sitting = [(s, str(om.seat_holder(conn, lord, s) or "")) for s in _all_seats]
    sitting = [(s, c) for s, c in sitting if c and c not in kin]
    if len(sitting) < 3:
        # On an unplayed world an unvisited NPC fort holds only the lord's
        # noble kin, so Section 4's recovery refills empty lay seats with kin.
        # Seat fresh non-kin councillors for Section 5's wage-arrears test.
        for s_fill in ("chancellor", "marshal", "spymaster", "steward"):
            if len(sitting) >= 3:
                break
            cur_h = str(om.seat_holder(conn, lord, s_fill) or "")
            if cur_h and cur_h not in kin:
                continue
            if cur_h:
                ce.dismiss_officer(conn, lord, s_fill, cid=cur_h,
                                   insult=False, grace=False, day=d_ord, state=st)
            ce.mint_replacement(conn, lord, s_fill, f"probe5_{s_fill}", day=d_ord)
            sitting = [(s, str(om.seat_holder(conn, lord, s) or "")) for s in _all_seats]
            sitting = [(s, c) for s, c in sitting if c and c not in kin]
    check("5 setup: three non-kin councillors to be owed wages", len(sitting) >= 3, str(sitting))
    if len(sitting) >= 3:
        (s_q, c_q), (s_k, c_k), (s_y, c_y) = sitting[:3]
        for c, months, op in ((c_q, 3, -25), (c_k, 3, -10), (c_y, 2, -25)):
            st.setdefault("wage_arrears", {})[c] = {"by": lord, "owed": 300, "months": months, "last": "2000-01"}
            set_opinion(conn, c, lord, op)
        quits = wp.process_arrears_quits(conn, st, day=d_ord)
        check("5a only the man owed 3 months at opinion -25 quits", quits == [c_q], str(quits))
        check("5b he is out of the seat, with his arrears still owed",
              not om.seat_holder(conn, lord, s_q) and role_state(conn, c_q)[2] != lord
              and st["wage_arrears"][c_q]["owed"] == 300)
        check("5c seekers.leave_service recorded him as unpaid",
              ((st.get(sk.STORE_KEY) or {}).get(c_q) or {}).get("why") == "unpaid")
        check("5d the man at -10 and the man owed only 2 months stay in their seats",
              om.seat_holder(conn, lord, s_k) == c_k and om.seat_holder(conn, lord, s_y) == c_y)
        check("5e a second pass does not make him quit twice", wp.process_arrears_quits(conn, st, day=d_ord) == [])
        cands_q = {s_: [c["cid"] for c in ce.appoint_candidates(conn, lord, s_, day=d_ord, state=st,
                                                                cap=10 ** 6)["candidates"]] for s_ in ce.SEATS}
        check("5f the man who quit is on the let-go list, and NO auto path offers him back for ANY seat",
              c_q in ce._let_go_of(conn, lord, st) and all(c_q not in v for v in cands_q.values()),
              str(ce._let_go_of(conn, lord, st)))
        ra.acute_reviews(conn, st, [{"ruler": lord, "top": tid, "why": "probe"}], d_ord, budget=3)
        ra.fill_marshals(conn, st, [{"ruler": lord, "top": tid}], d_ord)
        ce.ensure_council(conn, lord)
        check("5g the same day he sits nowhere on the board again",
              all(om.seat_holder(conn, lord, s_) != c_q for s_ in ce.SEATS))

        # ---- 6 npc_debt counts real souls
        npc_debt.settle(st, tid, 0, 0, 0, 0, 0, d_ord, holder=lord, short=0)
        real = sk.departure_count(st, lord_cid=lord, top_tid=tid)
        check("6a npc_debt's deserted equals the real departure count", real == 1
              and st["npc_debt"][tid]["deserted"] == real == npc_debt.deserted_of(st, tid), str(st.get("npc_debt")))
        sk.leave_service(conn, st, c_k, lord, "deserted", d_ord)
        npc_debt.settle(st, tid, 0, 0, 0, 0, 0, d_ord, holder=lord, short=0)
        check("6b ... and moves with it (a second man leaves)", st["npc_debt"][tid]["deserted"] == 2
              == sk.departure_count(st, lord_cid=lord, top_tid=tid))
    # ---- 7 the dead never sit (_mint_officer's salt loop)
    sp_seat = ce._ruler_seat(conn, lord)
    m_a = ce._mint_officer(conn, lord, sp_seat, "Probe Corpse", (None, None, None))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": m_a})
    m_b = ce._mint_officer(conn, lord, sp_seat, "Probe Corpse", (None, None, None))
    dead_b = (rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": m_b})[0][0]
              if m_b else True)
    check("7a a dead deterministic councillor is skipped: a NEW living man is minted, the corpse is not seated",
          bool(m_a) and bool(m_b) and m_b != m_a and not dead_b, f"{m_a} {m_b}")
    legacy = {npc_debt.STORE_KEY: {"t_old": dict(npc_debt._new_rec(), status=npc_debt.BANKRUPT, holder="x")}}
    npc_debt.settle(legacy, "t_old", 0, 0, 0, 0, 0, d_ord, holder="x", short=10)
    check("6c an old world with no seekers store keeps the legacy counter (a bankrupt month: one man leaves)",
          sk.STORE_KEY not in legacy and legacy["npc_debt"]["t_old"]["deserted"] == 1,
          str(legacy))


if __name__ == "__main__":
    sys.exit(main())
