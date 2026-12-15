"""
ruler_circle_probe.py - rulers meet each other, and a first glance between rulers is political
(world-titles, 10-28).

ANY world (mints nothing it can find; it works on the rulers already there):
  A  REGISTRY   - the "ruler-meetings" MIGRATION doctor (revision 17) is registered
  B  COVERAGE   - after meet(), every ruler has HAS_MET and holds an OPINION_OF toward each ruler whose county
                  borders one of his (an independent BORDERS read) and toward his de facto liege
  C  NO DUPES   - no (a, b) pair holds two OPINION_OF / FEAR_OF edges among the rulers
  D  IDEMPOTENT - a second meet() introduces nothing
  E  RANGES     - the seeded opinion is in [-60, 60], fear in [0, 60]
  F  FEAR       - the fear term exists only toward a stronger bordering ruler or the liege
  G  RESTORE    - an absent edge is re-created (and only that one); an EXISTING edge is never touched
  H  NO TRESPASS- meet() writes no ESTEEM_OF, and gives the PLAYER no regard edge of his own
  P  PLAYER     - his circle (non-placeholder rulers) has met him both ways with names, and holds
                  exactly one OPINION_OF toward him (seed_default_regard is the one writer)
  I  SUCCESSION - a forced succession seeds the heir's circle
  J  PLAYER     - rulers hold a repute of the player where he is in their circle, and a later
                  main.seed_default_regard still adds TRUST etc. without doubling the OPINION_OF
  K  IN-LAWS    - two houses joined by their children's marriage are kin (KIN_FAR), both ways
  L  CHAINS     - every ruler on a county's full liege chain is paired with the rulers on a
                  bordering county's chain (a vassal duke regards the neighbouring duke)
  M  SEATING    - titles.on_transferred introduces the newly seated holder

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe ruler_regard_probe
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

import main  # noqa: E402
from db import death_engine as de  # noqa: E402
from db import ruler_circle as rr  # noqa: E402
from db import world_doctors as wd  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def edge(table, a, b):
    r = rows(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
             "RETURN r.score", {"a": a, "b": b})
    return [x[0] for x in r]


def met_edge(a, b):
    return bool(rows("MATCH (a:Character {id: $a})-[:HAS_MET]->(b:Character {id: $b}) "
                     "RETURN 1", {"a": a, "b": b}))


def hist(vals, lo, step):
    out = {}
    for v in vals:
        k = lo + ((v - lo) // step) * step
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def table_count(t):
    return len(rows(f"MATCH ()-[r:{t}]->() RETURN r"))


def run():
    conn = main.conn
    docs = [d for d in wd.REGISTRY if d.name == "ruler-meetings"]
    check("A. ruler-meetings doctor registered (MIGRATION, rev 17)",
          len(docs) == 1 and docs[0].phase == wd.MIGRATION and docs[0].revision == 17, str(docs))
    check("A. WORLD_REVISION >= 17", wd.WORLD_REVISION >= 17, str(wd.WORLD_REVISION))

    # R. THE BOOT ORDER (final review R1): at boot meet() runs thousands of lines BEFORE main.py defines
    # anything late, so the seeder must come from db.regard_seed, never from sys.modules["main"]. Make the
    # player's live circle strangers to him again, hide `main` from sys.modules (as at boot) and meet:
    # every non-placeholder circle ruler must hold exactly one OPINION_OF toward him.
    _pic0 = rr._picture(conn)
    _pl0 = sorted(rr._player_ids(conn))
    if _pic0 is not None and _pl0:
        _circ0 = rr.circles(_pic0)
        _pid0 = _pl0[0]
        _live0 = sorted({x for (a, b) in _circ0 for x in (a, b)
                         if _pid0 in (a, b) and x != _pid0 and x not in _pic0["placeholder"]})
        for r in _live0:
            for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO", "ESTEEM_OF"):
                conn.execute(f"MATCH (a:Character {{id: $a}})-[e:{t}]->(b:Character {{id: $b}}) DELETE e",
                             {"a": r, "b": _pid0})
            for x, y in ((_pid0, r), (r, _pid0)):
                for t in ("HAS_MET", "KNOWS_NAME"):
                    conn.execute(f"MATCH (a:Character {{id: $a}})-[e:{t}]->(b:Character {{id: $b}}) DELETE e",
                                 {"a": x, "b": y})
        _saved_main = sys.modules.pop("main", None)
        try:
            rr.meet(conn)
        finally:
            if _saved_main is not None:
                sys.modules["main"] = _saved_main
        _ok0 = [r for r in _live0 if len(edge("OPINION_OF", r, _pid0)) == 1]
        check("R. boot order: with main absent from sys.modules the player's live circle holds exactly "
              "one OPINION_OF toward him", bool(_live0) and len(_ok0) == len(_live0),
              f"{len(_ok0)}/{len(_live0)}")
        check("R. regard_seed is the writer main.seed_default_regard fronts",
              main.seed_default_regard is __import__("db.regard_seed", fromlist=["x"]).seed_default_regard)

    made1 = rr.meet(conn)
    print(f"  first meet: {made1}")
    pic = rr._picture(conn)
    if pic is None:
        print("SKIP: no rulers in this world")
        return
    rulers = pic["rulers"]
    rset = set(rulers)
    circ = rr.circles(pic)
    _pl = sorted(rr._player_ids(conn))
    for t in ("HAS_MET", "KNOWS_NAME", "OPINION_OF", "FEAR_OF"):
        among = len(rows(f"MATCH (a:Character)-[r:{t}]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
                         "AND NOT a.id IN $p AND NOT b.id IN $p RETURN r", {"r": rulers, "p": _pl}))
        to_pl = len(rows(f"MATCH (a:Character)-[r:{t}]->(b:Character) WHERE a.id IN $r AND b.id IN $p "
                         "RETURN r", {"r": rulers, "p": _pl}))
        from_pl = len(rows(f"MATCH (a:Character)-[r:{t}]->(b:Character) WHERE a.id IN $p AND b.id IN $r "
                           "RETURN r", {"r": rulers, "p": _pl}))
        print(f"  COUNT {t}: among NPC rulers {among}; rulers->player {to_pl}; player->rulers {from_pl}")
    check("substrate: rulers and a circle exist", len(rulers) >= 2 and bool(circ),
          f"{len(rulers)} rulers, {len(circ)} pairs")
    players = rr._player_ids(conn)

    # B. coverage, with an independent border read
    from db import war_engine
    ctx = war_engine.WarContext(conn, 0)
    by_loc = {}
    for tid, loc in ctx._county_loc.items():
        h = ctx._ruler.get(tid)
        if h in rset:
            by_loc.setdefault(loc, set()).add(h)
    locs = sorted(by_loc)
    bpairs = set()
    for x, y in rows("MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                     "WHERE x.id IN $l AND y.id IN $l RETURN x.id, y.id", {"l": locs}):
        for a in by_loc.get(x, ()):
            for b in by_loc.get(y, ()):
                if a != b and a not in players:      # the player is never a source
                    bpairs.add((a, b))
    have_op = {(a, b) for a, b in rows(
        "MATCH (a:Character)-[:OPINION_OF]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
        "RETURN a.id, b.id", {"r": rulers})}
    have_met = {(a, b) for a, b in rows(
        "MATCH (a:Character)-[:HAS_MET]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
        "RETURN a.id, b.id", {"r": rulers})}
    bnp = {k for k in bpairs if k[1] not in players}       # the player's meetings are not ours
    miss_m = sorted(bnp - have_met)
    check("B. every ruler has met each bordering ruler (both ways)",
          not miss_m and all((b, a) in have_met for a, b in bnp), f"missing {miss_m[:3]}")
    bpairs = bnp
    miss = sorted(bpairs - have_op)
    check("B. every ruler holds opinion toward each bordering ruler",
          bool(bpairs) and not miss, f"{len(bpairs)} pairs, missing {miss[:3]}")
    liege_pairs = {(a, l) for a, l in pic["liege"].items()
                   if a not in players and l not in players}
    miss_l = sorted(liege_pairs - have_op)
    check("B. every ruler holds opinion toward his liege",
          not miss_l, f"{len(liege_pairs)} pairs, missing {miss_l[:3]}")
    check("B. a vassal's liege holds opinion of him",
          all((l, a) in have_op for a, l in liege_pairs))

    # C. no duplicates
    dup = 0
    for t in ("OPINION_OF", "FEAR_OF", "HAS_MET"):
        dup += len(rows(f"MATCH (a:Character)-[r:{t}]->(b:Character) WHERE a.id IN $r "
                        "WITH a.id AS x, b.id AS y, count(r) AS n WHERE n > 1 RETURN x, y",
                        {"r": rulers}))
    check("C. no doubled OPINION_OF / FEAR_OF / HAS_MET among rulers", dup == 0, str(dup))

    # D. idempotent
    made2 = rr.meet(conn)
    check("D. a second meet introduces nobody", made2["pairs"] == 0, str(made2))

    # E/F. ranges and the fear rule over the circle pairs
    keys = sorted(circ)
    seeded_ops = [rr._opinion(a, b, pic, circ[(a, b)]) for (a, b) in keys]
    seeded_fear = [rr._fear(a, b, pic, circ[(a, b)]) for (a, b) in keys]
    check("E. seeded opinions are within [-60, 60]",
          all(-60 <= v <= 60 for v in seeded_ops), f"{min(seeded_ops)}..{max(seeded_ops)}")
    check("E. seeded fear is within [0, 60]",
          all(0 <= v <= 60 for v in seeded_fear if v is not None))
    bad_fear = []
    for (a, b), f in zip(keys, seeded_fear):
        if f is None:
            continue
        stronger = pic["strength"].get(b, 0) > pic["strength"].get(a, 0)
        if not (stronger or pic["liege"].get(a) == b):
            bad_fear.append((a, b))
    check("F. fear is seeded only toward a stronger neighbour or the liege",
          not bad_fear, str(bad_fear[:3]))
    # the fear edges must really be in the database, and none outside stronger-or-liege
    fear_db = {(x, y): sc for x, y, sc in rows(
        "MATCH (a:Character)-[r:FEAR_OF]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
        "RETURN a.id, b.id, r.score", {"r": rulers})}
    miss_f = [k for k, f in zip(keys, seeded_fear)
              if f is not None and f > 0 and k[0] not in players and k[1] not in players
              and k not in fear_db]
    check("F. every positive political fear is persisted as a FEAR_OF edge", not miss_f,
          str(miss_f[:3]))
    nfear = len([v for v in seeded_fear if v])
    print(f"  circle pairs {len(keys)}; fear-eligible pairs {nfear}")
    print(f"  seeded opinion histogram (step 10): {hist(seeded_ops, -60, 10)}")
    print(f"  seeded fear histogram (step 10): "
          f"{hist([v for v in seeded_fear if v is not None], 0, 10)}")
    on_file = [edge("OPINION_OF", a, b) for (a, b) in keys]
    print(f"  circle pairs holding an opinion edge: {sum(1 for e in on_file if e)} of {len(keys)}")

    # G. restore one absent edge; an existing edge is never touched
    pair = next(k for k in keys if k[0] not in players and k[1] not in players)
    a, b = pair
    want = rr._opinion(a, b, pic, circ[pair])
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                 {"a": a, "b": b})
    other = next(((x, y) for (x, y) in keys if (x, y) != pair and edge("OPINION_OF", x, y)), None)
    if other:
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                     "SET r.score = 77", {"a": other[0], "b": other[1]})
    m = rr.meet(conn)
    got = edge("OPINION_OF", a, b)
    check("G. the absent edge is re-created exactly once",
          m["pairs"] == 1 and len(got) == 1, f"{m} {got}")
    check("G. and to its deterministic value", got == [want], f"{got} vs {want}")
    if other:
        check("G. an existing edge is never overwritten",
              edge("OPINION_OF", *other) == [77], str(edge("OPINION_OF", *other)))

    # H. no trespass
    before = {t: table_count(t) for t in ("ESTEEM_OF", "KNOWS_NAME")}
    pl_reg = len(rows("MATCH (p:Character)-[r:OPINION_OF|FEAR_OF|TRUST_OF|ATTRACTION_TO]->"
                      "(x:Character) WHERE p.id IN $p RETURN r", {"p": sorted(players)}))
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                 {"a": a, "b": b})
    rr.meet(conn)
    after = {t: table_count(t) for t in ("ESTEEM_OF", "KNOWS_NAME")}
    pl_reg2 = len(rows("MATCH (p:Character)-[r:OPINION_OF|FEAR_OF|TRUST_OF|ATTRACTION_TO]->"
                       "(x:Character) WHERE p.id IN $p RETURN r", {"p": sorted(players)}))
    check("H. meet() writes no ESTEEM_OF", before["ESTEEM_OF"] == after["ESTEEM_OF"],
          f"{before} -> {after}")
    check("H. the player gains no regard edge of his own", pl_reg == pl_reg2, f"{pl_reg} -> {pl_reg2}")

    # P/J. the player, and seed_default_regard's per-table guard
    pid = next(iter(sorted(players)), None)
    if pid:
        ph = pic["placeholder"]
        pcirc = sorted({a for (a, b) in circ if b == pid} | {b for (a, b) in circ if a == pid})
        live = [r for r in pcirc if r not in ph and r != pid]
        named = {(x, y) for x, y in rows(
            "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
            "RETURN a.id, b.id", {"r": rulers})}
        met_both = [r for r in live if (pid, r) in have_met and (r, pid) in have_met]
        named_both = [r for r in live if (pid, r) in named and (r, pid) in named]
        one_op = [r for r in live if len(edge("OPINION_OF", r, pid)) == 1]
        print(f"  player circle: {len(pcirc)} rulers ({len(pcirc) - len(live)} placeholder); "
              f"met both ways {len(met_both)}, named both ways {len(named_both)}, "
              f"opinion of him {len(one_op)}")
        check("P. the player's circle has met him both ways, named", len(met_both) == len(live)
              and len(named_both) == len(live), f"{len(live)} live, met {len(met_both)}, "
              f"named {len(named_both)}")
        check("P. and holds exactly one OPINION_OF toward him", len(one_op) == len(live),
              str([r for r in live if r not in one_op][:3]))
        met_by_pl = [r for (r,) in rows(
            "MATCH (p:Character {id: $p})-[:HAS_MET]->(x:Character) WHERE x.id IN $r "
            "RETURN x.id ORDER BY x.id", {"p": pid, "r": rulers})]
        with_op = [r for r in met_by_pl if edge("OPINION_OF", r, pid)]
        print(f"  rulers the player met: {len(met_by_pl)}; of them holding an opinion of him: "
              f"{len(with_op)}")
        # Q. THE THIN RULER: no model here (SOVEREIGN_NO_LLM), so nothing is queued or broken, a raw
        # placeholder stays unmet, and once he is "written" (the flag the writer clears) the
        # after-enrichment hook meets him, both ways, with the seeder's one OPINION_OF.
        thin_now = [r for r in pcirc if r in ph and r != pid]
        made_q = rr.meet(main.conn, cids=[pid])
        check("Q. meet() lists exactly the circle's placeholders as thin",
              sorted(made_q["thin"]) == sorted(thin_now), f"{made_q['thin']} vs {thin_now}")
        check("Q. no HAS_MET onto a placeholder ruler either way",
              not any(met_edge(pid, r) or met_edge(r, pid) for r in thin_now),
              str(thin_now[:3]))
        check("Q. queue_thin queues nothing without the model and does not raise",
              rr.queue_thin(main.conn, made_q["thin"]) == 0)
        mpc = rr.meet_player_circle(main.conn)
        check("Q. meet_player_circle runs without the model, queues 0", mpc["queued"] == 0, str(mpc))
        test_r = thin_now[0] if thin_now else None
        if test_r is None:
            # mint the case on the copy: a live circle ruler made thin and unmet
            cand = next((r for r in live if r != pid), None)
            if cand:
                for t in ("HAS_MET", "OPINION_OF", "KNOWS_NAME"):
                    for x, y in ((pid, cand), (cand, pid)):
                        main.conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character "
                                          "{id: $b}) DELETE r", {"a": x, "b": y})
                main.conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true",
                                  {"c": cand})
                test_r = cand
        if test_r:
            rr.meet(main.conn, cids=[pid])
            check("Q. a thin circle ruler stays unmet after another meet",
                  not met_edge(pid, test_r) and not met_edge(test_r, pid), test_r)
            main.conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                              {"c": test_r})
            rr.after_enrichment(main.conn, test_r)
            check("Q. once written, the hook meets him both ways",
                  bool(met_edge(pid, test_r)) and bool(met_edge(test_r, pid)), test_r)
            check("Q. and he holds exactly one OPINION_OF toward the lord",
                  len(edge("OPINION_OF", test_r, pid)) == 1, str(edge("OPINION_OF", test_r, pid)))
        else:
            print("  Q: no circle ruler to test the hook on")
        npc = next((r for r in rulers if r not in players), None)
        for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO", "ESTEEM_OF"):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) DELETE r",
                         {"a": npc, "b": pid})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: 3}]->(b)", {"a": npc, "b": pid})
        main.seed_default_regard(conn, npc, pid, [], 30)
        got = (edge("OPINION_OF", npc, pid), edge("TRUST_OF", npc, pid), edge("FEAR_OF", npc, pid))
        check("J. a later seed_default_regard adds TRUST_OF without doubling OPINION_OF",
              got[0] == [3] and len(got[1]) == 1 and len(got[2]) == 1, str(got))
        main.seed_default_regard(conn, npc, pid, [], 30)
        check("J. and a second call changes nothing",
              len(edge("OPINION_OF", npc, pid)) == 1 and len(edge("TRUST_OF", npc, pid)) == 1)

    # K. in-laws through the children's marriage (the alliances.bond_between shape)
    par, chi, spo = pic["kin"]
    ra = next((r for r in rulers if r not in players), None)
    rb = next((r for r in rulers if r not in players and r != ra
               and not rr._kin_term(ra, r, par, chi, spo)), None)
    if ra and rb:
        xa, yb = "probe_child_a", "probe_child_b"
        par2 = {**par, xa: {ra}, yb: {rb}}
        chi2 = {**chi, ra: set(chi.get(ra, ())) | {xa}, rb: set(chi.get(rb, ())) | {yb}}
        spo2 = {**spo, xa: {yb}, yb: {xa}}
        check("K. in-law via the children's marriage is KIN_FAR, both ways",
              rr._kin_term(ra, rb, par2, chi2, spo2) == rr.KIN_FAR
              and rr._kin_term(rb, ra, par2, chi2, spo2) == rr.KIN_FAR)
        pic_k = dict(pic, kin=(par2, chi2, spo2))
        ck = rr.circles(pic_k)
        check("K. circles pairs the two houses both ways",
              (ra, rb) in ck and (rb, ra) in ck and "kin" in ck.get((ra, rb), ()))

    # L. full liege chains across each bordering county pair
    def chain(t):
        out, cur, seen = [], t, set()
        while cur is not None and cur not in seen and len(seen) < 8:
            seen.add(cur)
            r = ctx._ruler.get(cur)
            if r and r not in out:
                out.append(r)
            cur = ctx._liege.get(cur)
        return out
    want, deep = set(), 0
    loc_t = {}
    for tid, loc in ctx._county_loc.items():
        loc_t.setdefault(loc, []).append(tid)
    for x, y in rows("MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                     "WHERE x.id IN $l AND y.id IN $l RETURN x.id, y.id", {"l": sorted(loc_t)}):
        for tx in loc_t.get(x, ()):
            for ty in loc_t.get(y, ()):
                cx, cy = chain(tx), chain(ty)
                for a in cx:
                    for b in cy:
                        if a != b and pic["liege"].get(a) != b and pic["liege"].get(b) != a \
                                and a in rset and b in rset:
                            want.add((a, b))
                            if a != ctx._ruler.get(tx) and b != ctx._ruler.get(ty):
                                deep += 1
    miss_c = sorted(k for k in want if k not in circ and k[0] not in players)
    check("L. every pair across the liege chains of bordering counties is in the circle",
          not miss_c, f"{len(want)} pairs ({deep} above-count), missing {miss_c[:3]}")

    # M. a seating (the shared post-commit hook) seeds the new holder's circle
    from db import titles
    seat = next((k[0] for k in keys if k[0] not in players), None)
    if seat:
        mine = [k for k in keys if k[0] == seat or k[1] == seat]
        for x, y in mine:
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                         {"a": x, "b": y})
        titles.on_transferred(conn, {"to_cid": seat, "from_cid": None})
        back = [k for k in mine if edge("OPINION_OF", *k)]
        check("M. titles.on_transferred introduces the new holder",
              len(back) == len(mine) and bool(mine), f"{len(back)} of {len(mine)}")

    # I. a forced succession seeds the heir
    cand = None
    for dead in rulers:
        if dead in players:
            continue
        hs = rows("MATCH (h:Character)-[:HEIR_TO]->(t:TitleNode)<-[:HOLDS_TITLE]-(c:Character {id: $c}) "
                  "WHERE h.id <> $c RETURN DISTINCT h.id ORDER BY h.id", {"c": dead})
        hs = [h[0] for h in hs if h[0] not in rset and h[0] not in players]
        if hs and any(k[0] == dead for k in keys):
            cand = (dead, hs[0])
            break
    if cand is None:
        print("SKIP: I. no ruler with a non-ruling heir on this world")
        return
    dead, heir = cand
    res = de.kill(conn, dead, "old_age")
    succ = (res or {}).get("successions") or []
    check("I. the substrate succession happened", bool(succ), str(res)[:200])
    pic3 = rr._picture(conn)
    c3 = {k: v for k, v in rr.circles(pic3).items() if k[0] not in players and k[1] not in players}
    got_heirs = [s["successor_id"] for s in succ if s["successor_id"] in set(pic3["rulers"])]
    check("I. an NPC heir now rules", bool(got_heirs), str(succ)[:200])
    met3 = {(x, y) for x, y in rows(
        "MATCH (a:Character)-[:HAS_MET]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
        "RETURN a.id, b.id", {"r": pic3["rulers"]})}
    op3 = {(x, y) for x, y in rows(
        "MATCH (a:Character)-[:OPINION_OF]->(b:Character) WHERE a.id IN $r AND b.id IN $r "
        "RETURN a.id, b.id", {"r": pic3["rulers"]})}
    for h in got_heirs:
        mine = sorted(k for k in c3 if k[0] == h or k[1] == h)
        check(f"I. the new ruler has met his circle ({len(mine)} pair(s))",
              bool(mine) and all(k in op3 and k in met3 for k in mine),
              str([k for k in mine if k not in op3 or k not in met3][:3]))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    try:
        run()
    finally:
        finish()
