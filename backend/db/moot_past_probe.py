"""
moot_past_probe.py - PAST CASES of the moot hearing (batch-1129b WP-MOOTPAST),
through the REAL justice_api.moot_past (GET /api/moot/past) on a world copy.

Pins:
  A. COURT     - only the seat county's 'hall' cases, settled or moot: another
                 county's, a church case, a doom the shire spoke and a case held
                 over to a later sitting (still 'accused', hear_next) never list.
  B. TOLD      - a case the lord was never told of never lists, and fourteen
                 newer untold dooms do not starve the known ones (the told test
                 runs BEFORE the cap).
  C. ORDER     - newest settled first; each row carries settled_day, fort_id,
                 county_id.
  D. KNOWLEDGE - deed_id is the case's deed only when the lord holds it AND the
                 charge names its doer (justice_engine.charge_names_doer); a deed
                 he does not hold never leaks (nor one whose doer is another);
                 else the judgement deed he holds; else ''. Every deed_id served
                 is one he holds.
  E. GATE      - an unknown sitting, an empty ev_id, or a sitting at a seat the
                 lord does not hold answers ok False with no cases.
  F. INQUIRY   - an inquiry closed uncharged (no fault / culprit dead) never lists.
  G. GATE      - case_view's outcome gate: an untold doom never lists because
                 he holds its crime deed.
  H. TOWN      - a town-court sitting of his answers with that town's cases only.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe moot_past_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths
    from db import deeds
    from db import justice_engine as je
    from db import justice_model as jm
    from db import moot_session as ms
    from db import moot_probe as mp
    from db import town_court

    print("=== moot past-cases probe (batch-1129b WP-MOOTPAST) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        deeds.configure(conn)
        ms.ensure_schema(conn)
        pid, county, fort = mp._player_seat(conn)
        check("the player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return finish()
        import justice_api
        justice_api.configure(conn)
        je._told_armed[id(conn)] = True     # the told-before-tried rule is on

        today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()
        ev = None
        for d in range(today, today + 21):
            if jm.is_moot_day(d):
                ev = ms.seed_day(conn, fort, d)
                break
        check("a sitting of the lord's moot is minted", bool(ev), str(ev))
        if not ev:
            return finish()

        souls = [r[0] for r in _rows(conn, """
            MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false
              AND coalesce(c.is_placeholder, false) = false
              AND NOT 'Player' IN c.roles
            RETURN c.id ORDER BY c.id LIMIT 6""")]
        if len(souls) < 6:
            check("six souls to stage", False, str(len(souls)))
            return finish()
        A, B, C, D, E, F = souls

        def doom(day, by="moot", kind="bot"):
            return {"kind": kind, "by": by, "day": int(day)}

        def told(det):
            return dict(det, lord_told=1)

        def case(tag, accused, accuser, det, state="settled", court="hall",
                 cty=None, frt=None, deed_id="", days_ago=30, crime="theft"):
            return je.mint_case(conn, f"mp_{tag}", crime, accused,
                                accuser_id=accuser, victim_id=accuser,
                                fort_id=frt or fort, county_id=cty or county,
                                minted_minute=(today - days_ago) * 1440 + 600,
                                state=state, detail=det, court=court,
                                deed_id=deed_id)

        # K1: told, its deed held, the charge names the deed's doer -> the deed opens
        d1 = deeds.record(conn, "theft", A, victim_id=B, fort_id=fort, county_id=county,
                          minute=(today - 40) * 1440, crime_key="theft", deed_id="deed_mp_k1")
        deeds.learn(conn, pid, d1, "told", (today - 40) * 1440, feel=False, queue=False)
        k1 = case("k1", A, B, told({"doom": doom(today - 2)}), deed_id=d1, days_ago=40)
        # K2: told, its deed held, but the deed's doer is A and C is charged -> no deed
        d2 = deeds.record(conn, "theft", A, victim_id=D, fort_id=fort, county_id=county,
                          minute=(today - 50) * 1440, crime_key="theft", deed_id="deed_mp_k2")
        deeds.learn(conn, pid, d2, "told", (today - 50) * 1440, feel=False, queue=False)
        k2 = case("k2", C, D, told({"doom": doom(today - 5, kind="wite")}), deed_id=d2,
                  days_ago=50)
        # K3: told, its deed NOT held, a judgement deed he does not hold -> ''
        d3 = deeds.record(conn, "theft", E, victim_id=F, fort_id=fort, county_id=county,
                          minute=(today - 60) * 1440, crime_key="theft", deed_id="deed_mp_k3")
        k3 = case("k3", E, F, told({"doom": doom(today - 8)}), deed_id=d3, days_ago=60)
        j3 = town_court.record_judgement(conn, je.case_of(conn, k3), "bot", B,
                                         (today - 8) * 1440 + 600, ["court:keep"],
                                         teach_doers=False, fort_id=fort, county_id=county)
        # K4: told, its deed NOT held, the judgement deed held -> the judgement deed
        d4 = deeds.record(conn, "theft", F, victim_id=E, fort_id=fort, county_id=county,
                          minute=(today - 70) * 1440, crime_key="theft", deed_id="deed_mp_k4")
        k4 = case("k4", F, E, told({"doom": doom(today - 11)}), deed_id=d4, days_ago=70)
        j4 = town_court.record_judgement(conn, je.case_of(conn, k4), "bot", B,
                                         (today - 11) * 1440 + 600, ["court:keep"],
                                         teach_doers=False, fort_id=fort, county_id=county)
        if j4:
            deeds.learn(conn, pid, j4, "told", (today - 11) * 1440 + 700, feel=False, queue=False)
        # K5: settled but never told of (no word, no deed held) -> absent
        k5 = case("k5", B, A, {"doom": doom(today - 1)}, days_ago=20)
        # A: other courts and other states -> absent
        k_church = case("church", A, B, told({"doom": doom(today - 3)}), court="church")
        k_shire = case("shire", B, C, told({"doom": doom(today - 3, by="shire", kind="outlawed")}))
        k_held = case("held", C, D, told({"hear_next": True}), state="accused", days_ago=10)
        oc, ofort, _ol = mp._npc_seat(conn)
        k_other = (case("other", D, E, told({"doom": doom(today - 1)}), cty=oc, frt=ofort)
                   if oc else None)
        # F (FIX-B 11-29): inquiries closed UNCHARGED never came before a court, even told of
        k_nofault = case("nofault", A, B, told({
            "doom": {"kind": "no_fault", "by": "inquiry", "day": today - 1, "minute": (today - 1) * 1440},
            "closed": {"disposition": "no_fault", "by": B, "minute": (today - 1) * 1440}}))
        k_dead = case("culpdead", C, B, told({
            "closed": {"disposition": "culprit_dead", "by": B, "minute": (today - 1) * 1440,
                       "culprit": C}}), state="moot")
        # G: a doom never told of whose CRIME deed he holds (justice_engine.lord_told's deed branch) -> absent
        d6 = deeds.record(conn, "theft", D, victim_id=E, fort_id=fort, county_id=county,
                          minute=(today - 30) * 1440, crime_key="theft", deed_id="deed_mp_k6")
        deeds.learn(conn, pid, d6, "told", (today - 30) * 1440, feel=False, queue=False)
        k_deedonly = case("deedonly", D, E, {"doom": doom(today - 1)}, deed_id=d6)
        # H: the lord's TOWN COURT shares the window: its past cases are his hall cases of that town
        town_sid = "probe_mp_town"
        k_town = case("town", E, F, told({"doom": doom(today - 4, by="lord")}), frt=town_sid,
                      days_ago=25)
        # B: fourteen newer untold dooms must not starve the known ones
        flood = [case(f"flood{i}", A if i % 2 else B, C, {"doom": doom(today - 1)}, days_ago=3)
                 for i in range(14)]

        out = justice_api.moot_past(ev)
        rows = out.get("cases") or []
        ids = [r["id"] for r in rows]
        by = {r["id"]: r for r in rows}
        check("the route answers ok for his own sitting", out.get("ok") is True, str(out)[:200])
        check("its court is the seat county", out.get("county_id") == county, out.get("county_id"))
        # A. COURT
        check("A. every row is this county's hall court",
              all(r["court"] == "hall" and r["county_id"] == county for r in rows), str(rows)[:300])
        check("A. a church case does not list", k_church not in ids)
        check("A. a doom the shire spoke does not list", k_shire not in ids)
        check("A. a case held over to a later sitting does not list", k_held not in ids)
        if k_other:
            check("A. another county's doom does not list", k_other not in ids)
        check("A. only settled or moot rows",
              all(r["state"] in ("settled", "moot") for r in rows))
        # B. TOLD
        check("B. a case never told of does not list", k5 not in ids)
        check("B. the untold flood lists none", not any(f in ids for f in flood))
        check("B. the known cases outlast the untold flood",
              all(k in ids for k in (k1, k2, k3, k4)), str(ids))
        check("B. never more than the cap", len(rows) <= justice_api.MOOT_PAST_SHOWN)
        # C. ORDER
        days = [r["settled_day"] for r in rows]
        check("C. newest settled first", days == sorted(days, reverse=True), str(days))
        check("C. K1 dated by its doom's day", by.get(k1, {}).get("settled_day") == today - 2,
              str(by.get(k1)))
        check("C. rows carry fort_id", all("fort_id" in r for r in rows))
        # D. KNOWLEDGE
        check("D. a held deed whose charge names its doer opens",
              by.get(k1, {}).get("deed_id") == d1, str(by.get(k1)))
        check("D. a held deed naming ANOTHER doer never leaks",
              by.get(k2, {}).get("deed_id") == "", str(by.get(k2)))
        check("D. a deed (and a judgement) he does not hold never leaks",
              by.get(k3, {}).get("deed_id") == "" and bool(j3), f"{by.get(k3)} j3={j3}")
        check("D. the judgement deed he holds opens",
              bool(j4) and by.get(k4, {}).get("deed_id") == j4, f"{by.get(k4)} j4={j4}")
        check("D. every deed served is one he holds",
              all(not r["deed_id"] or deeds.via_of(conn, pid, r["deed_id"]) for r in rows))
        # F / G
        check("F. an inquiry closed no fault does not list", k_nofault not in ids)
        check("F. an inquiry closed on a dead culprit does not list", k_dead not in ids)
        check("G. an untold doom whose crime deed he holds does not list", k_deedonly not in ids)
        check("H. the keep's roll lists the town's case too (one county court)", k_town in ids, str(ids))
        # H. THE TOWN COURT
        t_ev = town_court.event_id(town_sid, today, 1)
        t_det = {"county_id": county, "settlement_id": town_sid, "ruler_id": pid, "judge_id": pid,
                 "heard": [], "read": [], "flags": {"moot": True, "town_court": True}}
        import datetime as _dt
        import json as _json
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: $type, "
            "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
            "target_id: '', thread_id: '', template_key: 'town_court_sitting', "
            "state: 'scheduled', juiciness: 3, is_public: true, abs_minute: $abs, "
            "duration_min: 120, created_date: $day, rumor_t0: 0, detail: $detail})",
            {"id": t_ev, "d": "The lord's court sits in the town hall.", "type": town_court.EVENT_TYPE,
             "f": town_sid, "abs": today * 1440 + 600, "day": _dt.date.fromordinal(today),
             "detail": _json.dumps(t_det)})
        tout = justice_api.moot_past(t_ev)
        tids = [r["id"] for r in tout.get("cases") or []]
        check("H. a town-court sitting answers ok, its county", tout.get("ok") is True
              and tout.get("county_id") == county, str(tout)[:200])
        check("H. it lists the town's own case and not the keep's", k_town in tids and k1 not in tids,
              str(tids))
        # E. GATE
        nope = justice_api.moot_past("ev_moot_nowhere_1")
        check("E. an unknown sitting answers ok False, no cases",
              nope.get("ok") is False and not nope.get("cases"))
        blank = justice_api.moot_past("")
        # crime-flow FR4 [2]: no sitting named answers HIS OWN moot (his first county) - the Moot
        # Roll's past cases; an unknown sitting (above) still answers ok False
        check("E. no sitting named answers his own moot (ok, a county he holds)",
              blank.get("ok") is True and blank.get("county_id") == county, str(blank)[:200])
        if ofort:
            for d in range(today, today + 21):
                if jm.is_moot_day(d):
                    oev = ms.seed_day(conn, ofort, d) or ms.event_id(ofort, d)
                    break
            other = justice_api.moot_past(oev)
            check("E. another lord's sitting answers ok False",
                  other.get("ok") is False and not other.get("cases"), str(other)[:200])
    finally:
        del conn
        db.close()
    finish()


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
