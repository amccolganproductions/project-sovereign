"""
judge_own_cause_probe.py - NO MAN IS JUDGE IN HIS OWN CAUSE (deeds-book Package D).

When a hall case's accused is the soul who would doom it at the moot (the seated
chancellor in `read_out`, `sit_without_judge` or `rise`), the sitting must NOT
doom it and must NOT list it among the sitting's dooms; instead it marks
`detail["hear_next"] = True` via `justice_engine.save_case_detail` so the case
comes before the lord himself, while dooming every other case at the sitting as
before. A second pass over an own-cause case that already carries `hear_next`
leaves it open with a single `hear_next` mark and raises nothing.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe judge_own_cause_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

from db import ages  # noqa: E402
from db import bearer  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import officer_missions as om  # noqa: E402
from db import regency  # noqa: E402
from db import word  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731


def _seat_chancellor(pid, fort, fallback_cid):
    chan = om.seat_holder(conn, pid, "chancellor")
    chair = (ms.chair_of(conn, fort) or {}).get("cid") or ""
    if chan and chair == chan:
        return chan
    for m in de._load_roster(conn, fort) or []:
        cid = m.get("cid") or ""
        if (cid and cid != pid and "Player" not in (m.get("roles") or [])
                and m.get("dob") and not ages.is_minor(int(m.get("age") or 30))):
            ce._appoint_officer(conn, pid, cid, "Chancellor")
            if (ms.chair_of(conn, fort) or {}).get("cid") == cid:
                return cid
    target = chan or fallback_cid
    if target:
        ce._appoint_officer(conn, pid, target, "Chancellor")
    return target


def _seeded_sitting(fort, week, chan):
    ev = ms.seed_day(conn, fort, week)
    s = ms.sitting_of(conn, ev)
    if s and s["detail"].get("chair_id") != chan:
        s["detail"]["chair_id"] = chan
        ms._save_detail(conn, s["id"], s["detail"])
        s = ms.sitting_of(conn, ev)
    return ev, s


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    ms.dismiss_justice(conn, pid)
    regency.end_if_over(conn, pid)
    mp._clear_docket(conn, county)

    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    circle = bearer.close_circle(conn, pid)
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' "
        "RETURN c.id ORDER BY c.id LIMIT 600")]
    strangers = [c for c in people if c not in circle and c not in titled
                 and not je._is_noble(conn, c)]
    if len(strangers) < 6:
        print("SKIP: too few strangers")
        return

    real_seat = om.seat_holder
    seat = word.seat_of(conn, pid)
    real_place, real_trav = word.lord_place, word._lord_travelling
    real_reg, real_under = regency.regent_of, regency.under_regency
    word.lord_place = lambda c, p, locations=None: seat
    word._lord_travelling = lambda c, p: False
    regency.regent_of = lambda c, r: None
    regency.under_regency = lambda c, r: False

    try:
        chan = _seat_chancellor(pid, fort, strangers[0])
        others = [c for c in strangers if c != chan]
        if len(others) < 4:
            print("SKIP: too few strangers beside the chancellor")
            return
        S1, S2, S3, S4 = others[:4]
        stew_fb = real_seat(conn, pid, "steward")
        if not stew_fb or stew_fb in (pid, chan, S3):
            stew_fb = S4
        om.seat_holder = lambda c, ruler, role: (
            chan if ruler == pid and role == "chancellor"
            else (stew_fb if ruler == pid and role == "steward" else real_seat(c, ruler, role)))

        week1 = jm.next_moot_day(mp._today_ord(conn) + 60)
        week2 = week1 + 7
        week3 = week2 + 7

        def hall(key, crime, accused, accuser, minute):
            cid = je.mint_case(conn, key, crime, accused, accuser_id=accuser,
                               fort_id=fort, county_id=county,
                               minted_minute=minute, court="hall",
                               state="accused")
            je.mark_lord_told(conn, cid, minute)
            return cid

        def det(cid):
            return (je.case_of(conn, cid) or {}).get("detail_obj") or {}

        # ---- Sitting 1: sit_without_judge (lord absent) ---------------------
        t1 = (week1 - 2) * 1440 + 600
        own_case = hall("joc_own", "theft", chan, S1, t1)
        other_case = hall("joc_other", "theft", S2, S1, t1 + 1)
        ev1, s1 = _seeded_sitting(fort, week1, chan)
        res1 = ms.sit_without_judge(conn, s1, week1, locations={})
        doomed1 = {d["case_id"] for d in (res1.get("doomed") or [])}
        k_own1 = je.case_of(conn, own_case)
        k_oth1 = je.case_of(conn, other_case)

        check("J1 chancellor's own hall case is NOT settled, has hear_next set, and records no doom",
              k_own1["state"] == "accused"
              and det(own_case).get("hear_next") is True
              and not det(own_case).get("doom")
              and not det(own_case).get("doom_applied")
              and own_case not in doomed1,
              f"state={k_own1['state']} det={det(own_case)} doomed={doomed1}")

        check("J2 ordinary accused's case at the same sitting IS doomed as before",
              k_oth1["state"] == "settled"
              and bool((det(other_case).get("doom") or {}).get("kind"))
              and other_case in doomed1,
              f"state={k_oth1['state']} det={det(other_case)} doomed={doomed1}")

        # ---- Sitting 2: same own-cause case run through a second time -------
        ev2, s2 = _seeded_sitting(fort, week2, chan)
        res2 = ms.sit_without_judge(conn, s2, week2, locations={})
        doomed2 = {d["case_id"] for d in (res2.get("doomed") or [])}
        k_own2 = je.case_of(conn, own_case)
        raw_detail2 = k_own2.get("detail") or ""

        check("J3 second sitting on the same own-cause case: still open, one hear_next, nothing raised",
              k_own2["state"] == "accused"
              and det(own_case).get("hear_next") is True
              and raw_detail2.count('"hear_next"') == 1
              and not det(own_case).get("doom")
              and own_case not in doomed2,
              f"state={k_own2['state']} raw={raw_detail2} doomed={doomed2}")

        # ---- Sitting 3: read_out and rise paths -----------------------------
        mp._clear_docket(conn, county)
        t3 = (week3 - 2) * 1440 + 600
        ri_own = hall("joc_ri_own", "assault", chan, S1, t3 + 1)
        ri_oth1 = hall("joc_ri_o1", "assault", S2, S1, t3 + 2)
        ri_oth2 = hall("joc_ri_o2", "assault", S3, S1, t3 + 3)
        ro_own = hall("joc_ro_own", "theft", chan, S1, t3 + 4)
        ro_oth = hall("joc_ro_oth", "theft", S4, S1, t3 + 5)
        ev3, s3 = _seeded_sitting(fort, week3, chan)

        out_ro = ms.read_out(conn, s3, week3)
        out_ro_again = ms.read_out(conn, ms.sitting_of(conn, ev3), week3)
        ro_ids = {r["case_id"] for r in out_ro}
        res_ri = ms.rise(conn, ms.sitting_of(conn, ev3), week3 * 1440 + 660,
                         locations={}, close_register=False)
        ri_ids = {d["case_id"] for d in (res_ri.get("doomed") or [])}

        check("J4 read_out and rise hold the chancellor's own cause for the lord while dooming others",
              ro_oth in ro_ids and ro_own not in ro_ids and out_ro_again == []
              and je.case_of(conn, ro_oth)["state"] == "settled"
              and je.case_of(conn, ro_own)["state"] == "accused"
              and det(ro_own).get("hear_next") is True
              and not det(ro_own).get("doom")
              and ri_oth1 in ri_ids and ri_oth2 in ri_ids and ri_own not in ri_ids
              and je.case_of(conn, ri_oth1)["state"] == "settled"
              and je.case_of(conn, ri_oth2)["state"] == "settled"
              and je.case_of(conn, ri_own)["state"] == "accused"
              and det(ri_own).get("hear_next") is True
              and not det(ri_own).get("doom"),
              f"ro={ro_ids} ri={ri_ids} ro_own={det(ro_own)} ri_own={det(ri_own)}")

        # ---- J5: doom_one_case with an appointed Justice who is the accused -
        week4 = week3 + 7
        t5 = (week4 - 2) * 1440 + 600
        ms.appoint_justice(conn, pid, S3)
        try:
            k5 = hall("joc_j5_jus", "theft", S3, S1, t5)
            r5 = ms.doom_one_case(conn, je.case_of(conn, k5), S3,
                                  week4 * 1440 + 600, locations={})
            check("J5 doom_one_case with an appointed Justice who is the accused returns {} and holds the case",
                  r5 == {}
                  and je.case_of(conn, k5)["state"] == "accused"
                  and det(k5).get("hear_next") is True
                  and not det(k5).get("doom"),
                  f"res={r5} state={je.case_of(conn, k5)['state']} det={det(k5)}")
        finally:
            ms.dismiss_justice(conn, pid)

        # ---- J6: own_cause_held word once when told; none on repeat; none when untold (still held)
        open_own = lambda: [e for e, _d, w in word._open_items(conn)
                            if w.get("kind") == "own_cause_held"]
        t6 = t5 + 60
        # (a different wrong from the earlier own-cause cases: a word's id is hashed from kind, subject,
        # MINUTE and sentence, and this probe never moves the world clock, so a second "theft" against the
        # same judge would reuse the first word's node here, as it would not across real days)
        k6_told = hall("joc_j6_told", "trespass", chan, S1, t6)
        b6_0 = set(open_own())
        h6_1 = ms._hold_own_cause(conn, je.case_of(conn, k6_told), chan)
        new6_1 = [e for e in open_own() if e not in b6_0]
        h6_2 = ms._hold_own_cause(conn, je.case_of(conn, k6_told), chan)
        new6_2 = [e for e in open_own() if e not in b6_0]

        k6_untold = je.mint_case(conn, "joc_j6_untold", "theft", chan,
                                 accuser_id=S1, fort_id=fort, county_id=county,
                                 minted_minute=t6 + 1, court="hall",
                                 state="accused")
        b6_u = set(open_own())
        h6_u = ms._hold_own_cause(conn, je.case_of(conn, k6_untold), chan)
        new6_u = [e for e in open_own() if e not in b6_u]
        check("J6 own_cause_held sent once when lord_told, never on repeat, never when untold (still held)",
              h6_1 is True and len(new6_1) == 1
              and h6_2 is True and len(new6_2) == 1
              and h6_u is True and len(new6_u) == 0
              and det(k6_untold).get("hear_next") is True
              and je.case_of(conn, k6_untold)["state"] == "accused",
              f"new1={new6_1} new2={new6_2} newU={new6_u} detU={det(k6_untold)}")

        # ---- J7: under a regency, _hold_own_cause returns False -------------
        k7 = hall("joc_j7_reg", "theft", chan, S1, t6 + 10)
        prev_ur = regency.under_regency
        regency.under_regency = lambda c, r: True
        try:
            h7 = ms._hold_own_cause(conn, je.case_of(conn, k7), chan)
        finally:
            regency.under_regency = prev_ur
        check("J7 under a regency _hold_own_cause returns False",
              h7 is False and not det(k7).get("hear_next"),
              f"h7={h7} det={det(k7)}")

        # ---- J9: the LORD presides: a read case whose doomer (the chancellor) is its accused joins the
        # sitting's heard cases (he hears it now), is not doomed by the read-out; left undoomed, the rise
        # holds it again (WP-JUSTICE 11-29)
        mp._clear_docket(conn, county)
        week5 = week4 + 14
        t9 = (week5 - 2) * 1440 + 600
        k9 = hall("joc_j9_lord", "theft", chan, S1, t9)
        ev9, s9 = _seeded_sitting(fort, week5, chan)
        s9["detail"]["heard"], s9["detail"]["read"] = [], [k9]
        ms._save_detail(conn, ev9, s9["detail"])
        s9 = ms.sitting_of(conn, ev9)
        ro9 = ms.read_out(conn, s9, week5, lord_presides=True)
        s9b = ms.sitting_of(conn, ev9)
        check("J9 the lord presiding: the own-cause read case is moved to the heard, not doomed, not held",
              k9 not in {r["case_id"] for r in ro9}
              and k9 in (s9b["detail"].get("heard") or [])
              and k9 not in (s9b["detail"].get("read") or [])
              and je.case_of(conn, k9)["state"] == "accused"
              and not det(k9).get("hear_next"),
              f"ro={ro9} heard={s9b['detail'].get('heard')} read={s9b['detail'].get('read')} det={det(k9)}")
        res9 = ms.rise(conn, s9b, week5 * 1440 + 660, locations={}, close_register=False)
        check("J9b ...and the rise (the lord gave no doom) holds it for him again",
              k9 not in {d["case_id"] for d in (res9.get("doomed") or [])}
              and je.case_of(conn, k9)["state"] == "accused"
              and det(k9).get("hear_next") is True,
              f"res={res9} det={det(k9)}")

        # ---- J10: a STAND-IN for one case: never the accused or a party; the officer named dooms it
        def give(cid_, to):
            d_ = dict(det(cid_))
            d_["judge_for_case"] = to
            d_.pop("hear_next", None)
            je.save_case_detail(conn, cid_, d_)

        mp._clear_docket(conn, county)
        week6 = week5 + 7
        t10 = (week6 - 2) * 1440 + 600
        k10 = hall("joc_j10_sub", "theft", chan, S1, t10)
        c10 = je.case_of(conn, k10)
        ok_acc, ok_party = ms.stand_in_ok(conn, c10, chan), ms.stand_in_ok(conn, c10, S1)
        ok_stew = ms.stand_in_ok(conn, c10, stew_fb)
        give(k10, stew_fb)
        ev10, s10 = _seeded_sitting(fort, week6, chan)
        res10 = ms.sit_without_judge(conn, s10, week6, locations={})
        check("J10 the stand-in: the accused and the accuser may not take it; the steward named dooms it",
              not ok_acc and not ok_party and ok_stew
              and k10 in {d["case_id"] for d in (res10.get("doomed") or [])}
              and je.case_of(conn, k10)["state"] == "settled",
              f"acc={ok_acc} party={ok_party} stew={ok_stew} res={res10} det={det(k10)}")

        # ---- J10b (FIX-A): the parties a stand-in must not be read from the deed only when
        # the charge names its doer, and never its beneficiaries - else leaving an officer out
        # of "Give this case to" names a hidden culprit / beneficiary
        from db import deeds as _dd_pi
        d10b = _dd_pi.record(conn, "theft", S2, victim_id=S1, beneficiary_ids=[stew_fb],
                             fort_id=fort, county_id=county, minute=t10 + 5)
        wrong = ms._party_ids(conn, {"id": "joc_j10b_w", "accused_id": chan,
                                     "accuser_id": S1, "victim_id": "", "deed_id": d10b})
        right = ms._party_ids(conn, {"id": "joc_j10b_r", "accused_id": S2,
                                     "accuser_id": S1, "victim_id": "", "deed_id": d10b})
        check("J10b a charge against another names none of the deed's cast; the right charge "
              "names its doer; a beneficiary is never a party by the deed",
              bool(d10b) and S2 not in wrong and stew_fb not in wrong
              and S2 in right and stew_fb not in right,
              f"wrong={wrong} right={right}")

        # ---- J11: the stand-in is DISMISSED before the sitting: cleared, and the case held for the lord again
        mp._clear_docket(conn, county)
        week7 = week6 + 7
        t11 = (week7 - 2) * 1440 + 600
        k11 = hall("joc_j11_gone", "trespass", chan, S1, t11)
        give(k11, stew_fb)
        _seat_on = om.seat_holder
        om.seat_holder = lambda c, ruler, role: ("" if ruler == pid and role == "steward"
                                                 else _seat_on(c, ruler, role))
        try:
            ev11, s11 = _seeded_sitting(fort, week7, chan)
            res11 = ms.sit_without_judge(conn, s11, week7, locations={})
        finally:
            om.seat_holder = _seat_on
        check("J11 a stand-in no longer an officer at the sitting: cleared, the case held, not doomed",
              k11 not in {d["case_id"] for d in (res11.get("doomed") or [])}
              and je.case_of(conn, k11)["state"] == "accused"
              and not det(k11).get("judge_for_case")
              and det(k11).get("hear_next") is True,
              f"res={res11} det={det(k11)}")

        # ---- J12: the accused JUSTICE (kept in office) - his case given to the chancellor is doomed by him
        ms.appoint_justice(conn, pid, S3)
        try:
            k12 = hall("joc_j12_jus", "theft", S3, S1, t11 + 30)
            c12 = je.case_of(conn, k12)
            ok12_j = ms.stand_in_ok(conn, c12, S3)
            give(k12, chan)
            r12 = ms.doom_one_case(conn, je.case_of(conn, k12), S3, (week7 + 7) * 1440 + 600, locations={})
            check("J12 the justice accused keeps his office; his case, given to the chancellor, is doomed",
                  not ok12_j and bool((r12 or {}).get("kind"))
                  and je.case_of(conn, k12)["state"] == "settled"
                  and ms.justice_of_ruler(conn, pid) == S3,
                  f"okJ={ok12_j} r={r12} det={det(k12)}")
        finally:
            ms.dismiss_justice(conn, pid)

        # ---- J13: the case file's box (cases_api.judge_box) offers the steward, never the accused/accuser
        if (ms.chair_of(conn, fort) or {}).get("cid") == chan:
            import cases_api
            from db import deeds as _dd
            k13 = hall("joc_j13_box", "assault", chan, S1, t11 + 40)
            box = cases_api.judge_box(conn, pid, je.case_of(conn, k13), _dd.viewer_namer(conn, pid))
            offs = {o["cid"] for o in (box or {}).get("offers") or []}
            check("J13 the case file's box: own cause, offers the steward, never the accused or the accuser",
                  bool(box) and box["own_cause"] and stew_fb in offs and chan not in offs and S1 not in offs,
                  f"box={box}")
        else:
            print("SKIP J13: the chancellor is not the chair in this world", flush=True)

        # ---- J14: the LORD presides and the chancellor's own-cause READ case is the ONLY case: it is
        # promoted where the docket is split (seed_day, call_the_moot), so the court IS called (no
        # 'nothing before the court') and the case's accuser is in the cast that is sent for (FIX-B 11-29)
        mp._clear_docket(conn, county)
        week8 = week7 + 21
        t14 = (week8 - 2) * 1440 + 600
        k14 = hall("joc_j14_only", "theft", chan, S1, t14)
        d14 = dict(det(k14))
        d14["chancellor_took"] = t14        # below the forward severity: read, never heard, by moot_split
        je.save_case_detail(conn, k14, d14)
        h14, r14 = ms.split_docket(conn, county)
        ev14, s14 = _seeded_sitting(fort, week8, chan)
        check("J14 (setup) moot_split alone reads the sole case out",
              k14 in r14 and k14 not in h14, f"heard={h14} read={r14}")
        if s14["room_id"] and (ms.chair_of(conn, fort) or {}).get("cid") == chan:
            check("J14 seed_day: the lord sits, so his chancellor's own cause is among the HEARD",
                  k14 in (s14["detail"].get("heard") or [])
                  and k14 not in (s14["detail"].get("read") or []), f"det={s14['detail']}")
            call14 = ms.call_the_moot(conn, fort, s14["abs_minute"] - 30, {})
            s14b = ms.sitting_of(conn, ev14)
            check("J14b call_the_moot calls the court for it, and sends for its accuser",
                  call14 is not None and k14 in (s14b["detail"].get("heard") or [])
                  and S1 in (s14b["detail"].get("cast") or []),
                  f"call={call14} det={s14b['detail']}")
            # the convene's own move (a chair changed after the call): the same helper on a stale split
            stale = dict(s14b["detail"], heard=[], read=[k14])
            moved = ms.lord_hears_own_cause(conn, fort, stale)
            check("J14c the convene's move: a stale read list is moved to the heard before its gate",
                  moved and stale["heard"] == [k14] and stale["read"] == [], f"stale={stale}")
            ms.rise(conn, ms.sitting_of(conn, ev14), week8 * 1440 + 660, locations={}, close_register=False)
        else:
            print("SKIP J14b/c: the keep has no hall to call the court to", flush=True)

        # ---- J15: TAKE IT BACK: a case held for the lord, given to the steward, then taken back, waits on
        # him again (hear_next back, so its Before You card stays); J16: while it is before the LIVE court
        # it may not be given (cases_api.post_judge 409, judge_box None) (FIX-B 11-29)
        if (ms.chair_of(conn, fort) or {}).get("cid") == chan:
            import cases_api
            import parley_session as ps
            from fastapi import HTTPException as _HE
            from db import deeds as _dd
            mp._clear_docket(conn, county)
            k15 = hall("joc_j15_back", "assault", chan, S1, t14 + 30)
            ms._hold_own_cause(conn, je.case_of(conn, k15), chan)
            g15 = cases_api.post_judge(k15, {"cid": stew_fb})
            d15g = dict(det(k15))
            b15 = cases_api.post_judge(k15, {"cid": ""})
            d15b = dict(det(k15))
            check("J15 given: hear_next off, the steward named; taken back: hear_next on, no stand-in",
                  g15.get("ok") and d15g.get("judge_for_case") == stew_fb and not d15g.get("hear_next")
                  and b15.get("ok") and d15b.get("hear_next") is True and not d15b.get("judge_for_case"),
                  f"given={d15g} back={d15b}")
            ps.set_formal(True, chair_id=chan, ev_id="ev_moot_probe_j16", room_id="",
                          mode=ps.MODE_COURT, judge_id=pid)
            ps.set_court([k15], 0, [], k15)
            try:
                try:
                    cases_api.post_judge(k15, {"cid": stew_fb})
                    st16 = 200
                except _HE as exc:
                    st16 = exc.status_code
                box16 = cases_api.judge_box(conn, pid, je.case_of(conn, k15), _dd.viewer_namer(conn, pid))
            finally:
                ps.set_formal(False)
            check("J16 before the live court: it may not be given, and the case file offers no box",
                  st16 == 409 and box16 is None and not det(k15).get("judge_for_case"),
                  f"status={st16} box={box16} det={det(k15)}")
        else:
            print("SKIP J15/J16: the chancellor is not the chair in this world", flush=True)

        # ---- J8: npc_moots dooms an NPC county's case whose appointed justice is accused
        npc_county, npc_fort, npc_lord = mp._npc_seat(conn)
        if npc_county and npc_fort and npc_lord:
            npc_jus = next((c for c in others if c not in (npc_lord, S1)), S2)
            prev_nj = ms.justice_of_ruler(conn, npc_lord)
            ms.appoint_justice(conn, npc_lord, npc_jus)
            try:
                week_npc = jm.next_moot_day(mp._today_ord(conn) + 90)
                t_npc = (week_npc - 2) * 1440 + 600
                k8 = je.mint_case(conn, "joc_j8_npc", "theft", npc_jus,
                                  accuser_id=S1, fort_id=npc_fort,
                                  county_id=npc_county, minted_minute=t_npc,
                                  court="hall", state="accused")
                ms.npc_moots(conn, week_npc)
                k8_after = je.case_of(conn, k8)
                check("J8 npc_moots dooms an NPC county case whose appointed justice is the accused",
                      k8_after["state"] == "settled"
                      and bool((det(k8).get("doom") or {}).get("kind")),
                      f"state={k8_after['state']} det={det(k8)}")
            finally:
                if prev_nj:
                    ms.appoint_justice(conn, npc_lord, prev_nj)
                else:
                    ms.dismiss_justice(conn, npc_lord)
        else:
            print("SKIP J8: no NPC county seat in this world", flush=True)
    finally:
        ms.dismiss_justice(conn, pid)
        om.seat_holder = real_seat
        word.lord_place, word._lord_travelling = real_place, real_trav
        regency.regent_of, regency.under_regency = real_reg, real_under


run()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
