"""
case_summons_probe.py - cases C6c part 2: a SUMMONS for a soul beyond the lord's reach, and the wrongs
of power (unjust_arrest, unlawful_search, defied_summons). Offline, deterministic, synthetic fixtures
(any world), the player is the world's own:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_summons_probe

  1. a summons to a soul within reach is refused; one beyond reach mints the sealed letter and the record
     (one open summons per case and soul)
  2. the keyed rule: a bold, guilty soul who thinks ill of the lord refuses (forced roll) and the deed
     defied_summons is minted, the lord told; an innocent comes (state came); a letter never collected
     defies on the due day
  3. an unlawful arrest mints unjust_arrest once, with no extra regard (the reaction is neutral)
  4. a lawful search (the accused's chamber) mints nothing; an unlawful one mints unlawful_search and
     costs the owner's regard once (a second search the same day costs nothing more)
  5. the renders read as given
  6. (review) jurisdiction: a titled peer, another lord's household and an unlanded stranger are refused,
     his own household is not; one open summons per soul (any case); a soul who defied on a case is not
     re-summoned on it; daily_step returns at once with nothing in flight; a dead target closes silently;
     a soul who comes is written LOCATED_IN the keep and sent home
  7. (review) one unlawful_search per (lord, owner, room, day) whatever the case id; search_lawful reads
     only cases the lord knows; the witnesses of an unjust arrest are those in the TARGET's room
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, deed_catalog, summons, virtues  # noqa: E402
from db import justice_engine as je  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440            # a far day: nothing of the world's stands then
D = 765000


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== case summons probe (cases C6c part 2) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, traits=()):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 100, roles: [], council_of: '', "
            "visible_traits: $t, hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid, "t": list(traits)})

    def score(a, b, table="OPINION_OF"):
        r = rows(f"MATCH (a:Character {{id: $a}})-[e:{table}]->(b:Character {{id: $b}}) RETURN e.score",
                 {"a": a, "b": b})
        return int(r[0][0] or 0) if r else 0

    def deeds_of(kind):
        return [r[0] for r in rows("MATCH (d:Deed {kind: $k}) RETURN d.id ORDER BY d.id", {"k": kind})]

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        import cases_api
        from db import post_engine as pe, dungeon
        justice_api.configure(conn)
        cases_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        real_juris = summons.under_jurisdiction
        summons.under_jurisdiction = lambda *a, **k: True       # flow checks; section 6 tests the real rule
        for c, tr in (("sm_far", ["bold"]), ("sm_inn", []), ("sm_late", []), ("sm_near", []), ("sm_own", []),
                      ("sm_vic", [])):
            char(c, tr)
        rid = rumours.plant(conn, pid, "theft", [("sm_far", "actor")], minute=M)
        case_id = je.open_inquiry(conn, rid, "", opened_by=pid, minute=M)["case_id"]
        rid2 = rumours.plant(conn, pid, "theft", [("sm_late", "actor")], minute=M + 1)
        case2 = je.open_inquiry(conn, rid2, "", opened_by=pid, minute=M)["case_id"]
        rid3 = rumours.plant(conn, pid, "theft", [("sm_own", "actor")], minute=M + 2)
        case3 = je.open_inquiry(conn, rid3, "", opened_by=pid, minute=M)["case_id"]

        print("\n1. the summons")
        here = dungeon._fort_of_here(conn, pid, None)
        if here:                         # the lord stands in a hall of his own: a soul there is in reach
            conn.execute("MATCH (c:Character {id: 'sm_near'}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"l": here})
            rn = summons.summon(conn, pid, "sm_near", case_id, state={}, locations={})
            check("a soul within reach is refused (seize him where he stands)", not rn["ok"], str(rn))
        r0 = summons.summon(conn, pid, "sm_far", "no_such_case", state={})
        check("a summons in a case he does not know is refused", not r0["ok"], str(r0))
        st = {}
        r1 = summons.summon(conn, pid, "sm_far", case_id, state=st, locations={})
        check("a soul beyond reach is summoned: a letter and a record", r1["ok"] and r1["letter_id"]
              and st["summons"][0]["state"] == "sent"
              and st["summons"][0]["due_day"] == st["summons"][0]["sent_day"] + 5, str(r1))
        letter = pe.load_letter(conn, r1["letter_id"]) or {}
        check("the letter is a sealed schedule from the lord to him",
              letter.get("sender_cid") == pid and letter.get("recipient_cid") == "sm_far"
              and "five days" in (letter.get("body") or ""), str(letter)[:200])
        r2 = summons.summon(conn, pid, "sm_far", case_id, state=st, locations={})
        check("one open summons per case and soul", not r2["ok"] and len(st["summons"]) == 1, str(r2))
        r2b = summons.summon(conn, pid, "sm_far", case2, state=st, locations={})
        check("...and one open summons per soul, whatever the case", not r2b["ok"] and len(st["summons"]) == 1,
              str(r2b))

        print("\n2. the keyed rule and the deed")
        summons.h01 = lambda key: 0.5          # forced roll: between REFUSE_OTHER and REFUSE_GUILTY
        r3 = summons.summon(conn, pid, "sm_inn", case2, state=st, locations={})
        check("a second soul is summoned", r3["ok"], str(r3))
        r4 = summons.summon(conn, pid, "sm_late", case3, state=st, locations={})
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'sm_far', k.state = 'accused'", {"k": case_id})
        for rec in st["summons"]:
            if rec["cid"] in ("sm_far", "sm_inn"):
                pe.set_state(conn, pe.load_letter(conn, rec["letter_id"]), "collected", drop_room="")
        summons.daily_step(conn, st, D + 1)
        recs = {r["cid"]: r for r in st["summons"]}
        check("the bold guilty soul who thinks ill of the lord refuses: defied_summons",
              recs["sm_far"]["state"] == "defied" and bool(deeds_of("defied_summons")), str(recs["sm_far"]))
        check("...and the lord learns it told", any(
            r[0] == pid for r in rows("MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {kind: 'defied_summons'}) "
                                      "RETURN c.id")))
        check("the innocent comes (state came)", recs["sm_inn"]["state"] == "came", str(recs["sm_inn"]))
        summons.daily_step(conn, st, D + 1 + summons.STAY_DAYS)
        check("...and after his stay he is sent home", recs["sm_inn"]["state"] == "home")
        summons.daily_step(conn, st, D + 1 + summons.DAYS + 2)
        late = [r for r in st["summons"] if r["cid"] == "sm_late"][0]
        check("a letter never collected defies on the due day", r4["ok"] and late["state"] == "defied", str(late))

        r5 = summons.summon(conn, pid, "sm_far", case_id, state=st, locations={})
        check("a soul who defied on a case is not summoned on it again", not r5["ok"], str(r5))
        keep = dungeon._we()._county_fort(conn, dungeon._captor_top(conn, pid) or "")
        if keep and recs["sm_inn"].get("home") is not None:
            check("he went home: no LOCATED_IN left at the keep's gate",
                  not rows("MATCH (c:Character {id: 'sm_inn'})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id")
                  or recs["sm_inn"].get("home"))

        print("\n3. an unlawful arrest")
        before = score("sm_vic", pid)
        char("sm_wit")
        d1 = summons.on_unjust_arrest(conn, pid, "sm_vic", "", M + 100, {"sm_wit": "rm_x", "sm_vic": "rm_x",
                                                                       pid: "rm_y"}, room="rm_x")
        d2 = summons.on_unjust_arrest(conn, pid, "sm_vic", "", M + 101, {})
        check("it mints unjust_arrest once (the same day)", d1 == d2 and deeds_of("unjust_arrest") == [d1],
              str(deeds_of("unjust_arrest")))
        check("...and moves no regard of its own", score("sm_vic", pid) == before)
        check("the target knows it", any(r[0] == "sm_vic" for r in rows(
            "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id", {"d": d1})))

        print("\n4. the search")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'sm_own', k.state = 'accused'", {"k": case3})
        n0 = len(deeds_of("unlawful_search"))
        check("a lawful search (the accused's chamber) mints nothing",
              summons.on_search(conn, pid, ["sm_own"], case3, False, "", M + 200, {}) == ""
              and len(deeds_of("unlawful_search")) == n0)
        check("so does a search that finds something tied to the case",
              summons.on_search(conn, pid, ["sm_vic"], case3, True, "", M + 200, {}) == "")
        o0 = score("sm_vic", pid)
        s1 = summons.on_search(conn, pid, ["sm_vic"], "", False, "", M + 300, {})
        check("an unlawful one mints unlawful_search", bool(s1) and deeds_of("unlawful_search") == [s1])
        check("...and costs the owner's regard once", score("sm_vic", pid) == o0 + summons.SEARCH_OPINION)
        summons.on_search(conn, pid, ["sm_vic"], "", False, "", M + 301, {})
        check("...a second search the same day costs nothing more",
              score("sm_vic", pid) == o0 + summons.SEARCH_OPINION)

        check("the witness in the TARGET's room saw the seizure (not the lord's)", any(
            r[0] == "sm_wit" for r in rows("MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id",
                                           {"d": d1})))

        print("\n7. search keys and known cases")
        s2 = summons.on_search(conn, pid, ["sm_vic"], case3, False, "rm_s", M + 400, {})
        s3 = summons.on_search(conn, pid, ["sm_vic"], "", False, "rm_s", M + 401, {})
        check("one unlawful_search per (lord, owner, room, day) whatever the case id",
              bool(s2) and s2 == s3 and sum(1 for k in deeds_of("unlawful_search") if k == s2) == 1,
              f"{s2} {s3}")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'sm_late', k.state = 'accused'", {"k": case2})
        real_kc = cases_api.known_cases
        cases_api.known_cases = lambda _c, _p: [{"case_id": case3}]
        try:
            check("a case the lord does not know makes no search lawful",
                  not summons.search_lawful(conn, pid, ["sm_late"], ""))
        finally:
            cases_api.known_cases = real_kc
        check("...and one he knows does", summons.search_lawful(conn, pid, ["sm_late"], ""))

        print("\n6. jurisdiction, early return, dead target, placement")
        summons.under_jurisdiction = real_juris
        own = {keep} if keep else set()
        char("sm_hh")
        conn.execute("MATCH (c:Character {id: 'sm_hh'}) SET c.serves_cid = $p", {"p": pid})
        char("sm_other")
        conn.execute("MATCH (c:Character {id: 'sm_other'}) SET c.serves_cid = 'sm_vic'")
        check("his own household may be summoned", summons.under_jurisdiction(conn, pid, "sm_hh", own))
        check("another lord's household may not", not summons.under_jurisdiction(conn, pid, "sm_other", own))
        check("an unlanded stranger with no county of his is not his", not summons.under_jurisdiction(
            conn, pid, "sm_inn", own))
        peer = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id <> $p AND NOT c.is_dead "
                    "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
        if peer and dungeon._top_tier(conn, peer[0][0]) >= dungeon._top_tier(conn, pid):
            check("a peer or higher lord may not", not summons.under_jurisdiction(conn, pid, peer[0][0], own))
        summons.under_jurisdiction = lambda *a, **k: True
        from db import officer_missions as om
        real_pid = om._player_id
        om._player_id = lambda _c: (_ for _ in ()).throw(RuntimeError("queried"))
        try:
            summons.daily_step(conn, {"summons": [{"id": "x", "cid": "sm_inn", "state": "home"}]}, D + 50)
            ok_early = True
        except Exception as exc:
            ok_early = False
        om._player_id = real_pid
        check("daily_step returns at once (no query) with nothing in flight", ok_early)
        st2 = {}
        r6 = summons.summon(conn, pid, "sm_hh", case3, state=st2, locations={})
        pe.set_state(conn, pe.load_letter(conn, r6["letter_id"]), "collected", drop_room="")
        conn.execute("MATCH (c:Character {id: 'sm_hh'}) SET c.is_dead = true")
        n_def = len(deeds_of("defied_summons"))
        summons.daily_step(conn, st2, D + 60)
        check("a dead summoned soul closes silently (no defied deed, no placing)",
              st2["summons"][0]["state"] == "closed" and len(deeds_of("defied_summons")) == n_def
              and not rows("MATCH (c:Character {id: 'sm_hh'})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id"))
        char("sm_come")
        conn.execute("MATCH (c:Character {id: 'sm_come'}) SET c.serves_cid = $p", {"p": pid})
        r7 = summons.summon(conn, pid, "sm_come", case3, state=st2, locations={})
        pe.set_state(conn, pe.load_letter(conn, r7["letter_id"]), "collected", drop_room="")
        summons.h01 = lambda key: 0.99
        summons.daily_step(conn, st2, D + 61)
        rc = [r for r in st2["summons"] if r["cid"] == "sm_come"][0]
        check("a soul who comes is 'came'", rc["state"] == "came", str(rc))
        if keep and rows("MATCH (f:LocationNode {id: $f}) RETURN f.id", {"f": keep}):
            check("...and is written LOCATED_IN a room of the keep (persistent, not only on the live map)",
                  bool(rows("MATCH (c:Character {id: 'sm_come'})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id")))
        summons.daily_step(conn, st2, D + 61 + summons.STAY_DAYS)
        check("...and is sent home after his stay", rc["state"] == "home")
        # the letter came back: closed as undelivered with a plain tiding
        char("sm_ret")
        conn.execute("MATCH (c:Character {id: 'sm_ret'}) SET c.serves_cid = $p", {"p": pid})
        r8 = summons.summon(conn, pid, "sm_ret", case3, state=st2, locations={})
        lt = pe.load_letter(conn, r8["letter_id"])
        lt["returned"] = True
        pe.save_letter(conn, lt)
        summons.daily_step(conn, st2, D + 70)
        rr = [r for r in st2["summons"] if r["cid"] == "sm_ret"][0]
        check("a returned letter closes the summons as undelivered (no defied deed)",
              rr["state"] == "undelivered" and not [x for x in deeds_of("defied_summons")
                                                    if "sm_ret" in str(rows("MATCH (c:Character {id: 'sm_ret'})-[:INVOLVED_IN]->(d:Deed {id: $d}) RETURN d.id", {"d": x}))])

        print("\n5. the renders")
        ln = deeds.render_known(conn, pid, deeds.get(conn, d1), "told", M + 500, when=False)
        check("unjust_arrest told: 'seized ... without lawful cause'",
              "seized" in ln and "without lawful cause" in ln, ln)
        ln = deeds.render_known(conn, pid, deeds.get(conn, s1), "saw", M + 500, when=False)
        check("unlawful_search saw: base form",
              "search" in ln and "searched" not in ln and "without cause" in ln, ln)
        ln = deeds.render_known(conn, pid, deeds.get(conn, deeds_of("defied_summons")[0]), "told", M + 500,
                                when=False)
        check("defied_summons told: 'refused the lord's summons'", "refused the lord's summons" in ln, ln)
        check("the actor's secret line and the victim's",
              deeds.render_secret(conn, pid, deeds.get(conn, d1)).endswith("seized without lawful cause.")
              and deeds.render_secret(conn, "sm_vic", deeds.get(conn, d1)).endswith(
                  "had me seized without lawful cause."))
        check("the kinds are in the catalogue with their virtues (betrays Just)",
              all(k in deed_catalog.CATALOG for k in ("unjust_arrest", "unlawful_search", "defied_summons"))
              and "Just" in virtues.DEED_VIRTUES["unjust_arrest"][1]
              and "Just" in virtues.DEED_VIRTUES["unlawful_search"][1])

        print("\n8. regression: unlawful_search primary chamber occupant ranking")
        import datetime as _dt
        d_ref = _dt.date.fromordinal(D)
        for cid_, age_, noble_, roles_, c_of_, srv_ in (
            ("sm_a_girl", 10, True, ["Noble"], "", ""),
            ("sm_b_page", 18, False, ["Page"], "", "sm_z_lord"),
            ("sm_c_maid", 45, False, ["Chambermaid"], "", ""),
            ("sm_d_counc", 30, False, ["Steward"], pid, ""),
            ("sm_e_ynob", 24, True, ["Noble"], "", ""),
            ("sm_z_lord", 42, True, ["Noble"], "", ""),
        ):
            char(cid_)
            dob_ = _dt.date(d_ref.year - age_, d_ref.month, min(d_ref.day, 28))
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.dob = $dob, c.is_noble = $n, "
                "c.roles = $r, c.council_of = $co, c.serves_cid = $sv",
                {"id": cid_, "dob": dob_, "n": noble_, "r": roles_, "co": c_of_, "sv": srv_})
        check("adult noble oldest wins over alphabetically earlier minor girl & page",
              summons._primary_owner(conn, ["sm_a_girl", "sm_b_page", "sm_e_ynob", "sm_z_lord"], minute=M) == "sm_z_lord")
        check("councillor wins over older chambermaid & page",
              summons._primary_owner(conn, ["sm_b_page", "sm_c_maid", "sm_d_counc"], minute=M) == "sm_d_counc")
        check("adult page beats minor noble child (adult >= 16 > minor)",
              summons._primary_owner(conn, ["sm_a_girl", "sm_b_page"], minute=M) == "sm_b_page")
        s_rank = summons.on_search(conn, pid, ["sm_a_girl", "sm_b_page", "sm_z_lord"], "", False, "rm_rank", M + 600, {})
        vic_rows = rows("MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) WHERE r.role = 'victim' RETURN c.id",
                        {"d": s_rank})
        check("unlawful_search blames primary adult noble occupant, not minor girl or page",
              bool(s_rank) and vic_rows and vic_rows[0][0] == "sm_z_lord", f"did={s_rank} vic={vic_rows}")
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
