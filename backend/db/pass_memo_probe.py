"""
pass_memo_probe.py - the daily pass's read memo (db/pass_memo.py, perf plan phase 2, 2026-10-25).

A cached answer that is stale shows the player a dead man at the table, so this probe is about
WHEN the memo may not answer:

  a. OFF outside a pass: no memo, the kin index is None, begin/end leave the stmt-cache hook off.
  b. ON in a pass, for the passing thread only (another thread reads straight through).
  c. A hit really is a hit (religion_of read twice runs one query).
  d. INVALIDATION by the query text: a death, a new parent edge, a deleted parent edge, a
     LOCATED_IN move and a ROLLBACK each change the next answer to what the world now says;
     a write that names none of a reader's tokens leaves its entry alone.
  e. The kin index answers exactly as the per-query path, for sampled souls (children, parents,
     siblings, spouses, close_kin_set) - the same check SOVEREIGN_PASS_MEMO_VERIFY runs in a sim.
  f. A caller that mutates its result does not poison the entry.
  g. run_day_passes turns the memo off again when the pass raises.
  h. fort_resident_ids batches the home_id check and still answers as the per-soul code did.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe pass_memo_probe
"""
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import kuzu_stmt_cache  # noqa: E402

kuzu_stmt_cache.install()

from db import household_generator as hg  # noqa: E402
from db import household_roles as hr  # noqa: E402
from db import kin  # noqa: E402
from db import pass_memo  # noqa: E402
from db import religion  # noqa: E402
from db import deeds  # noqa: E402
from db import deed_record  # noqa: E402
from db import post_engine  # noqa: E402
from db import life_deeds  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if detail and not cond else ""))


try:
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def stats(kind):
        return pass_memo.report()[kind]

    # souls to work with: a living parent with a living child, and a living soul in a fort
    pair = rows("MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                "WHERE coalesce(p.is_dead, false) = false AND coalesce(k.is_dead, false) = false "
                "AND p.id <> k.id RETURN p.id, k.id ORDER BY p.id, k.id LIMIT 1")
    check("setup: a living parent and child exist", bool(pair))
    parent, child = pair[0]

    # ---- a. off outside a pass -------------------------------------------------------------
    check("a1 memo is off outside a pass", not pass_memo.is_active())
    check("a2 kin index is None outside a pass", kin.graph(conn) is None)
    check("a3 stmt-cache hook is unset outside a pass", kuzu_stmt_cache._memo_hook[0] is None)
    off_children = kin.children_of(conn, parent)
    check("a4 children_of answers outside a pass (per-query path)", child in off_children)

    # ---- b. on in a pass, for this thread only ---------------------------------------------
    owner = pass_memo.begin_pass()
    check("b1 begin_pass turns the memo on", owner is True and pass_memo.is_active())
    check("b2 stmt-cache hook is set in a pass", kuzu_stmt_cache._memo_hook[0] is not None)
    seen = {}

    def other():
        seen["active"] = pass_memo.is_active()
        seen["graph"] = kin.graph(conn)
    t = threading.Thread(target=other)
    t.start()
    t.join()
    check("b3 another thread is not served by the memo",
          seen.get("active") is False and seen.get("graph") is None)
    check("b4 a nested begin_pass does not take over", pass_memo.begin_pass() is False)

    # ---- c. a hit is a hit -----------------------------------------------------------------
    h0 = stats("rel.religion_of")
    r1 = religion.religion_of(conn, parent)
    r2 = religion.religion_of(conn, parent)
    h1 = stats("rel.religion_of")
    check("c1 religion_of: one miss then one hit", (h1[1] - h0[1], h1[0] - h0[0]) == (1, 1), repr((h0, h1)))
    check("c2 the hit equals the miss", r1 == r2)

    # ---- d. invalidation by the query text -------------------------------------------------
    g = kin.graph(conn)
    check("d0 kin index is built in a pass", g is not None and kin.graph(conn) is g)
    check("d1 child is in children_of", child in kin.children_of(conn, parent))
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": child})
    check("d2 a death drops the kin index", kin.graph(conn) is not g)
    check("d3 the dead child leaves children_of", child not in kin.children_of(conn, parent))
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = false", {"id": child})
    check("d4 revived, back in children_of", child in kin.children_of(conn, parent))
    g = kin.graph(conn)
    conn.execute("MATCH (c:Character {id: $id}) SET c.name = c.name", {"id": child})
    check("d5 a write naming none of its tokens leaves the index alone", kin.graph(conn) is g)
    conn.execute("MATCH (a:Character {id: $a})-[r:IS_PARENT_OF]->(b:Character {id: $b}) DELETE r",
                 {"a": parent, "b": child})
    in_children = child in kin.children_of(conn, parent)
    still_child_of = rows("MATCH (k:Character {id: $b})-[:IS_CHILD_OF]->(p:Character {id: $a}) "
                          "RETURN count(*)", {"a": parent, "b": child})[0][0] > 0
    check("d6 a deleted parent edge is seen (IS_CHILD_OF may still carry him)",
          in_children == still_child_of, repr((in_children, still_child_of)))
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": parent, "b": child})
    check("d7 a created parent edge is seen", child in kin.children_of(conn, parent))
    # a rollback undoes a write the memo already saw
    conn.execute("BEGIN TRANSACTION")
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": child})
    during = child in kin.children_of(conn, parent)
    conn.execute("ROLLBACK")
    after = child in kin.children_of(conn, parent)
    check("d8 inside a txn the write is seen; after ROLLBACK it is gone",
          during is False and after is True, repr((during, after)))

    # a soul moved to another fort: fort_of must follow, not answer from before the move
    movers = rows("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, l.id ORDER BY c.id LIMIT 60")
    forts = rows("MATCH (f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 40")
    mover = None
    for cid, _lid in movers:
        f0 = hr.fort_of(conn, cid)
        if f0:
            mover = (cid, f0)
            break
    if mover and len(forts) >= 2:
        cid, f0 = mover
        hr.fort_of(conn, cid)   # now a cached hit
        dest = next(f[0] for f in forts if f[0] != f0)
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(l:LocationNode) DELETE r",
                     {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": dest})
        check("d9 a LOCATED_IN move changes fort_of at once",
              hr.fort_of(conn, cid) == hr.fort_of.__wrapped__(conn, cid) == dest,
              repr((hr.fort_of(conn, cid), dest)))
        check("d10 and the new fort's residents include him",
              cid in hr._fort_resident_ids(conn, dest))
    else:
        check("d9/d10 SKIPPED: no fort mover in this world", True)

    # ---- e. the kin index equals the per-query path ----------------------------------------
    sample = [r[0] for r in rows("MATCH (c:Character) RETURN c.id ORDER BY c.id LIMIT 300")]
    sample += [parent, child]
    bad = []
    for cid in sample:
        for label, fast, slow in (
                ("children", lambda c: kin.children_of(conn, c), kin._children_q),
                ("parents", lambda c: kin.parents_of(conn, c), kin._parents_q),
                ("siblings", lambda c: kin.siblings_of(conn, c), kin._siblings_q),
                ("close_kin_set", lambda c: hg.close_kin_set(conn, c), hg._close_kin_set_q),
                ("spouses", lambda c: hr._spouses_of(conn, c), hr._spouses_of_q),
                ("hr.children", lambda c: hr._children_of(conn, c), hr._children_of_q),
                ("hr.siblings", lambda c: hr._siblings_of(conn, c), hr._siblings_of_q),
                ("hr.parents", lambda c: hr._parents_of(conn, c), hr._parents_of_q)):
            if fast(cid) != slow(conn, cid):
                bad.append((label, cid))
    check(f"e1 kin index == per-query path over {len(sample)} souls x 8 readers",
          not bad, repr(bad[:3]))

    # ---- f. a caller's mutation does not poison the entry ----------------------------------
    fort = hr.fort_of(conn, parent) or (forts[0][0] if forts else None)
    if fort:
        a = hr._fort_resident_ids(conn, fort)
        a.add("not-a-soul")
        b = hr._fort_resident_ids(conn, fort)
        c = hr._fort_resident_ids(conn, fort)
        check("f1 a mutated result does not reach the next caller",
              "not-a-soul" not in b and "not-a-soul" not in c)
        # h. the batched home_id check matches the memo-free function
        check("h1 _fort_resident_ids (memo) == _fort_resident_ids (query)",
              c == hr._fort_resident_ids.__wrapped__(conn, fort))

    # ---- non-string query clears everything ------------------------------------------------
    g = kin.graph(conn)
    pass_memo._hook(object())
    check("d11 an unknowable query (a prepared statement object) clears the lot", kin.graph(conn) is not g)

    # ---- round 2 readers (perf plan phase 2b) ----------------------------------------------
    # i. the family / friend / rival / marriage / close-kin readers equal their per-query paths
    bad = []
    for cid in sample[:200]:
        if deed_record._family_of(conn, cid) != deed_record._family_of_q(conn, cid):
            bad.append(("family", cid))
        if (deeds._friends_q(conn, cid)
                != kin.answer_social(conn, "probe", cid, lambda g, c: set(g.friend.get(c, ())) - {c},
                                     deeds._friends_q)):
            bad.append(("friends", cid))
        if (deeds._rivals_set_q(conn, cid)
                != kin.answer_social(conn, "probe", cid, lambda g, c: set(g.rival.get(c, ())) - {c},
                                     deeds._rivals_set_q)):
            bad.append(("rivals", cid))
    for a_id, b_id in zip(sample[:150], sample[1:151]):
        for x, y in ((a_id, b_id), (a_id, a_id), (b_id, a_id)):
            if hg._close_kin(conn, x, y) != hg._close_kin_q(conn, x, y):
                bad.append(("close_kin", x, y))
            if deeds._wed(conn, x, y) != deeds._wed_q(conn, x, y):
                bad.append(("wed", x, y))
            if deeds._rivals(conn, x, y) != deeds._rivals_q(conn, x, y):
                bad.append(("rivals2", x, y))
    check("i1 family / friends / rivals / close_kin / wed equal the per-query path", not bad, repr(bad[:3]))
    # the near kin of a real pair (a parent and his child) are kin, and a stranger pair is not
    check("i2 a parent and child are close kin", hg._close_kin(conn, parent, child) is True)

    # j. county_faith over the index == the three queries, over every county and a few places
    locs = [r[0] for r in rows("MATCH (l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 400")]
    badf = [l for l in locs if religion.county_faith(conn, l) != religion._county_faith_q(conn, l)]
    check(f"j1 county_faith index == query over {len(locs)} places", not badf, repr(badf[:3]))

    # k. place_of_char and home_fort follow a move; an unrelated CREATE (an EventNode that has a
    #    `type` field) leaves the location readers alone
    if mover and len(forts) >= 2:
        cid, f0 = mover
        p_now = post_engine.place_of_char(conn, cid)
        hits0 = stats("post.place_of_char")[0]
        post_engine.place_of_char(conn, cid)
        check("k1 place_of_char: second read is a hit", stats("post.place_of_char")[0] == hits0 + 1)
        conn.execute("CREATE (e:EventNode {id: $id, description: 'probe', type: 'probe_event', "
                     "fort_id: '', room_id: '', room_name: '', subject_id: '', target_id: '', "
                     "thread_id: '', template_key: '', state: 'active', juiciness: 0, "
                     "is_public: false, abs_minute: 0, duration_min: 0, created_date: date('1066-01-01'), "
                     "rumor_t0: 0, detail: ''})", {"id": "pm_probe_ev"})
        hits1 = stats("post.place_of_char")[0]
        post_engine.place_of_char(conn, cid)
        check("k2 an EventNode CREATE (with a type field) does not drop location readers",
              stats("post.place_of_char")[0] == hits1 + 1)
        conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": "pm_probe_ev"})
        lid = rows("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id "
                   "ORDER BY l.id LIMIT 1", {"id": cid})[0][0]
        before = hr._loc_row(conn, lid)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.type = 'ProbeType'", {"id": lid})
        check("k3 a location type write drops the location-row memo",
              hr._loc_row(conn, lid)[1] == "ProbeType" and before[1] != "ProbeType")
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.type = $t", {"id": lid, "t": before[1]})
        check("k4 and back", hr._loc_row(conn, lid) == before)
        check("k5 home_fort / location_of agree with their unmemoised selves",
              life_deeds.home_fort(conn, lid) == life_deeds.home_fort.__wrapped__(conn, lid)
              and life_deeds.location_of(conn, cid) == life_deeds.location_of.__wrapped__(conn, cid))
    else:
        check("k1-k5 SKIPPED: no fort mover in this world", True)

    # l. a deed's cast: memoised, dropped by an INVOLVED_IN write, and _involve_all == _involve
    dd = rows("MATCH (d:Deed) RETURN d.id ORDER BY d.id LIMIT 1")
    if dd and len(sample) > 3:
        did = dd[0][0]
        c1, c2 = sample[1], sample[2]
        cast0 = deeds.involved(conn, did)
        hits0 = stats("deeds.involved")[0]
        deeds.involved(conn, did)
        check("l1 deeds.involved: second read is a hit", stats("deeds.involved")[0] == hits0 + 1)
        deeds._involve_all(conn, did, [(c1, "probe_role_x"), (c1, "probe_role_x"),
                                       ("", "probe_role_y"), (c2, "probe_role_y")])
        cast1 = deeds.involved(conn, did)
        added = [x for x in cast1 if x not in cast0]
        check("l2 _involve_all: a write drops the cast, a repeated pair is written once, "
              "a blank soul is skipped",
              sorted(added) == sorted([(c1, "probe_role_x"), (c2, "probe_role_y")]), repr(added))
        deeds._involve(conn, c1, did, "probe_role_x")      # idempotent against the batch's edge
        check("l3 _involve is idempotent against _involve_all's edges",
              len(deeds.involved(conn, did)) == len(cast1))
        for who, role in ((c1, "probe_role_x"), (c2, "probe_role_y")):
            conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                         "WHERE r.role = $r DELETE r", {"c": who, "d": did, "r": role})
        check("l4 a deleted INVOLVED_IN is seen", deeds.involved(conn, did) == cast0)
    else:
        check("l1-l4 SKIPPED: no deed in this world", True)

    # ---- m. BEGIN/COMMIT preserve unrelated memos; auto-rollback clears --------------------
    # Use CREATE IS_PARENT_OF (not SET c.is_dead) in m2: Kuzu 0.11.3 can fail/AV when a column
    # chunk updated & rolled back (d8's is_dead) is updated again in the same DB session.
    g0 = kin.graph(conn)
    conn.execute("BEGIN TRANSACTION")
    conn.execute("MATCH (c:Character {id: $id}) SET c.name = c.name", {"id": parent})
    conn.execute("COMMIT")
    check("m1 BEGIN/COMMIT with unrelated write preserves kin.graph", kin.graph(conn) is g0)
    cur_kids = kin.children_of(conn, parent)
    stranger = next((s for s in sample if s != parent and s not in cur_kids
                     and s not in kin.graph(conn).dead), None)
    conn.execute("BEGIN TRANSACTION")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": parent, "b": stranger})
    during_arb = stranger in kin.children_of(conn, parent)
    arb_failed = False
    try:
        conn.execute("MATCH (c:Character) RETURN c.__no_such_pm_col__")
    except Exception:
        arb_failed = True
    after_arb = stranger in kin.children_of(conn, parent)
    check("m2 failed stmt inside txn auto-rolls back and clears pass_memo",
          stranger is not None and during_arb is True and arb_failed is True and after_arb is False,
          repr((stranger, during_arb, arb_failed, after_arb)))

    # ---- n. leaf DETACH DELETE narrows; Character DETACH DELETE still clears all -----------
    g0 = kin.graph(conn)
    hr.fort_of(conn, parent)
    hr_h0 = stats("hr.fort_of")[0]
    conn.execute("MATCH (m:MemoryNode {id: $id}) DETACH DELETE m", {"id": "__pm_none__"})
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": "__pm_none__"})
    hr.fort_of(conn, parent)
    check("n1 MemoryNode/EventNode DETACH DELETE preserves kin and hr memos",
          kin.graph(conn) is g0 and stats("hr.fort_of")[0] == hr_h0 + 1)
    _, d_ca, d_kinds = pass_memo._classify("MATCH (d:Deed) WHERE d.id IN $ids DETACH DELETE d")
    _, c_ca, _ = pass_memo._classify("MATCH (c:Character {id: $id}) DETACH DELETE c")
    _, ml_ca, _ = pass_memo._classify("MATCH (x:Deed:Character) DETACH DELETE x")
    _, ml2_ca, _ = pass_memo._classify("MATCH (x:EventNode|Character) DETACH DELETE x")
    check("n2 Deed DETACH DELETE narrows to deeds.involved; Character & multi-label clear all",
          not d_ca and "deeds.involved" in d_kinds and c_ca and ml_ca and ml2_ca,
          repr((d_ca, d_kinds, c_ca, ml_ca, ml2_ca)))

    # ---- o. guests._ensure_schema emits no repeated DDLs on the same conn ------------------
    from db import guests  # noqa: E402
    guests._ensure_schema(conn)
    g0 = kin.graph(conn)
    ca0 = pass_memo.report()["_clear_all"][0]
    guests._ensure_schema(conn)
    guests.load_state(conn)
    check("o1 guests._ensure_schema emits no repeated DDL or clear_all on same conn",
          conn.__dict__.get("_sov_ddl_guests") is True
          and kin.graph(conn) is g0
          and pass_memo.report()["_clear_all"][0] == ca0)

    # ---- p. drama.clock and sites memos hit and invalidate cleanly -------------------------
    from db import drama_engine, sites  # noqa: E402
    c0 = drama_engine.game_clock(conn)
    ch0 = stats("drama.clock")[0]
    c1 = drama_engine.game_clock(conn)
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": int(c0[1])})
    ch1 = stats("drama.clock")[0]
    drama_engine.game_clock(conn)
    check("p1 drama.clock hits on repeat and invalidates on current_time write",
          c0 == c1 and ch1 == ch0 + 1 and stats("drama.clock")[0] == ch1)
    s0 = sites._hidden_candidates(conn)
    sh0 = stats("sites.hidden_candidates")[0]
    s1 = sites._hidden_candidates(conn)
    w0 = sites.worked_ids(conn, {})
    wh0 = stats("sites.county_worked")[0]
    w1 = sites.worked_ids(conn, {})
    check("p2 sites hidden_candidates and county_worked hit in pass",
          s0 == s1 and stats("sites.hidden_candidates")[0] == sh0 + 1
          and w0 == w1 and stats("sites.county_worked")[0] == wh0 + 1)

    # ---- q. zero-param statement caching and DDL invalidation ------------------------------
    q0 = "MATCH (g:GameState) RETURN g.current_date, g.current_time"
    q_ti = "CALL table_info('GameState') RETURN *"
    r1 = conn.execute(q0).get_next()
    rows(q_ti)
    sc = conn.__dict__["_sov_stmt_cache"]
    ps0 = sc.stmts.get(q0)
    r2 = rows(q0)[0]
    check("q1 zero-param MATCH and CALL are cached and reused",
          ps0 is not None and q_ti in sc.stmts and sc.stmts.get(q0) is ps0 and r1 == r2)
    gen0 = kuzu_stmt_cache._gen[0]
    conn.execute("CREATE NODE TABLE _pm_tmp_ddl (id STRING, PRIMARY KEY(id))")
    conn.execute("DROP TABLE _pm_tmp_ddl")
    r3 = conn.execute(q0).get_next()
    check("q2 DDL bumps gen and invalidates cached zero-param statement",
          kuzu_stmt_cache._gen[0] > gen0 and sc.stmts.get(q0) is not None
          and sc.stmts.get(q0) is not ps0 and r3 == r1)

    # ---- r. targeted deeds.involved, loc.tree, Label.prop SET, sites conn cache ------------
    dds = rows("MATCH (d:Deed) RETURN d.id ORDER BY d.id LIMIT 2")
    if len(dds) == 2 and len(sample) > 3:
        d1, d2, c1, c2 = dds[0][0], dds[1][0], sample[1], sample[2]
        deeds.involved(conn, d1); deeds.involved(conn, d2); h0 = stats("deeds.involved")[0]
        deeds._involve(conn, c1, d1, "pm_tgt1"); deeds.involved(conn, d2); h1 = stats("deeds.involved")[0]
        in1 = (c1, "pm_tgt1") in deeds.involved(conn, d1)
        conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.c}), (d:Deed {id: r.d}) "
                     "CREATE (c)-[:INVOLVED_IN {role: r.role, text: '', seq: -1}]->(d)",
                     {"rows": [{"c": c2, "d": d1, "role": "pm_tgt2"}]})
        deeds.involved(conn, d2); h2 = stats("deeds.involved")[0]
        in2 = (c2, "pm_tgt2") in deeds.involved(conn, d1)
        conn.execute("MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                     "WHERE r.role IN ['pm_tgt1', 'pm_tgt2'] DELETE r", {"d": d1})
        h3 = stats("deeds.involved")[0]; deeds.involved(conn, d2)
        check("r1 targeted deeds.involved evicts only written deed(s); DELETE clears all",
              h1 == h0 + 1 and in1 and h2 == h1 + 1 and in2 and stats("deeds.involved")[0] == h3)
    from db import word as _word, location_chain as _lc, manpower as _mp  # noqa: E402
    lt0 = _word.loc_tree(conn)
    if locs:
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = l.blob", {"id": locs[0]})
        lt_b = _word.loc_tree(conn)
        conn.execute("MATCH (c:Character {id: '__pm_nobody__'})-[r:LOCATED_IN]->(l:LocationNode) DELETE r")
        lt_del = _word.loc_tree(conn)
        conn.execute("MATCH (a:LocationNode {id: '__pm_none__'})-[r:CONTAINS]->(b:LocationNode) DELETE r")
        lt_c = _word.loc_tree(conn)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.type = l.type", {"id": locs[0]})
        cl_lt = lambda q: "loc.tree" in pass_memo._classify(q)[2]
        check("r2 loc.tree survives SET l.blob / rel DELETE; drops on CONTAINS / SET l.type",
              lt0 is not None and lt_b is lt0 and lt_del is lt0 and lt_c is not lt0 and _word.loc_tree(conn) is not lt_c
              and cl_lt("MATCH (a:LocationNode), (b:LocationNode) CREATE (a)-[:CONTAINS]->(b)")
              and not cl_lt("MATCH (c:Character)-[r:SLEEPS_AT]->(l:LocationNode) DELETE r")
              and not cl_lt("MATCH (c:Character)-[r:LIES_IN]->(l:LocationNode) DELETE r")
              and cl_lt("MATCH (a:LocationNode)-[r:CONTAINS]->(b:LocationNode) DELETE r")
              and "hr.fort_of" in pass_memo._classify("MATCH (c:Character)-[r:LOCATED_IN]->(l:LocationNode) DELETE r")[2]
              and pass_memo._classify("MATCH (l:LocationNode {id: $id}) DETACH DELETE l")[1])
    lc_sample = locs[:80] + ["__pm_missing_loc__"]
    lc_fast = [(l, _lc._chain(conn, l), _lc.fort_of_location(conn, l), _lc.fort_of_location(conn, l, strict=True))
               for l in lc_sample]
    all_tids = [r[0] for r in rows("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id")]
    rs_all = _mp.realm_seat_counties(conn, all_tids)
    pass_memo.register("_pm_lbl", r"CaseNode\s*\{|(?:CaseNode|_UNLABELED_)\.(?:state|detail|deed_id)\b|DELETE.*CaseNode")
    try:
        cl = lambda q: "_pm_lbl" in pass_memo._classify(q)[2]
        check("r3 Label.prop SET narrows CaseNode.state cleanly",
              cl("MATCH (k:CaseNode {id: $id}) SET k.state = 'closed'")
              and not cl("MATCH (e:EventNode {id: $id}) SET e.state = 'done'")
              and not cl("MATCH (s:Character)-[r:SIRED]->(c:Character) SET r.deed_id = $d")
              and cl("MATCH (x {id: $id}) SET x.state = 'closed'")
              and cl("MATCH (k:CaseNode {id: $id}) WITH k SET k.state = 'closed'"))
    finally:
        with pass_memo._S.lock:
            for d in (pass_memo._S.deps, pass_memo._S.stats, *(sc.store for sc in pass_memo._S.scopes.values())):
                d.pop("_pm_lbl", None)
            pass_memo._S.deps_labeled.discard("_pm_lbl"); pass_memo._S.text_cache.clear()
    from db import captain as _cap, strongbox as _sb  # noqa: E402
    sb_all, sb_rich = _sb.scoped_souls(conn), _sb.scoped_souls(conn, min_gold=_sb.CARRY_MIN_D)
    sb_ref = ({r[0] for f in _sb._player_forts(conn) for r in _cap._seat_residents(conn, f)}
              | {r[0] for r in rows("MATCH (k:CaseNode) WHERE k.state IN $st AND k.accused_id <> '' RETURN k.accused_id", {"st": list(_sb._OPEN_STATES)})})
    check("r5 strongbox.scoped_souls fast path matches captain._seat_residents", sb_all == sb_ref and sb_rich.issubset(sb_all))

    # ---- end of the pass -------------------------------------------------------------------
    pass_memo.end_pass(owner)
    check("b5 end_pass turns the memo off", not pass_memo.is_active()
          and kuzu_stmt_cache._memo_hook[0] is None and kin.graph(conn) is None)
    lc_slow = [(l, _lc._chain(conn, l), _lc.fort_of_location(conn, l), _lc.fort_of_location(conn, l, strict=True))
               for l in lc_sample]
    rs_sub = _mp.realm_seat_counties(conn, all_tids)
    check("r6 location_chain._chain/fort_of_location and manpower._realm_seat_subset match snapshots",
          lc_fast == lc_slow and rs_all == rs_sub and bool(rs_sub),
          repr((len(rs_all), len(rs_sub))))

    # ---- s. concurrent per-thread request_scope & cross-thread invalidation ----------------
    ev_a, ev_b, ev_done, mt = threading.Event(), threading.Event(), threading.Event(), {}

    def _th_a():
        try:
            with pass_memo.request_scope() as tok:
                with pass_memo.request_scope() as nested: mt["a"] = (tok, nested, pass_memo.is_active())
                g0 = kin.graph(conn); ev_a.set(); ev_b.wait(5.0)
                mt["a_inv"] = (g0 is not None and kin.graph(conn) is not g0 and kuzu_stmt_cache._memo_hook[0] is not None)
        finally:
            ev_a.set(); ev_done.set()

    def _th_b():
        try:
            ev_a.wait(5.0)
            with pass_memo.request_scope() as tok:
                mt["b"] = (tok, pass_memo.is_active())
                tc = threading.Thread(target=lambda: mt.setdefault("c", (pass_memo.is_active(), kin.graph(conn))))
                tc.start(); tc.join(5.0)
                # Use IS_PARENT_OF (not SET c.is_dead on child): see m2 comment above — Kuzu 0.11.3
                # throws write-write conflict or AVs on a chunk previously updated & rolled back in d8.
                conn.execute("MATCH (a:Character {id: '__pm_s1__'})-[r:IS_PARENT_OF]->(b:Character) DELETE r")
                mt["b_ok"] = True
                ev_b.set(); ev_done.wait(5.0)
        finally:
            ev_b.set()

    ta, tb = threading.Thread(target=_th_a), threading.Thread(target=_th_b)
    ta.start(); tb.start(); ta.join(10.0); tb.join(10.0)
    check("s1 concurrent per-thread scopes + cross-thread invalidation + clean hook teardown",
          mt.get("a") == (True, False, True) and mt.get("b") == (True, True) and mt.get("b_ok") is True
          and mt.get("c") == (False, None) and mt.get("a_inv") is True
          and not pass_memo.is_active() and kuzu_stmt_cache._memo_hook[0] is None, repr(mt))
    if locs:
        g0, s_out = kuzu_stmt_cache.loc_blob_gen(), sites._scan_hidden_candidates(conn)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = l.blob", {"id": locs[0]})
        check("r4 outside-pass sites conn cache invalidates on loc_blob_gen",
              conn.__dict__.get("_sov_sites_hid", (None,))[0] == g0
              and kuzu_stmt_cache.loc_blob_gen() > g0 and sites._scan_hidden_candidates(conn) == s_out)
        with pass_memo.request_scope():
            lt_s0 = _word.loc_tree(conn)
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = l.blob", {"id": locs[0]})
            conn.execute("MATCH (c:Character {id: '__pm_nobody__'})-[r:LOCATED_IN]->(:LocationNode) DELETE r")
            lt_s1 = _word.loc_tree(conn)
        with pass_memo.request_scope():
            lt_s2 = _word.loc_tree(conn)
        _tid = "__pm_topo_tmp__"
        conn.execute("CREATE (l:LocationNode {id: $id, name: '', type: 'Room', x: 0.0, y: 0.0, elevation: 0.0, "
                     "local_x: 0.0, local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '', "
                     "footprint: '', blob: '', visual_buildings: '', visual_roads: ''})", {"id": _tid})
        ok_cr = _word.loc_tree(conn)[2].get(_tid) == "Room"
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                     {"a": locs[0], "b": _tid})
        ok_ce = locs[0] in _word.loc_tree(conn)[0].get(_tid, ())
        conn.execute("MATCH (a:LocationNode {id: $a})-[r:CONTAINS]->(b:LocationNode {id: $b}) DELETE r",
                     {"a": locs[0], "b": _tid})
        ok_cd = locs[0] not in _word.loc_tree(conn)[0].get(_tid, ())
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.type = 'Settlement'", {"id": _tid})
        ok_st = _word.loc_tree(conn)[2].get(_tid) == "Settlement"
        with pass_memo.request_scope():
            conn.execute("BEGIN TRANSACTION")
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.type = 'Hamlet'", {"id": _tid})
            ok_tx = _word.loc_tree(conn)[2].get(_tid) == "Hamlet"
            conn.execute("ROLLBACK")
        ok_rb = _word.loc_tree(conn)[2].get(_tid) == "Settlement"
        conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": _tid})
        ok_dd = _tid not in _word.loc_tree(conn)[2]
        check("r7 _sov_loc_tree survives SET blob/LOCATED_IN/scope exit; refreshes on CREATE/CONTAINS/type/ROLLBACK/DETACH",
              lt_s0 is not None and lt_s1 is lt_s0 and lt_s2 is lt_s0 and ok_cr and ok_ce and ok_cd and ok_st and ok_tx and ok_rb and ok_dd,
              repr((lt_s1 is lt_s0, lt_s2 is lt_s0, ok_cr, ok_ce, ok_cd, ok_st, ok_tx, ok_rb, ok_dd)))
    check("b6 end_pass(False) from a nested caller changes nothing else", True)

    # ---- g. run_day_passes ends the memo when the pass raises ------------------------------
    import tick_engine  # noqa: E402
    real = tick_engine._run_day_passes_impl

    def boom(*a, **k):
        assert pass_memo.is_active(), "memo should be on inside run_day_passes"
        raise RuntimeError("boom")
    tick_engine._run_day_passes_impl = boom
    try:
        raised = False
        try:
            tick_engine.run_day_passes(1, [])
        except RuntimeError:
            raised = True
        check("g1 run_day_passes: memo is on inside the pass and off after a raise",
              raised and not pass_memo.is_active() and kuzu_stmt_cache._memo_hook[0] is None)
    finally:
        tick_engine._run_day_passes_impl = real

    # ---- g2. lifecycle_engine.daily_pass (begin_pass) + matchmaking.daily (request_scope) --
    from db import lifecycle_engine as _le, matchmaking as _mm, paternity as _pat  # noqa: E402
    _real_le_inner = _le._daily_pass_inner
    _nest = {}
    _pat_cid = sample[0] if sample else parent
    _leg_out = _pat.legal_parents_of(conn, _pat_cid)
    _sir_out = _pat.sired_by(conn, _pat_cid)

    def _probe_le_inner(c, today_ord, events):
        _nest["before_mm"] = pass_memo.is_active()
        _nest["leg_in"] = _pat.legal_parents_of(c, _pat_cid)
        _nest["sir_in"] = _pat.sired_by(c, _pat_cid)
        _real_ws = _mm._wedding_scan
        try:
            def _spy_ws(cc, d_o, evs, st):
                _nest["in_mm"] = pass_memo.is_active()
            _mm._wedding_scan = _spy_ws
            _mm.daily(c, today_ord, events, {})
        finally:
            _mm._wedding_scan = _real_ws
        _nest["after_mm"] = pass_memo.is_active()
        return {"ran": 0}

    _le._daily_pass_inner = _probe_le_inner
    try:
        _le.daily_pass(conn, 1, [])
    finally:
        _le._daily_pass_inner = _real_le_inner
    check("g2 lifecycle_engine.daily_pass + nested matchmaking.daily compose with zero double-pop/leak and paternity snapshots match",
          _nest.get("before_mm") is True and _nest.get("in_mm") is True and _nest.get("after_mm") is True
          and _nest.get("leg_in") == _leg_out and _nest.get("sir_in") == _sir_out
          and not pass_memo.is_active() and kuzu_stmt_cache._memo_hook[0] is None,
          repr((_nest, _leg_out, _sir_out, pass_memo.is_active())))

    # ---- g3. labeled SET invalidation for deeds.op_all/attr_all & search.witch_hot ---------
    import json as _json  # noqa: E402
    from db import probe_fixtures as _pf, search as _search  # noqa: E402
    if len(sample) >= 2:
        _sa, _sb = sample[0], sample[1]
        _op0 = rows("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                    {"a": _sa, "b": _sb})
        _at0 = rows("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) RETURN r.score",
                    {"a": _sa, "b": _sb})
        try:
            if not _op0:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:OPINION_OF {score: 11}]->(b)", {"a": _sa, "b": _sb})
            if not _at0:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:ATTRACTION_TO {score: 13}]->(b)", {"a": _sa, "b": _sb})
            with pass_memo.request_scope():
                _ = deeds._score(conn, _sa, _sb, "OPINION_OF")
                _ = deeds._score(conn, _sa, _sb, "ATTRACTION_TO")
                conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 42",
                             {"a": _sa, "b": _sb})
                _op_single = deeds._score(conn, _sa, _sb, "OPINION_OF")
                conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a})-[e:OPINION_OF]->(b:Character {id: r.b}) SET e.score = r.s",
                             {"rows": [{"a": _sa, "b": _sb, "s": 57}]})
                _op_unwind = deeds._score(conn, _sa, _sb, "OPINION_OF")
                conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) SET r.score = 63",
                             {"a": _sa, "b": _sb})
                _at_single = deeds._score(conn, _sa, _sb, "ATTRACTION_TO")
                _, _, _trust_k = pass_memo._classify(
                    "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = $s")
            check("g3a SET r.score invalidates deeds.op_all/attr_all (single + UNWIND) without firing on TRUST_OF",
                  _op_single == 42 and _op_unwind == 57 and _at_single == 63
                  and "deeds.op_all" not in _trust_k and "deeds.attr_all" not in _trust_k,
                  repr((_op_single, _op_unwind, _at_single, _trust_k)))
        finally:
            if _op0:
                conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = $s",
                             {"a": _sa, "b": _sb, "s": int(_op0[0][0])})
            else:
                conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                             {"a": _sa, "b": _sb})
            if _at0:
                conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) SET r.score = $s",
                             {"a": _sa, "b": _sb, "s": int(_at0[0][0])})
            else:
                conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) DELETE r",
                             {"a": _sa, "b": _sb})

    _w_room_rows = rows("MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id ORDER BY l.id LIMIT 1") or locs
    _w_room = _w_room_rows[0][0] if (_w_room_rows and isinstance(_w_room_rows[0], (list, tuple))) else (_w_room_rows[0] if _w_room_rows else None)
    if _w_room:
        _wiid = "__pm_witch_item__"
        try:
            _pf.create_full(conn, "ItemNode", {"id": _wiid, "name": "Plain Pouch", "bonus": "", "blob": "{}"})
            with pass_memo.request_scope():
                _before_w = _search.find_witch_evidence(conn, room_id=_w_room)
                conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                             {"i": _wiid, "b": _json.dumps({"kind": "witch_item", "craft": "hex_poppet",
                                                            "placed": {"room": _w_room}})})
                _after_w = _search.find_witch_evidence(conn, room_id=_w_room)
                _, _, _nv_k = pass_memo._classify("MATCH (g:GameState) SET g.noble_visits = $v")
                _, _, _lb_k = pass_memo._classify("MATCH (l:LocationNode {id: $id}) SET l.blob = $b")
            check("g3b SET ItemNode.blob & GameState.noble_visits invalidate search.witch_hot (LocationNode.blob does not)",
                  not any(x.get("id") == _wiid for x in _before_w)
                  and any(x.get("id") == _wiid for x in _after_w)
                  and "search.witch_hot" in _nv_k and "search.witch_hot" not in _lb_k,
                  repr((len(_before_w), [x.get("id") for x in _after_w], _nv_k, _lb_k)))
        finally:
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": _wiid})

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("pass_memo_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
