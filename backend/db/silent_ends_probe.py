"""
silent_ends_probe.py - WORD WHEN A CASE WOULD END IN SILENCE (Deeds Book P9).

An officer brings household word once before an unpressed grievance the lord
knows of falls away, and once when an inquiry of the lord's goes cold after
sixty unworked days.

  G1 a grievance the lord was told of, in his county, on the warn day ->
     exactly one grievance_lapsing word, and lapse_warned is set.
  G2 the same day's sweep run again -> still exactly one.
  G3 a grievance the lord was NOT told of -> no word.
  G4 a grievance whose accused is the lord -> no word.
  G5 a catch-up where today_ord is already past the lapse -> no word, and the
     grievance still lapses.
  C1 an inquiry opened by the lord, aged 60 days unworked -> cold_since set and
     exactly one inquiry_cold word.
  C2 the next day's sweep -> no second word.
  C3 an inquiry that is not his and not told to him -> goes cold, no word.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe silent_ends_probe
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
deeds.configure(conn)
deeds.ensure_schema(conn)


def open_words(kind):
    return [ev_id for ev_id, _det, w in word._open_items(conn)
            if w.get("kind") == kind]


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return

    # Clear pre-existing open grievances and inquiries so only this probe's
    # fixtures are visited by _lapse_grievances and _cold_sweep.
    mp._clear_docket(conn, county)
    for k in je.open_cases(conn, _where="k.state = 'grievance'"):
        je._set_case(conn, k["id"], state="lapsed")
    for k in je.open_inquiries(conn):
        je._set_case(conn, k["id"], state="settled")

    # Arm the told-before-tried gate so untold cases are genuinely untold.
    dw.seed_told(conn, pid, mt.load_matters_state(conn))

    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' "
        "RETURN c.id ORDER BY c.id DESC LIMIT 40")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    cast = [c for c in people if c not in titled and not je._is_noble(conn, c)]
    while len(cast) < 16:
        cid = f"se_soul_{len(cast)}"
        mp._soul(conn, cid)
        cast.append(cid)
    A1, B1, A3, B3, B4, A5, B5, X1, V1, X3, V3, SPARE, A6, B6, X4, V4 = cast[:16]

    real_sh = om.seat_holder
    real_now = word._now
    if not (real_sh(conn, pid, "chancellor") or real_sh(conn, pid, "steward")) \
            or not (real_sh(conn, pid, "spymaster") or real_sh(conn, pid, "steward")):
        om.seat_holder = lambda c, ruler, role: real_sh(c, ruler, role) or (
            SPARE if ruler == pid and role in ("chancellor", "spymaster", "steward") else "")

    try:
        base_day = mp._today_ord(conn) + 30
        warn_age = jm.GRIEVANCE_LAPSE_DAYS - je.GRIEVANCE_WARN_DAYS

        # ---- G1 & G2: told grievance on warn day, once ----------------------
        d1 = base_day
        m1 = d1 * 1440 + 600
        g1 = je.mint_case(conn, "se_g1", "theft", A1, accuser_id=B1,
                          fort_id=fort, county_id=county,
                          minted_minute=m1, state="grievance")
        je.mark_lord_told(conn, g1, m1)
        b_g1 = set(open_words("grievance_lapsing"))
        je._lapse_grievances(conn, d1 + warn_age)
        new_g1 = [e for e in open_words("grievance_lapsing") if e not in b_g1]
        det1 = je.case_of(conn, g1)["detail_obj"]
        check("G1 a grievance the lord was told of, in his county, on the warn day -> "
              "exactly one grievance_lapsing word, and lapse_warned is set",
              len(new_g1) == 1
              and det1.get("lapse_warned") == d1 + warn_age,
              f"new={new_g1} det={det1}")

        b_g2 = set(open_words("grievance_lapsing"))
        word._now = lambda c: real_now(c) + 5
        try:
            je._lapse_grievances(conn, d1 + warn_age)
        finally:
            word._now = real_now
        new_g2 = [e for e in open_words("grievance_lapsing") if e not in b_g2]
        check("G2 the same day's sweep run again -> no second word",
              len(new_g2) == 0, str(new_g2))

        # ---- G3: untold grievance -> no word --------------------------------
        d3 = base_day + 20
        m3 = d3 * 1440 + 600
        g3 = je.mint_case(conn, "se_g3", "theft", A3, accuser_id=B3,
                          fort_id=fort, county_id=county,
                          minted_minute=m3, state="grievance")
        b_g3 = set(open_words("grievance_lapsing"))
        je._lapse_grievances(conn, d3 + warn_age)
        new_g3 = [e for e in open_words("grievance_lapsing") if e not in b_g3]
        det3 = je.case_of(conn, g3)["detail_obj"]
        check("G3 a grievance the lord was NOT told of -> no word",
              len(new_g3) == 0 and "lapse_warned" not in det3,
              f"new={new_g3} det={det3}")

        # ---- G4: accused is the lord -> no word -----------------------------
        d4 = base_day + 40
        m4 = d4 * 1440 + 600
        g4 = je.mint_case(conn, "se_g4", "theft", pid, accuser_id=B4,
                          fort_id=fort, county_id=county,
                          minted_minute=m4, state="grievance")
        je.mark_lord_told(conn, g4, m4)
        b_g4 = set(open_words("grievance_lapsing"))
        je._lapse_grievances(conn, d4 + warn_age)
        new_g4 = [e for e in open_words("grievance_lapsing") if e not in b_g4]
        det4 = je.case_of(conn, g4)["detail_obj"]
        check("G4 a grievance whose accused is the lord -> no word",
              len(new_g4) == 0 and "lapse_warned" not in det4,
              f"new={new_g4} det={det4}")

        # ---- G5: catch-up already past lapse -> no word, still lapses -------
        d5 = base_day + 60
        m5 = d5 * 1440 + 600
        g5 = je.mint_case(conn, "se_g5", "theft", A5, accuser_id=B5,
                          fort_id=fort, county_id=county,
                          minted_minute=m5, state="grievance")
        je.mark_lord_told(conn, g5, m5)
        st_j = je._load_state(conn)
        st_j["day"] = d5 + warn_age - 1
        je._save_state(conn, st_j)
        b_g5 = set(open_words("grievance_lapsing"))
        je.daily_pass(conn, d5 + jm.GRIEVANCE_LAPSE_DAYS + 1, [])
        new_g5 = [e for e in open_words("grievance_lapsing") if e not in b_g5]
        k5 = je.case_of(conn, g5)
        check("G5 a catch-up where today_ord is already past the lapse -> "
              "no word, and the grievance still lapses",
              len(new_g5) == 0
              and k5["state"] == "lapsed"
              and "lapse_warned" not in k5["detail_obj"],
              f"new={new_g5} case={k5}")

        # ---- G6: lord holds the deed (doer named) but never told of grievance
        #          and not the accuser -> no word -----------------------------
        d6 = base_day + 80
        m6 = d6 * 1440 + 600
        did6 = deeds.record(conn, "theft", A6, victim_id=B6, fort_id=fort,
                            county_id=county, minute=m6, crime_key="theft",
                            deed_id="se_g6_deed")
        deeds.learn(conn, pid, did6, "told", m6, source=B6,
                    feel=False, queue=False)
        g6 = je.mint_case(conn, "se_g6", "theft", A6, accuser_id=B6,
                          victim_id=B6, fort_id=fort, county_id=county,
                          minted_minute=m6, state="grievance", deed_id=did6)
        b_g6 = set(open_words("grievance_lapsing"))
        je._lapse_grievances(conn, d6 + warn_age)
        new_g6 = [e for e in open_words("grievance_lapsing") if e not in b_g6]
        k6 = je.case_of(conn, g6)
        check("G6 lord holds the deed (doer named) but was never told of the grievance "
              "and is not accuser -> no word",
              len(new_g6) == 0
              and "lapse_warned" not in k6["detail_obj"]
              and je._lord_knows_accused(conn, pid, k6) is False
              and deeds.via_of(conn, pid, did6) == "told",
              f"new={new_g6} det={k6['detail_obj']}")

        # ---- G7: grievance_lapsing word's stored `until` is the lapse minute -
        w_g1 = ((word._load(conn, new_g1[0]) or {}).get("word") or {}) if new_g1 else {}
        want_g1_until = (d1 + warn_age + je.GRIEVANCE_WARN_DAYS + 1) * 1440
        check("G7 grievance_lapsing word's stored until is the minute the grievance lapses",
              bool(new_g1) and w_g1.get("until") == want_g1_until,
              f"got={w_g1.get('until')} want={want_g1_until}")
        # ---- G8 (WP-WORD 11-29): a quiet end goes by its named bearer only, and is never
        # offered to "Hear his news" once its moment has passed
        check("G8 grievance_lapsing / inquiry_cold are strict-bearer word",
              word._strict_bearer(conn, {"kind": "grievance_lapsing"})
              and word._strict_bearer(conn, {"kind": "inquiry_cold"}))
        _g1_bearer = w_g1.get("bearer") or w_g1.get("carrier") or ""
        if new_g1 and _g1_bearer:
            _was_now = word._now
            try:
                word._now = lambda c: int(w_g1.get("until") or 0) - 1
                _before = new_g1[0] in word.pending_for_bearer(conn, pid, _g1_bearer)
                word._now = lambda c: int(w_g1.get("until") or 0) + 1
                _after = new_g1[0] in word.pending_for_bearer(conn, pid, _g1_bearer)
            finally:
                word._now = _was_now
            check("G8 its bearer offers it before `until`, never after", _before and not _after,
                  f"before={_before} after={_after}")

        # ---- C1 & C2: lord's inquiry goes cold once at 60 days --------------
        dc1 = base_day + 100
        mc1 = dc1 * 1440 + 600
        did1 = deeds.record(conn, "theft", X1, victim_id=V1, fort_id=fort,
                            county_id=county, minute=mc1, crime_key="theft",
                            deed_id="se_c1_deed")
        res1 = je.open_inquiry(conn, did1, opened_by=pid, minute=mc1)
        inq1 = res1["case_id"]
        b_c1 = set(open_words("inquiry_cold"))
        je._cold_sweep(conn, dc1 + je.COLD_DAYS)
        new_c1 = [e for e in open_words("inquiry_cold") if e not in b_c1]
        cdet1 = je.case_of(conn, inq1)["detail_obj"]
        check("C1 an inquiry opened by the lord, aged 60 days unworked -> "
              "cold_since set and exactly one inquiry_cold word",
              cdet1.get("cold_since") == dc1 + je.COLD_DAYS
              and len(new_c1) == 1,
              f"new={new_c1} det={cdet1}")

        b_c2 = set(open_words("inquiry_cold"))
        word._now = lambda c: real_now(c) + 1440
        try:
            je._cold_sweep(conn, dc1 + je.COLD_DAYS + 1)
        finally:
            word._now = real_now
        new_c2 = [e for e in open_words("inquiry_cold") if e not in b_c2]
        check("C2 the next day's sweep -> no second word",
              len(new_c2) == 0, str(new_c2))

        # ---- C3: inquiry not his and not told to him -> cold, no word -------
        dc3 = base_day + 200
        mc3 = dc3 * 1440 + 600
        did3 = deeds.record(conn, "theft", X3, victim_id=V3, fort_id=fort,
                            county_id=county, minute=mc3, crime_key="theft",
                            deed_id="se_c3_deed")
        res3 = je.open_inquiry(conn, did3, opened_by="", minute=mc3)
        inq3 = res3["case_id"]
        b_c3 = set(open_words("inquiry_cold"))
        je._cold_sweep(conn, dc3 + je.COLD_DAYS)
        new_c3 = [e for e in open_words("inquiry_cold") if e not in b_c3]
        cdet3 = je.case_of(conn, inq3)["detail_obj"]
        check("C3 an inquiry that is not his and not told to him -> "
              "goes cold, no word",
              cdet3.get("cold_since") == dc3 + je.COLD_DAYS
              and len(new_c3) == 0,
              f"new={new_c3} det={cdet3}")

        # ---- C4: inquiry_cold until is COLD_WORD_DAYS after cold day; stale
        #          catch-up stamps cold_since but sends no word --------------
        w_c1 = ((word._load(conn, new_c1[0]) or {}).get("word") or {}) if new_c1 else {}
        want_c1_until = (dc1 + je.COLD_DAYS + je.COLD_WORD_DAYS) * 1440
        dc4 = base_day + 300
        mc4 = dc4 * 1440 + 600
        did4 = deeds.record(conn, "theft", X4, victim_id=V4, fort_id=fort,
                            county_id=county, minute=mc4, crime_key="theft",
                            deed_id="se_c4_deed")
        res4 = je.open_inquiry(conn, did4, opened_by=pid, minute=mc4)
        inq4 = res4["case_id"]
        cold_day4 = dc4 + je.COLD_DAYS
        b_c4 = set(open_words("inquiry_cold"))
        je._cold_sweep(conn, cold_day4, today_ord=cold_day4 + je.COLD_WORD_DAYS + 1)
        new_c4 = [e for e in open_words("inquiry_cold") if e not in b_c4]
        cdet4 = je.case_of(conn, inq4)["detail_obj"]
        check("C4 inquiry_cold carries until COLD_WORD_DAYS after cold day, and "
              "stale catch-up stamps cold_since with no word",
              bool(new_c1) and w_c1.get("until") == want_c1_until
              and cdet4.get("cold_since") == cold_day4
              and len(new_c4) == 0,
              f"until={w_c1.get('until')} want={want_c1_until} cdet4={cdet4} new_c4={new_c4}")
    finally:
        om.seat_holder = real_sh
        word._now = real_now


run()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
