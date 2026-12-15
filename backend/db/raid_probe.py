"""
raid_probe.py - a border raid is a RAID, not a war of muster (world-titles wave 3,
R1/R3/R4/R7). Offline, on a COPY of the world, through run_probes:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe raid_probe

  A  a raid declared through a ruler's own door is stamped a raid; a bare
     _declare_war fixture keeps the full-war ledger (in-flight wars keep the
     rules they were declared under)
  B  the raiding party: the attacker's OWN titles at RAID_SHARE, no vassal's
     banners; the defender's own titles and the raided county at RAID_SHARE
  C  no siege, no occupation; the party in the county is in contact; the raid
     ends in weeks by its score; no title changes hands
  D  loot is a MOVE: the raided county's folk coin and barn grain go to the
     raider's chest and seat barn, the sum of coin and food is unchanged
  E  R3: a realm title whose ruler holds its seat Count title drains nothing
     from the seat county; R4: every booked death is in the war_dead log
  F  R7: the grievance factor (opinion), esteem and fear curves, and a liked
     neighbour is never raided

SOVEREIGN_RAID_MARCH_YEARS=<n> instead marches the war-only daily pass n years
(as war_probe section D does) and prints wars declared, raids and war dead a
year, plus the ruler pairs' opinion / fear / esteem distribution. A
measurement, not a gate.
"""
import datetime
import json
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


def today(conn):
    row = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else datetime.date(1066, 1, 1).toordinal()


# ---------------------------------------------------------------------------
# The measurement march
# ---------------------------------------------------------------------------

def regard_distribution(conn, we):
    """Opinion / fear / esteem between the rulers of every cross-realm pair of
    evaluators that share a border (the pairs a raid can be cast between)."""
    d0 = today(conn)
    ctx = we.WarContext(conn, d0)
    evs = [e for e in we._evaluators(conn) if ctx.strength(e) > 0]
    rulers = sorted({ctx.ruler_of(e) for e in evs if ctx.ruler_of(e)})
    est = {}
    try:
        for a, b, s in rows(conn, "MATCH (a:Character)-[e:ESTEEM_OF]->(b:Character) "
                                  "WHERE a.id IN $ids AND b.id IN $ids "
                                  "RETURN a.id, b.id, e.score", {"ids": rulers}):
            est[(a, b)] = int(s or 0)
    except Exception:
        pass
    pairs = border = 0
    ops, fears, ests = [], [], []
    for a in evs:
        for b in evs:
            if a == b or ctx.realm_top(a) == ctx.realm_top(b):
                continue
            ra, rb = ctx.ruler_of(a), ctx.ruler_of(b)
            if not ra or not rb or ra == rb:
                continue
            pairs += 1
            if not ctx.border_pair(a, b):
                continue
            border += 1
            ops.append(ctx.opinion(ra, rb))
            fears.append(ctx.fear(ra, rb))
            ests.append(est.get((ra, rb), 0))

    def bands(xs, cuts):
        out = {}
        for x in xs:
            k = next((f"<{c}" for c in cuts if x < c), f">={cuts[-1]}")
            out[k] = out.get(k, 0) + 1
        return out
    print(f"    evaluators {len(evs)}, cross-realm ruler pairs {pairs}, "
          f"bordering {border}")
    print(f"    opinion (bordering): nonzero {sum(1 for x in ops if x)}; "
          f"bands {bands(ops, (-60, -20, 0, 1, 20, 60))}")
    print(f"    fear (bordering): nonzero {sum(1 for x in fears if x)}; "
          f"max {max(fears, default=0)}; bands {bands(fears, (1, 20, 40, 60))}")
    print(f"    esteem (bordering): nonzero {sum(1 for x in ests if x)}; "
          f"bands {bands(ests, (-40, -10, 1, 10, 40))}")
    all_fear = rows(conn, "MATCH (a:Character)-[f:FEAR_OF]->(b:Character) "
                          "WHERE a.id IN $ids AND b.id IN $ids "
                          "RETURN f.score", {"ids": rulers})
    print(f"    fear edges among the {len(rulers)} rulers (any pair): "
          f"{len(all_fear)}, nonzero {sum(1 for r in all_fear if r[0])}, "
          f"scores {sorted(int(r[0] or 0) for r in all_fear)[-12:]}")


def march(conn, we, years):
    from db import manpower
    d0 = today(conn)
    print(f"M. war-only march, {years} years from day {d0}")
    regard_distribution(conn, we)
    we._configured["done"] = False
    we.daily_pass(conn, d0, [])
    dead = []          # (day, title, n asked, gone)
    real = manpower.record_losses
    cur = {"d": d0}

    def spy(conn_, st, tid, n, *a, **k):
        g = real(conn_, st, tid, n, *a, **k)
        dead.append((cur["d"], tid, int(n), int(g or 0)))
        return g
    manpower.record_losses = spy
    d = d0
    span = years * 365
    try:
        while d < d0 + span:
            d = min(d + 30, d0 + span)
            cur["d"] = d
            we.daily_pass(conn, d, [])
    finally:
        manpower.record_losses = real
    wars = rows(conn, "MATCH (w:WarNode) WHERE w.started_day > $d0 RETURN w.id, w.cb, "
                      "w.started_day, w.ended_day, w.status, w.outcome, w.detail, "
                      "w.attacker_title, w.defender_title ORDER BY w.started_day, w.id",
                {"d0": d0})
    tiers = {r[0]: r[1] for r in rows(conn, "MATCH (t:TitleNode) RETURN t.id, t.tier")}
    for y in range(years):
        lo, hi = d0 + 365 * y, d0 + 365 * (y + 1)
        ws = [w for w in wars if lo < int(w[2]) <= hi]
        raids = [w for w in ws if w[1] == "cb_border_raid"]
        stamped = [w for w in raids if json.loads(w[6] or "{}").get("raid")]
        dy = [x for x in dead if lo < x[0] <= hi]
        print(f"    year {y + 1}: {len(ws)} wars declared, {len(raids)} border raids "
              f"({len(stamped)} stamped raids); war dead booked {sum(x[3] for x in dy)} "
              f"people ({sum(x[2] for x in dy)} banners asked) over {len(dy)} title-losses")
    by_cb = {}
    for w in wars:
        by_cb[w[1]] = by_cb.get(w[1], 0) + 1
    print(f"    by cause: {dict(sorted(by_cb.items()))}")
    ended = [w for w in wars if w[4] == "ended" and int(w[3] or 0) > 0]
    for label, ws in (("raids", [w for w in ended if w[1] == "cb_border_raid"]),
                      ("other wars", [w for w in ended if w[1] != "cb_border_raid"])):
        if ws:
            days = sorted(int(w[3]) - int(w[2]) for w in ws)
            outs = {}
            for w in ws:
                outs[w[5]] = outs.get(w[5], 0) + 1
            print(f"    {label} ended: {len(ws)}, days mean "
                  f"{sum(days) / len(days):.0f} median {days[len(days) // 2]}, outcomes {outs}")
    by_tier = {}
    for _d, tid, _n, g in dead:
        by_tier[tiers.get(tid, "?")] = by_tier.get(tiers.get(tid, "?"), 0) + g
    print(f"    war dead by contributing title tier: {by_tier}")
    pairs = {}
    for w in wars:
        k = f"{tiers.get(w[7], '?')}->{tiers.get(w[8], '?')}"
        pairs[k] = pairs.get(k, 0) + 1
    print(f"    attacker->defender tiers: {dict(sorted(pairs.items()))}")
    try:
        log = we._load_state(conn).get("war_dead_log") or []
        print(f"    war_dead log entries: {len(log)}, people {sum(int(e.get('n') or 0) for e in log)}")
    except Exception as exc:
        print(f"    war_dead log unreadable: {exc}")
    check("the march ran", True)


# ---------------------------------------------------------------------------

def main():
    db_path = world_paths.db_file()
    print(f"raid probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    finance_engine.ensure_schema(conn)
    finance_engine.ensure_money_scale(conn)
    from db import war_engine as we
    we._configured["done"] = False
    we.configure(conn)
    years = int(os.environ.get("SOVEREIGN_RAID_MARCH_YEARS", "0") or 0)
    if years > 0:
        march(conn, we, years)
    else:
        sections(conn, we)
    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


def _pairs(conn, we, ctx):
    """Cross-realm evaluator pairs (a, b) that share a border, both with men,
    neither ruled by the player: those outside the player's realm (Tier B,
    the positionless ledger) first, then those inside it (Tier A: offline the
    march runs on the ledger ETA)."""
    p_id, p_top = we._player_war_top(conn, ctx)
    p_realm = ctx.realm_top(p_top) if p_top else None
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0
           and ctx.ruler_of(e) != p_id]
    out = []
    for a in evs:
        for b in evs:
            if a != b and ctx.realm_top(a) != ctx.realm_top(b) \
                    and ctx.border_pair(a, b):
                out.append((p_realm in (ctx.realm_top(a), ctx.realm_top(b)), a, b))
    return [(a, b) for _t, a, b in sorted(out)]


def _raid(conn, we, ctx, a, b, day, raid=True):
    from db import war_catalog as wc
    op = wc.get("cb_border_raid")["valid"](conn, ctx, a, b)[0]
    return we._declare_war(conn, ctx, "cb_border_raid", a, b, op, day, [], raid=raid)


def _war(conn, we, wid):
    return next((w for w in we.active_wars(conn) if w["id"] == wid), None)


def _strengths(conn):
    return {r[0]: int(r[1]) for r in rows(conn, "MATCH (t:TitleNode) RETURN t.id, "
                                                "coalesce(t.military_strength, 0)")}


def _folk(conn, cid):
    from db import econ
    c = (econ.load(conn).get("counties") or {}).get(cid) or {}
    return int(c.get("folk_d") or 0), float((c.get("stock") or {}).get("grain_sack") or 0.0)


def _gold(conn, tid):
    r = one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(r[0]) if r else 0


def _people(conn):
    from db import manpower
    st = manpower.load_state(conn)
    return sum(int(p.get("total") or 0) for p in (st.get("counties") or {}).values())


def _calls(conn):
    try:
        from db import alliances
        return list((alliances.load_state(conn).get("calls") or {}).values())
    except Exception:
        return []


def sections(conn, we):
    from db import war_catalog as wc, manpower
    d0 = today(conn)
    ctx = we.WarContext(conn, d0)
    pairs = _pairs(conn, we, ctx)
    check("a bordering cross-realm pair exists", bool(pairs), "")
    if not pairs:
        return

    def vassals(t):
        r = ctx.ruler_of(t)
        return [m for m in ctx.members(t) if m != t and ctx.ruler_of(m) != r
                and ctx._title[m][2] > 0]
    # the attacker with the most vassals, so B can show they stay home
    _p_id, p_top = we._player_war_top(conn, ctx)
    p_realm = ctx.realm_top(p_top) if p_top else None
    a, b = min(pairs, key=lambda ab: (p_realm in (ctx.realm_top(ab[0]), ctx.realm_top(ab[1])),
                                      -len(vassals(ab[0])), ab))
    print(f"    fixture: {a} ({len(vassals(a))} vassals) raids {b}")

    # ---------------------------------------------------------------- A
    print("A. a raid is stamped at the ruler's door; a bare declaration is not")
    wid = _raid(conn, we, ctx, a, b, d0 - 200)
    det = we._det(_war(conn, we, wid)["detail"])
    check("the ruler's door stamps the raid", det.get("raid") is True, str(det))
    lo, hi = we.RAID_DAYS
    check("its length is fixed at the sealing, five to eight weeks",
          lo <= int(det.get("raid_end_day", 0)) - (d0 - 200) <= hi,
          str(det.get("raid_end_day")))
    bare = we._declare_war(conn, ctx, "cb_border_raid", a, b,
                           wc.get("cb_border_raid")["valid"](conn, ctx, a, b)[0],
                           d0 - 199, [])
    check("a bare declaration keeps the full-war ledger (fixtures, old wars)",
          not we._det(_war(conn, we, bare)["detail"]).get("raid"))
    check("no ally is called to a raid",
          not [c for c in _calls(conn) if c.get("war_id") == wid])
    for w_ in (wid, bare):
        conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'ended', x.ended_day = $d",
                     {"id": w_, "d": d0 - 150})

    # ---------------------------------------------------------------- B
    print("B. the raiding party: his own men and the border, at RAID_SHARE")
    we.refresh_caps(conn)    # the facades read from the people, as the weekly sync leaves them
    ctx = we.WarContext(conn, d0)
    wid = _raid(conn, we, ctx, a, b, d0 - 120)
    conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'raging'", {"id": wid})
    w = _war(conn, we, wid)
    pre = _strengths(conn)
    ctx = we.WarContext(conn, d0 - 110)
    we._complete_muster(conn, ctx, w, "attacker", d0 - 113)
    we._complete_muster(conn, ctx, w, "defender", d0 - 117)
    hosts = we._hosts_of(conn, wid)
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    check("both parties stand", bool(ha and hd))
    if not (ha and hd):
        return
    con_a, con_d = json.loads(ha["contributions"]), json.loads(hd["contributions"])
    ra, rb = ctx.ruler_of(a), ctx.ruler_of(b)
    border_a = ctx.border_pair(a, b)[0]
    own_a = {t for t in ctx.members(a) if ctx.ruler_of(t) == ra}
    own_b = {t for t in ctx.members(b) if ctx.ruler_of(t) == rb}
    check("the attacker's riders are his own titles' and his border county's only",
          set(con_a) <= own_a | {border_a}, f"{sorted(set(con_a) - own_a - {border_a})}")
    check("the defender answers with his own titles and the raided county",
          set(con_d) <= own_b | {w["goal_title"]}, f"{sorted(set(con_d) - own_b)}")
    stay = [v for v in vassals(a) if v != border_a]
    check("a vassal of the raider is not called", not (set(stay) & set(con_a)),
          str(sorted(set(stay) & set(con_a))))
    men = we._company_men_by_title(conn)

    def want(t):
        s_ = pre[t]
        if ctx._title[t][0] in ("Duke", "King", "Emperor"):
            s_ = max(0, s_ - int(men.get(t) or 0))   # no hired company rides a raid
        return int(s_ * we.RAID_SHARE)
    ok_share = all(c == want(t) for t, c in con_a.items()) and \
        all(c == want(t) for t, c in con_d.items())
    check("every rider is RAID_SHARE of his title's men", ok_share, f"{con_a} {con_d}")
    post = _strengths(conn)
    check("every rider is deducted from his title's strength",
          all(post[t] == pre[t] - c for t, c in list(con_a.items()) + list(con_d.items())))
    check("the party's banners are exactly its contributions (no company rides a raid)",
          int(ha["banners"]) == sum(con_a.values()) and int(hd["banners"]) == sum(con_d.values()),
          f"{ha['banners']} vs {sum(con_a.values())}; {hd['banners']} vs {sum(con_d.values())}")
    realm_a = sum(pre[t] for t in ctx.members(a))
    print(f"    party {ha['banners']} of a realm of {realm_a}; defender {hd['banners']}")
    check("the raiding party is a small part of the realm",
          int(ha["banners"]) <= 0.35 * max(1, realm_a))

    # ---------------------------------------------------------------- D (loot, R4)
    print("D. a won raid carries its loot home: moved, never minted")
    goal_c = one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
                       "RETURN l.id", {"t": w["goal_title"]})[0]
    dest_c = manpower.county_of_title(conn, a)
    f0, g0 = _folk(conn, goal_c)
    _f1, h0 = _folk(conn, dest_c)
    gold0 = _gold(conn, a)
    def_gold0 = _gold(conn, b)
    people0 = _people(conn)
    riders = int(ha["banners"])
    we._make_peace(conn, _war(conn, we, wid), "attacker", d0 - 80, [])
    f1, g1 = _folk(conn, goal_c)
    _f2, h1 = _folk(conn, dest_c)
    gold1 = _gold(conn, a)
    wdet = we._det(one(conn, "MATCH (x:WarNode {id: $id}) RETURN x.detail", {"id": wid})[0])
    loot = wdet.get("loot") or {}
    print(f"    loot {loot}; folk {f0}->{f1}; chest {gold0}->{gold1}; "
          f"grain {g0}->{g1} / {h0}->{h1}")
    check("the folk's coin went into the raider's chest, pence for pence",
          f0 - f1 == gold1 - gold0 == int(loot.get("coin", -1)), "")
    check("the riders carried what riders carry",
          int(loot.get("coin", 0)) == min(f0, riders * we.RAID_CARRY_D), str(loot))
    check("the raided lord's chest paid nothing (a raid takes from the fields)",
          _gold(conn, b) == def_gold0, f"{def_gold0} -> {_gold(conn, b)}")
    if dest_c and dest_c != goal_c:
        check("the grain moved from the raided county to the raider's",
              abs((g0 - g1) - (h1 - h0)) < 0.05 and (g0 - g1) > 0, f"{g0 - g1} vs {h1 - h0}")
    liege_now = one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                          "RETURN l.id", {"t": w["goal_title"]})
    check("no title changed hands: the raided county keeps its liege",
          (liege_now[0] if liege_now else None) == ctx._liege.get(w["goal_title"]))
    log = [e for e in (we._load_state(conn).get("war_dead_log") or []) if e.get("war") == wid]
    people1 = _people(conn)
    check("R4: the war_dead log holds this peace's dead, exactly",
          sum(int(e["n"]) for e in log) == people0 - people1,
          f"log {sum(int(e['n']) for e in log)} vs people {people0 - people1}")
    check("R4: every entry names its title, tier and county",
          all(e.get("title") and e.get("tier") and "county" in e for e in log), str(log[:2]))

    # ---------------------------------------------------------------- E (R3)
    print("E. R3: a realm title whose ruler holds the seat drains nothing")
    mst = manpower.load_state(conn)
    held, scaled = [], []
    for (t,) in rows(conn, "MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King', 'Emperor'] "
                           "RETURN t.id ORDER BY t.id"):
        cid = manpower.county_of_title(conn, t)
        seat_t = manpower.title_of_county(conn, cid) if cid else None
        rt = ctx.ruler_of(t)
        if not seat_t or not rt:
            continue
        (held if ctx.ruler_of(seat_t) == rt else scaled).append(t)
    if held:
        n, tier, _c = we._people_dead_of(conn, mst, held[0], 100)
        check(f"a {tier} who holds his seat county books none of 100 dead", n == 0, str(n))
    else:
        check("(no realm title holds its seat county on this world)", True)
    cnt = next((t for t in sorted(ctx._title) if ctx._title[t][0] == "Count"), None)
    if cnt:
        n, _t, _c = we._people_dead_of(conn, mst, cnt, 100)
        check("a Count title books all its dead", n == 100, str(n))
    if scaled:
        n, tier, _c = we._people_dead_of(conn, mst, scaled[0], 100)
        check(f"a {tier} without his seat county books only the folk part", 0 < n < 100, str(n))

    # ---------------------------------------------------------------- C (life of a raid)
    print("C. a raid rides in, fights, goes home in weeks; no siege")
    real_eval = we._evaluate_realm
    we._evaluate_realm = lambda *aa, **kk: None   # this raid alone
    try:
        # a raid its lord would make: his party the stronger (_judged_raid_ratio),
        # outside the player's realm when one is (Tier A AI attackers withdraw a
        # party that is outmatched, which is the rule, not this check)
        cpx = we.WarContext(conn, d0)
        free = [ab for ab in pairs if set(ab).isdisjoint({a, b})] or list(pairs)
        a2, b2 = min(free, key=lambda ab: (
            p_realm in (cpx.realm_top(ab[0]), cpx.realm_top(ab[1])),
            -min(2.0, we._judged_raid_ratio(conn, cpx, ab[0], ab[1])), ab))
        conn.execute("MATCH (:TitleNode)-[tr:TRUCE_WITH]->(:TitleNode) WHERE tr.war_id = $w "
                     "DELETE tr", {"w": wid})
        we._configured["done"] = False
        we.daily_pass(conn, d0, [])
        ctx = we.WarContext(conn, d0)
        wid2 = _raid(conn, we, ctx, a2, b2, d0)
        end = we.raid_end_day(_war(conn, we, wid2))
        d = d0
        while d < d0 + 80:
            d += 1
            we.daily_pass(conn, d, [])
            r = one(conn, "MATCH (x:WarNode {id: $id}) RETURN x.status", {"id": wid2})
            if r and r[0] == "ended":
                break
        row = one(conn, "MATCH (x:WarNode {id: $id}) RETURN x.status, x.ended_day, "
                        "x.outcome, x.score, x.detail", {"id": wid2})
        det2 = we._det(row[4])
        print(f"    raid {a2} -> {b2}: {row[0]} on day +{int(row[1] or 0) - d0} "
              f"(end day +{end - d0}), outcome {row[2]}, score {row[3]}, loot {det2.get('loot')}")
        check("the raid ended in weeks (by its end day + a campaign week)",
              row[0] == "ended" and int(row[1]) <= end + we.EVAL_PERIOD_DAYS,
              f"{row[0]} {row[1]} vs {end}")
        check("no siege was laid", not det2.get("siege"), str(det2.get("siege")))
        check("nothing was occupied",
              not rows(conn, "MATCH (:TitleNode)-[o:OCCUPIED_BY]->(:TitleNode) "
                             "WHERE o.war_id = $w RETURN o", {"w": wid2}))
        evk = {r_[0] for r_ in rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = $w "
                                          "RETURN e.template_key", {"w": wid2})}
        check("the riders came into the raided county (the news says so)",
              "war_raid_in" in evk, str(sorted(evk)))
        check("the raid was answered, or plundered unopposed (the score moved)",
              bool(det2.get("battle")) or int(row[3] or 0) != 0, str(sorted(evk)))
        check("the truce stands", bool(rows(
            conn, "MATCH (:TitleNode)-[tr:TRUCE_WITH]->(:TitleNode) WHERE tr.war_id = $w "
                  "RETURN tr", {"w": wid2})))
    finally:
        we._evaluate_realm = real_eval

    # ---------------------------------------------------------------- F (R7)
    print("F. R7: grievance, esteem and fear")
    gf, ef, ff = we.grievance_factor, we.esteem_factor, we.fear_factor
    check("a liked man is never attacked (op >= +20 -> 0)", gf(20) == 0.0 and gf(80) == 0.0)
    check("indifference halves it, dislike restores it, hatred whets it",
          abs(gf(0) - 0.5) < 1e-9 and abs(gf(-20) - 1.0) < 1e-9
          and abs(gf(-60) - 1.5) < 1e-9 and gf(-100) == 1.5)
    check("the grievance curve is smooth and falls as liking rises",
          all(gf(x) >= gf(x + 1) for x in range(-100, 100)) and
          all(abs(gf(x) - gf(x + 1)) <= 0.03 for x in range(-100, 100)))
    check("contempt whets to 1.25, regard cools to 0.6",
          abs(ef(-100) - 1.25) < 1e-9 and abs(ef(100) - 0.6) < 1e-9 and ef(0) == 1.0)
    check("fear slows his hand to half at 100", abs(ff(100) - 0.5) < 1e-9 and ff(0) == 1.0)
    _r7_live(conn, we, d0)
    _final_fixes(conn, we, d0, pairs, a, b, vassals)


def _final_fixes(conn, we, d0, pairs, a, b, vassals):
    """Final review F1-F4 (fixer FW)."""
    import types
    from db import manpower, finance_military as fm, host_orders
    print("G. final review fixes F1-F4")
    # ---- F1: a player-vassal never summoned to a raid sends no hall knights
    ctx = we.WarContext(conn, d0)
    border_a = ctx.border_pair(a, b)[0]
    stay = [v for v in vassals(a) if v != border_a]
    if not stay:
        print("  info  F1 skipped: the raider has no non-border vassal in this world")
    else:
        v = stay[0]
        wid = _raid(conn, we, ctx, a, b, d0 - 90)
        conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'raging'", {"id": wid})
        w = _war(conn, we, wid)
        seen = []
        real_levy, real_pk = we._levy_for, manpower._player_top_knight_cids
        real_kb = manpower.knight_banners_of

        def spy_levy(conn_, war_id, contributions, *aa, **kk):
            if kk.get("roles") is not None and kk.get("salt") == "knights":
                seen.append(dict(contributions))
            return real_levy(conn_, war_id, contributions, *aa, **kk)
        we._levy_for = spy_levy
        manpower._player_top_knight_cids = lambda c_: (v, ["ch_f1probe"], 0)
        manpower.knight_banners_of = lambda c_, cids: 0
        try:
            we._complete_muster(conn, we.WarContext(conn, d0 - 80), w, "attacker", d0 - 93)
        finally:
            we._levy_for, manpower._player_top_knight_cids = real_levy, real_pk
            manpower.knight_banners_of = real_kb
        check("F1 an unsummoned player-vassal's hall knights are not swept into a raid",
              bool(seen) and v not in seen[0], str(seen))
        conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'ended', x.ended_day = $d",
                     {"id": wid, "d": d0 - 80})
    # ---- F2: avoid while the defender stands ready earns no plunder; no skirmish before contact
    def host(side, kind, stance):
        return {"side": side, "owner_title": a if side == "attacker" else b, "detail": json.dumps({"order": {
            "kind": kind, "stance": stance, "target_title": "", "effective_day": 0}})}
    rw = {"id": "w_f2", "goal_title": b, "attacker_title": a, "defender_title": b,
          "detail": json.dumps({"raid": True}), "tier": "B"}
    real_ric = we.raid_in_county
    try:
        we.raid_in_county = lambda *aa, **kk: True
        ha, hd = host("attacker", "advance", "avoid"), host("defender", "hold", "seek")
        check("F2 a raider at avoid, the defender ready: declines the field and earns no plunder",
              we.week_mode(conn, rw, ha, hd, d0) is None
              and we._raid_declines_field(ha, hd, d0))
        hd2 = host("defender", "hold", "avoid")
        check("F2 nobody to meet him (defender avoids): the plunder stands",
              not we._raid_declines_field(ha, hd2, d0))
        we.raid_in_county = lambda *aa, **kk: False
        ha3, hd3 = host("attacker", "advance", "seek"), host("defender", "hold", "seek")
        nr = dict(rw, detail=json.dumps({}))
        check("F2 a raid not yet in contact rolls no skirmish on the road",
              we.week_mode(conn, rw, ha3, hd3, d0) is None)
        check("F2 (control) a war of muster in the default posture still skirmishes",
              we.week_mode(conn, nr, ha3, hd3, d0) == "skirmish")
    finally:
        we.raid_in_county = real_ric
    # ---- F3: the hired companies stayed home from a raid
    real_ce = fm.company_edge
    fm.company_edge = lambda st_, t_: 5.0
    try:
        h = {"owner_title": a, "detail": "{}", "contributions": "{}", "knights": "[]", "side": "attacker"}
        e_war = we._host_edge(conn, h, False, None)
        e_raid = we._host_edge(conn, h, False, None, True)
    finally:
        fm.company_edge = real_ce
    check("F3 a raid host gets no company edge (a war host does)",
          abs((e_war - e_raid) - 5.0) < 1e-9, f"{e_war} {e_raid}")
    import inspect
    src = inspect.getsource(we._commit_battle)
    i = src.find("apply_company_losses")
    check("F3 apply_company_losses is gated on not _is_raid in _commit_battle",
          i > 0 and "not _is_raid(war)" in src[max(0, i - 200):i])
    # ---- F4: a refused ultimatum fought as a raid ends on raid_terms; a yielded one on the terms
    from db import war_catalog as wc
    cb = wc.get("cb_border_raid")
    ops_seen = []
    real_at, real_uy = we._apply_term, we._ultimatum_yields
    we._apply_term = lambda c_, war_, outc, op, d_: ops_seen.append(op) or None
    try:
        for label, yields in (("refused", False), ("yielded", True)):
            ops_seen.clear()
            ctx = we.WarContext(conn, d0)
            wid = we._declare_war(conn, ctx, "cb_border_raid", a, b,
                                  wc.get("cb_border_raid")["valid"](conn, ctx, a, b)[0],
                                  d0 - 60, [], terms=["probe_term"], raid=True)
            conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'herald'", {"id": wid})
            we._ultimatum_yields = lambda *aa, y=yields, **kk: y
            ev = []
            we._instrument_effect(conn, _war(conn, we, wid) or {}, "declaration", d0 - 59, ev)
            w = _war(conn, we, wid)
            if label == "refused":
                check("F4 a refused ultimatum is not recorded as yielded",
                      w is not None and not we._det(w["detail"]).get("ultimatum_yielded"))
                ops_seen.clear()
                we._make_peace(conn, w, "attacker", d0 - 50, [])
                check("F4 a refused ultimatum fought as a raid ends on raid_terms",
                      ops_seen == list(cb["raid_terms"]["attacker"]), str(ops_seen))
            else:
                st = one(conn, "MATCH (x:WarNode {id: $id}) RETURN x.status, x.detail", {"id": wid})
                check("F4 a yielded ultimatum closed on the sealed (full) terms",
                      st and st[0] == "ended" and we._det(st[1]).get("ultimatum_yielded") is True
                      and ops_seen == list(cb["terms"]["attacker"]), str(ops_seen))
            conn.execute("MATCH (x:WarNode {id: $id}) SET x.status = 'ended', x.ended_day = $d",
                         {"id": wid, "d": d0 - 40})
    finally:
        we._apply_term, we._ultimatum_yields = real_at, real_uy


def _r7_live(conn, we, d0):
    """With every declaration roll forced to pass, a ruler who likes all his
    neighbours declares on none; let him hate one and the war comes to him."""
    ctx = we.WarContext(conn, d0)
    busy = we._tops_at_war(we.active_wars(conn))
    cands = []
    for a, b in _pairs(conn, we, ctx):
        if {a, b, ctx.realm_top(a), ctx.realm_top(b)} & set(busy):
            continue
        if ctx.truce_between(a, b):
            continue
        mr, _pm = we._appetite_of(conn, ctx, ctx.ruler_of(a))
        if we.strength_factor(we._judged_ratio(conn, ctx, a, b), mr) > 0 and \
                we.strength_factor(we._judged_raid_ratio(conn, ctx, a, b), mr) > 0:
            cands.append((a, b))
    if not cands:
        check("(R7 live: no attacker strong enough on this world - skipped)", True)
        return
    a, b = cands[0]
    ra, rb = ctx.ruler_of(a), ctx.ruler_of(b)
    others = sorted({ctx.ruler_of(t) for t in we._evaluators(conn)} - {ra, None})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10000000", {"t": a})
    real_h = we.h01
    we.h01 = lambda k: 0.0 if k.startswith("war_declare|") else real_h(k)

    def set_op(score_of):
        conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(:Character) DELETE o",
                     {"a": ra})
        for r in others:
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                         "CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                         {"a": ra, "b": r, "s": int(score_of(r))})

    def declared(day):
        return rows(conn, "MATCH (w:WarNode) WHERE w.attacker_title = $a AND w.started_day = $d "
                          "RETURN w.id, w.defender_title, w.cb, w.detail", {"a": a, "d": day})
    try:
        set_op(lambda r: 40)
        day = d0 + 1
        we._evaluate_realm(conn, we.WarContext(conn, day), a, day, [],
                           wars=we.active_wars(conn), state=None)
        check("R7: liking every neighbour, he declares on none (every roll forced)",
              not declared(day), str(declared(day)))
        set_op(lambda r: -50 if r == rb else 40)
        day = d0 + 2
        we._evaluate_realm(conn, we.WarContext(conn, day), a, day, [],
                           wars=we.active_wars(conn), state=None)
        got = declared(day)
        check("R7: let him hate one neighbour and the war comes to that one",
              len(got) == 1 and got[0][1] == b, str(got))
        if got and got[0][2] == "cb_border_raid":
            check("... and a raid so declared is stamped a raid",
                  we._det(got[0][3]).get("raid") is True)
    finally:
        we.h01 = real_h


if __name__ == "__main__":
    main()
