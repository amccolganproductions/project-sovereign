"""
face_press_probe.py - PRESSING A CASE AGAINST A FACE (user, 2026-10-11).

A witness who SAW a stranger do a crime ('saw_unknown': catch_sneaker, the
doer unnamed to them) could never press: a case needs an accused. Now:

  A. The witness presses against the face: the case is minted (or an
     unidentified theft's faceless 'moot' case is given its accused) against
     the TRUE doer, detail.by_face, the witness the accuser, before the lord's
     moot ('hall'). The press odds are deeds.witness_choice's own die,
     untouched; a saw_unknown witness's other picks fall to silence.
  B. The court cannot SUMMON a face: moot_session.cast_of leaves a by-face
     accused out (the witness is still called).
  C. The hearing: doer in the hall -> identified (the witness KNOWS_NAME him,
     the deed is known by sight, by_face stays for the oath rule); absent ->
     put off ('hear it next week'); the third put-off lapses the case
     (the grievance's own 'lapsed' state). The arithmetic moot (doom_at_sitting)
     does the same by the doer's presence under the fort's roof.
  D. A face-only charge needs ONE FEWER oath-helper (min 1).
  E. The PLAYER as the witness presses a saw_unknown deed the same way.
  F. A noble doer is NOT flagged (the shire hears it as any named charge).
  G. The witness's own deed line reads a descriptor once pressed (never the
     name, never 'someone'), and the name after identification.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe face_press_probe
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

from db import deed_witness  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import name_knowledge as nk  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731


def forget(a, b):
    for x, y in ((a, b), (b, a)):
        try:
            conn.execute("MATCH (p:Character {id: $a})-[r:KNOWS_NAME]->"
                         "(q:Character {id: $b}) DELETE r", {"a": x, "b": y})
        except Exception:
            pass


def name_of(cid):
    return rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})[0][0]


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    mp._clear_docket(conn, county)
    commoners = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_noble, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 30")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in commoners if c not in titled]
    if len(commoners) < 8:
        print("SKIP: too few commoners")
        return
    DOER, WIT, VICTIM, DOER2, WIT2, DOER3, WIT3, DOER4 = commoners[:8]
    now = mp._today_ord(conn) * 1440 + 600
    t0 = now - 3 * 1440

    # ---- A. the press -----------------------------------------------------
    print("\nA. the press against a face")
    forget(WIT, DOER)
    did = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                       county_id=county, minute=t0, crime_key="theft",
                       deed_id="fp_deed1")
    # the production shape: the catch minted a faceless 'moot' case
    ev_case = je.mint_from_caught(conn, "fp_ev1", DOER, WIT, fort, t0, False,
                                  deed_id=did)
    deeds.learn(conn, WIT, did, "saw_unknown", t0, feel=False, queue=False)
    before = je.case_of(conn, ev_case)
    check("A0 stage: the catch left a case against nobody",
          bool(before) and before["accused_id"] == ""
          and before["state"] == "moot", str(before))
    line0 = deeds.render_known(conn, WIT, deeds.get(conn, did),
                               "saw_unknown", now)
    check("A1 unpressed, the saw_unknown line still reads 'someone'",
          "someone" in line0 and name_of(DOER) not in line0, line0)
    pick = deeds.witness_choice(conn, WIT, deeds.get(conn, did))
    forced = deed_witness.resolve(conn, WIT, "fp_nonexistent", t0)
    check("A2 witness_choice rolls as ever (a valid choice)",
          pick in deeds.CHOICES and forced["choice"] is None, str(pick))
    tell = deed_witness.resolve(conn, WIT, did, t0, choice="tell")
    check("A3 a saw_unknown witness's tell falls to silence",
          tell["choice"] == "silent", str(tell))
    res = deed_witness.resolve(conn, WIT, did, t0 + 1, choice="press")
    cid = res.get("case_id")
    k = je.case_of(conn, cid) if cid else None
    check("A4 the press lands on the faceless case (same id)",
          cid == ev_case, f"{cid} vs {ev_case}")
    check("A5 ...against the TRUE doer, by_face, the witness accusing",
          bool(k) and k["accused_id"] == DOER and k["accuser_id"] == WIT
          and (k["detail_obj"] or {}).get("by_face") is True, str(k))
    check("A6 ...before the lord's moot, on the docket",
          bool(k) and k["court"] == "hall" and k["state"] == "accused",
          str(k))
    line1 = deeds.render_known(conn, WIT, deeds.get(conn, did),
                               "saw_unknown", now)
    check("A7 pressed, the witness's line is a descriptor (no name, "
          "no 'someone')", name_of(DOER) not in line1 and "someone" not in
          line1 and line1.startswith("You saw a"), line1)

    # a deed with NO case at all: the press mints it
    forget(WIT2, DOER2)
    did2 = deeds.record(conn, "trespass", DOER2, victim_id=VICTIM,
                        fort_id=fort, county_id=county, minute=t0,
                        crime_key="trespass", deed_id="fp_deed2")
    deeds.learn(conn, WIT2, did2, "saw_unknown", t0, feel=False, queue=False)
    c2 = deeds.press(conn, WIT2, did2, t0 + 2)
    k2 = je.case_of(conn, c2) if c2 else None
    check("A8 a deed with no case: the press MINTS it by face",
          bool(k2) and k2["accused_id"] == DOER2
          and k2["detail_obj"].get("by_face") is True
          and k2["state"] == "accused" and k2["court"] == "hall", str(k2))

    # a NAMED press is untouched
    forget(WIT3, DOER3)
    nk.ensure_knows_name(conn, WIT3, DOER3, "probe", t0)
    did3 = deeds.record(conn, "theft", DOER3, victim_id=VICTIM, fort_id=fort,
                        county_id=county, minute=t0 + 7, crime_key="theft",
                        deed_id="fp_deed3")
    deeds.learn(conn, WIT3, did3, "saw", t0 + 7, feel=False, queue=False)
    c3 = deeds.press(conn, WIT3, did3, t0 + 8)
    k3 = je.case_of(conn, c3) if c3 else None
    check("A9 a named press is not by_face", bool(k3)
          and not k3["detail_obj"].get("by_face")
          and k3["accused_id"] == DOER3, str(k3))

    # ---- D. oaths ---------------------------------------------------------
    print("\nD. the oath rule")
    base = int(jm.classify("theft")["oaths"])
    check("D1 a named theft needs the crime's full count",
          je.oaths_needed(k3) == base, f"{je.oaths_needed(k3)} vs {base}")
    check("D2 a by-face theft needs one fewer",
          je.oaths_needed(k) == max(1, base - 1),
          f"{je.oaths_needed(k)} vs {base}")
    one = jm.classify("trespass")["oaths"]
    check("D3 never below 1", je.oaths_needed(k2) == max(1, int(one) - 1)
          and je.oaths_needed(k2) >= 1, str(je.oaths_needed(k2)))

    # ---- B. the cast ------------------------------------------------------
    print("\nB. the court does not summon a face")
    d_ord = jm.next_moot_day(mp._today_ord(conn) + 30)
    ev = ms.seed_day(conn, fort, d_ord)
    sitting = ms.sitting_of(conn, ev)
    det = sitting["detail"]
    det["heard"] = [cid, c3]
    ms._save_detail(conn, ev, det)
    cast = ms.cast_of(conn, ms.sitting_of(conn, ev))
    got = {m["cid"]: m["role"] for m in cast}
    check("B1 the by-face accused is NOT in the cast", DOER not in got,
          str(got))
    check("B2 the witness (accuser) IS called", got.get(WIT) == "accuser",
          str(got))
    check("B3 a named accused still is", got.get(DOER3) == "accused",
          str(got))
    kk = je.case_of(conn, cid)
    kd = kk["detail_obj"]
    kd["face_identified"] = True
    kk["detail_obj"] = kd
    je._save_case_detail(conn, kk)
    got2 = {m["cid"] for m in ms.cast_of(conn, ms.sitting_of(conn, ev))}
    check("B4 once identified he is summoned like any accused",
          DOER in got2, str(got2))
    kd.pop("face_identified")
    je._save_case_detail(conn, kk)

    # ---- C. the hearing ---------------------------------------------------
    print("\nC. the hearing")
    hall = sitting["room_id"]
    k = je.case_of(conn, cid)
    out = je.face_hearing(conn, k, False, now)
    k = je.case_of(conn, cid)
    check("C1 doer absent: put off, hear-it-next-week, still before the "
          "court", out["state"] == "put_off"
          and k["detail_obj"].get("hear_next") is True
          and k["detail_obj"].get("face_put_offs") == 1
          and k["state"] == "accused", f"{out} {k}")
    check("C2 ...and not named to the witness",
          not nk.knows_name(conn, WIT, DOER))
    out = je.face_hearing(conn, k, False, now + 1440 * 7)
    k = je.case_of(conn, cid)
    out3 = je.face_hearing(conn, k, False, now + 1440 * 14)
    k = je.case_of(conn, cid)
    check("C3 the third put-off lapses it (the grievance's own state)",
          out["state"] == "put_off" and out3["state"] == "lapsed"
          and k["state"] == "lapsed", f"{out} {out3} {k['state']}")
    # a lapsed matter can be pressed afresh (deeds.press revives lapsed)
    c_again = deeds.press(conn, WIT, did, now + 1440 * 15)
    k = je.case_of(conn, cid)
    check("C4 pressed afresh it is back before the court, put-offs reset",
          c_again == cid and k["state"] == "accused"
          and k["detail_obj"].get("face_put_offs") == 0, str(k))
    # identified
    out = je.face_hearing(conn, k, True, now + 1440 * 16)
    k = je.case_of(conn, cid)
    check("C5 doer in the hall: identified", out["state"] == "identified",
          str(out))
    check("C6 ...the witness now KNOWS_NAME him (via moot)",
          nk.knows_name(conn, WIT, DOER))
    via = rows("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->"
               "(b:Character {id: $b}) RETURN r.via", {"a": WIT, "b": DOER})
    check("C7 ...via 'moot'", bool(via) and via[0][0] == "moot", str(via))
    check("C8 ...by_face stays true for the oath rule, hearing proceeds",
          k["detail_obj"].get("by_face") is True
          and k["detail_obj"].get("face_identified") is True
          and k["state"] == "accused"
          and je.oaths_needed(k) == max(1, base - 1)
          and not je.face_pending(k), str(k["detail_obj"]))
    line2 = deeds.render_known(conn, WIT, deeds.get(conn, did),
                               deeds.via_of(conn, WIT, did), now)
    check("C9 the witness's line now carries the NAME",
          name_of(DOER) in line2, line2)
    again = je.face_hearing(conn, k, False, now)
    check("C10 identification is final (no second hearing of the face)",
          again["state"] == "na")

    # the arithmetic moot: doom_at_sitting looks for him under the roof
    print("\nC'. the arithmetic moot")
    real_locations = ms._locations
    try:
        ms._locations = lambda: {DOER2: "probe_nowhere_room"}
        r = je.doom_at_sitting(conn, c2, None, d_ord, [], "hall")
        k2 = je.case_of(conn, c2)
        check("C11 doer not under the roof: put off, no doom",
              r.get("face") == "put_off" and not r.get("kind")
              and k2["state"] == "accused", f"{r} {k2['state']}")
        ms._locations = lambda: {DOER2: hall} if hall else {}
        if hall:
            r = je.doom_at_sitting(conn, c2, None, d_ord, [], "hall")
            k2 = je.case_of(conn, c2)
            check("C12 doer under the roof: identified and doomed",
                  k2["detail_obj"].get("face_identified") is True
                  and (r.get("ok") or r.get("kind")), f"{r}")
            check("C13 ...the witness knows the name",
                  nk.knows_name(conn, WIT2, DOER2))
        else:
            print("SKIP C12/C13: no hall room in this keep")
    finally:
        ms._locations = real_locations

    # ---- E. the player ----------------------------------------------------
    print("\nE. the player as witness")
    forget(pid, DOER4)
    did4 = deeds.record(conn, "theft", DOER4, victim_id=VICTIM, fort_id=fort,
                        county_id=county, minute=t0 + 9, crime_key="theft",
                        deed_id="fp_deed4")
    deeds.learn(conn, pid, did4, "saw_unknown", t0 + 9, feel=False,
                queue=False)
    c4 = deeds.press(conn, pid, did4, t0 + 10)
    k4 = je.case_of(conn, c4) if c4 else None
    check("E1 the player presses a saw_unknown deed: a by-face case against "
          "the true doer", bool(k4) and k4["accused_id"] == DOER4
          and k4["accuser_id"] == pid
          and k4["detail_obj"].get("by_face") is True, str(k4))
    out = je.face_hearing(conn, k4, True, now)
    check("E2 identified at the hearing: the player learns the name",
          out["state"] == "identified" and nk.knows_name(conn, pid, DOER4),
          str(out))

    # ---- F. a noble doer --------------------------------------------------
    print("\nF. a noble doer (the shire's)")
    LORD, WIT5 = "fp_noble", "fp_wit5"
    mp._soul(conn, LORD, noble=True)
    mp._soul(conn, WIT5)
    did5 = deeds.record(conn, "theft", LORD, victim_id=VICTIM, fort_id=fort,
                        county_id=county, minute=t0 + 11, crime_key="theft",
                        deed_id="fp_deed5")
    deeds.learn(conn, WIT5, did5, "saw_unknown", t0 + 11, feel=False,
                queue=False)
    c5 = deeds.press(conn, WIT5, did5, t0 + 12)
    k5 = je.case_of(conn, c5) if c5 else None
    check("F1 a noble's case goes to the shire, NOT flagged by_face "
          "(unchanged)", bool(k5) and k5["court"] == "shire"
          and not k5["detail_obj"].get("by_face"), str(k5))

    # ---- main's call of a case -------------------------------------------
    print("\nH. main._moot_call_case")
    try:
        import parley_session as ps
        c6 = mp._case(conn, "fp_call", "theft", DOER2, county, fort, t0 + 20,
                      accuser=WIT2, detail={"by_face": True,
                                            "face_put_offs": 0})
        c7 = mp._case(conn, "fp_call_named", "theft", DOER3, county, fort,
                      t0 + 21, accuser=WIT3)
        main._moot_take_call_notes()
        ps.set_court([c6, c7], 0, [], "")
        main.character_locations[DOER2] = "probe_nowhere_room"
        header = main._moot_call_case(0)
        notes = main._moot_take_call_notes()
        check("H1 doer absent: the by-face case is put off and the NEXT "
              "case is called in its place",
              bool(header) and header["case_id"] == c7
              and len(notes) == 1 and "put off" in notes[0], f"{header} {notes}")
        k6 = je.case_of(conn, c6)
        check("H2 ...marked, counted", k6["detail_obj"].get("hear_next")
              and k6["detail_obj"].get("face_put_offs") == 1, str(k6))
        if hall:
            # ONE presence rule: under the fort's roof (anywhere in it)
            main.character_locations[DOER2] = hall
            ps.set_court([c6], 0, [], "")
            header = main._moot_call_case(0)
            notes = main._moot_take_call_notes()
            k6 = je.case_of(conn, c6)
            check("H3 doer under the roof: identified, the case is called",
                  bool(header) and header["case_id"] == c6
                  and notes and "names the face" in notes[0]
                  and k6["detail_obj"].get("face_identified") is True,
                  f"{header} {notes}")
            # summon_identified files him in the cast and sends for him
            locs = {DOER2: hall}
            ev_dets = ms.sitting_of(conn, ev)["detail"]
            ev_dets["heard"] = [c6]
            ms._save_detail(conn, ev, ev_dets)
            check("H4 an identified by-face accused is back in cast_of",
                  DOER2 in {m["cid"] for m in ms.cast_of(
                      conn, ms.sitting_of(conn, ev))})
            far = {DOER2: "probe_nowhere_room"}
            ms.summon_identified(conn, ev, DOER2, now, far)
            ev_dets = ms.sitting_of(conn, ev)["detail"]
            check("H5 summon_identified files him in the sitting's cast "
                  "(the hall-clearing keeps him)",
                  DOER2 in (ev_dets.get("cast") or []), str(ev_dets))
        else:
            print("SKIP H3-H5: no hall room in this keep")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("H ran without an exception", False, repr(exc))


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the probe ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
