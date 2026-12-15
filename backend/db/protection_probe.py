"""
protection_probe.py - the weak seek a protector (world-titles wave 3, R2; db/protection.py).
Offline, on a COPY of the world; the fixtures are MINTED here:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe protection_probe

  A  a pressured independent count (a raid on him last year, fear of the raider) swears within
     the run of monthly rolls, to the right protector (a bordering higher realm, never the
     feared raider while another qualifies); the edge, the cleared stamp, the deed and the
     lieges/Rulers read are right
  B  a calm independent (strong, rich, unafraid, unraided) never swears
  C  the PLAYER never swears, however pressed
  D  a defender in an open war: swearing ends that war in a white peace, and the edge lands
  E  deterministic: assess() twice is the same
  F  no omniscient notice: the oaths mint no EventNode beyond the war_peace line of D
  Z  reports how many ruler pairs carry any fear (the fear term is not a no-op)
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
from db import world_paths  # noqa: E402

PASS = FAIL = 0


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


def liege_of(conn, tid):
    r = one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                  "RETURN l.id ORDER BY l.id", {"t": tid})
    return r[0] if r else None


def set_fear(conn, a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character {id: $b}) DELETE r",
                 {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:FEAR_OF {score: $s}]->(y)", {"a": a, "b": b, "s": int(score)})


def mint_war(conn, wid, cb, atk, dfd, started, status, day):
    conn.execute(
        "CREATE (:WarNode {id: $id, cb: $cb, attacker_title: $a, defender_title: $d, "
        "goal_title: $d, claimant_cid: '', started_day: $s, ended_day: $e, status: $st, "
        "outcome: '', score: 0, tier: 'Count', holy: false, detail: '{}'})",
        {"id": wid, "cb": cb, "a": atk, "d": dfd, "s": int(started),
         "e": int(day) if status == "ended" else 0, "st": status})


def run(conn):
    from db import lieges, protection, temperament, titles
    from db import war_engine as we
    we._configured["done"] = False
    we.configure(conn)
    row = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d0 = row[0].toordinal() if row and row[0] else 740000
    pid_row = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    pid = pid_row[0] if pid_row else None

    # ---- Z: how many ruler pairs carry any fear
    ctx = we.WarContext(conn, d0)
    rulers = sorted(set(ctx._ruler.values()))
    pairs = {k: v for k, v in ctx._fearmap.items() if v > 0 and k[0] != k[1]}
    borders = protection._borders(ctx)
    hi_pairs = 0
    for top, nbrs in sorted(borders.items()):
        a = ctx.ruler_of(top)
        for n in sorted(nbrs):
            if (protection._tier(ctx, n) > protection._tier(ctx, top)
                    and pairs.get((a, ctx.ruler_of(n)), 0) > 0):
                hi_pairs += 1
    print(f"  info  rulers {len(rulers)}; ruler pairs with any fear {len(pairs)} "
          f"(max {max(pairs.values() or [0])}); bordering lower->higher realm pairs with fear: {hi_pairs}")
    check("Z the fear read sees the world's fear edges (ctx fear map non-empty)", len(pairs) > 0,
          f"{len(pairs)} pairs")

    # ---- the standing rate: independents in this world, and the monthly chance the rules give them
    ind = protection._independents(conn)
    exp_p, n_pressed = 0.0, 0
    wars0 = we.active_wars(conn)
    for t in ind:
        if t in ctx._liege:
            continue
        a0 = protection.assess(conn, ctx, wars0, t, borders, {pid}, {}, d0)
        if a0:
            n_pressed += 1
            exp_p += a0["p"]
    print(f"  info  independents {len(ind)}; under pressure {n_pressed}; expected oaths a year "
          f"{12 * exp_p:.2f}")
    # ---- fixtures: a lone NPC count, a vassal inside a higher realm, bordering a SECOND higher realm
    ready = []
    for top in sorted(borders):
        if protection._tier(ctx, top) < 2 or not ctx.ruler_of(top) or ctx.ruler_of(top) == pid:
            continue
        for ct, loc in ctx.counties(top):
            if ct == top or ctx.is_demesne(ct) or ct not in ctx._liege:
                continue
            h = ctx.ruler_of(ct)
            if not h or h == pid or h == ctx.ruler_of(top):
                continue
            if set(ctx._char_titles.get(h, ())) != {ct} or ctx.members(ct) != [ct]:
                continue
            nloc = {r[0] for r in rows(conn, "MATCH (x:LocationNode {id: $a})-[:BORDERS]-(y:LocationNode) "
                                             "RETURN y.id ORDER BY y.id", {"a": loc})}
            nb = {ctx.realm_top(t) for t, l in sorted(ctx._county_loc.items()) if l in nloc}
            others = sorted(n for n in nb if n not in (top, ct) and protection._tier(ctx, n) >= 2
                            and ctx.ruler_of(n) and ctx.ruler_of(n) != pid)
            if others:
                ready.append((ct, top, others[0]))
    check("fixtures: three counties bordering two higher realms exist", len(ready) >= 3, f"{len(ready)}")
    if len(ready) < 3:
        return
    used, pick = set(), []
    for ct, top, other in ready:
        if {ct, top, other} & used:
            continue
        pick.append((ct, top, other))
        used.update({ct, top, other})
        if len(pick) == 3:
            break
    if len(pick) < 3:
        pick = ready[:3]
    (c1, t1, p1), (c2, t2, _p2), (c3, t3, p3) = pick
    r1, rp1 = ctx.ruler_of(c1), ctx.ruler_of(p1)
    r2 = ctx.ruler_of(c2)

    # ---- A: pressured c1 (raided by p1 last year, broke, fears p1)
    titles.set_independent(conn, c1, d0 - 30)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": c1})
    mint_war(conn, "war_protprobe_raid", "cb_border_raid", p1, c1, d0 - 100, "ended", d0 - 90)
    for (y,) in rows(conn, "MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character) RETURN y.id ORDER BY y.id",
                     {"a": r1}):
        conn.execute("MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character {id: $b}) DELETE r",
                     {"a": r1, "b": y})
    set_fear(conn, r1, rp1, 80)       # he fears ONLY the raider: another shield must exist
    # ---- B: calm c2 (strong, rich, unafraid)
    titles.set_independent(conn, c2, d0 - 30)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10000000, t.military_strength = 1000000",
                 {"t": c2})
    for (y,) in rows(conn, "MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character) RETURN y.id ORDER BY y.id",
                     {"a": r2}):
        conn.execute("MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character {id: $b}) DELETE r",
                     {"a": r2, "b": y})
    # ---- C: the player, pressed
    player_top = None
    if pid:
        pt = [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                       "RETURN t.id ORDER BY t.id", {"c": pid})]
        player_top = pt[0] if pt else None
    if player_top:
        titles.set_independent(conn, player_top, d0 - 30)
        mint_war(conn, "war_protprobe_praid", "cb_border_raid", p1, player_top, d0 - 50, "ended", d0 - 40)
    # ---- D: c3 defends an open war against p3
    titles.set_independent(conn, c3, d0 - 30)
    mint_war(conn, "war_protprobe_open", "cb_border_raid", p3, c3, d0 - 10, "raging", 0)

    ctx = we.WarContext(conn, d0)
    borders = protection._borders(ctx)
    wars = we.active_wars(conn)
    vals1 = temperament.values_for(conn, [r1])[r1]
    a1 = protection.assess(conn, ctx, wars, c1, borders, {pid}, vals1, d0)
    a1b = protection.assess(conn, ctx, wars, c1, borders, {pid}, vals1, d0)
    check("A1 the pressured count has raided + fear triggers",
          bool(a1) and "raided" in a1["triggers"] and "fear" in a1["triggers"], str(a1 and a1["triggers"]))
    if a1:
        check("A2 the feared raider is not first while another qualifies",
              len(a1["protectors"]) == 1 or a1["protectors"][0] != p1, str(a1["protectors"]))
        check("E1 assess is deterministic",
              (a1["p"], a1["protectors"], a1["triggers"]) == (a1b["p"], a1b["protectors"], a1b["triggers"]))
        print(f"  info  c1 p={a1['p']:.3f} triggers={a1['triggers']} protectors={a1['protectors']}")
    check("B1 the calm independent has no pressure",
          protection.assess(conn, ctx, wars, c2, borders, {pid}, {}, d0) is None)
    a3 = protection.assess(conn, ctx, wars, c3, borders, {pid}, {}, d0)
    check("D1 the defender is a candidate; the attacker is not offered as protector",
          bool(a3) and "defender" in a3["triggers"] and p3 not in a3["protectors"],
          str(a3 and (a3["triggers"], a3["protectors"])))

    # ---- G: final review F5 (fixer FW)
    # G1: the player's banners ride with the attacker (his realm's title is in the attacking realm,
    # or he is an ally on the attacking side) -> the defender may not swear his way out of it
    g_open = [w for w in wars if w["id"] == "war_protprobe_open"]
    if a3 and g_open:
        check("G1 a player title on the attacking side: no oath pulls the war from under him",
              protection.assess(conn, ctx, wars, c3, borders, {pid}, {}, d0, {p3}) is None)
        real_st = we.side_tops
        try:
            we.side_tops = lambda w_, side_: ([p3, "t_probe_ally"] if side_ == "attacker"
                                              and w_["id"] == "war_protprobe_open"
                                              else real_st(w_, side_))
            check("G2 the player an ally on the attacking side: no oath either",
                  protection.assess(conn, ctx, wars, c3, borders, {pid}, {}, d0, {"t_probe_ally"}) is None)
        finally:
            we.side_tops = real_st
        # G3: a protector who is an ally of either side of the war is never offered
        others = [x for x in a3["protectors"] if x != p3]
        if others:
            ally = others[0]
            try:
                we.side_tops = lambda w_, side_: ([p3, ally] if side_ == "attacker"
                                                  and w_["id"] == "war_protprobe_open"
                                                  else real_st(w_, side_))
                a3b = protection.assess(conn, ctx, wars, c3, borders, {pid}, {}, d0, ())
                check("G3 the attacker's ally is never offered as protector",
                      a3b is None or ally not in a3b["protectors"], str(a3b and a3b["protectors"]))
            finally:
                we.side_tops = real_st
        else:
            print("  info  G3 skipped: c3 has no second protector in this world")
    # G4: swear passes the protector's own ruler into the meeting
    meet_cids = []
    from db import ruler_circle
    real_meet = ruler_circle.meet

    def spy_meet(conn_, *aa, **kk):
        meet_cids.append(set(kk.get("cids") or ()))
        return real_meet(conn_, *aa, **kk)
    ruler_circle.meet = spy_meet

    ev_before = rows(conn, "MATCH (e:EventNode) RETURN count(e)")[0][0]
    deeds_before = len(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'oath_of_fealty' RETURN d.id"))
    sworn, day = {}, d0
    for month in range(1, 241):
        day = d0 + month * 28
        for ev in protection.run(conn, day):
            sworn[ev["title"]] = ev
        if c1 in sworn and c3 in sworn:
            break
    print(f"  info  sworn after {month} months: {sorted(sworn)}")
    check("A3 the pressured count swore within the run", c1 in sworn, f"{sorted(sworn)}")
    if c1 in sworn:
        ev = sworn[c1]
        lg = liege_of(conn, c1)
        ctx2 = we.WarContext(conn, day)
        check("A4 the edge is the one the oath names, under the protector's realm",
              lg == ev["liege_title"] and ctx2.realm_top(c1) == ev["protector"], f"{lg} {ev}")
        check("A5 the protector is a higher tier than the count",
              protection._tier(ctx2, ev["protector"]) > 1)
        check("A6 independent stamp cleared", not titles.is_independent(conn, c1))
        check("A7 the Rulers read (lieges.title_liege) sees the new liege",
              lieges.title_liege(conn, c1) == lg, str(lieges.title_liege(conn, c1)))
        check("A8 the protector is not the feared raider (another qualified)",
              ev["protector"] != p1 or len(a1["protectors"]) == 1, f"{ev['protector']} vs {p1}")
        check("A9 the fealty deed was minted",
              len(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'oath_of_fealty' RETURN d.id")) > deeds_before)
    check("B2 the calm independent never swore",
          c2 not in sworn and liege_of(conn, c2) is None and titles.is_independent(conn, c2))
    if player_top:
        check("C1 the player never swore", player_top not in sworn and liege_of(conn, player_top) is None
              and titles.is_independent(conn, player_top))
    else:
        print("  info  no player title in this world: C skipped")
    check("D2 the defender swore", c3 in sworn, f"{sorted(sworn)}")
    if c3 in sworn:
        st = one(conn, "MATCH (w:WarNode {id: 'war_protprobe_open'}) RETURN w.status")
        check("D3 his defensive war ended in peace", bool(st) and st[0] == "ended", str(st))
        check("D4 the edge landed and the stamp is clear",
              liege_of(conn, c3) is not None and not titles.is_independent(conn, c3))
        check("D5 the protector was not the attacker", sworn[c3]["protector"] != p3)
    ruler_circle.meet = real_meet
    if sworn:
        ctx3 = we.WarContext(conn, day)
        first = next(iter(sworn.values()))
        check("G4 the oath's meeting names the protector's own ruler too",
              any(ctx3.ruler_of(first["protector"]) in m_ for m_ in meet_cids),
              f"{first['protector']} {meet_cids[:3]}")
    ev_after = rows(conn, "MATCH (e:EventNode) RETURN count(e)")[0][0]
    check("F no notice minted beyond the one war_peace line of D", ev_after - ev_before <= 1,
          f"{ev_before}->{ev_after}")


def main():
    print("=== protection probe ===")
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
