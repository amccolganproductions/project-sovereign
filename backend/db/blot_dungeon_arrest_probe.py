"""
blot_dungeon_arrest_probe.py - Regression probe for:
  #19 Norse human sacrifice blót (war captives via PRISONER_OF, war-captured
      enemy nobles of any faith, same-faith noble vassal/kin penalty + virtues,
      non-war same-faith nobles barred)
  #26 Dungeon fates parity (90-day last_sacrifice_day cooldown, child fence,
      noble/war-captive rules shared between dungeon.fate_options and
      religion_mechanics.sacrifice; dungeon _fate_sacrifice stamps cooldown)
  #17 POST /api/dungeon/arrest lawful check after POST /api/cases/open turns
      a theft deed into an inquiry (preserves lawful=True, cause='theft',
      deed_id=did without breaking C2.2 heard-only or unknown-doer guards)

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe blot_dungeon_arrest_probe
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import cases_api  # noqa: E402
import justice_api  # noqa: E402
from db import deeds, dungeon as dg, justice_engine as je  # noqa: E402
from db import probe_fixtures, religion, religion_mechanics as rm  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _one(conn, q, p=None):
    r = conn.execute(q, p or {})
    return r.get_next() if r.has_next() else None


def _score(conn, a, b, tbl):
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->"
                     f"(y:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


def _set_edge(conn, a, b, tbl, score):
    if _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->"
                  f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b}):
        conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->"
                     f"(y:Character {{id: $b}}) SET r.score = $s",
                     {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{tbl} {{score: $s}}]->(y)",
                     {"a": a, "b": b, "s": int(score)})


def _mk_char(conn, cid, name, dob, *, noble=False, roles=None, council_of="",
             traits=None, faith="rel_norse", loc_id=""):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $n, dob: $dob, gender: 'Male', "
        "gold: 100, piety: 40, stress: 0, roles: $r, council_of: $co, "
        "visible_traits: $vt, hidden_traits: [], is_noble: $nob, is_dead: false})",
        {"id": cid, "n": name, "dob": dob, "r": list(roles or ["Resident"]),
         "co": council_of, "vt": list(traits or []), "nob": bool(noble)},
    )
    if faith:
        religion.follow(conn, cid, faith)
    if loc_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})


def main():
    print("=== blot / dungeon sacrifice / arrest inquiry probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        rm.ensure_schema(conn)
        dg.ensure_schema(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        justice_api.configure(conn)

        pid, tops = dg.player_tops(conn)
        seat_tid = sorted(tops)[0]
        today = dg.today_ord(conn)
        today_d = datetime.date.fromordinal(today)
        adult_dob = datetime.date(today_d.year - 28, 3, 15)
        child_dob = datetime.date(today_d.year - 9, 6, 1)
        fort = dg._we()._county_fort(conn, seat_tid)
        keep = dg._keep_structure(conn, fort)
        places, counties = justice_api._player_counties(pid, conn)
        county = sorted(counties)[0] if counties else ""

        # Make player Norse with clean cooldown
        religion.follow(conn, pid, "rel_norse")
        conn.execute("MATCH (c:Character {id: $p}) SET c.last_sacrifice_day = 0, "
                     "c.piety = 30", {"p": pid})

        # ------------------------------------------------------------------ 1
        print("\n1. #19 war-captive thrall sacrifice via PRISONER_OF")
        _mk_char(conn, "bd_cap_low", "Lowborn Captive", adult_dob,
                 noble=False, roles=["Resident"], faith="rel_catholic", loc_id=keep)
        dg.capture(conn, "bd_cap_low", seat_tid, today, "war", war_id="w_bd_1")
        opts = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_cap_low", day=today)}
        check("1.1 dungeon fate_options allows sacrificing PRISONER_OF war captive",
              opts["sacrifice"]["available"], str(opts["sacrifice"]))
        ok, why = rm.sacrifice(conn, pid, "thrall", victim_cid="bd_cap_low")
        dead_row = _one(conn, "MATCH (c:Character {id: 'bd_cap_low'}) "
                              "RETURN coalesce(c.is_dead, false), c.death_cause")
        check("1.2 rm.sacrifice(kind='thrall') accepts PRISONER_OF war captive",
              ok and bool(dead_row and dead_row[0]) and not dg.edge_of(conn, "bd_cap_low"),
              f"ok={ok} why={why} dead={dead_row}")

        # ------------------------------------------------------------------ 2
        print("\n2. #26 90-day cooldown & child fence parity")
        _mk_char(conn, "bd_cap_cd", "Cooldown Captive", adult_dob,
                 noble=False, roles=["Resident"], faith="rel_catholic", loc_id=keep)
        dg.capture(conn, "bd_cap_cd", seat_tid, today, "war", war_id="w_bd_2")
        opts_d0 = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_cap_cd", day=today)}
        opts_d89 = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_cap_cd", day=today + 89)}
        opts_d90 = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_cap_cd", day=today + 90)}
        ok_cd, why_cd = rm.sacrifice(conn, pid, "thrall", victim_cid="bd_cap_cd")
        check("2.1 day 0 cooldown blocks both dungeon fate_options and rm.sacrifice",
              not opts_d0["sacrifice"]["available"] and not ok_cd
              and opts_d0["sacrifice"]["why_not"] == why_cd,
              f"opts={opts_d0['sacrifice']} rm=({ok_cd}, {why_cd})")
        check("2.2 day +89 still blocked, day +90 available",
              not opts_d89["sacrifice"]["available"] and opts_d90["sacrifice"]["available"],
              f"d89={opts_d89['sacrifice']} d90={opts_d90['sacrifice']}")

        conn.execute("MATCH (c:Character {id: $p}) SET c.last_sacrifice_day = 0", {"p": pid})
        _mk_char(conn, "bd_child", "Captive Child", child_dob,
                 noble=False, roles=["Resident"], faith="rel_catholic", loc_id=keep)
        dg.capture(conn, "bd_child", seat_tid, today, "war", war_id="w_bd_3")
        opts_ch = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_child", day=today)}
        ok_ch, why_ch = rm.sacrifice(conn, pid, "thrall", victim_cid="bd_child")
        check("2.3 child captive blocked in both dungeon fate_options and rm.sacrifice",
              not opts_ch["sacrifice"]["available"] and "child" in opts_ch["sacrifice"]["why_not"]
              and not ok_ch and "child" in why_ch,
              f"opts={opts_ch['sacrifice']} rm=({ok_ch}, {why_ch})")
        dg.release(conn, "bd_child", "probe", today)
        dg.release(conn, "bd_cap_cd", "probe", today)

        # ------------------------------------------------------------------ 3
        print("\n3. #19 noble sacrifice rules (enemy war noble, same-faith penalty, non-war barred)")
        _mk_char(conn, "bd_vas_norse", "Norse Vassal", adult_dob,
                 noble=True, council_of=pid, traits=["Just", "Compassionate"],
                 faith="rel_norse", loc_id=keep)
        _mk_char(conn, "bd_vas_cath", "Catholic Vassal", adult_dob,
                 noble=True, council_of=pid, traits=["Just"],
                 faith="rel_catholic", loc_id=keep)
        for v in ("bd_vas_norse", "bd_vas_cath"):
            _set_edge(conn, v, pid, "OPINION_OF", 20)
            _set_edge(conn, v, pid, "TRUST_OF", 20)
            _set_edge(conn, v, pid, "FEAR_OF", 0)

        # 3a: non-war same-faith noble is barred in BOTH doors
        _mk_char(conn, "bd_nob_nonwar", "Non-War Norse Noble", adult_dob,
                 noble=True, faith="rel_norse", loc_id=keep)
        dg.capture(conn, "bd_nob_nonwar", seat_tid, today, "tyranny", war_id="")
        opts_nw = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_nob_nonwar", day=today)}
        ok_nw, why_nw = rm.sacrifice(conn, pid, "thrall", victim_cid="bd_nob_nonwar")
        check("3.1 non-war same-faith noble barred in both dungeon and rm.sacrifice",
              not opts_nw["sacrifice"]["available"] and not ok_nw
              and opts_nw["sacrifice"]["why_not"] == why_nw
              and "noble" in why_nw.lower(),
              f"opts={opts_nw['sacrifice']} rm=({ok_nw}, {why_nw})")
        dg.release(conn, "bd_nob_nonwar", "probe", today)

        # 3b: war-captured different-faith noble allowed without same-faith vassal penalty
        _mk_char(conn, "bd_nob_cath", "Enemy Catholic Noble", adult_dob,
                 noble=True, faith="rel_catholic", loc_id=keep)
        dg.capture(conn, "bd_nob_cath", seat_tid, today, "war", war_id="w_bd_4")
        opts_nc = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_nob_cath", day=today)}
        ok_nc, why_nc = rm.sacrifice(conn, pid, "thrall", victim_cid="bd_nob_cath")
        check("3.2 war-captured different-faith noble allowed",
              opts_nc["sacrifice"]["available"] and ok_nc,
              f"opts={opts_nc['sacrifice']} rm=({ok_nc}, {why_nc})")
        check("3.3 different-faith noble sacrifice does not apply same-faith vassal tyranny",
              _score(conn, "bd_vas_norse", pid, "TRUST_OF") == 20,
              f"trust={_score(conn, 'bd_vas_norse', pid, 'TRUST_OF')}")

        # 3c: war-captured SAME-FAITH noble allowed via dungeon.apply_fate, stamps cooldown,
        # and hits same-faith vassal + victim kin heavily (and routes esteem via virtues.judge)
        conn.execute("MATCH (c:Character {id: $p}) SET c.last_sacrifice_day = 0", {"p": pid})
        _mk_char(conn, "bd_nob_norse", "Enemy Norse Noble", adult_dob,
                 noble=True, faith="rel_norse", loc_id=keep)
        _mk_char(conn, "bd_nob_kin", "Norse Noble Kin", adult_dob,
                 noble=True, traits=["Just", "Compassionate"], faith="rel_norse", loc_id=keep)
        conn.execute("MATCH (p:Character {id: 'bd_nob_kin'}), (c:Character {id: 'bd_nob_norse'}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(c)")
        _set_edge(conn, "bd_nob_kin", pid, "OPINION_OF", 10)
        _set_edge(conn, "bd_nob_kin", pid, "TRUST_OF", 10)
        _set_edge(conn, "bd_vas_norse", pid, "OPINION_OF", 20)
        _set_edge(conn, "bd_vas_norse", pid, "TRUST_OF", 20)
        _set_edge(conn, "bd_vas_norse", pid, "FEAR_OF", 0)
        _set_edge(conn, "bd_vas_cath", pid, "OPINION_OF", 20)
        _set_edge(conn, "bd_vas_cath", pid, "TRUST_OF", 20)

        dg.capture(conn, "bd_nob_norse", seat_tid, today, "war", war_id="w_bd_5")
        opts_nn = {o["fate"]: o for o in dg.fate_options(conn, pid, "bd_nob_norse", day=today)}
        res_nn = dg.apply_fate(conn, pid, "bd_nob_norse", "sacrifice", day=today)
        check("3.4 war-captured same-faith noble allowed in dungeon fate & apply_fate",
              opts_nn["sacrifice"]["available"] and bool(res_nn.get("ok")),
              f"opts={opts_nn['sacrifice']} res={res_nn}")
        check("3.5 dungeon apply_fate('sacrifice') stamps last_sacrifice_day",
              rm._last_sacrifice_day(conn, pid) == today,
              str(rm._last_sacrifice_day(conn, pid)))
        check("3.6 same-faith vassal takes heavy opinion/trust/fear penalty",
              _score(conn, "bd_vas_norse", pid, "OPINION_OF") <= 20 + rm.HSAC_SAME_FAITH_NOBLE_VASSAL_OPINION
              and _score(conn, "bd_vas_norse", pid, "TRUST_OF") <= 20 + rm.HSAC_SAME_FAITH_NOBLE_VASSAL_TRUST
              and _score(conn, "bd_vas_norse", pid, "FEAR_OF") >= rm.HSAC_SAME_FAITH_NOBLE_VASSAL_FEAR,
              f"op={_score(conn, 'bd_vas_norse', pid, 'OPINION_OF')} "
              f"tr={_score(conn, 'bd_vas_norse', pid, 'TRUST_OF')} "
              f"fe={_score(conn, 'bd_vas_norse', pid, 'FEAR_OF')}")
        check("3.7 victim kin takes heavy opinion/trust penalty",
              _score(conn, "bd_nob_kin", pid, "OPINION_OF") <= 10 + rm.HSAC_SAME_FAITH_NOBLE_KIN_OPINION
              and _score(conn, "bd_nob_kin", pid, "TRUST_OF") <= 10 + rm.HSAC_SAME_FAITH_NOBLE_KIN_TRUST,
              f"op={_score(conn, 'bd_nob_kin', pid, 'OPINION_OF')} "
              f"tr={_score(conn, 'bd_nob_kin', pid, 'TRUST_OF')}")
        check("3.8 different-faith vassal does not take same-faith vassal trust penalty",
              _score(conn, "bd_vas_cath", pid, "TRUST_OF") == 20,
              f"cath_trust={_score(conn, 'bd_vas_cath', pid, 'TRUST_OF')}")

        # ------------------------------------------------------------------ 4
        print("\n4. #17 lawful arrest after POST /api/cases/open turns theft deed into inquiry")
        _mk_char(conn, "bd_thief", "Thief Suspect", adult_dob, noble=False, loc_id=keep)
        _mk_char(conn, "bd_innocent", "Innocent Bystander", adult_dob, noble=False, loc_id=keep)
        _mk_char(conn, "bd_unk_thief", "Unknown Thief", adult_dob, noble=False, loc_id=keep)
        now_min = today * 1440 + 600
        locs = {pid: keep, "bd_thief": keep, "bd_innocent": keep, "bd_unk_thief": keep}

        did_theft = deeds.record(
            conn, "theft", "bd_thief", victim_id=pid, minute=now_min - 60,
            fort_id=fort, county_id=county, deed_id="deed_bd_theft_1",
        )
        # Player learns second-hand -> belief='heard'
        deeds.learn(conn, pid, did_theft, "told", now_min - 30,
                    belief="heard", feel=False, queue=False)
        pre_gate = dg.can_arrest(conn, pid, "bd_thief", deed_id=did_theft, locations=locs)
        check("4.1 before open_case, heard-only theft deed is still tyranny (C2.2)",
              pre_gate.get("ok") and not pre_gate["lawful"] and pre_gate["cause"] == "tyranny",
              str(pre_gate))

        oc = cases_api.open_case(conn, pid, did_theft, minute=now_min - 10)
        check("4.2 cases_api.open_case opens inquiry on theft deed",
              bool(oc.get("ok")) and bool(oc.get("case_id")), str(oc))

        # Innocent bystander on that deed is still tyranny
        inn_gate = dg.can_arrest(conn, pid, "bd_innocent", deed_id=did_theft, locations=locs)
        check("4.3 innocent bystander with open inquiry deed is still tyranny",
              inn_gate.get("ok") and not inn_gate["lawful"] and inn_gate["cause"] == "tyranny",
              str(inn_gate))

        # Arresting the actual suspect with deed_id right after open_case is LAWFUL
        arr = dg.arrest(conn, pid, "bd_thief", deed_id=did_theft,
                        day=today, minute=now_min, locations=locs)
        rec_t = (dg.load_state(conn).get("p") or {}).get("bd_thief") or {}
        check("4.4 arrest on theft deed after open_case is lawful with deed_id preserved",
              bool(arr.get("ok")) and arr.get("lawful") is True
              and arr.get("cause") == "theft" and arr.get("deed_id") == did_theft
              and rec_t.get("lawful") is True and rec_t.get("cause") == "theft"
              and rec_t.get("deed_id") == did_theft,
              f"arr={arr} rec={rec_t}")

        # Unknown-doer deed + open_case must NOT make arresting a suspect lawful
        did_unk = deeds.record(
            conn, "theft", "bd_unk_thief", victim_id=pid, minute=now_min - 60,
            fort_id=fort, county_id=county, deed_id="deed_bd_theft_unk",
        )
        deeds.learn(conn, pid, did_unk, "told_unknown", now_min - 30,
                    belief="heard", feel=False, queue=False)
        cases_api.open_case(conn, pid, did_unk, minute=now_min - 5)
        unk_gate = dg.can_arrest(conn, pid, "bd_unk_thief", deed_id=did_unk, locations=locs)
        check("4.5 unknown-doer theft inquiry still does not grant lawful arrest",
              unk_gate.get("ok") and not unk_gate["lawful"] and unk_gate["cause"] == "tyranny",
              str(unk_gate))

    finally:
        conn.close()
        db.close()

    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
