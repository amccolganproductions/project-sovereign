"""
missions_probe.py — headless probe for the officers' missions (Military
options, plan section 5) and the war catalogue's new claim kinds.

Run through the runner (pristine world copy, the live world never touched):
  backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe missions_probe

Sections:
  A. start gates — wrong role refused, a second mission for the same officer
     refused, the coin gate (checked, not paid), a target out of reach
  B. deterministic resolution — nothing before the due day, resolves once at
     it, a second call changes nothing
  C. success mints CLAIM_ON with the right kind and a ten-year expiry; a
     claim already standing is not minted twice; the odds arithmetic
  D. forged — the discovery path (opinion -30, no claim) and the clean path
  E. cb_claim opens on a fabricated claim and stays shut without one;
     cb_succession ignores a fabricated claim
  F. cb_holy_war opens on a 'holy' claim below fervor 70
  G. month_step returns the Missions line
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else \
        datetime.date(1066, 1, 1).toordinal()


def _claims(conn, pid, tid):
    return _rows(conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                       "(t:TitleNode {id: $t}) RETURN cl.kind, cl.since_day, "
                       "cl.expires_day ORDER BY cl.kind",
                 {"c": pid, "t": tid})


def _set_roles(conn, cid, pid, role):
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, "
                 "c.council_of = $p, c.is_dead = false",
                 {"c": cid, "r": [role], "p": pid})


def _swap_faith(conn, tid, rid):
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->"
                 "(:ReligionNode) DELETE r", {"t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) "
                 "CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tid, "r": rid})


def _fixture(conn, om):
    """A lord with a Count title, and one county of each reach kind."""
    g = om._graph(conn)
    for tid in sorted(g["loc"]):
        pid = g["holder"].get(tid)
        if not pid:
            continue
        fab = om.eligible_targets(conn, pid, "fabricate_claim", tid)
        frg = om.eligible_targets(conn, pid, "forge_pretext", tid)
        if fab and frg:
            fab = [t for t in fab if g["holder"].get(t["id"])]
            frg = [t for t in frg if g["holder"].get(t["id"])]
            if fab and frg:
                return pid, tid, fab[0]["id"], frg[-1]["id"], g
    return None


def main():
    db_path = world_paths.db_file()
    print(f"missions probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    from db import drama_engine, death_engine, finance_engine as fe
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    from db import officer_missions as om
    from db import war_engine as we
    from db import war_catalog as wc
    we._configured["done"] = False
    we.configure(conn)

    fx = _fixture(conn, om)
    check("a lord with a fabricate and a forge target exists", fx is not None)
    if not fx:
        print(f"=== {PASS} passed, {FAIL} failed ===")
        sys.exit(1)
    pid, title, tgt, tgt2, g = fx
    d0 = _today(conn)
    print(f"  lord {pid} title {title} fabricate-target {tgt} forge-target {tgt2}")

    others = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id <> $p AND "
              "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id "
              "LIMIT 40", {"p": pid})]
    chan, spy, chap, bystander = others[0], others[1], others[2], others[3]
    _set_roles(conn, chan, pid, "Chancellor")
    _set_roles(conn, spy, pid, "Spymaster")
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], "
                 "c.hidden_traits = []", {"c": chan})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100000", {"t": title})
    # a clean slate of missions
    st = fe._load_state(conn)
    st["missions"] = []
    fe._save_state(conn, st)

    # The recall is by post since Realm Statecraft 2.2 (instant only while he
    # is in the lord's county): the chancellor works the rolls at the lord's
    # own seat, so his recall here is instant.
    from db import diplomacy as dp
    seat = dp.where_is(conn, pid)
    if seat:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                     "DELETE r", {"c": chan})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": chan, "l": seat})

    # ---- A. start gates ----------------------------------------------------
    print("A. start gates")
    r = om.start_mission(conn, pid, title, "fabricate_claim", spy, tgt, d0)
    check("a spymaster is refused the chancellor's matter",
          not r["ok"] and r["reason"], str(r))
    r = om.start_mission(conn, pid, title, "fabricate_claim", bystander, tgt, d0)
    check("a soul with no seat is refused", not r["ok"], str(r))
    r = om.start_mission(conn, pid, "title_nope", "fabricate_claim", chan, tgt, d0)
    check("a seal that is not the lord's is refused", not r["ok"], str(r))
    r = om.start_mission(conn, pid, title, "fabricate_claim", chan, title, d0)
    check("his own county is out of reach", not r["ok"], str(r))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100", {"t": title})
    r = om.start_mission(conn, pid, title, "fabricate_claim", chan, tgt, d0)
    check("the coin gate refuses a thin treasury", not r["ok"], str(r))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100000", {"t": title})
    r = om.start_mission(conn, pid, title, "fabricate_claim", chan, tgt, d0)
    check("a good start is ok", r["ok"] and r.get("line"), str(r))
    gold_after = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                      {"t": title})[0]
    check("the start charges nothing (checked, not paid)", gold_after == 100000,
          str(gold_after))
    mid = r.get("id")
    r2 = om.start_mission(conn, pid, title, "fabricate_claim", chan, tgt2, d0)
    check("a second mission for the same officer is refused",
          not r2["ok"], str(r2))
    st = fe._load_state(conn)
    ms = st.get("missions") or []
    check("one running mission is stored with its due day",
          len(ms) == 1 and ms[0]["state"] == "running"
          and ms[0]["due_day"] == d0 + 90 and ms[0]["cost_month"] == 120,
          str(ms))
    check("cancel_mission ends it 'cancelled'",
          om.cancel_mission(conn, pid, mid)["ok"]
          and fe._load_state(conn)["missions"][0]["state"] == "cancelled")
    check("cancelling twice is refused", not om.cancel_mission(conn, pid, mid)["ok"])
    r = om.start_mission(conn, pid, title, "fabricate_claim", chan, tgt, d0)
    check("the officer is free again after a cancel", r["ok"], str(r))
    om.cancel_mission(conn, pid, r.get("id"))

    # ---- B. deterministic resolution --------------------------------------
    print("B. deterministic resolution")

    def mission(i, kind="fabricate_claim", officer=chan, target=tgt, due=d0 + 90):
        return {"id": f"mis_probe_{i}", "kind": kind, "officer_cid": officer,
                "owner_pid": pid, "title_id": title, "target_tid": target,
                "started_day": due - 90, "due_day": due, "cost_month": om.MISSION_KINDS[kind]["cost_month"],
                "state": "running", "result": ""}

    state = {"missions": [mission(0)]}
    out = om.daily_step(conn, state, d0 + 89)
    check("nothing resolves before the due day",
          state["missions"][0]["state"] == "running" and not out["events"])
    out1 = om.daily_step(conn, state, d0 + 90)
    check("it resolves at the due day, once",
          state["missions"][0]["state"] in ("done", "failed")
          and len(out1["events"]) == 1 and len(out1["tidings"]) == 1, str(out1))
    # Later days legitimately move OTHER state: the spy staff's day cursor (spy_staff.daily_step:
    # spy_last_day / spy_month, "N single days equal one N-day jump"), the AI's monthly missions
    # appended on a new month, and the AI sweeps' swept_day marks (C3 investigate_court). So the
    # whole-state repr is not the idempotence test; THIS resolved mission, its tidings and the
    # claims are what must not move.
    snap = repr((state["missions"][0], state.get("tidings")))
    claims_before = _claims(conn, pid, tgt)
    out2 = om.daily_step(conn, state, d0 + 91)
    check("a second call changes nothing",
          repr((state["missions"][0], state.get("tidings"))) == snap and not out2["events"]
          and _claims(conn, pid, tgt) == claims_before)
    s2 = {"missions": [mission(0)]}
    a = om.daily_step(conn, s2, d0 + 90)
    check("the same key rolls the same way (replay-safe)",
          s2["missions"][0]["state"] == state["missions"][0]["state"])
    # drop whatever the replay minted so C starts clean
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                 "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})

    # ---- C. success mints the claim ---------------------------------------
    print("C. success mints CLAIM_ON")
    win = fail = None
    # The odds are a contest since 2.2: the base (mission_p, pinned below)
    # plus the skills and regard terms - read the whole of it.
    p = om.contest(conn, mission(1))["p"]
    for i in range(1, 60):
        roll = om.h01(f"mission|mis_probe_{i}|{d0 + 90}")
        if roll < p and win is None:
            win = i
        if roll >= p and fail is None:
            fail = i
        if win and fail:
            break
    check("found a winning and a losing key", bool(win and fail), f"{win} {fail}")
    state = {"missions": [mission(win)]}
    out = om.daily_step(conn, state, d0 + 90)
    cl = _claims(conn, pid, tgt)
    check("a success mints one 'fabricated' claim",
          [c[0] for c in cl] == ["fabricated"], str(cl))
    check("its expiry is ten years on",
          cl and cl[0][1] == d0 + 90 and cl[0][2] == d0 + 90 + 3650, str(cl))
    check("the mission reads done and a tiding is left",
          state["missions"][0]["state"] == "done"
          and out["tidings"] and state.get("tidings"), str(out))
    state = {"missions": [mission(win)]}
    om.daily_step(conn, state, d0 + 90)
    check("a standing live claim is not minted twice",
          len(_claims(conn, pid, tgt)) == 1)
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                 "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})
    state = {"missions": [mission(fail)]}
    om.daily_step(conn, state, d0 + 90)
    check("a failure mints no claim and ends 'failed'",
          state["missions"][0]["state"] == "failed" and not _claims(conn, pid, tgt))
    check("the odds: base .45, +.15 learned, +.10 per prior failure",
          abs(om.mission_p("fabricate_claim", set(), 0) - 0.45) < 1e-9
          and abs(om.mission_p("fabricate_claim", {"genius"}, 0) - 0.60) < 1e-9
          and abs(om.mission_p("fabricate_claim", set(), 2) - 0.65) < 1e-9)
    prior = {"missions": [dict(mission(900), state="failed"),
                          dict(mission(901), state="failed"), mission(902)]}
    check("prior failed terms on the same target are counted",
          om._prior_failed(prior, prior["missions"][2]) == 2)

    # ---- D. forged: discovery ---------------------------------------------
    print("D. forged discovery")
    disc = clean = None
    due = d0 + 45
    _set_roles(conn, spy, pid, "Spymaster")
    cf = om.contest(conn, mission(1, "forge_pretext", spy, tgt2, due))
    check("the forgery contest carries a discovery chance and odds words",
          0 < cf["disc"] < 1 and cf["word"] in [w for _e, w in om.ODDS_WORDS],
          str(cf))
    for i in range(1, 120):
        dr = om.h01(f"mission|mis_probe_{i}|{due}|disc")
        sr = om.h01(f"mission|mis_probe_{i}|{due}")
        if dr < cf["disc"] and disc is None:
            disc = i
        if dr >= cf["disc"] and sr < cf["p"] and clean is None:
            clean = i
        if disc and clean:
            break
    check("found a discovery key and a clean-success key",
          bool(disc and clean), f"{disc} {clean}")
    ruler = g["holder"].get(tgt2)
    conn.execute("MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                 "(b:Character {id: $b}) DELETE o", {"a": ruler, "b": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OPINION_OF {score: 0}]->(b)", {"a": ruler, "b": pid})
    _set_roles(conn, spy, pid, "Spymaster")
    m = mission(disc, "forge_pretext", spy, tgt2, due)
    state = {"missions": [m]}
    out = om.daily_step(conn, state, due)
    op = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                    "(b:Character {id: $b}) RETURN o.score",
              {"a": ruler, "b": pid})
    check("a discovered forgery ends 'discovered' with no claim",
          m["state"] == "discovered" and not _claims(conn, pid, tgt2), str(m))
    check("the target ruler's opinion of the lord falls by 30",
          op and int(op[0]) == -30, str(op))
    m = mission(clean, "forge_pretext", spy, tgt2, due)
    state = {"missions": [m]}
    om.daily_step(conn, state, due)
    cl = _claims(conn, pid, tgt2)
    check("a clean forgery mints 'forged'", m["state"] == "done"
          and [c[0] for c in cl] == ["forged"], f"{m['state']} {cl}")
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                 "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt2})
    m = mission(clean, "forge_pretext", spy, tgt2, due)
    _set_roles(conn, spy, "", "Courtier")
    state = {"missions": [m]}
    om.daily_step(conn, state, due)
    check("a mission whose officer left the council fails without a claim",
          m["state"] == "failed" and not _claims(conn, pid, tgt2), str(m))
    _set_roles(conn, spy, pid, "Spymaster")

    # ---- E. cb_claim --------------------------------------------------------
    print("E. cb_claim")
    for tid_ in (tgt,):
        conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                     "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tid_})
    ctx = we.WarContext(conn, d0)
    check("cb_claim is shut without a claim",
          not wc.CBS["cb_claim"]["valid"](conn, ctx, title, tgt))
    # Realm Statecraft wave 3 (Argon F12): the AI presses fabricated claims.
    check("cb_claim rolls at the blood claim's rate (base_p 0.145, wave 3)",
          wc.CBS["cb_claim"]["base_p"] == 0.145)
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, "
                 "expires_day: $e}]->(t)",
                 {"c": pid, "t": tgt, "d": d0, "e": d0 + 3650})
    ctx = we.WarContext(conn, d0)
    op = wc.CBS["cb_claim"]["valid"](conn, ctx, title, tgt)
    check("cb_claim opens on a fabricated claim",
          bool(op) and op[0]["goal_title"] == tgt and op[0]["claimant_cid"] == pid,
          str(op))
    check("cb_succession ignores a fabricated claim",
          not wc.CBS["cb_succession"]["valid"](conn, ctx, title, tgt))
    ctx = we.WarContext(conn, d0 + 4000)
    check("cb_claim ignores an expired claim",
          not wc.CBS["cb_claim"]["valid"](conn, ctx, title, tgt))
    terms = wc.CBS["cb_claim"]["terms"]
    check("cb_claim's terms transfer the title and bind a gold_pct",
          terms["attacker"][0]["op"] == "transfer_title"
          and any(t.get("op") == "gold_pct" for t in terms["defender"])
          and any(t.get("op") == "release_prisoners" for t in terms["white"]))
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                 "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, "
                 "expires_day: $e}]->(t)",
                 {"c": pid, "t": tgt, "d": d0, "e": d0 + 3650})
    ctx = we.WarContext(conn, d0)
    check("cb_succession still honours a claim of blood",
          bool(wc.CBS["cb_succession"]["valid"](conn, ctx, title, tgt)))
    check("cb_claim ignores a claim of blood",
          not wc.CBS["cb_claim"]["valid"](conn, ctx, title, tgt))
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                 "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})

    # ---- F. cb_holy_war on a holy claim ------------------------------------
    print("F. cb_holy_war")
    from db import religion_catalog as rc
    rids = [r[0] for r in _rows(conn, "MATCH (r:ReligionNode) RETURN r.id "
                                      "ORDER BY r.id")]
    pair = None
    for fa in rids:
        for fb in rids:
            if fa == fb:
                continue
            try:
                if not (rc.get(fa).get("legacy") or rc.get(fa).get("secret_only")) \
                        and rc.tolerance(fa, fb) <= wc.TOL_HOSTILE:
                    pair = (fa, fb)
                    break
            except Exception:
                continue
        if pair:
            break
    check("a hostile faith pair exists", pair is not None)
    if pair:
        fa, fb = pair
        _swap_faith(conn, title, fa)
        _swap_faith(conn, tgt, fb)
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 40", {"r": fa})
        ctx = we.WarContext(conn, d0)
        check("holy war is cold at fervor 40 with no claim",
              not wc.CBS["cb_holy_war"]["valid"](conn, ctx, title, tgt))
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, "
                     "expires_day: $e}]->(t)",
                     {"c": pid, "t": tgt, "d": d0, "e": d0 + 3650})
        ctx = we.WarContext(conn, d0)
        check("a fabricated claim does not open holy war",
              not wc.CBS["cb_holy_war"]["valid"](conn, ctx, title, tgt))
        conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                     "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'holy', since_day: $d, "
                     "expires_day: $e}]->(t)",
                     {"c": pid, "t": tgt, "d": d0, "e": d0 + 3650})
        ctx = we.WarContext(conn, d0)
        check("a holy claim opens holy war below fervor 70",
              bool(wc.CBS["cb_holy_war"]["valid"](conn, ctx, title, tgt)))
        ctx = we.WarContext(conn, d0 + 4000)
        check("an expired holy claim does not",
              not wc.CBS["cb_holy_war"]["valid"](conn, ctx, title, tgt))
        conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                     "(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": tgt})
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 90", {"r": fa})
        ctx = we.WarContext(conn, d0)
        check("holy war still opens at white heat with no claim",
              bool(wc.CBS["cb_holy_war"]["valid"](conn, ctx, title, tgt)))

        # sanctify_cause end to end (fervor gate + officer by chaplain title)
        conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 20", {"r": fa})
        ct = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                        "RETURN coalesce(r.chaplain_title, '')", {"r": fa})
        _set_roles(conn, chap, pid, (ct[0] if ct and ct[0] else "Chaplain"))
        st = fe._load_state(conn)
        st["missions"] = []
        fe._save_state(conn, st)
        sanct = None
        for cand in om.eligible_targets(conn, pid, "forge_pretext", title, d0):
            _swap_faith(conn, cand["id"], fb)
            if any(t["id"] == cand["id"] for t in om.eligible_targets(
                    conn, pid, "sanctify_cause", title, d0)):
                sanct = cand["id"]
                break
        check("a bordering county of another faith is offered for sanctify",
              sanct is not None)
        if sanct:
            r = om.start_mission(conn, pid, title, "sanctify_cause", chap, sanct, d0)
            check("sanctify_cause is refused below fervor 40",
                  not r["ok"], str(r))
            conn.execute("MATCH (r:ReligionNode {id: $r}) SET r.fervor = 55",
                         {"r": fa})
            r = om.start_mission(conn, pid, title, "sanctify_cause", chap, sanct, d0)
            check("sanctify_cause starts at fervor 55", r["ok"], str(r))

    # ---- G. month_step ------------------------------------------------------
    print("G. month_step")
    state = {"missions": [mission(0)]}
    out = om.month_step(conn, state, {"id": title}, {})
    check("month_step returns the Missions line",
          len(out["lines"]) == 1 and out["lines"][0]["amount"] == -120
          and out["lines"][0]["label"].startswith("Missions")
          and out["lines"][0]["step"] == "missions"
          and out["gold_delta"] == -120 and out["stmts"] == [], str(out))
    state["missions"].append(mission(1, "forge_pretext", spy, tgt2))
    out = om.month_step(conn, state, {"id": title}, {})
    check("two running matters cost 120 + 150",
          out["gold_delta"] == -270 and out["lines"][0]["amount"] == -270)
    state["missions"][0]["state"] = "done"
    state["missions"][1]["state"] = "failed"
    out = om.month_step(conn, state, {"id": title}, {})
    check("settled matters cost nothing and leave no line",
          out["lines"] == [] and out["gold_delta"] == 0)
    state["missions"] = [mission(0)]
    out = om.month_step(conn, state, {"id": "title_other"}, {})
    check("another title's books are not charged", out["lines"] == [])
    v = om.view({"missions": [mission(0)]}, pid, d0 + 60)
    check("view gives days_left", len(v) == 1 and v[0]["days_left"] == 30, str(v))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
