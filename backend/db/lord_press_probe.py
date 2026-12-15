"""
lord_press_probe.py - THE LORD PRESSES A DEED HIMSELF (user, 2026-10-12).

Until now only NPC witnesses pressed (deeds.press). Now, face to face in a
parley, the lord may Accuse a soul of a deed he SAW or was TOLD of:

  A. A delivered deed_report (word.send_word(deed_id=...)) makes the lord KNOW
     the deed, via 'told' (deeds.learn) - by the walk-up (_spoken) and by the
     letter (on_letter_read). deeds.seen_by still holds only eyewitnesses.
  B. The pressable list (justice_api.accusable_deeds) holds a crime he saw or
     was told of, its doer in the talk and alive; it leaves out his own deeds,
     deeds with no crime, deeds he already pressed, cases already accused, and
     a doer who is not in the talk.
  C. Pressing (justice_api.accuse) mints/moves the case into the RIGHT court
     with him as accuser: a commoner to his moot ('hall', accused), a noble to
     the shire (bound_over); the matter reads "a theft"; a stale pick is
     refused.
  D. Withdraw (justice_engine.withdraw_press): an accused case of his lapses
     and his press is undone (he may press it again); it refuses a case that
     is not his, a settled one, and one whose sitting has been called.
  E. He presides and the hall judges him (justice_engine.thin_proof_doom): a
     doom on a case HE pressed with no eyewitness drops each soul present's
     opinion of him by 5 and leaves each the fixed memory; an eyewitnessed
     doom, an acquittal and another's case cost nothing.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lord_press_probe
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

import justice_api  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import word  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731
justice_api.configure(conn)


def opinion(frm, to):
    r = rows("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
             "(b:Character {id: $b}) RETURN r.score", {"a": frm, "b": to})
    return int(r[0][0] or 0) if r else 0


def memories(cid, text):
    return rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.subjective_summary = $s RETURN m.id",
                {"c": cid, "s": text})


def ids_of(listing):
    return {r["deed_id"] for r in listing}


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    mp._clear_docket(conn, county)
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 80")]
    nobles = [c for c in people if je._is_noble(conn, c)]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in people
                 if not je._is_noble(conn, c) and c not in titled]
    if len(commoners) < 12:
        print("SKIP: too few commoners")
        return
    (DOER, WIT, VICTIM, DOER2, DOER3, DOER4, DOER5, DOER6, HALL1, HALL2,
     HALL3, DOER7) = commoners[:12]
    now = mp._today_ord(conn) * 1440 + 600
    t0 = now - 2 * 1440

    # ---- A. a delivered report makes the deed known (told) ---------------
    print("\nA. a delivered deed_report")
    did = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                       county_id=county, minute=t0, crime_key="theft",
                       deed_id="lp_deed1")
    deeds.learn(conn, WIT, did, "saw", t0, feel=False, queue=False)
    check("A0 stage: the lord does not know it", deeds.via_of(conn, pid, did)
          == "", deeds.via_of(conn, pid, did))
    ev = word.send_word(conn, facts=["a theft was done"], subjects=[WIT, DOER],
                        origin_id=fort, scope=word.HERE,
                        kind="deed_report", bearer=WIT, at_minute=t0,
                        deed_id=did)
    check("A1 the word carries the deed id",
          bool(ev) and (word._load(conn, ev)["word"].get("deed_id") == did),
          str(ev))
    check("A2 still unknown before it is delivered",
          deeds.via_of(conn, pid, did) == "")
    word._spoken(conn, WIT, {"ev_ids": [ev]})
    check("A3 delivered by the walk-up: the lord KNOWS it, via 'told'",
          deeds.via_of(conn, pid, did) == "told", deeds.via_of(conn, pid, did))
    check("A4 ...and is NOT an eyewitness (seen_by holds only the witness)",
          pid not in deeds.seen_by(conn, did) and WIT in
          deeds.seen_by(conn, did), str(deeds.seen_by(conn, did)))
    # the letter path
    did_l = deeds.record(conn, "theft", DOER2, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0, crime_key="theft",
                         deed_id="lp_deed_letter")
    ev_l = word.send_word(conn, facts=["another theft was done"],
                          subjects=[WIT, DOER2], origin_id=fort,
                          scope=word.HERE, kind="deed_report", bearer=WIT,
                          at_minute=t0, deed_id=did_l)
    word.on_letter_read(conn, {"word_events": [ev_l], "recipient_cid": pid,
                               "sender_cid": WIT}, pid, now)
    # The Word W5: a letter teaches via 'letter' (it is believed, not heard).
    check("A5 delivered by a letter read: known by the letter",
          deeds.via_of(conn, pid, did_l) == "letter",
          deeds.via_of(conn, pid, did_l))

    # ---- B. the pressable list -------------------------------------------
    print("\nB. what may be pressed")
    own = deeds.record(conn, "theft", pid, victim_id=VICTIM, fort_id=fort,
                       county_id=county, minute=t0, crime_key="theft",
                       deed_id="lp_own")
    deeds.learn(conn, pid, own, "saw", t0, feel=False, queue=False)
    nocrime = deeds.record(conn, "tenderness", DOER3, fort_id=fort,
                           county_id=county, minute=t0, deed_id="lp_nocrime")
    deeds.learn(conn, pid, nocrime, "saw", t0, feel=False, queue=False)
    pressed_d = deeds.record(conn, "theft", DOER4, victim_id=VICTIM,
                             fort_id=fort, county_id=county, minute=t0,
                             crime_key="theft", deed_id="lp_pressed")
    deeds.learn(conn, pid, pressed_d, "saw", t0, feel=False, queue=False)
    deeds.set_pressed(conn, pid, pressed_d)
    accused_d = deeds.record(conn, "theft", DOER5, victim_id=VICTIM,
                             fort_id=fort, county_id=county, minute=t0,
                             crime_key="theft", deed_id="lp_accused")
    deeds.learn(conn, pid, accused_d, "told", t0, feel=False, queue=False)
    other_case = mp._case(conn, "lp_other", "theft", DOER5, county, fort,
                          t0, accuser=WIT, state="accused")
    deeds.link_case(conn, other_case, accused_d)
    seen_d = deeds.record(conn, "theft", DOER6, victim_id=VICTIM,
                          fort_id=fort, county_id=county, minute=t0 - 5,
                          crime_key="theft", deed_id="lp_seen")
    deeds.learn(conn, pid, seen_d, "saw", t0 - 5, feel=False, queue=False)
    everyone = [DOER, DOER2, DOER3, DOER4, DOER5, DOER6, pid]
    listing = justice_api.accusable_deeds(conn, pid, everyone)
    got = ids_of(listing)
    check("B1 a deed told by report is pressable", did in got, str(got))
    check("B2 ...and one he saw", seen_d in got, str(got))
    check("B3 his own deed is not", own not in got)
    check("B4 a deed with no crime is not", nocrime not in got)
    check("B5 a deed he already pressed is not", pressed_d not in got)
    check("B6 a deed whose case is already accused is not",
          accused_d not in got)
    check("B7 only the souls in the talk count",
          ids_of(justice_api.accusable_deeds(conn, pid, [DOER6])) == {seen_d},
          str(ids_of(justice_api.accusable_deeds(conn, pid, [DOER6]))))
    check("B8 the row reads the matter with its article",
          next(r for r in listing if r["deed_id"] == did)["matter"]
          == "a theft", str(listing))
    check("B9 the chip label is the journal row's sentence (non-empty)",
          all(r["text"] for r in listing))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true",
                 {"c": DOER6})
    check("B10 a dead doer is not",
          seen_d not in ids_of(justice_api.accusable_deeds(conn, pid,
                                                           [DOER6])))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false",
                 {"c": DOER6})

    # ---- C. pressing ------------------------------------------------------
    print("\nC. pressing routes the court")
    res = justice_api.accuse(conn, pid, DOER, did, now)
    k = je.case_of(conn, res.get("case_id")) if res.get("ok") else None
    check("C1 pressing a commoner's deed mints a case, me accuser, before "
          "my moot", bool(k) and k["accuser_id"] == pid
          and k["accused_id"] == DOER and k["court"] == "hall"
          and k["state"] == "accused", str(res) + str(k))
    check("C2 ...the court reads 'his moot', the matter 'a theft'",
          res.get("court_phrase") == "his moot"
          and res.get("matter") == "a theft", str(res))
    check("C3 ...his press is recorded and he stays 'told'",
          deeds.is_pressed_by(conn, pid, did)
          and deeds.via_of(conn, pid, did) == "told")
    check("C4 ...and it leaves the pressable list",
          did not in ids_of(justice_api.accusable_deeds(conn, pid, [DOER])))
    again = justice_api.accuse(conn, pid, DOER, did, now)
    check("C5 a stale second pick is refused", not again.get("ok"),
          str(again))
    # a noble doer -> the shire
    if nobles:
        N = nobles[0]
        nd = deeds.record(conn, "theft", N, victim_id=VICTIM, fort_id=fort,
                          county_id=county, minute=t0, crime_key="theft",
                          deed_id="lp_noble")
        deeds.learn(conn, pid, nd, "saw", t0, feel=False, queue=False)
        nres = justice_api.accuse(conn, pid, N, nd, now)
        nk = je.case_of(conn, nres.get("case_id")) if nres.get("ok") else None
        check("C6 a noble's deed goes to the shire, bound over",
              bool(nk) and nk["court"] == "shire"
              and nk["state"] == "bound_over" and nk["accuser_id"] == pid
              and nres.get("court_phrase") == "the shire court",
              str(nres) + str(nk))
    else:
        print("SKIP C6: no noble in this world")

    # ---- D. withdraw ------------------------------------------------------
    print("\nD. withdraw before the hearing")
    cid = res["case_id"]
    row = justice_api._row(je.case_of(conn, cid))
    check("D0 the roll offers Withdraw on his own open case",
          row["pressed_by_you"] and row["can_withdraw"], str(row))
    r_other = je.withdraw_press(conn, other_case, pid)
    check("D1 a case that is not his is refused", not r_other["ok"],
          str(r_other))
    # a sitting that has been called holds the matter
    d_ord = jm.next_moot_day(mp._today_ord(conn) + 30)
    evs = ms.seed_day(conn, fort, d_ord)
    sdet = ms.sitting_of(conn, evs)["detail"]
    sdet["heard"], sdet["called"] = [cid], now
    ms._save_detail(conn, evs, sdet)
    r_called = je.withdraw_press(conn, cid, pid)
    check("D2 a case in a CALLED sitting is refused", not r_called["ok"]
          and je.case_of(conn, cid)["state"] == "accused", str(r_called))
    sdet["called"] = 0
    sdet["heard"] = []
    ms._save_detail(conn, evs, sdet)
    r_ok = je.withdraw_press(conn, cid, pid)
    k = je.case_of(conn, cid)
    check("D3 an accused case of his lapses, accuser cleared",
          r_ok["ok"] and k["state"] == "lapsed" and k["accuser_id"] == "",
          str(r_ok) + str(k))
    check("D4 ...and his press is undone", not deeds.is_pressed_by(
        conn, pid, did))
    check("D5 ...so he may press it again", did in ids_of(
        justice_api.accusable_deeds(conn, pid, [DOER])))
    again = justice_api.accuse(conn, pid, DOER, did, now)
    check("D6 ...and the second press revives the case (same id)",
          again.get("ok") and again.get("case_id") == cid, str(again))
    je._set_case(conn, cid, state="settled")
    r_done = je.withdraw_press(conn, cid, pid)
    check("D7 a settled case is refused", not r_done["ok"], str(r_done))
    je._set_case(conn, cid, state="accused")

    # ---- E. the hall judges the judge ------------------------------------
    print("\nE. a thin-proof doom costs regard")
    text = ("I watched the lord doom {a} on a charge he laid himself, with "
            "no one who saw it.")
    thin_d = deeds.record(conn, "theft", DOER7, victim_id=VICTIM, fort_id=fort,
                          county_id=county, minute=t0, crime_key="theft",
                          deed_id="lp_thin")
    deeds.learn(conn, pid, thin_d, "told", t0, feel=False, queue=False)
    c_thin = deeds.press(conn, pid, thin_d, now)
    case_thin = je.case_of(conn, c_thin)
    present = [HALL1, HALL2, HALL3, DOER7, pid]
    before = {c: opinion(c, pid) for c in present}
    regarded = je.thin_proof_doom(conn, case_thin, "bot", pid, present, now)
    check("E1 each soul present but the accused and the lord thinks the worse",
          sorted(regarded) == sorted([HALL1, HALL2, HALL3]), str(regarded))
    check("E2 ...opinion of the lord down 5 each",
          all(opinion(c, pid) == before[c] - 5
              for c in (HALL1, HALL2, HALL3)),
          str({c: (before[c], opinion(c, pid)) for c in present}))
    check("E3 ...the accused and the lord are untouched",
          opinion(DOER7, pid) == before[DOER7])
    line = text.format(a=justice_api._name_of(DOER7))
    check("E4 ...each keeps the memory, in the fixed words",
          all(memories(c, line) for c in (HALL1, HALL2, HALL3)), line)
    # an eyewitnessed doom costs nothing
    wit_d = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0, crime_key="theft",
                         deed_id="lp_witnessed")
    deeds.learn(conn, pid, wit_d, "told", t0, feel=False, queue=False)
    deeds.learn(conn, WIT, wit_d, "saw", t0, feel=False, queue=False)
    c_wit = deeds.press(conn, pid, wit_d, now)
    b2 = {c: opinion(c, pid) for c in (HALL1, HALL2)}
    # User's rule (WP-TRUTH): thin_proof_doom reads only proof the hall heard
    # (present eyewitnesses, sworn/testified), never an off-screen witness.
    r2 = je.thin_proof_doom(conn, je.case_of(conn, c_wit), "bot", pid,
                            [HALL1, HALL2, WIT], now)
    check("E5 a doom with an eyewitness in the hall costs nothing", r2 == [] and all(
        opinion(c, pid) == b2[c] for c in b2), str(r2))
    r3 = je.thin_proof_doom(conn, case_thin, "acquit", pid, [HALL1, HALL2],
                            now)
    check("E6 an acquittal costs nothing", r3 == [], str(r3))
    other = je.case_of(conn, other_case)
    r4 = je.thin_proof_doom(conn, other, "bot", pid, [HALL1, HALL2], now)
    check("E7 a case someone else pressed costs nothing", r4 == [], str(r4))


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the probe ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
