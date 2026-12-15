"""
case_claims2_probe.py - cases C5g-2a: the player forms, spreads and brings matters; go-betweens; sworn
witnesses (plan §10j). Offline, deterministic, synthetic fixtures (any world), the player is the world's own:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_claims2_probe

  1. a new claim (rumours.plant) is held by its maker alone; GET /api/claims lists it; tell_matter's path
     (justice_api.tell) teaches the talk and the claim shows who he told
  2. bring: council opens an inquiry (opened_by the lord); court presses the tale's alleged actor
  3. a go-between: spread_for_me arms a bribery attempt; a WON roll (_run_challenge, the escrowed coin)
     moves the coin, teaches him the tale, mints suborned (both hold it) and a go-between record; the
     daily step tells 2 a day (source him), never the alleged actor, stops when he is dead
  4. swear_to: arm validates (open case, stake small if he saw it else against); a won roll adds
     detail.sworn (one per witness; suborned when he did not see), a cover the testimony menu offers,
     a suborned deed when bought; the prosecution counts him firsthand; moot_session lists him first
  5. a sworn liar is a knowing liar; a lost bribe-for-a-lie may leave the suborned deed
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
from db import deeds, rumours, deed_catalog, go_between, testimony  # noqa: E402
from db import justice_engine as je, moot_session, challenge as ch  # noqa: E402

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


class _StubM:
    character_moods = {}
    character_locations = {}

    @staticmethod
    def _mood_now(_conn):
        return M


class _StubSess:
    def __init__(self):
        self.challenge_rolls = {}
        self.members = set()


def main(only=None):
    print("=== case claims 2 probe (cases C5g-2a) ===")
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
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via",
                 {"c": c, "d": d})
        return r[0][0] if r else ""

    def gold(c):
        return int(rows("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": c})[0][0] or 0)

    def win(actor, winner, attempt, tag):
        """Roll the ARMED attempt through the real pipeline, re-salting the words until it lands."""
        import parley_turn as pt
        for i in range(400):
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": actor["id"]})
            actor["gold"] = 500
            d, r = pt._run_challenge(_StubM, conn, None, actor, winner, f"{tag}{i}",
                                     trade_side_effects=True, tag="probe", sess=_StubSess(),
                                     attempt=attempt, player=actor, violence_out=[])
            if r and r["band"] in ("success", "partial_success"):
                return r
        return None

    try:
        deeds.configure(conn)
        # crime-flow H: deeds.known_by hides a deed learned after "now" (nobody knows a deed before he
        # learned it); this probe's fixture lives on a far day, so the deeds clock stands past it
        deeds._now = lambda _c: M + 1440
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        import cases_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        for c in ("c2_x", "c2_g", "c2_t1", "c2_t2", "c2_t3", "c2_t4", "c2_w", "c2_s"):
            char(c)
        for c in ("c2_x", "c2_g", "c2_t1", "c2_t2", "c2_t3", "c2_t4", "c2_w", "c2_s"):
            knows(pid, c)
        for c in ("c2_t1", "c2_t2", "c2_t3", "c2_t4", "c2_x"):
            knows("c2_g", c)

        print("\n1. a new claim, and telling it")
        check("the suborned kind is in the catalogue (chargeable as perjury, the crime it procured)",
              "suborned" in deed_catalog.CATALOG and deed_catalog.CATALOG["suborned"].crime_key == "perjury")
        rid = rumours.plant(conn, pid, "theft", [("c2_x", "actor")], minute=M)
        check("a new claim is known only to its maker",
              [(c, v) for c, v, _p in deeds.knowers(conn, rid)] == [(pid, "did")])
        cl = cases_api.claims_of(conn, pid)
        check("GET /api/claims lists it, told no one", any(
            c["deed_id"] == rid and c["told"] == [] and c["label"] for c in cl), str(cl))
        res = justice_api.tell(conn, pid, rid, ["c2_t1"], M)
        check("tell_matter (justice_api.tell) teaches the talk", res.get("ok") and via("c2_t1", rid) == "told",
              str(res))
        cl = cases_api.claims_of(conn, pid)
        check("the claim shows whom he has told", any(
            c["deed_id"] == rid and [t["cid"] for t in c["told"]] == ["c2_t1"] for c in cl), str(cl))

        print("\n2. bring a matter")
        out = cases_api.post_bring(rid, {"forum": "council"})
        kase = je.case_of(conn, out["case_id"])
        check("bring council opens an inquiry opened by the lord",
              kase["state"] == "inquiry" and ((kase["detail_obj"].get("inquiry") or {}).get("by") == pid),
              str(kase))
        rid2 = rumours.plant(conn, pid, "embezzlement", [("c2_x", "actor")], minute=M + 5)
        try:
            out2 = cases_api.post_bring(rid2, {"forum": "court"})
            if out2.get("reason") == "by_letter":
                # ORDERS TRAVEL (AFK-1129): a court officer not before him carries it by letter, keyed per deed + doer
                check("bring court with the officer away from him is an order by letter against the alleged",
                      (out2.get("order") or {}).get("kind") == "accuse"
                      and (out2["order"].get("args") or {}).get("doer_id") == "c2_x", str(out2))
                from db import matter_post as _mp
                _real_ff = _mp.face_to_face
                _mp.face_to_face = lambda *a, **k: True      # ... and spoken at once when he stands before him
                try:
                    out2 = cases_api.post_bring(rid2, {"forum": "court"})
                finally:
                    _mp.face_to_face = _real_ff
            k2 = je.case_of(conn, out2["case_id"])
            check("bring court presses the tale (a charged case against the alleged)",
                  k2["state"] in ("accused", "bound_over") and k2.get("accused_id") == "c2_x", str(k2))
        except Exception as exc:
            check("bring court presses the tale", False, repr(exc))

        print("\n3. a go-between")
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": pid})
        check("spread_for_me is refused (with its line) for a soul who knows no one",
              (lambda r: not r["ok"] and "no one to tell" in r["line"])(
                  go_between.arm(conn, pid, "c2_w", {"verb": "spread_for_me", "deed_id": rid, "amount": 5})))
        check("...for a purse that cannot cover the sum",
              (lambda r: not r["ok"] and "purse" in r["line"])(
                  go_between.arm(conn, pid, "c2_g", {"verb": "spread_for_me", "deed_id": rid, "amount": 10 ** 9})))
        check("...and for the tale's own cast (decision 5)",
              (lambda r: not r["ok"] and "cannot" in r["line"])(
                  go_between.arm(conn, pid, "c2_x", {"verb": "spread_for_me", "deed_id": rid, "amount": 5})))
        armed = go_between.arm(conn, pid, "c2_g", {"verb": "spread_for_me", "deed_id": rid, "amount": 40})
        check("spread_for_me arms a bribery attempt at favour with the task",
              armed["ok"] and armed["attempt"]["ctype"] == "bribery"
              and armed["attempt"]["stake"] == "favour" and armed["attempt"]["amount"] == 40
              and armed["attempt"]["task"] == {"kind": "spread", "deed_id": rid}, str(armed))
        check("...refused with no coin, for the tale's own subject, or for a tale he does not hold",
              not go_between.arm(conn, pid, "c2_g", {"verb": "spread_for_me", "deed_id": rid})["ok"]
              and not go_between.arm(conn, pid, "c2_x", {"verb": "spread_for_me", "deed_id": rid,
                                                         "amount": 5})["ok"]
              and not go_between.arm(conn, pid, "c2_g", {"verb": "spread_for_me", "deed_id": "nope",
                                                         "amount": 5})["ok"])
        actor = {"id": pid, "name": "the lord", "gold": 500}
        g = {"id": "c2_g", "name": "c2_g"}
        g0 = gold("c2_g")
        r = win(actor, g, armed["attempt"], "spread")
        check("a won roll lands", r is not None)
        check("the coin moved to the go-between (the bribe path)", gold("c2_g") == g0 + 40,
              f"{g0} -> {gold('c2_g')}")
        check("he learned the tale, source the player", via("c2_g", rid) == "told")
        subs = rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r RETURN d.id", {"r": rid})
        check("a suborned deed (payer and go-between both hold it)",
              len(subs) == 1 and via(pid, subs[0][0]) and via("c2_g", subs[0][0]), str(subs))
        from db import finance_engine as fe
        st = fe._load_state(conn)
        recs = [x for x in st.get("go_betweens") or () if x.get("deed_id") == rid]
        check("a go-between record with a ten-day run", len(recs) == 1
              and recs[0]["until_day"] - recs[0]["last_day"] == go_between.RUN_DAYS, str(recs))
        check("a go-between already carrying the tale is not armed twice",
              not go_between.arm(conn, pid, "c2_g", {"verb": "spread_for_me", "deed_id": rid, "amount": 5})["ok"])
        go_between.daily_step(conn, st, D + 1)
        told1 = [c for c in ("c2_t2", "c2_t3", "c2_t4") if via(c, rid) == "told"]
        src = rows("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE k.source = 'c2_g' "
                   "RETURN c.id ORDER BY c.id", {"d": rid})
        check("the daily step tells two a day, source the go-between", len(told1) == 2
              and sorted(x[0] for x in src) == sorted(told1), f"{told1} {src}")
        check("...never the alleged actor", via("c2_x", rid) in ("", None))
        go_between.daily_step(conn, st, D + 1)
        check("...and the same day twice tells no more",
              len([c for c in ("c2_t2", "c2_t3", "c2_t4") if via(c, rid) == "told"]) == 2)
        go_between.daily_step(conn, st, D + 2)
        check("the next day tells the last", all(via(c, rid) == "told" for c in ("c2_t2", "c2_t3", "c2_t4")))
        conn.execute("MATCH (c:Character {id: 'c2_g'}) SET c.is_dead = true")
        go_between.daily_step(conn, st, D + 3)
        check("a dead go-between's record is dropped",
              not [x for x in st.get("go_betweens") or () if x.get("cid") == "c2_g"])

        print("\n4. a sworn witness")
        tale = rumours.plant(conn, pid, "cheating", [("c2_x", "actor")], minute=M + 9)
        case = je.case_of(conn, je.open_inquiry(conn, tale, "", opened_by=pid, minute=M + 9)["case_id"])
        arm0 = go_between.arm(conn, pid, "c2_w", {"verb": "swear_to", "case_id": case["id"],
                                                  "mode": "bribery", "amount": 30})
        check("swear_to on what he did not see is `against`",
              arm0["ok"] and arm0["attempt"]["stake"] == "against" and arm0["attempt"]["ctype"] == "bribery"
              and arm0["attempt"]["task"]["saw"] is False, str(arm0))
        check("...refused with no open case, a bad mode, or the accused",
              not go_between.arm(conn, pid, "c2_w", {"verb": "swear_to", "case_id": "nope",
                                                     "mode": "persuasion"})["ok"]
              and not go_between.arm(conn, pid, "c2_w", {"verb": "swear_to", "case_id": case["id"],
                                                         "mode": "flattery"})["ok"])
        real = deeds.record(conn, "theft", "c2_x", victim_id="c2_t1", minute=M + 20, deed_id="deed_c2_real",
                            witnesses=["c2_s"])
        rcase = je.case_of(conn, je.open_inquiry(conn, real, "", opened_by=pid, minute=M + 21)["case_id"])
        rr = go_between.arm(conn, pid, "c2_s", {"verb": "swear_to", "case_id": rcase["id"], "mode": "persuasion"})
        check("swear_to on an unsolved crime names no one: refused, with its line (no culprit leaked)",
              not rr["ok"] and "no one is named" in rr["line"] + rr["reason"], str(rr))
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'c2_x'", {"k": rcase["id"]})
        rcase = je.case_of(conn, rcase["id"])
        check("...refused for the victim, the accused, the player, and a purse too thin",
              all(not go_between.arm(conn, pid, t, {"verb": "swear_to", "case_id": rcase["id"],
                                                    "mode": "persuasion"})["ok"] for t in ("c2_t1", "c2_x", pid))
              and not go_between.arm(conn, pid, "c2_s", {"verb": "swear_to", "case_id": rcase["id"],
                                                         "mode": "bribery", "amount": 10 ** 9})["ok"])
        armt = go_between.arm(conn, pid, "c2_s", {"verb": "swear_to", "case_id": rcase["id"],
                                                  "mode": "persuasion"})
        check("the roll tier is no oracle: a witness who truly saw it is still `against` (hidden saw flag stays)",
              armt["ok"] and armt["attempt"]["stake"] == "against" and armt["attempt"]["task"]["saw"] is True,
              str(armt))
        testimony.record(conn, "c2_s", rcase, "what_saw", {"id": "saw", "kind": "saw", "refs": {"doer": ["c2_x"]}},
                         ears=[pid])
        armt2 = go_between.arm(conn, pid, "c2_s", {"verb": "swear_to", "case_id": rcase["id"], "mode": "persuasion"})
        check("...`small` once the lord holds his `saw` testimony",
              armt2["ok"] and armt2["attempt"]["stake"] == "small", str(armt2))
        w = {"id": "c2_w", "name": "c2_w"}
        w0 = gold("c2_w")
        r = win(actor, w, arm0["attempt"], "swear")
        case = je.case_of(conn, case["id"])
        sw = (case["detail_obj"].get("sworn") or [])
        check("a won roll adds one sworn entry (suborned: he did not see it, paid)",
              r is not None and len(sw) == 1 and sw[0]["cid"] == "c2_w" and sw[0]["suborned"] is True
              and sw[0]["how"] == "paid" and gold("c2_w") == w0 + 30, str(sw))
        wmenu = testimony.menu(conn, "c2_w", case, "what_saw")
        check("no frozen cover story: the bought witness is offered a `saw` naming the accused (as an honest one)",
              not case["detail_obj"].get("cover") and any(
                  o["kind"] == "saw" and o["refs"].get("doer") == ["c2_x"] for o in wmenu)
              and {"dont_know", "deny", "refuse"} <= {o["kind"] for o in wmenu}, str(wmenu))
        check("_alleged: a rumour's actor, the case's accused, never a real crime's culprit",
              go_between._alleged(conn, tale) == "c2_x"
              and go_between._alleged(conn, "deed_c2_real") == ""
              and go_between._alleged(conn, "deed_c2_real", {"accused_id": "c2_s"}) == "c2_s")
        subs_swear = (rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r RETURN d.id",
                           {"r": case["id"]}) or [[""]])[0][0]
        check("a suborned deed (for:swear) was left", bool(subs_swear))
        go_between.settle(conn, actor, w, {"ctype": "bribery"}, "success", arm0["attempt"]["task"],
                          now_min=M + 30, moved=30)
        check("a sworn witness cannot be armed twice",
              (lambda r: not r["ok"] and "already" in r["line"])(
                  go_between.arm(conn, pid, "c2_w", {"verb": "swear_to", "case_id": case["id"],
                                                     "mode": "persuasion"})))
        check("one per (case, witness)", len(je.case_of(conn, case["id"])["detail_obj"]["sworn"]) == 1)
        case = je.case_of(conn, case["id"])
        pw = {c: b for c, b, _cr in je.prosecution_witnesses(conn, dict(case, accused_id="c2_x"))}
        check("the prosecution counts him firsthand", pw.get("c2_w") == 1.0, str(pw))
        check("a sworn liar is a knowing liar", "c2_w" in je.knowing_liars(conn, case))
        check("the moot calls him first", moot_session._witnesses_of(conn, dict(case, accused_id="c2_x"))[:1]
              == ["c2_w"])
        check("a withdrawn charge keeps what was sworn (INQUIRY_KEEP)", "sworn" in je.INQUIRY_KEEP)

        print("\n5. an honest witness, and a lost bribe")
        s = {"id": "c2_s", "name": "c2_s"}
        r = win(actor, s, armt["attempt"], "honest")
        rcase = je.case_of(conn, rcase["id"])
        sw = rcase["detail_obj"].get("sworn") or []
        check("an honest witness sworn is not suborned, has no cover and no suborned deed",
              r is not None and len(sw) == 1 and sw[0]["suborned"] is False
              and not (rcase["detail_obj"].get("cover")) and "c2_s" not in je.knowing_liars(conn, rcase)
              and not rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r RETURN d.id",
                           {"r": rcase["id"]}), str(sw))
        subs_before = [r[0] for r in rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r RETURN d.id ORDER BY d.id",
                                          {"r": case["id"]})]       # every earlier suborned deed (the paid one, any refused try)
        v = go_between.settle(conn, actor, {"id": "c2_t4", "name": "c2_t4"}, {"ctype": "persuasion"},
                              "full_failure", {"kind": "swear", "case_id": case["id"], "saw": False},
                              now_min=M + 40)
        check("a lost ask is a refusal and adds no oath",
              "not" in v and len(je.case_of(conn, case["id"])["detail_obj"].get("sworn") or []) <= 1)
        for k in range(60):         # the keyed 35% chance: the refuser SAW the attempt, he is no doer of it
            go_between.settle(conn, actor, {"id": "c2_t4", "name": "c2_t4"}, {"ctype": "bribery"}, "full_failure",
                              {"kind": "swear", "case_id": case["id"], "saw": False}, now_min=M + 50 + k * 1440)
            if rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r AND NOT d.id IN $o RETURN d.id",
                    {"r": case["id"], "o": subs_before}):
                break
        lost = rows("MATCH (c:Character)-[i:INVOLVED_IN]->(d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r "
                    "AND NOT d.id IN $o RETURN c.id, i.role ORDER BY c.id", {"r": case["id"], "o": subs_before})
        lostd = rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r AND NOT d.id IN $o RETURN d.id",
                     {"r": case["id"], "o": subs_before})
        check("a lost lying ask: the player alone is the doer; the refuser merely saw it and may report it",
              lost == [[pid, "actor"]] and bool(lostd) and via("c2_t4", lostd[0][0]) == "saw", str(lost))
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
