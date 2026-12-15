"""
case_info_probe.py - cases C6a: information attempts (pry / bribe / threaten FOR what a soul knows of a case or a
soul) and blackmail's "tell" demand (plan §10o). Offline, deterministic, synthetic fixtures (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_info_probe

  1. the info stake's tier is FIXED (the favour tier), whatever the soul holds; only pry / bribe / threaten take it
  2. a won info attempt about a person lifts her private deed past tell_odds for THAT soul only, and the
     DYN_INFO_REVEAL line reaches her menu; a half win adds DYN_INFO_HALF
  3. the case lift: half turns a `saw` into `saw_unknown` (a descriptor, never the doer's id); full breaks a hush
  4. blackmail "tell": demand_line reads "that you tell all you know of"; an unknown about is refused;
     compliance on a case records a testified deed and teaches the lord the deed; on a person teaches the lord
     the deeds the soul holds of her
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, deed_menu, challenge as ch, testimony, blackmail  # noqa: E402
from db import justice_engine as je  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main(only=None):
    print("=== case info probe (cases C6a) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, gold=500):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid, "g": gold})

    def knows(a, b):
        probe_fixtures.create_cypher(conn,
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME]->(b)",
            {"a": a, "b": b})

    def via(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via", {"c": c, "d": d})
        return r[0][0] if r else ""

    def menu_of(speaker, pid, sess):
        everyone = [{"id": c, "name": c, "gold": 100} for c in (pid, speaker)]
        return deed_menu.build_deed_menu(conn, {"id": speaker, "name": speaker, "gold": 100}, everyone, sess,
                                         now_min=M + 60)

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        import cases_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        for c in ("ci_x", "ci_a", "ci_w", "ci_o"):
            char(c)
        for c in ("ci_x", "ci_a", "ci_w", "ci_o"):
            knows(pid, c)
            knows("ci_a", c)

        print("\n1. the tier is fixed")
        tiers = {ch.attempt_verdict(c, "info")["tier"] for c in ("extraction", "bribery", "intimidation")}
        check("every info attempt is diced at the favour tier", tiers == {ch.STAKE_TIERS["favour"]}, str(tiers))
        check("persuasion / seduction have no info stake",
              ch.attempt_verdict("persuasion", "info") is None and ch.attempt_verdict("seduction", "info") is None)

        print("\n2. a person: the private deed is lifted for the soul won over")
        did = deeds.record(conn, "theft", "ci_x", victim_id="ci_o", minute=M + 10, deed_id="deed_ci_theft",
                           witnesses=["ci_a"])
        check("the alewife holds it", via("ci_a", did) == "saw")
        sess = types.SimpleNamespace(members={pid}, pending_offers={}, challenge_rolls={})
        before = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("before: a private theft is not hers to tell a stranger", did not in before, str(before))
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "full"}
        m2 = menu_of("ci_a", pid, sess)
        after = [d["id"] for d in m2.get("tellable_deeds") or []]
        check("after a won info attempt: the deed is tellable", did in after, str(after))
        lines = deed_menu.menu_prompt_lines(m2) if hasattr(deed_menu, "menu_prompt_lines") else {}
        check("...and the reveal line rides her menu",
              ddx.DYN_INFO_REVEAL.split("{about}")[0] in (lines.get("tellable") or ""), str(lines)[:200])
        other = [d["id"] for d in menu_of("ci_w", pid, sess).get("tellable_deeds") or []]
        check("another soul is not lifted", did not in other)
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "half"}
        lines = deed_menu.menu_prompt_lines(menu_of("ci_a", pid, sess))
        check("a half win adds the half line",
              ddx.DYN_INFO_HALF.split("{about}")[0] in (lines.get("tellable") or ""))

        # C6a review decisions: half is a hint, never a name; full is never downgraded
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "half"}
        half_t = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("a half win adds NO tellable deed (a hint, never a name)", did not in half_t, str(half_t))
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "full"}
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_o")] = {"level": "half"}
        mix = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("full dominates a half on another subject of the same deed (sorted, deterministic)", did in mix, str(mix))
        sess.challenge_rolls.pop(testimony.info_key("ci_a", "person", "ci_o"), None)
        # source-level checks for the settle paths that need a whole talk to run
        here = os.path.dirname(HERE)
        src_pt = open(os.path.join(here, "parley_turn.py"), encoding="utf-8").read()
        src_main = open(os.path.join(here, "main.py"), encoding="utf-8").read()
        check("a lift never goes down: parley_turn keeps a standing full",
              '.get("level") != "full"' in src_pt)
        check("a failed INFO bribe never records bribery; a half-won one pays half",
              'and cls["stake"] != "info"' in src_pt and "max(1, _bribe_amt // 2)" in src_pt)
        i0 = src_main.index("def _clear_parley_state")
        check("the lift dies with the talk: _clear_parley_state drops every info| verdict",
              'startswith("info|")' in src_main[i0:i0 + 9000])

        print("\n3. a case: half names no one, full breaks the hush")
        case = je.case_of(conn, je.open_inquiry(conn, did, "", opened_by=pid, minute=M + 11)["case_id"])
        base = testimony.menu(conn, "ci_a", case, "what_saw")
        half = testimony.menu(conn, "ci_a", case, "what_saw", "half")
        check("a `saw` becomes `saw_unknown` on half",
              any(o["kind"] == "saw" for o in base) and any(o["kind"] == "saw_unknown" for o in half)
              and not any(o["kind"] == "saw" for o in half), str((base, half)))
        check("...with a descriptor, never the doer's id",
              all("ci_x" not in str(o["refs"]) for o in half if o["kind"] == "saw_unknown"), str(half))
        conn.execute("MATCH (c:Character {id: 'ci_a'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET k.hushed_by = 'ci_x', k.hush_how = 'paid'", {"d": did})
        hushed = testimony.menu(conn, "ci_a", case, "what_saw")
        lifted = testimony.menu(conn, "ci_a", case, "what_saw", "full")
        check("a hush offers a cover / dont_know; full lifts it",
              any(o["kind"] == "dont_know" for o in hushed) and any(o["kind"] == "saw" for o in lifted)
              and not any(o["kind"] == "dont_know" for o in lifted), str((hushed, lifted)))
        conn.execute("MATCH (c:Character {id: 'ci_a'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET k.hushed_by = '', k.hush_how = ''", {"d": did})

        print("\n4. blackmail: tell")
        hold = deeds.record(conn, "embezzlement", "ci_x", minute=M + 12, deed_id="deed_ci_hold",
                            witnesses=[pid])
        check("the lord holds a secret over ci_x", bool(via(pid, hold)))
        # (open_demand also wants an adult target the lord may press, which synthetic souls are not: the
        # validator and the line are checked directly)
        bad = blackmail._validate_kind(conn, pid, "ci_x", hold, "tell", {"about_kind": "case", "about_id": "no_such_case"})
        check("an unknown about is refused", not bad[0], str(bad))
        good = blackmail._validate_kind(conn, pid, "ci_x", hold, "tell", {"about": {"kind": "person", "id": "ci_a"}})
        check("a known person is a valid about", good[0] and good[2] == {"about_kind": "person", "about_id": "ci_a"},
              str(good))
        check("a demand about the pressed soul himself is refused",
              not blackmail._validate_kind(conn, pid, "ci_x", hold, "tell",
                                           {"about_kind": "person", "about_id": "ci_x"})[0])
        line = blackmail.demand_line(conn, {"demand_kind": "tell", "to_cid": "ci_x", "from_cid": pid,
                                            "about_kind": "person", "about_id": "ci_a"}, pid)
        check("a tell line reads 'that you tell all you know of'",
              line.startswith("that you tell all you know of"), line)
        # compliance on a case: the pressed soul's true hold goes on the file, the lord learns the deed
        cdid = deeds.record(conn, "theft", "ci_o", victim_id="ci_w", minute=M + 13, deed_id="deed_ci_case",
                            witnesses=["ci_x"])
        kase = je.case_of(conn, je.open_inquiry(conn, cdid, "", opened_by=pid, minute=M + 14)["case_id"])
        rec = {"id": "bm_ci", "from_cid": pid, "to_cid": "ci_x", "deed_id": hold, "demand_kind": "tell",
               "about_kind": "case", "about_id": kase["id"]}
        blackmail._tell_all(conn, rec, M + 40)
        tdeeds = rows("MATCH (d:Deed {kind: 'testified'}) WHERE d.ref_id = $r RETURN d.id", {"r": kase["id"]})
        check("compliance on a case records a testified deed", len(tdeeds) >= 1, str(tdeeds))
        check("...and the lord learns the case's deed, told", via(pid, cdid) in ("told", "saw", "did"), via(pid, cdid))
        # crime-flow H: deeds.known_by hides a deed the soul learned after "now" (nobody knows a deed
        # before the minute they learned it); this fixture's deeds sit at day 765000, past the world's
        # clock, so the person tells below run with the clock at the fixture's own time
        _real_now = deeds._now
        deeds._now = lambda _c: M + 10 * 1440
        # a person: the lord learns the deeds the soul holds whose cast includes her
        pdid = deeds.record(conn, "theft", "ci_a", victim_id="ci_o", minute=M + 15, deed_id="deed_ci_pers",
                            witnesses=["ci_x"])
        rec2 = dict(rec, about_kind="person", about_id="ci_a")
        blackmail._tell_all(conn, rec2, M + 41)
        check("compliance on a person teaches the lord what the soul holds of her", via(pid, pdid) == "told",
              via(pid, pdid))
        # C6a review decisions 6 / 7
        check("the lord himself as the subject is refused, in the one fixed line",
              blackmail._validate_kind(conn, pid, "ci_x", hold, "tell",
                                       {"about_kind": "person", "about_id": pid})
              == (False, "You have no such matter or name to ask of.", {}))
        char("ci_u")
        knows("ci_x", "ci_u")
        check("demand_line names the subject through the VIEWER's namer (an unknown name is masked)",
              "ci_u" not in blackmail.demand_line(conn, {"demand_kind": "tell", "to_cid": "ci_x", "from_cid": pid,
                                                         "about_kind": "person", "about_id": "ci_u"}, pid))
        # a doer pressed for a case he did himself: a confession, never a lie in the file
        ddid = deeds.record(conn, "theft", "ci_w", victim_id="ci_o", minute=M + 16, deed_id="deed_ci_doer")
        dcase = je.case_of(conn, je.open_inquiry(conn, ddid, "", opened_by=pid, minute=M + 17)["case_id"])
        r3 = blackmail._tell_all(conn, dict(rec, to_cid="ci_w", about_kind="case", about_id=dcase["id"]), M + 42)
        check("a doer's case tell records a confession and the lord learns it 'confessed'",
              r3.get("confessed") is True and via(pid, ddid) == "confessed", f"{r3} {via(pid, ddid)}")
        # a person tell never makes the pressed soul incriminate himself
        own = deeds.record(conn, "theft", "ci_w", victim_id="ci_a", minute=M + 18, deed_id="deed_ci_own")
        oth = deeds.record(conn, "theft", "ci_o", victim_id="ci_a", minute=M + 19, deed_id="deed_ci_oth",
                           witnesses=["ci_w"])
        blackmail._tell_all(conn, dict(rec, to_cid="ci_w", about_kind="person", about_id="ci_a"), M + 43)
        check("a person tell excludes the soul's own deeds but teaches what he merely holds",
              via(pid, own) == "" and via(pid, oth) == "told", f"{via(pid, own)!r} {via(pid, oth)!r}")
        deeds._now = _real_now

        print("\n5. C6a second review: the lord's own wrongs, a half hides who, one lift per case, the lift dies")
        # (1) a FULL lift makes a deed whose VICTIM is the lord tellable; an *_unknown hold unmasks; a doer never
        vdid = deeds.record(conn, "theft", "ci_x", victim_id=pid, minute=M + 20, deed_id="deed_ci_vic",
                            witnesses=["ci_a"])
        conn.execute("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) DELETE k",
                     {"c": pid, "d": vdid})
        sess.challenge_rolls.clear()
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "full"}
        vt = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("a full lift: the deed the lord is the VICTIM of is tellable", vdid in vt, str(vt))
        deeds.learn(conn, pid, vdid, "saw_unknown", minute=M + 21)
        vt = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("...and an *_unknown hold of the lord's does not hide it (telling unmasks)", vdid in vt, str(vt))
        mdid = deeds.record(conn, "theft", pid, victim_id="ci_o", minute=M + 22, deed_id="deed_ci_mine",
                            witnesses=["ci_a"])
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_o")] = {"level": "full"}
        vt = [d["id"] for d in menu_of("ci_a", pid, sess).get("tellable_deeds") or []]
        check("...never when the lord is a DOER of it", mdid not in vt, str(vt))
        sess.challenge_rolls.clear()
        # (3) a half hides WHO: no office, trade or noble role in the descriptor
        char("ci_s")
        conn.execute("MATCH (c:Character {id: 'ci_s'}) SET c.roles = ['Steward'], c.gender = 'Male'")
        knows(pid, "ci_s")
        sdid = deeds.record(conn, "theft", "ci_s", victim_id="ci_o", minute=M + 23, deed_id="deed_ci_stew",
                            witnesses=["ci_a"])
        scase = je.case_of(conn, je.open_inquiry(conn, sdid, "", opened_by=pid, minute=M + 24)["case_id"])
        shalf = [o for o in testimony.menu(conn, "ci_a", scase, "what_saw", "half") if o["kind"] == "saw_unknown"]
        check("a half win offers a descriptor", bool(shalf), str(shalf))
        check("...that carries no office (not 'steward'), never his id",
              all("steward" not in str(o["refs"]).lower() and "ci_s" not in str(o["refs"]) for o in shalf), str(shalf))
        # (4) one lift for a case and its people: a person lift on the accused breaks the hush on his case
        conn.execute("MATCH (c:Character {id: 'ci_a'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET k.hushed_by = 'ci_x', k.hush_how = 'paid'", {"d": did})

        def case_menu(speaker):
            everyone = [{"id": c, "name": c, "gold": 100} for c in (pid, speaker)]
            return deed_menu.build_deed_menu(conn, {"id": speaker, "name": speaker, "gold": 100}, everyone, sess,
                                             now_min=M + 60, ask_matter=case["id"], ask_topic="what_saw")
        sess.challenge_rolls[testimony.info_key("ci_a", "person", "ci_x")] = {"level": "full"}
        cm = case_menu("ci_a")
        opts = ((cm.get("testimony") or {}).get("options")) or []
        check("a person lift on the accused breaks the hush on his case",
              any(o["kind"] == "saw" for o in opts) and not any(o["kind"] == "dont_know" for o in opts), str(opts))
        check("...and the info line rides the witness's menu", bool(cm.get("info_open")), str(cm.get("info_open")))
        sess.challenge_rolls[testimony.info_key("ci_x", "person", "ci_x")] = {"level": "full"}
        check("the doer of the deed is given no info line", not case_menu("ci_x").get("info_open"))
        sess.challenge_rolls.clear()
        conn.execute("MATCH (c:Character {id: 'ci_a'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET k.hushed_by = '', k.hush_how = ''", {"d": did})
        # (5) the lift dies with the talk, every way (source level: a whole talk is needed to run them)
        j0 = src_main.index("def _withdraw_from_parley")
        check("a soul's lift dies when she is withdrawn from the talk",
              'info|{cid}|' in src_main[j0:j0 + 9000])
        check("a new talk (accept / casual / forced initiate) seeds no old lift",
              src_main.count("_clear_info_lifts()") >= 4)
        # (6) a guilty man resists a tell of a grave matter he did (a murder: severity 3 outweighs the dread)
        kdid = deeds.record(conn, "murder", "ci_w", victim_id="ci_a", minute=M + 25, deed_id="deed_ci_murder")
        kcase = je.case_of(conn, je.open_inquiry(conn, kdid, "", opened_by=pid, minute=M + 26)["case_id"])
        krec = {"id": "bm_ci_k", "from_cid": pid, "to_cid": "ci_w", "deed_id": hold, "demand_kind": "tell",
                "status": "open", "about_kind": "case", "about_id": kcase["id"]}
        check("a doer resists a tell on the case he did", blackmail.npc_decide_response(conn, krec) == "refuse")
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
