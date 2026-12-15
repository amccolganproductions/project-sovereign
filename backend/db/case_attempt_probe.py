"""
case_attempt_probe.py - cases C7c: NPCs make the case attempts (db/case_attempts.py). Offline, deterministic,
synthetic fixtures (any world); the dice are forced by patching challenge.roll_challenge:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_attempt_probe

  1. no offer without a stake; the accuser beside a soul is offered INFO, the mode by nature; the player is
     never a target; a child beside is no target
  2. SWEAR only for a charged case's accuser (persuasion to the one who told him he saw it; a Deceitful
     accuser may buy / threaten anyone)
  3. a forced success teaches the actor the target's holding (told); a partial teaches it told_unknown and a
     bribe pays half; a failure costs regard and no coin
  4. a won SWEAR writes detail.sworn {cid, suborned, how, by}
  5. the budget: 2 attempts a keep a day, one per (actor, target, case) ever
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
from db import deeds, case_attempts as ca, challenge as ch, justice_engine as je  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440            # a far day: nothing of the world's stands then


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== case attempt probe (cases C7c) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_roll = ch.roll_challenge
    forced = {"band": "success"}
    ch.roll_challenge = lambda *a, **k: {"band": forced["band"], "roll": 1, "dc": 50, "mod": 0}

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, gold=100, traits=(), age=30):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: [], council_of: '', "
            "visible_traits: $t, hidden_traits: [], piety: 50, oft_guilty: 0, is_noble: false, is_dead: false})",
            {"id": cid, "g": gold, "t": list(traits)})
        from db import drama_engine
        today, _m = drama_engine.game_clock(conn)
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = date($d)",
                     {"id": cid, "d": f"{today.year - age}-01-01"})

    def gold(c):
        return int(rows("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": c})[0][0] or 0)

    def via(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via", {"c": c, "d": d})
        return r[0][0] if r else ""

    def opinion(a, b):
        r = rows("MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) RETURN e.score",
                 {"a": a, "b": b})
        return int(r[0][0]) if r else None

    def run(ctx, tid, now):
        """Execute the offer the decision would have picked (the exact offer, as _decide_llm persists it)."""
        o = ca.offers(conn, "ca_acc", ctx, now)
        o = next((x for x in o if x["target_cid"] == tid), {"target_cid": tid})
        return ca.execute(conn, "ca_acc", ctx, o, now)

    def ctx_of(cid, beside, keep, traits=(), pid=None):
        return {"fort_id": keep, "player_id": pid, "age": 30, "trait_names": list(traits),
                "co_present": [{"cid": b, "name": b} for b in beside]}

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        for c in ("ca_acc", "ca_x", "ca_w", "ca_s", "ca_v", "ca_idle", "ca_t3", "ca_b1", "ca_b2", "ca_b3", "ca_u", "ca_hid", "ca_str", "ca_pris"):
            char(c)
        char("ca_kid", age=5)
        char("ca_dec", traits=("Deceitful",))
        char("ca_poor", gold=3, traits=("Honest",))
        for a, b in (("ca_s", "ca_acc"), ("ca_w", "ca_acc"), ("ca_t3", "ca_acc"), ("ca_poor", "ca_acc")):
            probe_fixtures.create_cypher(conn,
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: 0}]->(b)",
                {"a": a, "b": b})
        did = deeds.record(conn, "theft", "ca_x", victim_id="ca_v", minute=M, deed_id="deed_ca_theft",
                           witnesses=["ca_w"])
        case_id = je.open_inquiry(conn, did, "", opened_by=pid, minute=M + 1)["case_id"]
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.fort_id = 'ca_keep'", {"k": case_id})

        print("\n1. offers")
        check("no offer without a stake (a bystander beside a soul)",
              ca.offers(conn, "ca_idle", ctx_of("ca_idle", ["ca_s"], "ca_keep"), M + 10) == [])
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accuser_id = 'ca_acc', k.state = 'accused', "
                     "k.accused_id = 'ca_x'", {"k": case_id})
        o = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_s"], "ca_keep"), M + 10)
        check("the accuser beside a soul is offered INFO, bribery by nature (a purse, not Honest)",
              len(o) == 1 and o[0]["kind"] == "info" and o[0]["ctype"] == "bribery"
              and o[0]["target_cid"] == "ca_s", str(o))
        check("the choice line fills the Opus constant", "for what they know of" in ca.choice_line(o[0]), str(o))
        conn.execute("MATCH (c:Character {id: 'ca_acc'}) SET c.gold = 2")
        o3 = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_s"], "ca_keep", traits=("Cruel",)), M + 10)
        check("a thin purse and a Cruel soul: intimidation; a thin purse alone: extraction",
              o3 and o3[0]["ctype"] == "intimidation"
              and ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_s"], "ca_keep"), M + 10)[0]["ctype"]
              == "extraction")
        conn.execute("MATCH (c:Character {id: 'ca_acc'}) SET c.gold = 100")
        check("the player is never offered as a target",
              ca.offers(conn, "ca_acc", ctx_of("ca_acc", [pid], "ca_keep", pid=pid), M + 10) == [])
        check("a child beside is no target", ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_kid"], "ca_keep"),
                                                        M + 10) == [])
        check("the accused beside is no target (a doer he knows of)",
              ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_x"], "ca_keep"), M + 10) == [])

        print("\n2. SWEAR")
        deeds.learn(conn, "ca_acc", did, "told", M + 5, source="ca_w")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'inquiry'", {"k": case_id})
        check("an uncharged case offers the accuser no SWEAR",
              all(x["kind"] == "info" for x in ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_w"], "ca_keep"),
                                                          M + 10)))
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'accused'", {"k": case_id})
        o = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_w"], "ca_keep"), M + 10)
        check("a charged case's accuser asks the one who told him he saw it (persuasion)",
              len(o) == 1 and o[0]["kind"] == "swear" and o[0]["ctype"] == "persuasion", str(o))
        o = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_s"], "ca_keep"), M + 10)
        check("an honest-ish accuser buys no witness (INFO only for one who did not tell him)",
              o and o[0]["kind"] == "info", str(o))
        check("a soul with no stake is offered no SWEAR",
              ca.offers(conn, "ca_idle", ctx_of("ca_idle", ["ca_w"], "ca_keep"), M + 10) == [])

        print("\n3. execution: INFO")
        forced["band"] = "success"
        g_a, g_w = gold("ca_acc"), gold("ca_s")
        deeds.learn(conn, "ca_s", did, "told", M + 6, source="ca_w")
        ctx = ctx_of("ca_acc", ["ca_s"], "ca_keep")
        res = run(ctx, "ca_s", M + 30)
        check("a forced success teaches the actor the target's holding (told)", res == "case_attempt:ok"
              and via("ca_acc", did) == "told", f"{res} {via('ca_acc', did)}")
        check("...and the bribe's coin moved by the purse (conserved)",
              gold("ca_acc") == g_a - ca.INFO_PAY and gold("ca_s") == g_w + ca.INFO_PAY, f"{gold('ca_acc')}")

        print("\n4. partial and failure")
        conn.execute("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE c.id = 'ca_acc' DELETE k",
                     {"d": did})
        forced["band"] = "partial_success"
        g_a = gold("ca_acc")
        res = run(ctx_of("ca_acc", ["ca_idle"], "ca_keep2"), "ca_idle", M + 40)
        check("an attempt on one who holds nothing teaches nothing", via("ca_acc", did) == "", via("ca_acc", did))
        deeds.learn(conn, "ca_t3", did, "told", M + 6, source="ca_w")
        conn.execute("MATCH (c:Character {id: 'ca_acc'}) SET c.gold = 100")
        res = run(ctx_of("ca_acc", ["ca_t3"], "ca_keep3"), "ca_t3", M + 41)
        check("a partial teaches it told_unknown (the deed, not the doer) and a bribe pays half",
              via("ca_acc", did) == "told_unknown" and gold("ca_acc") == 100 - ca.INFO_PAY // 2,
              f"{via('ca_acc', did)} {gold('ca_acc')}")
        conn.execute("MATCH (c:Character {id: 'ca_acc'}) SET c.gold = 100")
        forced["band"] = "full_failure"
        before, op0 = gold("ca_acc"), opinion("ca_poor", "ca_acc")
        res = run(ctx_of("ca_acc", ["ca_poor"], "ca_keep4"), "ca_poor", M + 50)
        check("a failed bribe moves no coin and costs regard", res == "case_attempt:refused"
              and gold("ca_acc") == before and opinion("ca_poor", "ca_acc") == (op0 or 0) + ca.REGARD_HIT,
              f"{res} {gold('ca_acc')} {opinion('ca_poor', 'ca_acc')}")

        print("\n5. SWEAR execution")
        forced["band"] = "success"
        deeds.learn(conn, "ca_acc", did, "told", M + 60, source="ca_w")
        res = run(ctx_of("ca_acc", ["ca_w"], "ca_keep5"), "ca_w", M + 70)
        sworn = (je.case_of(conn, case_id).get("detail_obj") or {}).get("sworn") or []
        check("a won SWEAR writes detail.sworn {cid, suborned False (he saw it), how, by}",
              res == "case_attempt:ok" and sworn and sworn[-1]["cid"] == "ca_w" and sworn[-1]["suborned"] is False
              and sworn[-1]["by"] == "ca_acc" and sworn[-1]["how"] == "asked", f"{res} {sworn}")

        print("\n6. the budget")
        keep = "ca_budget"
        forced["band"] = "full_failure"
        for t in ("ca_b1", "ca_b2"):
            run(ctx_of("ca_acc", [t], keep), t, M + 2 * 1440)
        check("a 3rd attempt in a keep in a day is not offered",
              ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_b3"], keep), M + 2 * 1440 + 5) == [])
        check("...and not executed", run(ctx_of("ca_acc", ["ca_b3"], keep), "ca_b3", M + 2 * 1440 + 5) == "brood")
        check("the next day the keep has room again",
              bool(ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_b3"], keep), M + 3 * 1440)))
        check("a repeat on the same (actor, target, case) is never offered again",
              ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_b1"], keep), M + 3 * 1440) == [])

        print("\n7. C7c review rules")
        k7 = "ca_k7"
        check("the one robbed unseen holds nothing yet: no stake",
              ca.offers(conn, "ca_v", ctx_of("ca_v", ["ca_s"], k7), M + 10) == [])
        deeds.learn(conn, "ca_v", did, "saw_unknown", M + 8)
        o = ca.offers(conn, "ca_v", ctx_of("ca_v", ["ca_s"], k7), M + 10)
        check("a victim holding *_unknown has a stake (wronged), INFO", len(o) == 1 and o[0]["kind"] == "info"
              and "wrong done to you" in o[0]["motive"], str(o))
        conn.execute("MATCH (c:Character {id: 'ca_acc'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) DELETE k", {"d": did})
        deeds.learn(conn, "ca_u", did, "saw_unknown", M + 8)
        forced["band"] = "success"
        res = run(ctx_of("ca_acc", ["ca_u"], "ca_k7b"), "ca_u", M + 11)
        check("a full win on one who holds it *_unknown teaches told_unknown (the clue, not the name)",
              res == "case_attempt:ok" and via("ca_acc", did) == "told_unknown", f"{res} {via('ca_acc', did)}")
        deeds.learn(conn, "ca_hid", did, "saw", M + 8)
        o = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_hid"], "ca_k7c"), M + 12)
        check("no persuasion offer from the target's hidden hold (he never told the accuser)",
              o and o[0]["kind"] == "info", str(o))
        check("a stranger beside is no target", ca.offers(conn, "ca_acc", {
            "fort_id": "ca_k7d", "age": 30, "trait_names": [],
            "co_present": [{"cid": "ca_str", "name": "ca_str", "stranger": True}]}, M + 12) == [])
        from db import dungeon
        real_edge = dungeon.edge_of
        dungeon.edge_of = lambda c, cid: ("t", "", 0, 0) if cid == "ca_pris" else None
        try:
            check("a prisoner is no target", ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_pris"], "ca_k7e"),
                                                       M + 12) == [])
        finally:
            dungeon.edge_of = real_edge
        o = ca.offers(conn, "ca_acc", ctx_of("ca_acc", ["ca_b3"], "ca_k7f"), M + 13)[0]
        res = ca.execute(conn, "ca_acc", ctx_of("ca_acc", ["ca_b3"], "ca_k7f"), dict(o, case_id="other"), M + 13)
        check("a case_pick that is not the live offer broods and burns no budget",
              res == "brood" and ca.budget_ok(conn, "ca_k7f", o["key"], M + 13))
        src = open(os.path.join(HERE, "idle_engine.py"), encoding="utf-8").read()
        i = src.index('elif intent == "case_attempt":')
        check("the idle engine drops the generic roll for a case attempt (one roll)",
              'decision["challenge"] = None' in src[i:i + 1500])
    finally:
        ch.roll_challenge = real_roll
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
