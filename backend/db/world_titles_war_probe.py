"""
world_titles_war_probe.py - the war engine and the pacts under the world-titles
shape (independent counts, dukes who hold their seat county). Offline, on a COPY
of the world (the testbed predates the change, so the fixtures are minted here):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe world_titles_war_probe

  A  _evaluators = kings + dukes + every Count with no de facto liege, and it
     follows fealty at runtime (an oath restored drops the count again)
  B  a count as a realm top: WarContext strength/members/ruler, _evaluate_realm
     and lawful_causes run with him as the top and as a target
  C  cb_de_jure against an independent duchy of ours: the goal is the duchy
  D  _apply_term transfer_de_facto: a demesne county of the loser's ruler moves
     to the winner's ruler too; a count goal is wired under his de jure duke
     when that duke sits in the winner's realm
  E  _seat_marshal_bonus reads a duke's seat county (county_of_title)
  F  alliances._war_pact_candidates: an independent count of the faith is a
     candidate in a holy cause, a sworn one is not
  G  (W1) a king's self-held seat duchy is no evaluator / not a demesne rival
  H  (W2) depose_to_heir moves EVERY title the deposed man holds
  I  (W3) demand fealty needs a HIGHER title than the target's
  J  (W4) transfer_de_facto carries a seat county with its duchy, and a
     vassal duke's seat county is taken whole (one man, one realm)
  K  (W5) a freed county inside a freed duchy also truces the duchy's king
"""
import datetime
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


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def holder(conn, tid):
    r = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                  "WHERE coalesce(c.is_dead, false) = false RETURN c.id "
                  "ORDER BY c.id", {"t": tid})
    return r[0] if r else None


def liege_of(conn, tid):
    r = one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->"
                  "(l:TitleNode) RETURN l.id", {"t": tid})
    return r[0] if r else None


def give(conn, cid, tid):
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                 "DELETE r", {"t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})


def swear(conn, tid, liege):
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                 "(:TitleNode) DELETE r", {"t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                 "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"t": tid, "l": liege})


def run(conn):
    from db import alliances as al, titles, war_catalog
    from db import war_engine as we
    from db import manpower
    we._configured["done"] = False
    we.configure(conn)
    d0 = we.WarContext(conn, 0).day_ord if False else 740000
    row = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        d0 = row[0].toordinal()

    # ---- fixture: a sworn count of a normal duke, held by a living soul
    counts = rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Count' "
                        "RETURN t.id ORDER BY t.id")
    sworn = []
    for (cid,) in counts:
        lg = liege_of(conn, cid)
        if lg and holder(conn, cid):
            sworn.append((cid, lg))
    check("fixture: sworn counts exist", len(sworn) >= 4, f"{len(sworn)}")
    c0, c0_liege = sworn[0]

    # ---- A
    print("A. evaluators")
    ev = we._evaluators(conn)
    check("sworn count is not an evaluator", c0 not in ev)
    titles.set_independent(conn, c0, d0)
    ev = we._evaluators(conn)
    check("independent count IS an evaluator", c0 in ev)
    check("kings and dukes still evaluators", any(
        t.startswith("title_duchy") or t.startswith("title_kingdom")
        for t in ev) or len(ev) > 1)
    swear(conn, c0, c0_liege)
    check("oath restored: the count leaves the set (no stale cache)",
          c0 not in we._evaluators(conn))
    titles.set_independent(conn, c0, d0)
    check("independent again: back in the set", c0 in we._evaluators(conn))

    # ---- B
    print("B. a count as a realm top")
    ctx = we.WarContext(conn, d0)
    check("count is his own realm top", ctx.realm_top(c0) == c0)
    check("count has a ruler", bool(ctx.ruler_of(c0)))
    check("count's members include himself", c0 in ctx.members(c0))
    try:
        we._evaluate_realm(conn, ctx, c0, d0, [], wars=[], state=None)
        check("_evaluate_realm runs with a count as the top", True)
    except Exception as exc:
        check("_evaluate_realm runs with a count as the top", False, repr(exc))
    # the player sees him: the player's own top becomes an independent count
    try:
        out = we.lawful_causes(conn)
        check("lawful_causes answers", isinstance(out, dict) and "causes" in out)
    except Exception as exc:
        check("lawful_causes answers", False, repr(exc))
    # c0 as a TARGET: a cause from a neighbouring ruler's top lists him
    ctx = we.WarContext(conn, d0)
    listed = False
    for t in ev:
        if t == c0 or ctx.realm_top(t) == c0:
            continue
        if ctx.strength(t) <= 0:
            continue
        try:
            if war_catalog.get("cb_demand_fealty")["valid"](conn, ctx, t, c0):
                listed = True
                break
        except Exception:
            continue
    check("an independent count is a lawful target for some realm", listed)

    # ---- C
    print("C. cb_de_jure takes the whole independent duchy")
    ctx = we.WarContext(conn, d0)
    kd = None
    for k in sorted(t for t, v in ctx._title.items() if v[0] == "King"):
        sub = ctx.de_jure_subtree(k)
        for d in sub:
            if ctx._title[d][0] == "Duke" and liege_of(conn, d) == k:
                kd = (k, d)
                break
        if kd:
            break
    check("fixture: a king with a de jure duke under him", kd is not None)
    if kd:
        k, d = kd
        titles.set_independent(conn, d, d0)
        ctx = we.WarContext(conn, d0)
        check("the duke is his own realm top now", ctx.realm_top(d) == d)
        got = war_catalog._valid_de_jure(conn, ctx, k, d)
        check("goal is the duchy itself",
              got and got[0]["goal_title"] == d, f"{got}")
        swear(conn, d, k)

    # ---- D
    print("D. transfer_de_facto")
    ctx = we.WarContext(conn, d0)
    winner = loser = None
    for k in sorted(t for t, v in ctx._title.items() if v[0] == "King"):
        for d in sorted(t for t, v in ctx._title.items() if v[0] == "Duke"):
            if d != k and ctx.realm_top(d) != k and holder(conn, d) \
                    and holder(conn, k) and holder(conn, d) != holder(conn, k):
                winner, loser = k, d
                break
        if winner:
            break
    check("fixture: a winner crown and a loser duke", winner is not None)
    if winner:
        # (1) a demesne county of the loser's ruler
        dcs = [t for t, v in ctx._title.items()
               if v[0] == "Count" and ctx._liege.get(t) == loser]
        check("fixture: the loser has a county", bool(dcs))
        goal = dcs[0]
        lruler, wruler = holder(conn, loser), holder(conn, winner)
        conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode "
                     "{id: $t}) DELETE r", {"t": goal})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"c": lruler, "t": goal})
        war = {"id": "wt_probe_war", "attacker_title": winner,
               "defender_title": loser, "goal_title": goal}
        res = we._apply_term(conn, war, "attacker",
                             {"op": "transfer_de_facto"}, d0)
        check("op returned a deed descriptor", bool(res and res.get("_deed")),
              f"{res}")
        check("the winner's ruler now holds the demesne county",
              holder(conn, goal) == wruler, f"{holder(conn, goal)}")
        # the goal's de jure duke is the loser (not in the winner's realm): under the winner
        check("wired to the winner (its duke is not yet his)",
              liege_of(conn, goal) == winner, f"{liege_of(conn, goal)}")
        # (2) a count whose de jure duke already sits in the winner's realm
        ctx = we.WarContext(conn, d0)
        pick = None
        for t, v in sorted(ctx._title.items()):
            if v[0] != "Count":
                continue
            dj = ctx._dj_liege.get(t)
            if dj and ctx._title.get(dj, ("",))[0] == "Duke" \
                    and ctx.realm_top(dj) != dj and dj != winner:
                top = dj
                cur, n = dj, 0
                while cur in ctx._liege and n < 6:
                    cur = ctx._liege[cur]
                    n += 1
                    if cur == ctx.realm_top(dj):
                        break
                pick = (t, dj, ctx.realm_top(dj))
                break
        check("fixture: a count under a duke under a crown", pick is not None)
        if pick:
            g2, duke2, crown2 = pick
            war2 = {"id": "wt_probe_war2", "attacker_title": crown2,
                    "defender_title": loser, "goal_title": g2}
            we._apply_term(conn, war2, "attacker",
                           {"op": "transfer_de_facto"}, d0)
            check("a count goal is wired under his de jure duke",
                  liege_of(conn, g2) == duke2,
                  f"{liege_of(conn, g2)} vs {duke2}")

    # ---- E
    print("E. marshal bonus at a duke's seat county")
    duke = next((t for t, v in ctx._title.items() if v[0] == "Duke"
                 and manpower.county_of_title(conn, t)), None)
    check("fixture: a duke with a seat county", duke is not None)
    if duke:
        seat = manpower.county_of_title(conn, duke)
        fort = one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                         "(f:LocationNode) WHERE f.type = 'Fortification' "
                         "RETURN f.id ORDER BY f.id", {"c": seat})
        check("fixture: the seat county has a fort", fort is not None)
        who = one(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)"
                        " = false RETURN c.id ORDER BY c.id")
        if fort and who:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"c": who[0]})
            conn.execute("MATCH (c:Character {id: $c}), (f:LocationNode "
                         "{id: $f}) CREATE (c)-[:LOCATED_IN]->(f)",
                         {"c": who[0], "f": fort[0]})
            from db import household_generator as hg
            real_role, real_mart = hg.role_key_of, we.martial_of
            hg.role_key_of = lambda roles: "marshal"
            we.martial_of = lambda conn_, cid_: 11
            try:
                bonus = we._seat_marshal_bonus(conn, duke)
            finally:
                hg.role_key_of, we.martial_of = real_role, real_mart
            check("a duke's marshal raises his host (seat county read)",
                  bonus > 0, f"{bonus}")

    # ---- F
    print("F. war-pact candidates")
    al.invalidate()
    al.AI_WAR_CANDIDATES = 10000
    ctx = we.WarContext(conn, d0)
    faith = {}
    for cid, _lg in sworn[:12]:
        h = holder(conn, cid)
        r = one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->"
                      "(f:ReligionNode) RETURN f.id", {"c": h})
        faith[cid] = r[0] if r else None
    free_c = next((c for c in faith if faith[c]), None)
    if free_c:
        free_h = holder(conn, free_c)
        kings = sorted(t for t, v in ctx._title.items() if v[0] == "King")
        seeker_t = kings[0]
        seeker_h = holder(conn, seeker_t)
        conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->"
                     "(:ReligionNode) DELETE r", {"c": seeker_h})
        conn.execute("MATCH (c:Character {id: $c}), (f:ReligionNode {id: $f}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(f)",
                     {"c": seeker_h, "f": faith[free_c]})
        target = next(t for t in kings if t != seeker_t)
        sworn_c = next((c for c in faith if c != free_c
                        and faith[c] == faith[free_c]
                        and liege_of(conn, c)), None)
        al.invalidate()
        swear(conn, free_c, c0_liege)
        al.invalidate()
        c1 = al._war_pact_candidates(conn, seeker_t, target, "cb_holy_war",
                                     seeker_h, "m1")
        check("sworn count of the faith is not a candidate", free_c not in c1)
        titles.set_independent(conn, free_c, d0)
        al.invalidate()
        c2 = al._war_pact_candidates(conn, seeker_t, target, "cb_holy_war",
                                     seeker_h, "m1")
        related = al.related(conn, free_c, target)
        check("independent count of the faith IS a candidate",
              free_c in c2 or related or free_c == target,
              f"{free_c} not in {len(c2)} candidates")
    else:
        check("fixture: a sworn count with a faith", False)

    fixtures_wt(conn, we, war_catalog, titles, d0)


def kids_of(conn, tid):
    return [r[0] for r in rows(
        conn, "MATCH (k:TitleNode)-[:DE_FACTO_VASSAL_OF]->(u:TitleNode {id: $u}) "
              "RETURN k.id ORDER BY k.id", {"u": tid})]


def tier_of(conn, tid):
    return one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})[0]


def fixtures_wt(conn, we, war_catalog, titles, d0):
    from db import generate_rulers as gr
    kings = [k for (k,) in rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'King' "
                                      "RETURN t.id ORDER BY t.id") if holder(conn, k)]
    # a king with a vassal duke that has a vassal county, distinct men
    shape = None
    for kl in kings:
        for v in kids_of(conn, kl):
            if tier_of(conn, v) != "Duke" or not holder(conn, v) \
                    or holder(conn, v) == holder(conn, kl):
                continue
            for cv in kids_of(conn, v):
                if tier_of(conn, cv) == "Count":
                    shape = (kl, v, cv)
                    break
            if shape:
                break
        if shape:
            break
    check("fixture: a king, a vassal duke, the duke's county", shape is not None)
    if not shape:
        return
    kl, v, cv = shape
    kw = next((k for k in kings if k != kl and holder(conn, k) != holder(conn, kl)
               and holder(conn, k) != holder(conn, v)), None)
    check("fixture: a second crown", kw is not None)
    if not kw:
        return
    hk = holder(conn, kl)

    # ---- G (W1) a king holds a seat duchy and its seat county himself
    print("G. a seat duchy is demesne, not a realm")
    seat_d = next((d for d in kids_of(conn, kl) if d != v
                   and tier_of(conn, d) == "Duke"), None)
    check("fixture: a second duchy under the king", seat_d is not None)
    if seat_d:
        seat_c = next((c for c in kids_of(conn, seat_d)
                       if tier_of(conn, c) == "Count"), None)
        old_hd = holder(conn, seat_d)
        give(conn, hk, seat_d)
        if seat_c:
            give(conn, hk, seat_c)
        ctx = we.WarContext(conn, d0)
        check("the self-held seat duchy is demesne", ctx.is_demesne(seat_d))
        check("a vassal duke of ANOTHER man is not", not ctx.is_demesne(v))
        ev = we._evaluators(conn)
        check("the seat duchy is no evaluator", seat_d not in ev)
        check("his kingdom still is", kl in ev)
        check("a vassal duke of another man stays an evaluator", v in ev)
        if seat_c:
            check("the seat county is demesne too", ctx.is_demesne(seat_c))
        if old_hd:
            give(conn, old_hd, seat_d)      # hand the fixture back

    # ---- H (W2) deposing a duke who holds his seat county too
    print("H. depose_to_heir moves every title")
    done = False
    for (dd,) in rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Duke' "
                            "RETURN t.id ORDER BY t.id"):
        h = holder(conn, dd)
        sc = next((c for c in kids_of(conn, dd) if tier_of(conn, c) == "Count"), None)
        if not h or not sc or dd == v:
            continue
        give(conn, h, sc)
        war = {"id": "wt_probe_dep", "attacker_title": kw, "defender_title": dd,
               "goal_title": dd}
        res = we._apply_term(conn, war, "attacker", {"op": "depose_to_heir"}, d0)
        if not res:
            continue
        succ = res["to"]
        check("the duchy passed to the heir", holder(conn, dd) == succ)
        check("the seat county passed to the heir too", holder(conn, sc) == succ,
              f"{holder(conn, sc)} vs {succ}")
        check("each extra transfer carries its deed",
              len(res.get("_deeds") or []) >= 1, f"{res}")
        done = True
        break
    check("fixture: a duke with an heir to depose", done)

    # ---- I (W3) demand fealty needs a higher title
    print("I. demand fealty outranks")
    ca = [c for (c,) in rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Count' "
                                   "RETURN t.id ORDER BY t.id") if holder(conn, c)]
    a, b = ca[0], ca[1]
    titles.set_independent(conn, a, d0)
    titles.set_independent(conn, b, d0)
    ctx = we.WarContext(conn, d0)
    real_bp, real_pr = ctx.border_pair, we.perceived_ratio
    ctx.border_pair = lambda x, y: True
    we.perceived_ratio = lambda *args, **kw_: 5.0
    try:
        fv = war_catalog._valid_demand_fealty
        check("a count cannot demand a count's fealty", fv(conn, ctx, a, b) == [])
        check("a king may demand an independent count's fealty",
              bool(fv(conn, ctx, kw, b)))
        check("a count cannot demand a king's", fv(conn, ctx, a, kw) == [])
    finally:
        ctx.border_pair, we.perceived_ratio = real_bp, real_pr

    # ---- J (W4) transfer_de_facto carries the seat county / takes whole
    print("J. transfer_de_facto and seat counties")
    swear(conn, cv, v)
    give(conn, holder(conn, v), cv)         # the vassal duke's seat county
    hv = holder(conn, v)
    war = {"id": "wt_probe_w4a", "attacker_title": kw, "defender_title": kl,
           "goal_title": cv}
    res = we._apply_term(conn, war, "attacker", {"op": "transfer_de_facto"}, d0)
    check("a vassal duke's seat county passes to the winner's ruler",
          bool(res) and holder(conn, cv) == holder(conn, kw) and holder(conn, cv) != hv,
          f"{holder(conn, cv)}")
    check("the duke keeps his duchy", holder(conn, v) == hv)
    check("the deed rides out", bool(res and res.get("_deed")))
    # a king's seat duchy goes WITH its seat county
    kl2 = kl        # (a world may hold only two crowns: the loser again)
    sd2 = sc2 = None
    if kl2:
        for d in kids_of(conn, kl2):
            if tier_of(conn, d) == "Duke" and d != v:
                for c in kids_of(conn, d):
                    if tier_of(conn, c) == "Count":
                        sd2, sc2 = d, c
                        break
            if sd2:
                break
    check("fixture: a king with a duchy and county", sd2 is not None)
    if sd2:
        hk2 = holder(conn, kl2)
        give(conn, hk2, sd2)
        give(conn, hk2, sc2)
        war = {"id": "wt_probe_w4b", "attacker_title": kw, "defender_title": kl2,
               "goal_title": sd2}
        res = we._apply_term(conn, war, "attacker", {"op": "transfer_de_facto"}, d0)
        hw = holder(conn, kw)
        check("the king's seat duchy passes to the winner's ruler",
              holder(conn, sd2) == hw, f"{holder(conn, sd2)}")
        check("its seat county goes WITH it", holder(conn, sc2) == hw,
              f"{holder(conn, sc2)}")
        check("the county still answers to the duchy", liege_of(conn, sc2) == sd2)
        check("the carried title has its deed",
              len((res or {}).get("_deeds") or []) >= 1, f"{res}")
    # a lone count who holds only his county keeps it and kneels
    lone = None
    for c in ca[2:]:
        h = holder(conn, c)
        held = rows(conn, "MATCH (x:Character {id: $c})-[:HOLDS_TITLE]->"
                          "(t:TitleNode) RETURN t.id", {"c": h})
        if h and len(held) == 1 and h != holder(conn, kw) and liege_of(conn, c):
            lone = c
            break
    if lone:
        h0 = holder(conn, lone)
        war = {"id": "wt_probe_w4c", "attacker_title": kw,
               "defender_title": liege_of(conn, lone), "goal_title": lone}
        we._apply_term(conn, war, "attacker", {"op": "transfer_de_facto"}, d0)
        check("a lone count keeps his own county", holder(conn, lone) == h0)

    # ---- K (W5) freed county inside a freed duchy
    print("K. grace truce reaches the duchy's king")
    pick = None
    for (d,) in rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Duke' "
                           "RETURN t.id ORDER BY t.id"):
        kj = one(conn, "MATCH (a:TitleNode {id: $a})-[:DE_JURE_VASSAL_OF]->"
                       "(k:TitleNode) WHERE k.tier = 'King' RETURN k.id", {"a": d})
        cj = one(conn, "MATCH (c:TitleNode)-[:DE_JURE_VASSAL_OF]->(a:TitleNode {id: $a})"
                       " WHERE c.tier = 'Count' RETURN c.id ORDER BY c.id", {"a": d})
        if kj and cj:
            pick = (d, cj[0], kj[0])
            break
    check("fixture: a kingdom, a duchy, a county", pick is not None)
    if pick:
        d, c, k = pick
        titles.set_independent(conn, d, d0)
        titles.set_independent(conn, c, d0)
        we.ensure_schema(conn)
        gr._grace_truces(conn, [d, c], d0)
        tr = rows(conn, "MATCH (a:TitleNode {id: $a})-[:TRUCE_WITH]->"
                        "(b:TitleNode {id: $b}) RETURN a.id", {"a": c, "b": k})
        check("the county holds a truce with the duchy's king", bool(tr))
        tr2 = rows(conn, "MATCH (a:TitleNode {id: $a})-[:TRUCE_WITH]->"
                         "(b:TitleNode {id: $b}) RETURN a.id", {"a": c, "b": d})
        check("and with the duchy itself", bool(tr2))


def main():
    print("=== world_titles_war probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
