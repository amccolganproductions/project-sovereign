"""
war_deed_probe.py - war is a DEED (Realm Statecraft 1.7; db/war_deeds.py, the
signed stake in deeds.py, war_catalog.CAUSE_JUSTICE and cb_demand_fealty).
Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe war_deed_probe

  A  a declaration records exactly one declared_war deed (replay-safe id)
  B  the wronged: the defender falls by 30 x vengefulness x cause scale, his
     son by 15 x scale; the glad: a brother who HOLDS A CLAIM on the goal
     rises (claim beats kinship), a rival of the defender rises; a vassal of
     the defender is untouched; a just cause moves less than an unjust one
  C  the deed is no crime, no secret, no infamy, never queued for a witness
  D  a rolled-back declaration leaves no deed; a failing hook never breaks it
  E  the GENERAL door: a non-war deed with a beneficiary gladdens him on
     learning it and his witness choice is never press / tell / confront;
     the wronged path is unchanged (negative stake, same weights)
  F  cb_demand_fealty: invalid at ratio 1.5, valid at 2.5 with a shared
     border, invalid for one realm or an existing vassal; peace with it moves
     DE_FACTO only; bordering rulers fall 5; the AI never rolls it (base_p 0)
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


def edge(conn, table, a, b):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                  f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return None if r is None else int(r[0] or 0)


def set_edge(conn, table, a, b, score):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                 f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


def run(conn):
    from db import deeds, deed_witness, peace_terms as pt, war_catalog
    from db import war_deeds
    from db import war_engine as we
    from db import death_engine as de
    deeds.configure(conn)
    we.configure(conn)

    d0 = datetime.date.today().toordinal()
    row = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        d0 = row[0].toordinal()

    # ------------------------------------------------------------ fixtures
    ctx = we.WarContext(conn, d0)
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0
           and ctx.ruler_of(e)]
    tops = sorted({ctx.realm_top(e) for e in evs})
    if len(tops) < 3:
        check("fixtures (skipped: fewer than three ruled realms)", True)
        return
    A, B = tops[0], tops[1]
    ra, rb = ctx.ruler_of(A), ctx.ruler_of(B)
    rulers = sorted(set(ctx._ruler.values()))
    others = [r for r in rulers if r not in (ra, rb)]
    if len(others) < 2:
        check("fixtures (skipped: too few rulers)", True)
        return
    rival, vassal_r = others[0], others[1]
    vassal_title = ctx._char_titles[vassal_r][0]
    free = [r[0] for r in rows(
        conn, f"MATCH (c:Character) WHERE {de.alive('c')} "
              f"AND NOT c.id IN $r RETURN c.id ORDER BY c.id LIMIT 8",
        {"r": rulers})]
    if len(free) < 4:
        check("fixtures (skipped: too few commoners)", True)
        return
    son, brother, parent, stranger = free[:4]
    # the vassal sits under the defender; the rival quarrels with him; the
    # son and the brother are his blood (the brother a sibling by a shared
    # parent)
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                 "(:TitleNode) DELETE r", {"t": vassal_title})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $b}) "
                 "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                 {"t": vassal_title, "b": B})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_CHILD_OF]->(b)", {"a": son, "b": rb})
    for kid in (rb, brother):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_CHILD_OF]->(b)", {"a": kid, "b": parent})
    for x in (rival, vassal_r, son, brother, stranger):
        for p, q in ((x, rb), (rb, x)):
            conn.execute("MATCH (x:Character {id: $x})-[r:IS_RIVAL]->"
                         "(y:Character {id: $y}) DELETE r", {"x": p, "y": q})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_RIVAL]->(b)", {"a": rival, "b": rb})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_RIVAL]->(b)", {"a": rb, "b": rival})
    goal = B
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, "
                 "expires_day: 0}]->(t)", {"c": brother, "t": goal, "d": d0})
    we._EVAL_CACHE.clear()
    ctx = we.WarContext(conn, d0)
    check("fixture: vassal under the defender, brother with a claim",
          ctx._liege.get(vassal_title) == B and brother in
          war_deeds._claimants(conn, goal, d0))

    watched = [rb, son, brother, rival, vassal_r, stranger]
    allknown = watched + [ra]

    def reset():
        for k in watched:
            for table in ("OPINION_OF", "TRUST_OF"):
                set_edge(conn, table, k, ra, 0)
        # nobody holds a grudge by accident
        for k in (vassal_r, stranger, son, brother):
            set_edge(conn, "OPINION_OF", k, rb, 0)
        set_edge(conn, "OPINION_OF", rival, rb, 0)

    def declare(cb, day, claimant=""):
        c = we.WarContext(conn, day)
        return we._declare_war(conn, c, cb, A, B,
                               {"goal_title": goal, "claimant_cid": claimant},
                               day, [])

    def deeds_of_war(wid):
        return rows(conn, "MATCH (d:Deed {kind: 'declared_war', ref_id: $r}) "
                          "RETURN d.id ORDER BY d.id", {"r": wid})

    def op(k):
        return edge(conn, "OPINION_OF", k, ra) or 0

    # ------------------------------------------------------------------ A
    print("A. one deed per declaration")
    reset()
    n0 = one(conn, "MATCH (d:Deed) RETURN count(d)")[0]
    w_just = declare("cb_succession", d0 - 40, claimant=brother)
    ds = deeds_of_war(w_just)
    check("exactly one declared_war deed", len(ds) == 1, str(ds))
    did = ds[0][0] if ds else ""
    check("its id is deterministic", did == war_deeds.deed_id_of(w_just))
    inv = dict((c, r) for c, r in deeds.involved(conn, did))
    check("actor = attacker ruler, victim = defender ruler, claimant a "
          "beneficiary", inv.get(ra) == "actor" and inv.get(rb) == "victim"
          and inv.get(brother) == "beneficiary", str(inv))
    check("a replayed declaration is the same war, still one deed",
          declare("cb_succession", d0 - 40, claimant=brother) == w_just
          and len(deeds_of_war(w_just)) == 1)
    war_deeds.record_declaration(conn, we.WarContext(conn, d0), w_just)
    check("re-recording is a no-op", len(deeds_of_war(w_just)) == 1)

    # ------------------------------------------------------------------ B
    print("B. the wronged and the glad, by stake")
    just = war_catalog.CAUSE_JUSTICE["cb_succession"]
    vf = war_deeds.vengeful_factor(conn, rb)
    exp_rb = -int(round(30 * vf * just))
    check("the defender falls 30 x vengefulness x 0.6",
          op(rb) == exp_rb, f"{op(rb)} vs {exp_rb} (vf {vf:.2f})")
    check("his trust falls by half that",
          (edge(conn, "TRUST_OF", rb, ra) or 0) == int(round(exp_rb / 2.0)))
    check("his son falls 15 x 0.6", op(son) == -int(round(15 * just)),
          str(op(son)))
    check("the brother who holds a claim RISES (claim beats kinship), 20 x 0.6",
          op(brother) == int(round(20 * just)) and op(brother) > 0,
          str(op(brother)))
    check("the defender's rival rises, 5 x 0.6",
          op(rival) == int(round(5 * just)) and op(rival) > 0, str(op(rival)))
    check("the defender's vassal is untouched",
          op(vassal_r) == 0 and edge(conn, "OPINION_OF", vassal_r, ra)
          in (None, 0))
    check("a stranger is untouched", op(stranger) == 0)
    just_move = abs(op(rb))

    reset()
    w_unj = declare("cb_border_raid", d0 - 41)
    unj = war_catalog.CAUSE_JUSTICE["cb_border_raid"]
    check("an unjust cause moves the defender more than a just one",
          abs(op(rb)) > just_move and op(rb) == -int(round(30 * vf * unj)),
          f"{op(rb)} vs {just_move}")
    check("the brother, no longer THE claimant, is still glad of it (28)",
          op(brother) == int(round(20 * unj)), str(op(brother)))
    check("the son falls 15 x 1.4", op(son) == -int(round(15 * unj)))
    check("a holy war against a believer is neither just nor unjust",
          war_catalog.justice_scale("cb_holy_war") == 1.0
          and war_catalog.justice_scale("cb_holy_war", True) == 0.6)
    check("every cause has a place in the table",
          all(c in war_catalog.CAUSE_JUSTICE for c in war_catalog.all_ids()))

    # ------------------------------------------------------------------ C
    print("C. no crime, no secret, no infamy, no witness")
    dd = deeds.get(conn, did)
    check("not shameful, no crime key, not a secret",
          not deeds.is_shameful(dd) and not dd["crime_key"]
          and not deeds.is_secret(conn, dd))
    check("infamy of the attacker unchanged (0) in the defender's eyes",
          deeds.infamy(conn, rb, ra) == 0 and deeds.infamy(conn, son, ra) == 0)
    check("it is no secret of the attacker's",
          all(s.get("deed_id") != did for s in deeds.entries_of(conn, ra)))
    check("law_of names no crime for it under any county",
          deeds.law_of(conn, "declared_war", ["cb_succession"], "") == ("", ""))
    check("no witness turn is ever queued for it",
          not deed_witness.worth_queuing(conn, stranger, did))
    check("its severity is zero", int(dd.get("severity") or 0) == 0)

    # ------------------------------------------------------------------ D
    # Runs LAST (2026-10-18): the rolled-back declaration leaves the opinion
    # rows its deed reactions touched wedged in Kuzu, so a later deed's SET
    # on them throws "Write-write conflict" and F's reactions were skipped.
    # F only passed while a war summons path happened to run first.
    #
    # NO GAMESTATE BLOB INSIDE THE ROLLED-BACK TXN (2026-11-06): the declaration's
    # kin-abroad hook (kin_abroad.on_war_declared -> diplomacy.save_state) SETs
    # GameState.diplomacy_state, ~5 KB on the testbed. Rolling back an update of a
    # STRING that size wedges the GameState row (Kuzu rollback law,
    # memory kuzu-rollback-wedges-big-string): the next declaration's SET on it threw
    # "Write-write conflict" on worldtick-clock (swallowed as 'kin abroad hostages
    # skipped'), and once any table was CREATEd earlier in the same session (the
    # Decision ledger's POST_BIRTH migration, 99a08a19; reproduced on base with a dummy
    # CREATE NODE TABLE) it became a NATIVE access violation in about 1 run in 3.
    # Production never declares inside a transaction of its own (the hooks run after
    # the WarNode is written; plot_depose writes its big sheet BEFORE its txn), so the
    # probe must not either: while the rollback txn is open, any SET on GameState is
    # refused in Python before Kuzu sees it (the hook's own try/except skips it), and
    # the row is then proved writable.
    def _no_gamestate_writes():
        orig_exec = kuzu.Connection.execute

        def guarded(self, query, parameters=None):
            q = " ".join(str(query).split())
            if "GameState" in q and " SET " in f" {q} ":
                raise RuntimeError("probe: no GameState blob write inside the "
                                   "rolled-back txn (Kuzu rollback-wedge law)")
            if parameters is None:
                return orig_exec(self, query)
            return orig_exec(self, query, parameters)
        kuzu.Connection.execute = guarded
        return orig_exec

    def section_d():
        print("D. rollback and hook failure")
        orig_exec = _no_gamestate_writes()
        try:
            conn.execute("BEGIN TRANSACTION")
            try:
                w_rb = declare("cb_border_raid", d0 - 60)
                conn.execute("ROLLBACK")
            except Exception:
                w_rb = ""
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
        finally:
            kuzu.Connection.execute = orig_exec
        wedged = ""
        try:
            conn.execute("MATCH (g:GameState) SET g.diplomacy_state = "
                         "g.diplomacy_state")
        except Exception as exc:
            wedged = str(exc)
        check("the GameState row is still writable after the rollback",
              not wedged, wedged)
        gone = one(conn, "MATCH (w:WarNode {id: $i}) RETURN w.id",
                   {"i": w_rb}) if w_rb else None
        check("a rolled-back declaration leaves neither war nor deed",
              not gone and not deeds_of_war(w_rb))
        orig = war_deeds.record_declaration

        def boom(*a, **k):
            raise RuntimeError("boom")
        war_deeds.record_declaration = boom
        try:
            w_ok = declare("cb_border_raid", d0 - 61)
        finally:
            war_deeds.record_declaration = orig
        check("a failing hook never breaks the declaration",
              bool(one(conn, "MATCH (w:WarNode {id: $i}) RETURN w.id",
                       {"i": w_ok})))

    # ------------------------------------------------------------------ E
    print("E. the general door: a beneficiary of any deed")
    reset()
    victim = stranger
    thief_deed = deeds.record(conn, "theft", son, victim_id=victim,
                              beneficiary_ids=[brother], minute=777,
                              place_id="")
    check("record(beneficiary_ids=...) writes the role",
          deeds.beneficiaries(conn, thief_deed) == [brother])
    deeds.add_beneficiary(conn, thief_deed, parent)
    deeds.add_beneficiary(conn, thief_deed, parent)
    check("add_beneficiary is idempotent",
          sorted(deeds.beneficiaries(conn, thief_deed))
          == sorted([brother, parent]))
    td = deeds.get(conn, thief_deed)
    k_b, w_b = deeds.stake_of(conn, brother, td)
    k_v, w_v = deeds.stake_of(conn, victim, td)
    check("the beneficiary's stake is POSITIVE, the victim's NEGATIVE (-1.0)",
          k_b == "beneficiary" and w_b > 0 and k_v == "victim"
          and abs(w_v + 1.0) < 1e-9, f"{k_b} {w_b} {k_v} {w_v}")
    check("the doer's stake is zero", deeds.stake_of(conn, son, td)
          == ("doer", 0.0))
    before = edge(conn, "OPINION_OF", brother, son) or 0
    deeds.learn(conn, brother, thief_deed, "told", 778)
    after = edge(conn, "OPINION_OF", brother, son) or 0
    # Deed reactions P1 (user, 10-21): an onlooker's move - a beneficiary's
    # too - scales by the deed's severity (deeds.severity_factor; a theft, 3,
    # is x0.75). This pinned the unscaled 30 x w before the user's change.
    w_s = w_b * deeds.severity_factor(td)
    check("learning it, the beneficiary's opinion of the doer RISES",
          after - before == int(round(30 * w_s)) and after > before,
          f"{before} -> {after}")
    check("his trust rises by half, no fear is bred",
          (edge(conn, "TRUST_OF", brother, son) or 0)
          == int(round(round(30 * w_s) / 2.0))
          and (edge(conn, "FEAR_OF", brother, son) or 0) == 0)
    picks = {deeds.witness_choice(conn, k, deeds.get(conn, thief_deed))
             for k in (brother, parent)}
    check("a beneficiary's witness choice is only silent or leverage",
          picks <= {"silent", "leverage"}, str(picks))
    # a keyed sweep: whatever the dice, never press / tell / confront
    seen = set()
    for i in range(60):
        d = dict(td)
        d["id"] = f"deed_sweep_{i}"
        d["crime_key"] = "theft"
        # stake_of reads involved(); give the sweep deed the same cast
        sd = deeds.record(conn, "theft", son, victim_id=victim,
                          beneficiary_ids=[brother], minute=5000 + i,
                          deed_id=d["id"])
        seen.add(deeds.witness_choice(conn, brother, deeds.get(conn, sd)))
    check("sixty keyed rolls: never press, tell or confront",
          seen <= {"silent", "leverage"}, str(seen))
    wrong_before = edge(conn, "OPINION_OF", victim, son) or 0
    deeds.learn(conn, victim, thief_deed, "told", 779)
    wrong_after = edge(conn, "OPINION_OF", victim, son) or 0
    check("the wronged path is unchanged: -30 x 1.0 for the victim",
          wrong_after - wrong_before == -30, f"{wrong_before}->{wrong_after}")
    vp = deeds.witness_choice(conn, victim, deeds.get(conn, thief_deed))
    check("the wronged may still choose press / tell", vp in deeds.CHOICES)
    nb = deeds.record(conn, "tenderness", son, partner_ids=[parent],
                      minute=900)
    ob = edge(conn, "OPINION_OF", stranger, son) or 0
    deeds.learn(conn, stranger, nb, "told", 901)
    check("a deed with no beneficiary and no shame moves nobody",
          (edge(conn, "OPINION_OF", stranger, son) or 0) == ob)

    # ------------------------------------------------------------------ F
    print("F. cb_demand_fealty")
    cb = war_catalog.get("cb_demand_fealty")
    # Realm Statecraft wave 3 (Argon F12): the bold and ambitious AI rolls it
    # at a small rate (<= 0.04).
    check("the AI rolls it rarely (0 < base_p <= 0.04), unjust, main term de facto",
          0.0 < cb["base_p"] <= 0.04
          and war_catalog.CAUSE_JUSTICE["cb_demand_fealty"] == 1.4
          and cb["terms"]["attacker"][0] == {"op": "transfer_de_facto"})
    from db.death_engine import TIER_ORDER as _TIER
    pair = None
    ctx = we.WarContext(conn, d0)
    for x in tops:
        for y in tops:
            # world-titles W3: only a HIGHER title may demand fealty, so X
            # must outrank Y (independent counts/dukes are realms now).
            if x != y and ctx.border_pair(x, y) and ctx.ruler_of(x) \
                    and ctx.ruler_of(y) \
                    and _TIER.get(ctx._title[x][0], 0) \
                    > _TIER.get(ctx._title[y][0], 0):
                pair = (x, y)
                break
        if pair:
            break
    if not pair:
        check("fealty fixtures (skipped: no two bordering realms)", True)
        section_d()
        return
    X, Y = pair
    rx, ry = ctx.ruler_of(X), ctx.ruler_of(Y)
    # same realm / existing vassal first
    sx0, sy0 = ctx.strength(X), ctx.strength(Y)

    def set_ratio(target):
        c = we.WarContext(conn, d0)
        sx, sy = c.strength(X), c.strength(Y)
        own = c._title[X][2]
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $m",
                     {"t": X, "m": int(own + (target * sy - sx) + 1)})
        return we.WarContext(conn, d0)

    c15 = set_ratio(1.5)
    r15 = c15.strength(X) / max(1, c15.strength(Y))
    check("invalid at a ratio of 1.5",
          1.4 < r15 < 1.7 and cb["valid"](conn, c15, X, Y) == [], str(r15))
    c25 = set_ratio(2.5)
    r25 = c25.strength(X) / max(1, c25.strength(Y))
    op25 = cb["valid"](conn, c25, X, Y)
    check("valid at 2.5 with a shared border, the goal his seat",
          2.4 < r25 < 2.7 and op25 == [{"goal_title": Y, "claimant_cid": ""}],
          f"{r25} {op25}")
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $b}) "
                 "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"t": Y, "b": X})
    c_v = we.WarContext(conn, d0)
    check("invalid once he is already our vassal (one realm)",
          cb["valid"](conn, c_v, X, Y) == [])
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                 "(:TitleNode {id: $b}) DELETE r", {"t": Y, "b": X})
    c25 = we.WarContext(conn, d0)

    # the bordering rulers (ground truth, by locations)
    locs = [loc for _t, loc in c25.counties(Y)]
    skip = set(c25.members(X)) | set(c25.members(Y))
    by_loc = {loc: t for t, loc in c25._county_loc.items()}
    nbr = set()
    for _a, b in rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode)"
                            " WHERE x.id IN $a RETURN x.id, y.id", {"a": locs}):
        t = by_loc.get(b)
        if t and t not in skip and c25.ruler_of(t):
            nbr.add(c25.ruler_of(t))
    nbr -= {rx, ry}
    # a neighbour who is also kin / rival / hater of ry would be moved by a
    # stronger rule: the probe wants the pure bullying case
    pure = []
    for z in sorted(nbr):
        if z in war_deeds._kin_ids(conn, ry) or z in war_deeds._haters(conn, ry) \
                or z in war_deeds._claimants(conn, Y, d0):
            continue
        pure.append(z)
    for z in pure:
        set_edge(conn, "OPINION_OF", z, rx, 0)
    ry_before = edge(conn, "OPINION_OF", ry, rx) or 0
    wid = we._declare_war(conn, c25, "cb_demand_fealty", X, Y,
                          {"goal_title": Y, "claimant_cid": ""}, d0 - 80, [])
    if pure:
        check("every bordering ruler falls 5 (bullied, unscaled)",
              all((edge(conn, "OPINION_OF", z, rx) or 0) == -5 for z in pure),
              str([(z, edge(conn, "OPINION_OF", z, rx)) for z in pure]))
    else:
        check("bordering rulers (skipped: none on this map)", True)
    check("the defender falls 30 x factor x 1.4 for a demand of fealty",
          (edge(conn, "OPINION_OF", ry, rx) or 0) - ry_before
          == -int(round(30 * war_deeds.vengeful_factor(conn, ry) * 1.4)))
    check("exactly one deed for the demand", len(deeds_of_war(wid)) == 1)

    # peace with it moves DE_FACTO only
    w = next(x for x in we.active_wars(conn) if x["id"] == wid)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging'",
                 {"id": wid})
    w = next(x for x in we.active_wars(conn) if x["id"] == wid)
    held_before = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                             "(t:TitleNode) RETURN c.id, t.id ORDER BY t.id")
    we._make_peace(conn, w, "attacker", d0 + 10, [], terms=["main"])
    ent = one(conn, "MATCH (t:TitleNode {id: $y})-[:DE_FACTO_VASSAL_OF]->"
                    "(l:TitleNode) RETURN l.id", {"y": Y})
    held_after = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                            "(t:TitleNode) RETURN c.id, t.id ORDER BY t.id")
    check("peace: he becomes our de facto vassal ...",
          ent is not None and ent[0] == X, str(ent))
    check("... and keeps his title (no HOLDS_TITLE moved)",
          held_before == held_after)
    wk = {"id": wid, "cb": "cb_demand_fealty", "attacker_title": X,
          "defender_title": Y, "goal_title": Y, "claimant_cid": "",
          "score": 0, "started_day": d0, "status": "raging", "detail": "{}",
          "holy": False, "tier": "A"}
    ids = {t["id"] for t in pt.allowed_terms(conn, wk, "attacker")}
    check("the main term is offered and vassalage-instead is not",
          "main" in ids and "vassalage" not in ids, str(ids))
    section_d()


def main():
    print("=== war deed probe ===")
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
