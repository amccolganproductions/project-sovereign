"""
told_gate_probe.py - TOLD BEFORE TRIED, AND THE PAGE'S DAILY WORD
(user, 2026-10-19).

A case on the lord's ground is invisible to him until someone tells him of
it; once a day his page brings him one word: new letters on his desk, and the
charges laid that nobody has told him of.

  A. Unarmed (a world the daily word never ran in): an untold case stands on
     the lord's docket as before - the old behaviour, unchanged.
  B. The seed (daily_word.seed_told): every open case is stamped told, the
     rule arms, and a second seed does nothing.
  C. Armed: a NEW hall case is off the lord's docket (moot_docket lord_view,
     split_docket, the Moot Roll heard/read, open_hall_case) but still on
     the plain docket; a case he is party to, or whose deed he saw, shows.
  D. The daily word: in the window, at his seat, it carries the case
     (case_ids), stamps lord_word_min, marks the day; a second call that day
     sends nothing; outside the window nothing is sent.
  E. Delivery: the page's word spoken -> the case is told and on his docket,
     its deed known to him 'told'.
  F. The court that sits without him: an untold case passes only after
     UNTOLD_GRACE_MIN.
  G. A fresh charge is not resent while its word is on the way.
  H. (bf1104c W3) A hall case touching none of his kin or council is the
     CHANCELLOR's, not the page's: stamped chancellor_took, carried by no
     word, on the Moot Roll and in moot_docket(lord_view) through him; with no
     chancellor seated nothing is stamped and it stays hidden as before.

The cases of sections A-G belong to souls of his COUNCIL (A2, A3, A5 are made
councillors here), so the page carries them whoever sits as chancellor.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe told_gate_probe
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
from db import daily_word as dw  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters as mt  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms_  # noqa: E402
from db import word  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731
justice_api.configure(conn)


def docket_ids(county, **kw):
    return {k["id"] for k in je.moot_docket(conn, county, **kw)}


def roll_ids():
    v = justice_api.get_cases()
    return {r["id"] for g in ("heard", "read") for r in (v.get(g) or [])}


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
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in people
                 if not je._is_noble(conn, c) and c not in titled]
    if len(commoners) < 10:
        print("SKIP: too few commoners")
        return
    A1, B1, A2, B2, A3, B3, A4, B4, A5, B5 = commoners[:10]
    # bf1104c W3: a crime touching none of his kin or council goes to the chancellor,
    # so the cases the page must carry here are a councillor's
    for _c in (A2, A3, A5):
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p",
                     {"c": _c, "p": pid})
    # CONTRACT CHANGE (opening pace, user 11-24; deliberate): the page's word walks up from day 2,
    # 09:00 (db/opening_pace.py). This probe is about the told rule, so its clock runs a month past
    # the pace (as bearer_docket_probe's does).
    day = mp._today_ord(conn) + 30
    now = day * 1440 + 10 * 60

    def hall(key, accused, accuser, minute, deed_id=""):
        cid = je.mint_case(conn, key, "theft", accused, accuser_id=accuser,
                           fort_id=fort, county_id=county,
                           minted_minute=minute, court="hall",
                           state="accused", deed_id=deed_id)
        return cid

    # ---- A. unarmed: the old docket -------------------------------------
    print("\nA. unarmed")
    mt.save_matters_state(conn, {k: v for k, v in
                                 mt.load_matters_state(conn).items()
                                 if k not in ("told_seeded", "daily_word_day",
                                              "daily_word_mail_min")})
    je._told_armed.clear()
    old = hall("tg_old", A1, B1, now - 3 * 1440)
    check("A1 an untold case shows on an unarmed world",
          old in docket_ids(county, lord_view=True))
    check("A2 lord_told answers True before the seed",
          je.lord_told(conn, pid, je.case_of(conn, old)))

    # ---- B. the seed ----------------------------------------------------
    print("\nB. the seed")
    st = mt.load_matters_state(conn)
    n = dw.seed_told(conn, pid, st)
    check("B1 the seed stamps the open case", n >= 1, str(n))
    check("B2 the rule is armed", je.told_rule_armed(conn))
    check("B3 the old case stays on his docket",
          old in docket_ids(county, lord_view=True))
    check("B4 a second seed does nothing",
          dw.seed_told(conn, pid, mt.load_matters_state(conn)) == 0)

    # ---- C. armed: a new case is invisible ------------------------------
    print("\nC. armed")
    new = hall("tg_new", A2, B2, now - 60)
    check("C1 off the lord's docket", new not in docket_ids(county,
                                                            lord_view=True))
    check("C2 still on the plain docket", new in docket_ids(county))
    heard, read = ms_.split_docket(conn, county)
    check("C3 not in the sitting's split", new not in heard + read)
    check("C4 not on the Moot Roll", new not in roll_ids())
    check("C5 no doom chip face to face",
          (je.open_hall_case(conn, A2, fort) or {}).get("id") != new)
    party = hall("tg_party", A3, pid, now - 60)
    check("C6 a charge in his name he was never told of stays hidden",
          party not in docket_ids(county, lord_view=True))
    vic = je.mint_case(conn, "tg_victim", "theft", B3, accuser_id=A3,
                       victim_id=pid, fort_id=fort, county_id=county,
                       minted_minute=now - 60, court="hall", state="accused")
    check("C6b a theft of his he was never told of stays hidden",
          vic not in docket_ids(county, lord_view=True))
    did = deeds.record(conn, "theft", A4, fort_id=fort, county_id=county,
                       minute=now - 120, crime_key="theft",
                       deed_id="tg_deed_seen")
    deeds.learn(conn, pid, did, "saw", now - 120, feel=False, queue=False)
    seen = hall("tg_seen", A4, B4, now - 60, deed_id=did)
    check("C7 a case whose deed he saw shows",
          seen in docket_ids(county, lord_view=True))

    # ---- D. the daily word ----------------------------------------------
    print("\nD. the daily word")
    seat = word.seat_of(conn, pid)
    real_place, real_trav = word.lord_place, word._lord_travelling
    word.lord_place = lambda c, p, locations=None: seat
    word._lord_travelling = lambda c, p: False
    try:
        dw._last_check["min"] = -10 ** 9
        early = dw.pass_(conn, [], day * 1440 + 2 * 60)
        check("D1 nothing before the household rises", early is None)
        dw._last_check["min"] = -10 ** 9
        ev = dw.pass_(conn, [], now)
        rec = (word._load(conn, ev) or {}).get("word") if ev else {}
        check("D2 a word is recorded", bool(ev), str(ev))
        check("D3 it carries the new case", new in (rec or {}).get(
            "case_ids", []), str(rec))
        check("D4 it does not carry a told case",
              old not in (rec or {}).get("case_ids", []))
        check("D5 the case is stamped on its way",
              (je.case_of(conn, new)["detail_obj"]).get("lord_word_min")
              == now)
        check("D6 household scope (the page walks it up)",
              (rec or {}).get("scope") == word.HOUSEHOLD, str(rec))
        dw._last_check["min"] = -10 ** 9
        check("D7 nothing more the same day",
              dw.pass_(conn, [], now + 120) is None)

        # ---- G. not resent while on its way ------------------------------
        print("\nG. not resent")
        st = mt.load_matters_state(conn)
        st["daily_word_day"] = day - 1
        mt.save_matters_state(conn, st)
        dw._last_check["min"] = -10 ** 9
        ev2 = dw.pass_(conn, [], now + 180)
        rec2 = (word._load(conn, ev2) or {}).get("word") if ev2 else {}
        check("G1 a charge on its way is not carried twice",
              new not in (rec2 or {}).get("case_ids", []), str(rec2))
    finally:
        word.lord_place, word._lord_travelling = real_place, real_trav

    # ---- E. delivery ----------------------------------------------------
    print("\nE. delivery")
    word._spoken(conn, B5, {"ev_ids": [ev]})
    check("E1 the case is told",
          (je.case_of(conn, new)["detail_obj"]).get("lord_told") is not None)
    check("E2 now on his docket", new in docket_ids(county, lord_view=True))
    check("E3 and on the Moot Roll", new in roll_ids())

    # ---- F. the court that sits without him -----------------------------
    print("\nF. grace")
    stale = hall("tg_stale", A5, B5, now - je.UNTOLD_GRACE_MIN - 60)
    fresh_id = hall("tg_fresh", B3, A3, now - 60)
    got = docket_ids(county, lord_view=True, grace_min=je.UNTOLD_GRACE_MIN,
                     now_min=now)
    check("F1 a long-untold case is doomed without him", stale in got)
    check("F2 a fresh untold case waits", fresh_id not in got)


def chancellor_section():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        return
    from db import officer_missions as om
    print("\nH. the chancellor")
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' "
        "RETURN c.id ORDER BY c.id DESC LIMIT 40")]
    from db import bearer
    circle = bearer.close_circle(conn, pid)
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    strangers = [c for c in people if c not in circle and c not in titled
                 and not je._is_noble(conn, c)]
    if len(strangers) < 4:
        print("SKIP H: too few strangers")
        return
    X, Y = strangers[:2]
    now = (mp._today_ord(conn) + 30) * 1440 + 11 * 60      # past the opening pace, as above
    real = om.seat_holder
    try:
        om.seat_holder = lambda c, ruler, role: "" if role == "chancellor" \
            else real(c, ruler, role)
        bare = je.mint_case(conn, "tg_nochan", "theft", X, accuser_id=Y,
                            fort_id=fort, county_id=county, minted_minute=now - 60,
                            court="hall", state="accused")
        check("H1 no chancellor seated: nothing is stamped",
              je.chancellor_intake(conn, pid, now) == 0
              and not (je.case_of(conn, bare)["detail_obj"]).get("chancellor_took"))
        check("H2 ...and the case stays hidden from the lord as before",
              bare not in docket_ids(county, lord_view=True))
        om.seat_holder = lambda c, ruler, role: "probe_chancellor" \
            if role == "chancellor" else real(c, ruler, role)
        check("H3 a chancellor seated: the stranger's case is taken",
              je.chancellor_intake(conn, pid, now) >= 1
              and (je.case_of(conn, bare)["detail_obj"]).get("chancellor_took") == now)
        check("H4 taking is idempotent", je.chancellor_intake(conn, pid, now + 5) == 0)
        case = je.case_of(conn, bare)
        check("H5 the chancellor's case passes lord_view_ok", je.lord_view_ok(conn, case, pid))
        check("H6 it is in moot_docket(lord_view)", bare in docket_ids(county, lord_view=True))
        check("H7 and on the Moot Roll", bare in roll_ids())
        dw._last_check["min"] = -10 ** 9
        st = mt.load_matters_state(conn)
        st["daily_word_day"] = -1
        mt.save_matters_state(conn, st)
        seat = word.seat_of(conn, pid)
        rp, rt = word.lord_place, word._lord_travelling
        word.lord_place = lambda c, p, locations=None: seat
        word._lord_travelling = lambda c, p: False
        try:
            ev = dw.pass_(conn, [], now)
        finally:
            word.lord_place, word._lord_travelling = rp, rt
        rec = (word._load(conn, ev) or {}).get("word") if ev else {}
        # crime-flow C2.1 (PLAN §9 Q1): the chancellor's intake is REPORTED, never swallowed -
        # the page carries the case and names his taking it up for the moot
        check("H8 the page carries it (the chancellor's intake is reported)",
              bare in ((rec or {}).get("case_ids") or []), str(rec))
    finally:
        om.seat_holder = real


run()
chancellor_section()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
