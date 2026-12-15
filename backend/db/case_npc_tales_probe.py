"""
case_npc_tales_probe.py - cases C5g-2b: NPCs make up tales and bring them (rumours.plausible_kinds /
tale_plan, idle_engine._tale_offers / _bring_offers / _execute_tale, the budget, word_spread's maker rule).

Runs on a COPY of the world (never the live file); synthetic fixtures, any world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_npc_tales_probe

  A. plausible_kinds: embezzlement needs an office, a market wrong a trade; the bed tale is adultery for a
     wed soul and fornication for an unwed one; never a child, never the dead; murder is never a tale
  B. adultery / fornication tales are `intimacy` + law_of's facts with a PARTNER (a living adult of the other
     sex the target has met, never the spouse) - the cast names both
  C. the keyed TRAIT roll comes before any query (counted on a wrapped connection)
  D. invent_tale: a motive, the catalogue's words, a tale only its maker holds, stamped with the MAKER's keep;
     the keep's budget (one key) blocks a second tale the same day through either path (_tale_offers and
     rumours.invent_daily); the maker's own 90 days; an unplaced soul has no budget; never of a child / the dead
  E. bring_tale: 2 believers; never against the player, never of a child or the dead; delivery is by WORD -
     the inquiry opens with no lord_told and the word carries the case and the deed (delivery stamps it)
  F. a town ctx has no tale offers; an unoffered target brood and mints nothing
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import deeds, rumours as ru, idle_engine as ie, justice_engine as je  # noqa: E402
from db import deed_witness as dw  # noqa: E402

PASS = 0
FAIL = 0
NOW = 600000 * 1440     # a fixed minute: the offers are keyed on the day, never the live clock
ADULT = "1600-01-01"
CHILD = "1640-01-01"


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def char(conn, cid, roles=(), traits=(), gender="m", dob=ADULT, dead=False):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $n, gold: 100, roles: $r, council_of: '', "
        "visible_traits: $t, hidden_traits: [], is_noble: false, is_dead: $dead, gender: $g, "
        "dob: date($dob)})",
        {"id": cid, "n": f"Name {cid}", "r": list(roles), "t": list(traits), "g": gender, "dob": dob,
         "dead": dead})


def node(conn, nid, ntype):
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: $t, blob: '{}', polygon: '', "
                 "footprint: '', visual_buildings: '', visual_roads: ''})", {"id": nid, "t": ntype})


def knows(conn, a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:KNOWS_NAME {via: 'probe', learned_minute: 1}]->(y)", {"a": a, "b": b})


def met(conn, a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:HAS_MET]->(y)", {"a": a, "b": b})


def opinion(conn, a, b, score):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": score})


def ctx_of(cid, traits=("Deceitful",), grudge=None):
    return {"cid": cid, "name": f"Name {cid}", "trait_names": list(traits), "age": 30,
            "grudge": ({"cid": grudge} if grudge else None), "admired": set(), "player_id": "nt_player"}


class Counting:
    """A connection that counts the statements run through it."""
    def __init__(self, c):
        self._c = c
        self.n = 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)

    def __getattr__(self, x):
        return getattr(self._c, x)


def main():
    print("=== case npc tales probe (cases C5g-2b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_pc = ru._player_counties
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        node(conn, "nt_county", "County")
        node(conn, "nt_fort", "Fortification")
        conn.execute("MATCH (a:LocationNode {id: 'nt_county'}), (b:LocationNode {id: 'nt_fort'}) "
                     "CREATE (a)-[:CONTAINS]->(b)")
        ru._player_counties = lambda _c: {"nt_county"}      # the player's county is the fixture's
        ie._TALE_KEEP_CACHE.clear()
        char(conn, "nt_steward", ("Steward",))
        char(conn, "nt_bach")
        char(conn, "nt_miller", ("Miller",))
        char(conn, "nt_husb")
        char(conn, "nt_wife", gender="f")
        char(conn, "nt_mistress", gender="f")
        char(conn, "nt_child", dob=CHILD)
        char(conn, "nt_dead", dead=True)
        char(conn, "nt_player", ("Player",))
        conn.execute("MATCH (a:Character {id: 'nt_husb'}), (b:Character {id: 'nt_wife'}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)")
        for c in ("nt_liar", "nt_liar2", "nt_calm", "nt_b1", "nt_b2", "nt_kid"):
            char(conn, c, (), ("Deceitful",) if c.startswith("nt_liar") else (),
                 dob=CHILD if c == "nt_kid" else ADULT)
        met(conn, "nt_husb", "nt_wife")
        met(conn, "nt_husb", "nt_mistress")
        met(conn, "nt_husb", "nt_child")
        met(conn, "nt_bach", "nt_mistress")
        for c in ("nt_liar", "nt_liar2", "nt_calm", "nt_kid"):
            for t in ("nt_steward", "nt_child", "nt_dead", "nt_player", "nt_husb"):
                knows(conn, c, t)

        print("\nA. plausible_kinds")
        probe = ["embezzlement", "theft", "murder", "false_measure", "brawl", "adultery", "fornication"]
        bach = ru.plausible_kinds(conn, "nt_bach", probe, NOW)
        check("an officeless, tradeless bachelor: no embezzlement, no market wrong, no brawl; theft and "
              "fornication stand", "embezzlement" not in bach and "false_measure" not in bach
              and "brawl" not in bach and "theft" in bach and "fornication" in bach
              and "adultery" not in bach, str(bach))
        check("a steward may be said to embezzle",
              "embezzlement" in ru.plausible_kinds(conn, "nt_steward", probe, NOW))
        check("a miller may be said to use false measure",
              "false_measure" in ru.plausible_kinds(conn, "nt_miller", probe, NOW))
        husb = ru.plausible_kinds(conn, "nt_husb", None, NOW)
        check("a husband may be said to stray, never to fornicate",
              "adultery" in husb and "fornication" not in husb, str(husb))
        check("a kind that needs a body is never a tale", not any(
            k in ru._NO_TALE_KINDS for k in husb + bach), str(husb))
        check("never a child, never the dead, never the player",
              all(ru.plausible_kinds(conn, c, None, NOW) == [] for c in ("nt_child", "nt_dead", "nt_player")))
        check("the court-only kinds (brawl, broken_confidence, usury, perjury) are not inventable tales",
              not (set(ru._NO_TALE_KINDS) & set(ru.plausible_kinds(conn, "nt_miller", None, NOW))))

        print("\nB. the bed tales name a partner")
        plan = ru.tale_plan(conn, "nt_husb", "adultery", NOW, salt="x")
        check("adultery: intimacy + the facts law_of reads as adultery, a partner alleged beside him",
              plan and plan[0] == "intimacy" and "married_other" in plan[1] and plan[3] == "nt_mistress"
              and (plan[3], "partner") in plan[2], str(plan))
        check("the partner is never the spouse, a child, or of his own sex",
              plan and plan[3] not in ("nt_wife", "nt_child", "nt_husb"))
        plan = ru.tale_plan(conn, "nt_bach", "fornication", NOW, salt="x")
        check("fornication: intimacy + 'unwed', a partner of the other sex",
              plan and plan[0] == "intimacy" and "unwed" in plan[1] and plan[3] == "nt_mistress", str(plan))
        check("no partner he has met -> no bed tale", ru.tale_plan(conn, "nt_steward", "adultery", NOW) is None)

        print("\nC. the trait roll gates before any query")
        opinion(conn, "nt_calm", "nt_steward", -70)
        cc = Counting(conn)
        day = NOW // 1440
        skipped = None
        for d in range(60):                                  # a day on which the keyed 0.25 roll fails
            if ru._h01(f"tale|{day + d}|nt_calm") >= 0.25:
                skipped = (day + d) * 1440
                break
        cc.n = 0
        got = ie._tale_offers(cc, "nt_calm", ctx_of("nt_calm", (), grudge="nt_steward"), skipped, "nt_fort")
        check("a failed roll returns [] with NO query", skipped is not None and got == [] and cc.n == 0,
              f"{got} {cc.n}")

        print("\nD. invent_tale")
        opinion(conn, "nt_liar", "nt_steward", -70)
        opinion(conn, "nt_liar2", "nt_steward", -70)
        opinion(conn, "nt_liar", "nt_child", -70)
        opinion(conn, "nt_liar", "nt_dead", -70)
        opinion(conn, "nt_liar", "nt_player", -70)
        opinion(conn, "nt_kid", "nt_steward", -70)
        ctxl = ctx_of("nt_liar", grudge="nt_steward")
        offs = ie._tale_offers(conn, "nt_liar", ctxl, NOW, "nt_fort")
        check("a Deceitful soul with a grudge is offered a tale of the steward, in catalogue words",
              any(o["target_cid"] == "nt_steward" and o["motive"] == "grudge" and bool(o["deed_words"])
                  for o in offs), str(offs))
        check("never a tale of a child, the dead or the player",
              not any(o["target_cid"] in ("nt_child", "nt_dead", "nt_player") for o in offs), str(offs))
        check("a child is offered no tale to make",
              ie._tale_offers(conn, "nt_kid", {**ctx_of("nt_kid", grudge="nt_steward"), "age": 12},
                              NOW, "nt_fort") == [])
        stew = next(o for o in offs if o["target_cid"] == "nt_steward")
        res = ie._execute_tale(conn, "nt_fort", ctxl, {"target": {"name": "Name nt_steward"},
                               "tale_pick": {"target_cid": "nt_steward", "kind": stew["kind"], "deed_id": ""}},
                               "invent_tale", {"cid": "nt_steward", "name": "Name nt_steward"}, NOW)
        rows = deeds._rows(conn, "MATCH (d:Deed) WHERE d.rumour_by = 'nt_liar' "
                                 "RETURN d.id, d.rumour_origin, d.fort_id, d.place_id ORDER BY d.id")
        check("executing it plants one invented tale stamped with the MAKER's keep, no room",
              res == "tale" and len(rows) == 1 and rows[0][1] == "invented" and rows[0][2] == "nt_fort"
              and rows[0][3] == "", f"{res} {rows}")
        did = rows[0][0] if rows else ""
        check("only its maker holds the tale", [k for k, _v, _p in deeds.knowers(conn, did)] == ["nt_liar"])
        check("a stale pick (a kind no longer on offer) broods",
              ie._execute_tale(conn, "nt_fort", ctx_of("nt_liar2", grudge="nt_steward"),
                               {"tale_pick": {"target_cid": "nt_steward", "kind": "no_such_kind"}},
                               "invent_tale", {"cid": "nt_steward", "name": "Name nt_steward"},
                               NOW + 31 * 1440) == "brood")
        ie._TALE_KEEP_CACHE.clear()
        check("the keep's budget blocks a second soul the same day (_tale_offers)",
              ie._tale_offers(conn, "nt_liar2", ctx_of("nt_liar2", grudge="nt_steward"), NOW, "nt_fort") == [])
        check("tale_budget_open('') is False: an unplaced maker has no budget",
              ru.tale_budget_open(conn, "", NOW) is False)
        check("...and the same keep's budget blocks the off-screen path (invent_daily)",
              ru.tale_budget_open(conn, "nt_fort", NOW) is False)
        check("the maker is not offered another within 90 days",
              ie._tale_offers(conn, "nt_liar", ctxl, NOW + 31 * 1440, "nt_fort") == [])
        ie._TALE_KEEP_CACHE.clear()
        l2b = ie._tale_offers(conn, "nt_liar2", ctx_of("nt_liar2", grudge="nt_steward"),
                              NOW + 31 * 1440, "nt_fort")
        check("the keep's budget reopens after 30 days", len(l2b) >= 1, str(l2b))

        print("\nE. bring_tale")
        ie._TALE_KEEP_CACHE.clear()
        check("no believers: not offered", ie._bring_offers(conn, "nt_liar", ctxl, NOW, "nt_fort") == [])
        deeds.learn(conn, "nt_b1", did, "told", NOW, feel=False, queue=False)
        deeds.set_belief(conn, "nt_b1", did, "believed", minute=NOW)
        check("one believer: not offered", ie._bring_offers(conn, "nt_liar", ctxl, NOW, "nt_fort") == [])
        deeds.learn(conn, "nt_b2", did, "told", NOW, feel=False, queue=False)
        deeds.set_belief(conn, "nt_b2", did, "believed", minute=NOW)
        bo = ie._bring_offers(conn, "nt_liar", ctxl, NOW, "nt_fort")
        check("two believers: offered, against the steward, with the motive",
              len(bo) == 1 and bo[0]["target_cid"] == "nt_steward" and bo[0]["deed_id"] == did
              and bo[0]["motive_words"] == ru.MOTIVE_WORDS["grudge"], str(bo))
        check("a believer with no quarrel with the steward is not offered it",
              ie._bring_offers(conn, "nt_b1", ctx_of("nt_b1", ()), NOW, "nt_fort") == [])
        check("never by a child",
              ie._bring_offers(conn, "nt_liar", {**ctxl, "age": 12}, NOW, "nt_fort") == [])
        check("never against the player: the tale is of the lord himself -> not offered",
              ie._bring_offers(conn, "nt_liar", {**ctxl, "grudge": {"cid": "nt_player"}, "player_id": "nt_steward"},
                               NOW, "nt_fort") == [])
        res = ie._execute_tale(conn, "nt_fort", ctxl, {"target": {"name": "Name nt_steward"},
                               "tale_pick": {"target_cid": "nt_steward", "kind": "", "deed_id": did}},
                               "bring_tale", {"cid": "nt_steward", "name": "Name nt_steward"}, NOW)
        case = deeds._one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                                "RETURN k.id, k.state, k.accuser_id", {"d": did})
        kase = je.case_of(conn, case[0]) if case else {}
        check("executing it opens an inquiry brought by him", res == "tale" and case
              and case[1] == "inquiry" and case[2] == "nt_liar", f"{res} {case}")
        check("the lord is NOT told by magic: no lord_told until the word is delivered",
              not (kase.get("detail_obj") or {}).get("lord_told"))
        check("a tale whose case already stands is not offered again",
              ie._bring_offers(conn, "nt_liar", ctxl, NOW, "nt_fort") == [])

        print("\nF. a town, and an unoffered target")
        tctx = dict(ctx_of("nt_liar"), tale_offers=[{"x": 1}], bring_offers=[{"x": 1}], cid="nt_liar")
        ie._town_ctx(tctx, "nt_town", set(), [], {}, "nt_player")
        check("a town ctx has no tale offers", tctx.get("tale_offers") == [] and tctx.get("bring_offers") == [])
        check("a name not on offer picks nothing",
              ie._pick_tale_offer(offs, None, "Somebody Else") is None
              and ie._pick_tale_offer(offs, {"cid": "nt_bach"}, "") is None)
        ie._TALE_KEEP_CACHE.clear()
        before = deeds._one(conn, "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
                                  "RETURN count(d)")[0]
        res = ie._execute_tale(conn, "nt_fort", ctx_of("nt_liar2", grudge="nt_steward"),
                               {"target": {"name": "Name nt_bach"}}, "invent_tale",
                               {"cid": "nt_bach", "name": "Name nt_bach"}, NOW + 31 * 1440)
        after = deeds._one(conn, "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
                                 "RETURN count(d)")[0]
        check("executing an unoffered target broods and mints nothing", res == "brood" and before == after,
              f"{res} {before} {after}")
    finally:
        ru._player_counties = real_pc
        ie._TALE_KEEP_CACHE.clear()
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
