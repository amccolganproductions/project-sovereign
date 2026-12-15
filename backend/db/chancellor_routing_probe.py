"""
chancellor_routing_probe.py - CRIME NEWS GOES TO THE CHANCELLOR (bf1104c W3,
user 2026-11-04).

"All these crimes should not be coming to me unless it affects me or my
council or my kin - send it to the chancellor, let him deal with it, and if he
thinks it's worthy of the moot, he can send it there."

  A. A stranger's theft (nobody of the lord's kin or council in it): the
     chancellor takes it (detail.chancellor_took), the page does not carry it,
     it is in moot_docket(lord_view) and on the Moot Roll, and moot_split READS
     it (the chancellor dooms it) - unless the lord marked it hear_next, which
     wins. No Before You card is built for it.
  B. A stranger's wounding (assault: at or above CHANCELLOR_FORWARD_SEVERITY):
     taken, and HEARD.
  C. A kin's case (a councillor / kin is the accuser): NOT taken; the page
     carries it; on delivery the lord learns the NAMES of its people.
  D. No chancellor seated: nothing is stamped and the page carries the case as
     before.
  E. The deed's own news: a stranger's crime is no longer walked up
     (bearer.concerns_lord), a kin's crime is.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe chancellor_routing_probe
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
from db import bearer  # noqa: E402
from db import daily_word as dw  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import matters as mt  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import officer_missions as om  # noqa: E402
from db import word  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731
justice_api.configure(conn)


def docket(county, **kw):
    return je.moot_docket(conn, county, **kw)


def roll_ids():
    v = justice_api.get_cases()
    return {r["id"] for g in ("heard", "read") for r in (v.get(g) or [])}


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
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
    if len(strangers) < 8:
        print("SKIP: too few strangers")
        return
    S1, S2, S3, S4, S5, S6, K1, K2 = strangers[:8]
    # K1 is made a councillor of the lord's: a close-circle soul
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p",
                 {"c": K1, "p": pid})
    check("A0 stage: the councillor is in the close circle, strangers are not",
          K1 in bearer.close_circle(conn, pid) and S1 not in bearer.close_circle(conn, pid))
    # CONTRACT CHANGE (opening pace, user 11-24; deliberate): the page's word walks up from day 2,
    # 09:00 (db/opening_pace.py). This probe is about the chancellor's routing, so its clock runs a
    # month past the pace (as bearer_docket_probe's does).
    day = mp._today_ord(conn) + 30
    now = day * 1440 + 10 * 60

    # arm the told rule (every case open now counts as told, once)
    st = mt.load_matters_state(conn)
    st.pop("told_seeded", None)
    mt.save_matters_state(conn, st)
    je._told_armed.clear()
    dw.seed_told(conn, pid, mt.load_matters_state(conn))
    check("A00 the told rule is armed", je.told_rule_armed(conn))

    def hall(key, crime, accused, accuser, minute=None, victim=""):
        return je.mint_case(conn, key, crime, accused, accuser_id=accuser,
                            victim_id=victim, fort_id=fort, county_id=county,
                            minted_minute=minute or now - 60, court="hall",
                            state="accused")

    def det(cid):
        return je.case_of(conn, cid)["detail_obj"]

    real_seat = om.seat_holder
    seat = word.seat_of(conn, pid)
    real_place, real_trav = word.lord_place, word._lord_travelling
    word.lord_place = lambda c, p, locations=None: seat
    word._lord_travelling = lambda c, p: False

    def chancellor(cid):
        om.seat_holder = lambda c, ruler, role: cid if role == "chancellor" \
            else real_seat(c, ruler, role)

    def page(at):
        st_ = mt.load_matters_state(conn)
        st_["daily_word_day"] = -1
        mt.save_matters_state(conn, st_)
        dw._last_check["min"] = -10 ** 9
        ev = dw.pass_(conn, [], at)
        return ev, ((word._load(conn, ev) or {}).get("word") or {}) if ev else {}

    try:
        # ---- A. a stranger's theft -----------------------------------------
        print("\nA. a stranger's theft")
        chancellor("probe_chancellor")
        theft = hall("cr_theft", "theft", S1, S2)
        wound = hall("cr_wound", "assault", S3, S4)
        kin = hall("cr_kin", "theft", S5, K1)
        _ev0, rec0 = page(now)
        # crime-flow C2.1 (PLAN 9 Q1): the chancellor's intake is REPORTED, never swallowed -
        # the page carries the stranger's theft, naming the chancellor's taking it up
        check("A1 the page carries the stranger's theft, and says the chancellor took it up",
              theft in rec0.get("case_ids", [])
              and any("the chancellor, has taken it up" in str(f) for f in (rec0.get("facts") or [])),
              str(rec0))
        check("A2 it is stamped chancellor_took by the seated chancellor",
              det(theft).get("chancellor_took") == now
              and det(theft).get("chancellor_cid") == "probe_chancellor", str(det(theft)))
        check("A3 it passes lord_view_ok", je.lord_view_ok(conn, je.case_of(conn, theft), pid))
        ids = {k["id"] for k in docket(county, lord_view=True)}
        check("A4 it is in moot_docket(lord_view)", theft in ids, str(ids))
        check("A5 and on the Moot Roll", theft in roll_ids())
        heard, read = je.moot_split(docket(county, lord_view=True))
        hid, rid = {k["id"] for k in heard}, {k["id"] for k in read}
        check("A6 the chancellor READS it, the lord does not hear it",
              theft in rid and theft not in hid, f"heard={hid} read={rid}")
        from db import moot_session as ms_
        sh, sr = ms_.split_docket(conn, county)
        check("A7 moot_session.split_docket reads it too", theft in sr and theft not in sh,
              f"{sh} {sr}")
        card_ids = {m.get("id") for m in mt.raw_docket(conn, pid)}
        check("A8 no Before You card for it", f"case:{theft}" not in card_ids)
        # the lord's own click on the Moot Roll wins
        d_ = je.case_of(conn, theft)
        d_["detail_obj"]["hear_next"] = True
        je._save_case_detail(conn, d_)
        heard2, read2 = je.moot_split(docket(county, lord_view=True))
        check("A9 hear_next (the lord's own click) makes it heard",
              theft in {k["id"] for k in heard2}, f"{[k['id'] for k in heard2]}")

        # ---- B. a stranger's wounding ----------------------------------------
        print("\nB. a stranger's wounding")
        check("B0 the cutoff splits the book: assault is above, theft below",
              jm.classify("assault")["severity"] >= jm.CHANCELLOR_FORWARD_SEVERITY
              > jm.classify("theft")["severity"])
        check("B1 it is taken", det(wound).get("chancellor_took"))
        heard3, _r3 = je.moot_split(docket(county, lord_view=True))
        check("B2 the wounding is HEARD", wound in {k["id"] for k in heard3},
              f"{[k['id'] for k in heard3]}")

        # ---- C. a kin's case ---------------------------------------------------
        print("\nC. a close-circle case")
        check("C1 a case with his councillor in it is not taken",
              not det(kin).get("chancellor_took"))
        rec = rec0                  # the same morning word carried the councillor's case
        check("C2 the page carries it", kin in (rec.get("case_ids") or []), str(rec))
        # crime-flow C2.1: the stranger's (taken) case rides the same page, reported
        check("C3 ...and the stranger's beside it (taken, but reported)",
              theft in (rec.get("case_ids") or []))
        for c in (S5, K1):
            conn.execute("MATCH (a:Character {id: $p})-[r:KNOWS_NAME]->"
                         "(b:Character {id: $c}) DELETE r", {"p": pid, "c": c})
        check("C4 stage: the lord cannot yet name the accused",
              not deeds.viewer_namer(conn, pid).knows(S5))
        word._learn_reported_deed(conn, pid, rec, now + 10, source=K1)
        check("C5 delivered: the case is told", det(kin).get("lord_told") is not None)
        check("C6 and the lord now knows the names of accused and accuser",
              deeds.viewer_namer(conn, pid).knows(S5)
              and deeds.viewer_namer(conn, pid).knows(K1))

        # ---- D. no chancellor ----------------------------------------------------
        print("\nD. no chancellor seated")
        chancellor("")
        bare = hall("cr_bare", "theft", S6, S1, minute=now - 30)
        check("D1 nothing is stamped", je.chancellor_intake(conn, pid, now) == 0
              and not det(bare).get("chancellor_took"))
        _ev, rec2 = page(now + 20)
        check("D2 the page carries it as today", bare in (rec2.get("case_ids") or []),
              str(rec2))

        # ---- E. the deed's own news ----------------------------------------------
        print("\nE. the walk-up of deed news")
        did = deeds.record(conn, "theft", S1, victim_id=S2, fort_id=fort,
                           county_id=county, minute=now - 90, crime_key="theft",
                           deed_id="cr_deed")
        check("E1 a stranger's theft on his own ground is not walked up",
              not bearer.concerns_lord(conn, pid, {S1, S2}, did))
        check("E2 a theft from his councillor is",
              bearer.concerns_lord(conn, pid, {S1, K1}, did))
    finally:
        om.seat_holder = real_seat
        word.lord_place, word._lord_travelling = real_place, real_trav


run()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
