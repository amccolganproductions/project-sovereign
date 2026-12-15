"""Epic C Phase C8 Part 7: depose_probe - the depose plot, INTEGRATED (offline, any world, SOVEREIGN_NO_LLM=1).

depose_core_probe guards the module's own arithmetic; this one proves the plot reads through the rest of the world:
  P1  a REAL secret lover's child (parents, a "Secret Child" secret, birth_status bastard) is no contender while
      dormant and IS one once a depose plot presses his claim with an adult hand behind it; the claim lapses with the
      plot, and with the kingmaker's death (the pressed claim needs an ADULT hand).
  P2  supporters and speed of word: a cross-court supporter's invitation and his reply ride as letters; he is not
      IN_PLOT while either is on the road, joins (and lifts the strength) only when the reply is delivered to the
      leader; an intercepted reply teaches the INTERCEPTOR the pledged deed and makes nobody a member.
  P3  more mouths, more leaks: the per-day hazard of an N-supporter plot rises with N; plot_leaks.daily_pass over a
      many-mouthed keep plot leaks to a listener who is NOT a member, and tells nobody by toast (no events).
  P4  a vassal supporter in a RIPE plot keeps his tribute (finance_engine._withheld_tids -> _tribute_cascade moves
      nothing, world coin is whole either way; a BREWING plot gives nothing away), and refuses the muster
      (war_engine._complete_muster) with the liege's regard falling MUSTER_PLOT_OPINION.
  P5  a pledged councillor votes 'against' (matters.council_stake_side) despite warm regard, only once the plot is
      ripe; an off-screen council turning (weekly_pass) moves an NPC title; a gaoled councillor breaks the majority;
      the PLAYER's ultimatum is answered by yield_crown and never leaves a landless Player (succession latched);
      a claimant dead by the time he answers leaves the lord his crown.
  P6  c8_daily: N single-day calls == ONE N-day call; a jump over a day_ord % 7 == 0 day still runs that week; a fresh
      cursor runs only its own day; a day already run does nothing; the PLAYER's own depose plot (start_plot) is
      marked c5+c2, never c4, and weekly_pass never strikes it.
  P7  no NULL string column on any PlotNode / Deed / EventNode the probe created (Kuzu Law 10).
Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe depose_probe
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import sys
import tempfile
import zlib
from collections import defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []
SKIPPED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" - {detail}"), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIP {name} - {why}", flush=True)


def _rows(conn, q, p=None):
    from db import probe_harness as ph
    return ph.rows(conn, q, p)


def _knows(conn, cid, did) -> bool:
    return bool(_rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def _home(conn, fort):
    """A Structure under the fort's roof (the household roster, and so the council table, is read from Structures)."""
    r = _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' RETURN b.id "
                    "ORDER BY b.id LIMIT 1", {"f": fort})
    if r:
        return str(r[0][0])
    # a keep nobody has visited has no interior stored: stage a hall under its roof (every STRING column written)
    bid = f"loc_probe_dp_hall_{abs(zlib.crc32(fort.encode('utf-8')))}"
    conn.execute("CREATE (b:LocationNode {id: $id, name: 'Probe Hall', type: 'Structure', x: 0.0, y: 0.0, elevation: 0.0, "
                 "local_x: 0.0, local_y: 0.0, width: 20.0, height: 20.0, z_level: 0, polygon: '', footprint: '', blob: '{}', "
                 "visual_buildings: '', visual_roads: ''})", {"id": bid})
    conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)", {"s": fort, "b": bid})
    return bid


def _mk(conn, pg, adult, ids, roles=None, where=None):
    """Mint placeholder adults {key: id}; `where` is a fort id they are placed in."""
    pg.insert_placeholder_chars(conn, [{"char_id": v, "name": f"probe {k}", "dob": adult, "gender": "Male",
                                        "roles": list((roles or {}).get(k) or ["Courtier"])} for k, v in ids.items()])
    if where:
        home = _home(conn, where)
        for v in ids.values():
            _place(conn, v, home)


def _opinion(conn, a, b, score):
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                 {"a": a, "b": b, "s": int(score)})


def _op_of(conn, a, b) -> int:
    r = _rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score", {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def _ripe(conn, pid):
    conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid})


def _world_coin(conn) -> int:
    return (int(_rows(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0] or 0)
            + int(_rows(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0][0] or 0))


def _string_cols(conn, table):
    out = []
    for r in _rows(conn, f"CALL TABLE_INFO('{table}') RETURN *"):
        # (property id, name, type, default, primary key)
        if "STRING" in str(r[2]).upper():
            out.append(str(r[1]))
    return out


def p3_leaks(X) -> None:
    """P3. More mouths, more leaks."""
    from db import deeds, placeholder_generator as pg, plot_depose as pd, plot_keep, plot_leaks, plots, post_engine as pe
    conn, R, Rt, fortR, t0, d_ord, adult = X["conn"], X["R"], X["Rt"], X["fortR"], X["t0"], X["d_ord"], X["adult"]
    haz = {n: 1.0 - ((1.0 - plot_leaks._leak_hazard("leader", set(), 8, 0, 1.0))
                     * (1.0 - plot_leaks._leak_hazard("supporter", set(), 8, 0, 1.0)) ** n) for n in (0, 1, 3, 6)}
    check("the daily chance of a leak rises with every supporter added (0 < 1 < 3 < 6 mouths)",
          haz[0] < haz[1] < haz[3] < haz[6], str(haz))
    ids = {f"m{i}": f"ch_dp_m{i}" for i in range(6)}
    ids["lead3"] = "ch_dp_lead3"
    ids["claim3"] = "ch_dp_claim3"
    _mk(conn, pg, adult, ids, where=fortR)
    pid = pd.begin_depose(conn, ids["lead3"], R, aim="rising", title_id=Rt, claimant_cid=ids["claim3"], now_min=t0 + 300, in_keep=True,
                          place_id=fortR)
    check("a keep depose plot is made, marked c2 (stepped by plot_leaks)", bool(pid)
          and plot_keep.is_c2_plot(plots.get_plot(conn, pid)))
    if not pid:
        return
    for i in range(6):
        plots.add_member(conn, pid, ids[f"m{i}"], "supporter", job="household", since_min=t0 + 310, record_deed=False)
    events: list = []
    before = deeds.has_word_cols(conn) and None
    res = plot_leaks.daily_pass(conn, d_ord + 60, events)
    check("the keep pass runs the plot over 60 days and a leak happens", res.get("checked", 0) >= 1 and res.get("leaks", 0) >= 1, str(res))
    members = {m["cid"] for m in plots.members_of(conn, pid)} | set(ids.values())
    knowers = {str(c) for c, _v, _p in deeds.knowers(conn, plot_keep.begun_deed_id(pid))}
    outsiders = sorted(knowers - members)
    check("the leak is a listener who is NOT in the plot, learned by 'told' from a member's mouth", bool(outsiders), str(sorted(knowers)))
    check("no toast, no omniscient notice: the pass put nothing in the event list, the lord is told nothing",
          events == [] and X["pid_pl"] not in knowers, f"{events} {X['pid_pl'] in knowers}")


def _find_liege_pair(conn, we, d_ord):
    """(K king title, kc holder, D duke title, dc holder, tv count title under K, vv its holder) - all NPC, distinct."""
    from db import probe_harness as ph
    ctx = we.WarContext(conn, d_ord)
    player = {str(x[0]) for x in ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")}
    for K, in [(x[0],) for x in ph.rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'King' RETURN t.id ORDER BY t.id")]:
        kc = ctx.ruler_of(K)
        if not kc or kc in player:
            continue
        dukes = [x for x in ph.rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $k}) WHERE a.tier = 'Duke' "
                                          "RETURN a.id ORDER BY a.id", {"k": K})]
        D = next((str(d[0]) for d in dukes if ctx.ruler_of(str(d[0])) and ctx.ruler_of(str(d[0])) not in player
                  and ctx.ruler_of(str(d[0])) != kc), None)
        if not D:
            continue
        dc = ctx.ruler_of(D)
        for m in sorted(ctx.members(K)):
            vv = ctx.ruler_of(m)
            if m != K and vv and vv not in player and vv != kc and ctx._title.get(m, ("", 0, 0))[2] > 0 \
                    and ctx._title[m][0] == "Count":
                return K, kc, D, dc, m, vv
    return None


def p4_vassal(X) -> None:
    """P4. A vassal in a ripe plot keeps his tribute and will not ride."""
    from db import finance_engine as fe, placeholder_generator as pg, plot_depose as pd, plots, war_engine as we
    conn, t0, d_ord, adult = X["conn"], X["t0"], X["d_ord"], X["adult"]
    pair = _find_liege_pair(conn, we, d_ord)
    if not pair:
        skip("P4 vassal tribute and muster", "no King with a Duke and a Count vassal held by three distinct NPCs in this world")
        return
    K, kc, D, dc, TV, vv = pair
    ids = {"lead4": "ch_dp_lead4", "claim4": "ch_dp_claim4"}
    _mk(conn, pg, adult, ids)
    pid = pd.begin_depose(conn, ids["lead4"], kc, aim="rising", title_id=K, claimant_cid=ids["claim4"], now_min=t0 + 500)
    check("a depose plot against a King is made (P4)", bool(pid))
    if not pid:
        return
    plots.add_member(conn, pid, dc, "supporter", job="vassal", since_min=t0 + 510, record_deed=False)
    plots.add_member(conn, pid, vv, "supporter", job="vassal", since_min=t0 + 510, record_deed=False)
    from collections import defaultdict as dd
    from db import finance_military as fm

    def cascade(gold_d=5000, income=1000):
        title_list = [{"id": D, "holder": dc, "is_player": False, "tier": "Duke", "gold": gold_d},
                      {"id": K, "holder": kc, "is_player": False, "tier": "King", "gold": 0}]
        by_id = {x["id"]: x for x in title_list}
        withheld = fe._withheld_tids(conn, title_list, {D: K})
        gd_, income_of, paid, up = dd(int), {dc: income, kc: 0}, {}, {}
        fe._tribute_cascade(title_list, by_id, {D: K}, {dc: by_id[D], kc: by_id[K]}, income_of, paid, gd_, up, withheld)
        return withheld, dict(gd_), dict(up)

    coin0 = _world_coin(conn)
    check("a BREWING plot gives nothing away: no tribute withheld, no muster refused (the secret keeps)",
          not pd.withholds_tribute(conn, D, K) and not pd.refuses_muster(conn, TV, kc))
    w0, gd0, up0 = cascade()
    check("brewing: the duke's tribute flows up (a real transfer, sum of the month's deltas zero)",
          w0 == set() and gd0.get(K, 0) > 0 and sum(gd0.values()) == 0 and D in up0, f"{w0} {gd0} {up0}")
    _ripe(conn, pid)
    check("RIPE: the vassal duke withholds his tribute", pd.withholds_tribute(conn, D, K))
    w1, gd1, up1 = cascade()
    check("ripe: the cascade moves NOTHING for him (_withheld_tids read the plot): no delta, no tribute sent",
          w1 == {D} and not any(gd1.values()) and D not in up1, f"{w1} {gd1} {up1}")
    check("... and total world coin is whole through both months (nothing minted, nothing lost)", _world_coin(conn) == coin0,
          f"{coin0} -> {_world_coin(conn)}")

    # the muster: two wars with the king at the head (control: the plot brewing; then ripe)
    def war(wid):
        conn.execute("CREATE (w:WarNode {id: $id, cb: 'cb_claim', attacker_title: $a, defender_title: $d, goal_title: $d, "
                     "claimant_cid: '', started_day: $sd, ended_day: 0, status: 'raging', outcome: '', score: 0, tier: 'B', "
                     "holy: false, detail: '{}', private: false})",
                     {"id": wid, "a": K, "d": X["FARt"], "sd": d_ord - 2})
        return next(w for w in we.active_wars(conn) if w["id"] == wid)

    def refused_of(wid):
        row = _rows(conn, "MATCH (h:HostNode {war_id: $w, side: 'attacker'}) RETURN h.detail", {"w": wid})
        return (json.loads(row[0][0] or "{}").get("refused") or []) if row else None

    _opinion(conn, kc, vv, 20)
    conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'brewing'", {"id": pid})
    we.refresh_caps(conn) if hasattr(we, "refresh_caps") else None
    wa = war("war_dp_ctl")
    we._complete_muster(conn, we.WarContext(conn, d_ord), wa, "attacker", d_ord)
    check("control (plot brewing): the liege's regard for the plotter is untouched by the muster", _op_of(conn, kc, vv) == 20,
          str(_op_of(conn, kc, vv)))
    _ripe(conn, pid)
    _opinion(conn, kc, vv, 20)
    wb = war("war_dp_ripe")
    we._complete_muster(conn, we.WarContext(conn, d_ord), wb, "attacker", d_ord)
    ref = refused_of("war_dp_ripe")
    check("ripe: the plotting vassal's county is in the muster's REFUSED list (war_engine._complete_muster via refuses_muster)",
          ref is not None and TV in ref, str(ref))
    n_ref = len([t for t in (ref or []) if _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
                                                  {"c": vv, "t": t})])
    check("... and the liege's regard of him fell by MUSTER_PLOT_OPINION (-15) for each of his counties that stayed home",
          we.MUSTER_PLOT_OPINION == -15 and n_ref >= 1 and _op_of(conn, kc, vv) == max(-100, 20 + n_ref * we.MUSTER_PLOT_OPINION),
          f"{_op_of(conn, kc, vv)} refused-of-his={n_ref}")
    conn.execute("MATCH (w:WarNode) WHERE w.id IN ['war_dp_ctl', 'war_dp_ripe'] SET w.status = 'ended', w.ended_day = $d", {"d": d_ord})
    plots.set_state(conn, pid, "abandoned", now_min=t0 + 600)
    check("the plot over, he rides again (refuses_muster / withholds_tribute false)", not pd.refuses_muster(conn, TV, kc)
          and not pd.withholds_tribute(conn, D, K))


def p5_council(X) -> None:
    """P5. The council turns; the player's ultimatum."""
    from db import deeds, matters, placeholder_generator as pg, plot_depose as pd, plots, titles
    conn, t0, d_ord, adult = X["conn"], X["t0"], X["d_ord"], X["adult"]
    R, Rt, fortR = X["R"], X["Rt"], X["fortR"]
    ids = {k: f"ch_dp_c5_{k}" for k in ("lead", "claim", "c1", "c2", "c3", "loyal")}
    _mk(conn, pg, adult, ids, where=fortR)
    for k in ("c1", "c2", "c3", "loyal"):
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": ids[k], "r": R})
        _opinion(conn, ids[k], R, 80)
    pid = pd.begin_depose(conn, ids["lead"], R, aim="council", title_id=Rt, claimant_cid=ids["claim"], now_min=t0 + 700)
    check("a council-aim depose plot is made (P5)", bool(pid))
    if not pid:
        return
    for k in ("c1", "c2"):
        plots.add_member(conn, pid, ids[k], "supporter", job="council", since_min=t0 + 710, record_deed=False)
    seated = [ids[k] for k in ("c1", "c2", "c3", "loyal")]
    spec = {"kind": "build_works", "args": {}}
    side = lambda who: matters.council_stake_side(conn, R, Rt, spec, who, seated)      # noqa: E731
    check("brewing: the pledged councillor still votes as himself (a secret keeps; warm regard, no 'against')",
          side(ids["c1"]) != "against", str(side(ids["c1"])))
    _ripe(conn, pid)
    check("ripe: the pledged councillor votes 'against' the lord DESPITE regard 80 (matters.council_stake_side)",
          side(ids["c1"]) == "against" and side(ids["c2"]) == "against", f"{side(ids['c1'])} {side(ids['c2'])}")
    check("... the councillor NOT in the plot, warm to the lord, is not swept in", side(ids["loyal"]) != "against", str(side(ids["loyal"])))
    plots.set_state(conn, pid, "abandoned", now_min=t0 + 720)
    check("the plot gone, the bloc votes as itself again", side(ids["c1"]) != "against")

    # ---- an off-screen council turning moves an NPC title (weekly_pass, the keyed roll forced to carry)
    FARR, FARt, fortFar = X["FARR"], X["FARt"], X["fortFar"]
    ids2 = {"lead": "ch_dp_c5b_lead", "claim": "ch_dp_c5b_claim"}
    plotters = [f"ch_dp_c5b_p{i}" for i in range(7)]
    loyal = [f"ch_dp_c5b_l{i}" for i in range(5)]
    _mk(conn, pg, adult, ids2, where=fortFar)
    # the table seats ten (SEAT_CAP) by precedence then age, older first: the plotters are the older men, so seven of them sit
    _mk(conn, pg, datetime.date(X["gd"].year - 45, 3, 3), {f"p{i}": c for i, c in enumerate(plotters)}, where=fortFar)
    _mk(conn, pg, adult, {f"l{i}": c for i, c in enumerate(loyal)}, where=fortFar)
    for c in plotters + loyal:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": c, "r": FARR})
    pid2 = pd.begin_depose(conn, ids2["lead"], FARR, aim="council", title_id=FARt, claimant_cid=ids2["claim"], now_min=t0 + 800)
    for c in plotters:
        plots.add_member(conn, pid2, c, "supporter", job="council", since_min=t0 + 810, record_deed=False)
    _ripe(conn, pid2)
    st2, gd2 = pd.recompute_strength(conn, pid2)
    # the sitting is read LIVE (council_session.attendees): gaol three of the seven plotters and they no longer sit
    for c in plotters[:3]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d", {"c": c, "d": d_ord + 400})
    res_g = pd.strike_depose(conn, pid2, (d_ord + 1) * 1440 + 720)
    sitting = pd._seated_cids(conn, plots.get_plot(conn, pid2))
    seated_n = len(sitting) if not set(plotters[:3]) & set(sitting) else 99
    check("three plotters gaoled the night before: they do not sit, and the rest of the bloc is no majority of the table - "
          "the turning waits, nothing moves",
          res_g.get("deferred") and res_g.get("reason") == "no_majority" and titles._holder(conn, FARt) == FARR and seated_n <= 10,
          f"{res_g} seated={seated_n}")
    for c in plotters[:3]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": c})
    real_h = pd.h01
    # Pin off-screen leak (8ef3e059) and sound-out rolls alongside the strike roll so
    # world-keyed leaks or Loyal/Honest world councillors never expose pid2 before strike.
    pd.h01 = lambda key: (
        0.0 if str(key).startswith("depose_strike")
        else 0.99 if str(key).startswith("depose_leak")
        else (0.0 if f"depose_pick|{pid2}|ch_dp_c5b_l" in str(key) else 0.99)
        if str(key).startswith("depose_pick")
        else 0.5 if str(key).startswith("depose_ask")
        else real_h(key)
    )
    try:
        day_w = ((d_ord + 1) // 7 + 1) * 7
        stats = pd.weekly_pass(conn, day_w)
    finally:
        pd.h01 = real_h
    p2 = plots.get_plot(conn, pid2)
    if stats.get("struck", 0) < 1:
        why = pd.strike_depose(conn, pid2, day_w * 1440 + 720)
        seated_dbg = pd._seated_cids(conn, plots.get_plot(conn, pid2))
        why = f"{why} seated={len(seated_dbg)} plotters_seated={len([c for c in plotters if c in seated_dbg])} " \
              f"loyal_seated={len([c for c in loyal if c in seated_dbg])} court={p2.get('court_id')} fortFar={fortFar}"
        check("the weekly court pass struck the ripe council plot (strength clears the guard, a majority sits)", False,
              f"{stats} state={p2['state']} strength/guard={st2}/{gd2} direct strike says {why}")
    else:
        check("the weekly court pass carried the council turning: the NPC lord's title moved to the claimant",
              titles._holder(conn, FARt) == ids2["claim"] and p2["state"] == "succeeded", f"{titles._holder(conn, FARt)} {p2['state']}")
        check("... the deposed lord holds none of it, and the plot's outcome is council_yield",
              all(t[0] != FARt for t in titles._held(conn, FARR)) and (p2["detail_obj"].get("outcome") == "council_yield"),
              str(p2["detail_obj"].get("outcome")))

    # ---- the PLAYER's ultimatum, in its own world copy
    # The player's own hall is read as it stands (council_session.attendees: who is in the hall). The probe seats its
    # bloc by council_of only, as it already does for strike_depose(seated_cids=...), so present those three as the
    # seated board for this section (plot_depose._ultimatum_stands re-checks the seated majority since the C8 review).
    from db import plot_depose as _pd
    _real = _pd._seated_cids
    _pd._seated_cids = lambda _c, _plot: [f"ch_dp_pu_{k}" for k in ("c1", "c2", "c3")]
    try:
        _player_ultimatum(X)
    finally:
        _pd._seated_cids = _real


def _player_ultimatum(X) -> None:
    from db import houses, placeholder_generator as pg, plot_depose as pd, plots, titles
    from db import probe_harness as ph
    d_ord, t0, adult = X["d_ord"], X["t0"], X["adult"]

    def stage(tag):
        c = X["open_copy"](tag)
        pid, fort = ph.world_ids(c)
        held = [r for r in titles._held(c, pid)]
        if not held:
            return None
        top = max(held, key=lambda r: ({"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}.get(r[1], 0), r[0]))
        prow = _rows(c, "MATCH (p:Character {id: $p}) RETURN p.name, coalesce(p.dynasty, ''), coalesce(p.is_noble, false)", {"p": pid})[0]
        ids = {k: f"ch_dp_pu_{k}" for k in ("lead", "claim", "c1", "c2", "c3")}
        _mk(c, pg, adult, ids, where=fort)
        # the claimant is of the lord's house (so Epic A's succession can seat him)
        c.execute("MATCH (c:Character {id: $c}) SET c.dynasty = $d, c.is_noble = true, c.name = $n",
                  {"c": ids["claim"], "d": prow[1], "n": prow[0]})
        for k in ("c1", "c2", "c3"):
            c.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": ids[k], "r": pid})
        plot_id = pd.begin_depose(c, ids["lead"], pid, aim="council", title_id=top[0], claimant_cid=ids["claim"], now_min=t0 + 900)
        for k in ("c1", "c2", "c3"):
            plots.add_member(c, plot_id, ids[k], "supporter", job="council", since_min=t0 + 910, record_deed=False)
        _ripe(c, plot_id)
        res = pd.strike_depose(c, plot_id, (d_ord + 1) * 1440 + 720, seated_cids=[ids[k] for k in ("c1", "c2", "c3")])
        return c, pid, ids, plot_id, top, res, houses

    st = stage("depose_probe_pu1")
    if not st:
        skip("P5 the player's ultimatum", "the player holds no title in this world")
        return
    c, pid, ids, plot_id, top, res, houses = st
    check("a council bloc against the PLAYER stamps an ultimatum and stops - the seat is never taken by rule",
          res.get("outcome") == "ultimatum" and res.get("ultimatum") and titles._holder(c, top[0]) == pid, str(res))
    standing = pd.ripe_council_turning_at(c, "", pid, d_ord + 1)
    check("the ultimatum stands for the docket (ripe_council_turning_at names the leader, claimant and bloc)",
          standing and standing["claimant_cid"] == ids["claim"] and set(standing["member_cids"]) >= {ids["c1"], ids["c2"]}, str(standing))
    bad = pd.answer_council_turning(c, pid, plot_id, "give_me_a_horse")
    check("an unknown answer is refused and nothing moves", not bad.get("ok") and titles._holder(c, top[0]) == pid, str(bad))
    out = pd.answer_council_turning(c, pid, plot_id, "yield_crown")
    check("yield_crown: the answer is taken", out.get("ok") and out.get("outcome") == "council_yield", str(out)[:300])
    players = [x[0] for x in _rows(c, "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id")]
    sj = _rows(c, "MATCH (g:GameState) RETURN coalesce(g.succession, '')")[0][0]
    latch = json.loads(sj) if sj else {}
    check("NEVER a landless Player: exactly one living Player remains and he is NOT the deposed lord (succession latched)",
          len(players) == 1 and players[0] != pid and latch.get("state") == "pending" and latch.get("old_pid") == pid, f"{players} {sj[:200]}")
    check("... the deposed lord holds no title, the claimant holds the seat", not titles._held(c, pid) and titles._holder(c, top[0]) == ids["claim"])
    again = pd.answer_council_turning(c, pid, plot_id, "yield_crown")
    check("answering the same ultimatum twice does nothing the second time", not again.get("ok"), str(again))

    # a claimant dead before he answers: the crown stays
    st2 = stage("depose_probe_pu2")
    c2, pid2, ids2, plot2, top2, res2, _h = st2
    c2.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ids2["claim"]})
    out2 = pd.answer_council_turning(c2, pid2, plot2, "yield_crown")
    check("the pretender died before the answer: yielding hands the crown to no one - the lord keeps his seat",
          not out2.get("ok") and titles._holder(c2, top2[0]) == pid2, str(out2))
    # defied: the bloc has broken openly with him and he is still the Player
    st3 = stage("depose_probe_pu3")
    c3, pid3, ids3, plot3, top3, res3, _h = st3
    out3 = pd.answer_council_turning(c3, pid3, plot3, "defy_council")
    pl3 = [x[0] for x in _rows(c3, "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id")]
    rf = _rows(c3, "MATCH (v:Character {id: $v})-[:INVOLVED_IN]->(d:Deed {kind: 'refused_fealty'}) RETURN d.id", {"v": ids3["c1"]})
    rv = _rows(c3, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN b.id", {"a": ids3["c1"], "b": pid3})
    check("defy_council: the lord keeps his crown and stays the Player; the bloc has broken openly (refused fealty, rivals)",
          out3.get("outcome") in ("council_defied",) and titles._holder(c3, top3[0]) == pid3 and pl3 == [pid3] and bool(rf) and bool(rv),
          f"{out3} {pl3} refused={rf} rival={rv}")


def _stage_c4(c, adult, t0, d_ord):
    """A ripe, strong off-screen depose plot (identical on every copy it is staged on)."""
    from db import placeholder_generator as pg, plot_depose as pd, plots, risings as r, war_engine as we
    holdings = r._holdings(c)
    rl = None
    for cid, h in sorted(holdings.items()):
        if h["player"] or not h["titles"]:
            continue
        top = r.top_of(h["titles"])
        if top[1] == "Count" and len(h["titles"]) == 1 and we._county_fort(c, top[0]):
            rl = (cid, top[0], we._county_fort(c, top[0]))
            break
    if not rl:
        return None
    ids = {"lead": "ch_dp_cu_lead", "claim": "ch_dp_cu_claim"}
    cs = [f"ch_dp_cu_c{i}" for i in range(9)]
    _mk(c, pg, adult, ids, where=rl[2])
    _mk(c, pg, adult, {f"c{i}": x for i, x in enumerate(cs)}, where=rl[2])
    for x in cs:
        c.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": x, "r": rl[0]})
    pid = pd.begin_depose(c, ids["lead"], rl[0], aim="council", title_id=rl[1], claimant_cid=ids["claim"], now_min=d_ord * 1440 - 40 * 1440)
    for x in cs:
        plots.add_member(c, pid, x, "supporter", job="council", since_min=d_ord * 1440 - 39 * 1440, record_deed=False)
    _ripe(c, pid)
    return rl, pid


def _signature(c):
    return (sorted((str(a), str(b)) for a, b in _rows(c, "MATCH (p:PlotNode) RETURN p.id, p.state")),
            sorted((str(a), str(b)) for a, b in _rows(c, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id, t.id")),
            sorted(str(x[0]) for x in _rows(c, "MATCH (d:Deed) WHERE d.kind IN ['plot_begun', 'conspired', 'pledged', 'refused_fealty', "
                                               "'sold_secret', 'opened_gate'] RETURN d.id")))


def p6_catchup(X) -> None:
    """P6. The one door: c8_daily replays missed days; the player's own plot is never struck by the weekly pass."""
    from db import plot_betray, plot_depose as pd, plot_schemes, plots, titles
    d_ord, t0, adult = X["d_ord"], X["t0"], X["adult"]
    N = 21
    days_a = X["open_copy"]("depose_probe_ca")
    days_b = X["open_copy"]("depose_probe_cb")
    sa, sb = _stage_c4(days_a, adult, t0, d_ord), _stage_c4(days_b, adult, t0, d_ord)
    if not sa or not sb:
        skip("P6 catch-up equivalence", "no NPC Count with a fort to stage the plot on")
        return
    base = d_ord + (7 - d_ord % 7) % 7 + 6        # base % 7 == 6: the very next day is a multiple of 7
    for c in (days_a, days_b):
        c.execute("MATCH (g:GameState) SET g.c8_plots_day = $d", {"d": base})
    before = _signature(days_a)
    calls_a, calls_b = [], []
    real_w, real_b = pd.weekly_pass, plot_betray.daily_pass

    def spy(log, w, b):
        def wp(conn_, day, ev=None):
            log.append(("dep", int(day)))
            return w(conn_, day, ev)

        def bp(conn_, day, ev=None):
            log.append(("bet", int(day)))
            return b(conn_, day, ev)
        pd.weekly_pass, plot_betray.daily_pass = wp, bp
    real_h = pd.h01
    pd.h01 = lambda key: 0.0 if str(key).startswith("depose_strike") else real_h(key)
    try:
        spy(calls_a, real_w, real_b)
        total_a = 0
        for d in range(base + 1, base + N + 1):
            total_a += pd.c8_daily(days_a, d).get("days", 0)
        spy(calls_b, real_w, real_b)
        res_b = pd.c8_daily(days_b, base + N)
    finally:
        pd.weekly_pass, plot_betray.daily_pass, pd.h01 = real_w, real_b, real_h
    check(f"{N} single-day c8_daily calls ran {N} days; ONE {N}-day call replayed {N} days", total_a == N and res_b.get("days") == N,
          f"{total_a} {res_b}")
    check("the replay visits every missed day once, both engines, in order (a jump loses no week)",
          [d for k, d in calls_b if k == "dep"] == list(range(base + 1, base + N + 1))
          and [d for k, d in calls_b if k == "bet"] == list(range(base + 1, base + N + 1)) and calls_a == calls_b, str(calls_b)[:200])
    sig_a, sig_b = _signature(days_a), _signature(days_b)
    check("catch-up equivalence: the world after 21 one-day calls equals the world after ONE 21-day call", sig_a == sig_b,
          "plots/holders/deeds differ")
    check("... and the passes did real work (a plot changed state, started or moved a title)", sig_a != before, "nothing changed")

    # a jump over a day_ord % 7 == 0 day still runs that week
    d0 = base + N
    d0 = d0 + (5 - d0 % 7) % 7                     # d0 % 7 == 5; d0 + 2 is a multiple of 7
    for c in (days_a,):
        c.execute("MATCH (g:GameState) SET g.c8_plots_day = $d", {"d": d0})
    calls = []
    spy(calls, real_w, real_b)
    try:
        r1 = pd.c8_daily(days_a, d0 + 3)
        r2 = pd.c8_daily(days_a, d0 + 3)
        days_run = [d for k, d in calls if k == "dep"]
        check("a jump from a day % 7 == 5 to 3 days on runs the day % 7 == 0 between them (that week is not skipped)",
              days_run == [d0 + 1, d0 + 2, d0 + 3] and any(d % 7 == 0 for d in days_run) and r1.get("days") == 3, str(calls))
        check("a day already run does nothing a second time (cursor-guarded)", r2.get("days") == 0 and len(calls) == 6, str((r2, calls)))
        days_a.execute("MATCH (g:GameState) SET g.c8_plots_day = 0")
        calls.clear()
        r3 = pd.c8_daily(days_a, d0 + 40)
        check("a fresh cursor (0) runs only its own day - a load, not a replay of history", r3.get("days") == 1
              and [d for k, d in calls if k == "dep"] == [d0 + 40], str((r3, calls)))
        days_a.execute("MATCH (g:GameState) SET g.c8_plots_day = $d", {"d": d0 + 40})
        calls.clear()
        r4 = pd.c8_daily(days_a, d0 + 40 + 400)
        check("a long sleep replays at most C8_CATCHUP_MAX_DAYS (120), not 400", r4.get("days") == pd.C8_CATCHUP_MAX_DAYS == len(
            [1 for k, _d in calls if k == "dep"]), str((r4, len(calls))))
    finally:
        pd.weekly_pass, plot_betray.daily_pass = real_w, real_b

    # ---- the player lays his own depose plot: marked his, never struck by the court pass
    conn, R, Rt, pid_pl = X["conn"], X["R"], X["Rt"], X["pid_pl"]
    for a, b in ((pid_pl, R), (R, pid_pl)):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                     {"a": a, "b": b})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $s, "
                 "expires_day: $e}]->(t)", {"c": pid_pl, "t": Rt, "s": d_ord, "e": d_ord + 900})
    aims = [a["aim"] for a in pd.eligible_depose_aims(conn, pid_pl, R, d_ord)]
    check("the lord's own claim opens a 'rising' (eligible_depose_aims for the Player)", "rising" in aims, str(aims))
    mine = plot_schemes.start_plot(conn, pid_pl, R, "depose", "rising", now_min=t0 + 1000)
    check("start_plot lays the lord's own depose plot (the same call /api/intrigue/start makes)", mine.get("ok"), str(mine))
    if not mine.get("ok"):
        return
    pl = plots.get_plot(conn, mine["plot_id"])
    det = pl["detail_obj"]
    check("it is marked c5 + c2 (his, stepped by the keep) and NEVER c4 (the weekly court pass does not own it)",
          det.get("c5_plot") and det.get("c2_plot") and not det.get("c4_plot"), str(det))
    cs = [f"ch_dp_pl_c{i}" for i in range(9)]
    from db import placeholder_generator as pg
    _mk(conn, pg, adult, {f"c{i}": x for i, x in enumerate(cs)}, where=X["fortR"])
    for x in cs:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": x, "r": R})
        plots.add_member(conn, mine["plot_id"], x, "supporter", job="council", since_min=t0 + 1010, record_deed=False)
    _ripe(conn, mine["plot_id"])
    st_, gd_ = pd.recompute_strength(conn, mine["plot_id"])
    pd.h01 = lambda key: 0.0 if str(key).startswith("depose_strike") else real_h(key)
    try:
        stats = [pd.weekly_pass(conn, ((d_ord + 1) // 7 + 1 + w) * 7) for w in range(12)]
    finally:
        pd.h01 = real_h
    after = plots.get_plot(conn, mine["plot_id"])
    check("twelve court passes with a strong ripe plot: the lord's own plot is NEVER struck for him", after["state"] == "ripe"
          and not after["detail_obj"].get("outcome") and titles._holder(conn, Rt) == R, f"{after['state']} {st_}/{gd_} {stats}")


def p8_truce_coup_and_restyle(X) -> None:
    """P8. Truce-blocked / solo rising cannot fire a 0-backer palace coup; >=2 sworn insiders can, and
    usurping a higher title restyles the usurper's Character.name prefix (Bug #38)."""
    from db import placeholder_generator as pg, plot_depose as pd, plots, titles, war_engine as we
    conn = X["open_copy"]("depose_probe_p8")
    we.ensure_schema(conn)
    d_ord, t0, adult = X["d_ord"], X["t0"], X["adult"]
    # Pick an NPC Duke with a fort (target) and the Player (or a Count) as usurper
    dukes = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.tier = 'Duke' "
                        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                        "RETURN c.id, t.id ORDER BY t.id")
    target, target_tid, target_fort = "", "", ""
    for dc, dt in dukes:
        f = we._county_fort(conn, dt) or ""
        if not f:
            ct = _rows(conn, "MATCH (c:TitleNode)-[:DE_FACTO_VASSAL_OF]->(d:TitleNode {id: $d}) "
                             "RETURN c.id ORDER BY c.id LIMIT 1", {"d": dt})
            f = we._county_fort(conn, ct[0][0]) if ct else ""
        if f:
            target, target_tid, target_fort = str(dc), str(dt), str(f)
            break
    if not target:
        skip("P8 truce coup and usurper restyle", "no NPC Duke with a fort in this world")
        return

    # 1) Solo unlanded 0-backer rising (no truce) -> blocked with reason 'no_insiders'
    ids = {"solo": "ch_dp_p8_solo", "in1": "ch_dp_p8_in1", "in2": "ch_dp_p8_in2"}
    _mk(conn, pg, adult, ids, where=target_fort)
    pid_solo = pd.begin_depose(conn, ids["solo"], target, aim="rising", title_id=target_tid,
                               claimant_cid=ids["solo"], now_min=t0 + 10)
    _ripe(conn, pid_solo)
    real_h = pd.h01
    pd.h01 = lambda key: 0.0
    try:
        res_solo = pd.strike_depose(conn, pid_solo, t0 + 20)
    finally:
        pd.h01 = real_h
    check("solo 0-backer rising cannot fire a bloodless palace coup (reason='no_insiders')",
          not res_solo.get("ok") and res_solo.get("deferred") and res_solo.get("reason") == "no_insiders"
          and plots.get_plot(conn, pid_solo)["state"] == "ripe" and titles._holder(conn, target_tid) == target,
          str(res_solo))
    plots.set_state(conn, pid_solo, "abandoned", now_min=t0 + 25)

    # 2) Active truce blocks landed usurper with 0 or 1 insider backers (reason='truce_holds')
    pid_pl = X["pid_pl"]
    pl_top = pd._top_title(conn, pid_pl)
    if not pl_top or pl_top[0] == target_tid or pd._TIER_RANK.get(pl_top[1], 0) >= pd._TIER_RANK["Duke"]:
        # Fallback: pick an NPC Count not holding target_tid
        pl_cid = X["R"]
        pl_top = pd._top_title(conn, pl_cid)
    else:
        pl_cid = pid_pl
    conn.execute("MATCH (c:Character {id: $c}) SET c.name = 'Countess Morwenna de Vance', c.gender = 'Female'",
                 {"c": pl_cid})
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: 'war_p8_truce'}]->(b)",
                 {"a": pl_top[0], "b": target_tid, "u": d_ord + 365})
    pid_tr = pd.begin_depose(conn, pl_cid, target, aim="rising", title_id=target_tid,
                             claimant_cid=pl_cid, now_min=t0 + 30)
    _ripe(conn, pid_tr)
    wars_before = len(we.active_wars(conn))
    pd.h01 = lambda key: 0.0
    try:
        res_t0 = pd.strike_depose(conn, pid_tr, t0 + 40)
    finally:
        pd.h01 = real_h
    check("active truce + 0 insiders blocks rising with reason='truce_holds' (no war, no solo coup)",
          not res_t0.get("ok") and res_t0.get("deferred") and res_t0.get("reason") == "truce_holds"
          and len(we.active_wars(conn)) == wars_before and titles._holder(conn, target_tid) == target,
          str(res_t0))

    # Add 1 insider councillor -> still blocked (< 2 insiders)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $t", {"c": ids["in1"], "t": target})
    plots.add_member(conn, pid_tr, ids["in1"], "supporter", job="council", since_min=t0 + 45, record_deed=False)
    pd.h01 = lambda key: 0.0
    try:
        res_t1 = pd.strike_depose(conn, pid_tr, t0 + 50)
    finally:
        pd.h01 = real_h
    check("active truce + 1 insider still blocks rising (needs >= 2 sworn insiders)",
          not res_t1.get("ok") and res_t1.get("deferred") and res_t1.get("reason") == "truce_holds"
          and titles._holder(conn, target_tid) == target,
          str(res_t1))

    # 3) Add 2nd sworn insider -> palace coup proceeds AND restyles 'Countess ...' -> 'Duchess ...' (Bug #38)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $t", {"c": ids["in2"], "t": target})
    plots.add_member(conn, pid_tr, ids["in2"], "supporter", job="council", since_min=t0 + 55, record_deed=False)
    pd.h01 = lambda key: 0.0
    try:
        res_t2 = pd.strike_depose(conn, pid_tr, t0 + 60)
    finally:
        pd.h01 = real_h
    new_name = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": pl_cid})[0][0]
    check("active truce + 2 sworn insiders allows palace coup to succeed",
          res_t2.get("ok") and res_t2.get("outcome") == "coup" and titles._holder(conn, target_tid) == pl_cid,
          str(res_t2))
    check("usurping a Duchy restyles 'Countess Morwenna de Vance' -> 'Duchess Morwenna de Vance' (Bug #38)",
          new_name == "Duchess Morwenna de Vance", f"got={new_name!r}")


def p7_null_audit(X) -> None:
    """P7. Kuzu Law 10: no NULL string column on a node the probe created."""
    conn = X["conn"]
    for table in ("PlotNode", "Deed", "EventNode"):
        cols = _string_cols(conn, table)
        fresh = [str(x[0]) for x in _rows(conn, f"MATCH (n:{table}) RETURN n.id") if str(x[0]) not in X["base_nodes"][table]]
        bad = []
        for col in cols:
            if col == "id":
                continue
            got = _rows(conn, f"MATCH (n:{table}) WHERE n.{col} IS NULL RETURN n.id")
            bad += [(col, str(g[0])) for g in got if str(g[0]) in set(fresh)]
        check(f"no NULL string column on any of the {len(fresh)} {table} nodes this probe created (Kuzu Law 10)",
              bool(cols) and not bad, str(bad[:6]) if cols else "no string columns read")


def run_probe() -> None:
    from db import death_engine as de, deeds, lieges, plot_depose as pd, plots, risings as r, secret_store, titles
    from db import placeholder_generator as pg, post_engine as pe, probe_harness as ph, purse
    from db import plot_schemes

    work = tempfile.mkdtemp(prefix="depose_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    dbs = []
    try:
        src = ph.resolve_src_db(_BACKEND)

        def open_copy(tag):
            db_, conn_ = ph.open_world(ph.fresh_world(work, src, tag))
            plots.ensure_schema(conn_)
            deeds.ensure_schema(conn_)
            pe.ensure_schema(conn_)
            dbs.append((db_, conn_))
            return conn_

        conn = open_copy("depose_probe_main")
        gd = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        d_ord = gd.toordinal()
        t0 = d_ord * 1440 + 600
        adult = datetime.date(gd.year - 30, 3, 3)
        base_nodes = {t: {str(x[0]) for x in _rows(conn, f"MATCH (n:{t}) RETURN n.id")} for t in ("PlotNode", "Deed", "EventNode")}
        pid_pl, _pl_fort = ph.world_ids(conn)

        # ---- a ruler (an NPC Count with a fort), a second one for the far court
        holdings = r._holdings(conn)
        from db import war_engine as we
        counts = []
        for cid, h in sorted(holdings.items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1 and we._county_fort(conn, top[0]):
                counts.append((cid, top[0]))
        check("two NPC Counts with forts exist (the ruler, a far court)", len(counts) >= 2)
        if len(counts) < 2:
            return
        (R, Rt), (FARR, FARt) = counts[0], counts[1]
        fortR, fortFar = we._county_fort(conn, Rt), we._county_fort(conn, FARt)
        realm = lieges.realm_top_title(conn, Rt)
        tier = "Count"

        # ================================================================ P1. the dormant claim, with a REAL secret child
        ids = {k: f"ch_dp_{k}" for k in ("pa", "pb", "kid", "king", "spare")}
        _mk(conn, pg, adult, ids, where=fortR)
        PA, PB, KID, KING, SPARE = (ids[k] for k in ("pa", "pb", "kid", "king", "spare"))
        conn.execute("MATCH (c:Character {id: $c}) SET c.birth_status = 'bastard'", {"c": KID})
        for par in (PA, PB):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": par, "b": KID})
        secret_store.add_and_write(conn, PA, "A child no one may know of.", kind="Secret Child", with_id=PB)
        real_isc = de.is_secret_lover_child
        staged_real = bool(real_isc(conn, KID))
        check("a REAL secret lover's child is staged (parents + 'Secret Child' secret + bastard)", staged_real)
        if not staged_real:
            de.is_secret_lover_child = lambda c_, x_: x_ == KID          # fall back: the dormant filter is still the subject
        try:
            for who, kind in ((KID, "de_jure"),):
                conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $s, "
                             "expires_day: $e}]->(t)", {"c": who, "t": Rt, "k": kind, "s": d_ord, "e": d_ord + 900})

            def contends(x):
                hold = r._holdings(conn)
                ok = x in r.eligible(conn, [x], Rt, tier, gd, d_ord, hold, realm_top=realm, ruler_titles={Rt})
                order = [c for c, _t, _k in r.contenders_of(conn, {Rt}, Rt, tier, gd, d_ord, hold, r._all_claims(conn), realm)]
                return ok, x in order

            check("dormant: the secret child is no contender (eligible nor contenders_of)", contends(KID) == (False, False), str(contends(KID)))
            pid1 = pd.begin_depose(conn, KING, R, aim="rising", title_id=Rt, claimant_cid=KID, now_min=t0)
            check("a kingmaker's depose plot is made, pressing the child's claim", bool(pid1)
                  and plots.get_plot(conn, pid1)["detail_obj"]["secret_child_claim"] is True)
            check("pressed by an adult hand: the child IS a contender (eligible and contenders_of)", contends(KID) == (True, True),
                  str(contends(KID)))
            st_a, _g = pd.recompute_strength(conn, pid1)
            check("the secret child's claim counts in the plot's strength (a graded claim bonus)", st_a >= pd.CLAIM_GRADE_BONUS["secret_child"],
                  f"{st_a}")
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": KING})
            check("the kingmaker dies: no adult hand, the claim goes dormant again (child no contender)",
                  not pd.claim_pressed_for(conn, KID, Rt) and contends(KID) == (False, False), str(contends(KID)))
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": KING})
            check("he lives again: the claim is pressed again", pd.claim_pressed_for(conn, KID, Rt))
            plots.set_state(conn, pid1, "abandoned", now_min=t0 + 10)
            check("the plot abandoned: the claim lapses", not pd.claim_pressed_for(conn, KID, Rt) and contends(KID) == (False, False))
        finally:
            de.is_secret_lover_child = real_isc

        # ================================================================ P2. supporters and the speed of word
        L2 = "ch_dp_lead2"
        V1, V2, SN = "ch_dp_v1", "ch_dp_v2", "ch_dp_snoop"
        _mk(conn, pg, adult, {"lead2": L2}, where=fortR)
        _mk(conn, pg, adult, {"v1": V1, "v2": V2}, where=fortFar)
        _mk(conn, pg, adult, {"snoop": SN}, where=fortFar)
        pid2 = pd.begin_depose(conn, L2, R, aim="rising", title_id=Rt, claimant_cid=L2, now_min=t0 + 100)
        check("a pretender leads a depose plot (the P2 plot)", bool(pid2))
        # a LOCAL councillor backs at once (a hall answer): immediate IN_PLOT, pledged deed
        LOC = "ch_dp_local"
        _mk(conn, pg, adult, {"local": LOC}, where=fortR)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": LOC, "r": R})
        s0, _g0 = pd.recompute_strength(conn, pid2)
        check("a local councillor joins at once, face to face (a pledge in the hall)", plots.add_member(
            conn, pid2, LOC, "supporter", job="council", since_min=t0 + 110, record_deed=False)
            and LOC in [m["cid"] for m in plots.members_of(conn, pid2)])
        s1, _g1 = pd.recompute_strength(conn, pid2)
        check("... and the strength rises by his weight", s1 > s0, f"{s0}->{s1}")

        real_dec = plot_schemes.decide_invite_offscreen
        plot_schemes.decide_invite_offscreen = lambda *a, **k: "accept"        # the soul's own answer; the road is the subject
        try:
            sent = plot_schemes.send_letter_invite(conn, L2, V1, pid2, "supporter", now_min=t0 + 200)
            check("an invitation LETTER to the far vassal is sealed", sent.get("ok") and sent.get("letter_id"), str(sent))
            inv_lid = sent.get("letter_id")
            inv_lt = pe.load_letter(conn, inv_lid)
            check("the invitation is plot mail, queued, carrying the plot's begun deed", pe.is_plot_mail(inv_lt)
                  and plots.members_of(conn, pid2) and V1 not in [m["cid"] for m in plots.members_of(conn, pid2)]
                  and plot_schemes.begun_deed_id(pid2) in (inv_lt.get("deed_ids") or []), str(inv_lt)[:200])
            check("the far vassal knows nothing of the plot while the invitation rides", not _knows(conn, V1, plot_schemes.begun_deed_id(pid2)))
            pe._made_known_to(conn, inv_lt, V1, t0 + 400)                      # the rider arrives; the seal is broken
            inv = (plots.get_plot(conn, pid2)["detail_obj"].get("invites") or {}).get(V1) or {}
            check("the invitation is answered by a LETTER back: the reply rides (state reply_riding)", inv.get("state") == "reply_riding"
                  and inv.get("reply_letter_id"), str(inv))
            check("... and he is NOT in the plot while his reply is on the road (speed of word)",
                  V1 not in [m["cid"] for m in plots.members_of(conn, pid2)])
            s_mid, _g = pd.recompute_strength(conn, pid2)
            reply_lt = pe.load_letter(conn, inv["reply_letter_id"])
            pledged = str(inv.get("reply_deed_id") or "")
            check("the reply carries his pledged deed; only he knows it, the leader does not yet",
                  pledged and pledged in (reply_lt.get("deed_ids") or []) and _knows(conn, V1, pledged) and not _knows(conn, L2, pledged),
                  f"{pledged} {reply_lt.get('deed_ids')}")
            pe._made_known_to(conn, reply_lt, L2, t0 + 900)                    # the rider reaches the pretender
            check("the reply delivered to the leader: the vassal is IN_PLOT now", V1 in [m["cid"] for m in plots.members_of(conn, pid2)])
            s_end, _g = pd.recompute_strength(conn, pid2)
            check("... and the plot's strength rose only now, with his joining", s_end > s_mid and s_mid == s1,
                  f"{s1} -> {s_mid} -> {s_end}")
            check("the leader read the pledged deed with it (no 'informer' brand: learned by letter)", _knows(conn, L2, pledged))

            # a second vassal's reply is INTERCEPTED on the road
            sent2 = plot_schemes.send_letter_invite(conn, L2, V2, pid2, "supporter", now_min=t0 + 1000)
            pe._made_known_to(conn, pe.load_letter(conn, sent2["letter_id"]), V2, t0 + 1100)
            inv2 = (plots.get_plot(conn, pid2)["detail_obj"].get("invites") or {}).get(V2) or {}
            rep2 = pe.load_letter(conn, inv2.get("reply_letter_id") or "")
            pledged2 = str(inv2.get("reply_deed_id") or "")
            check("the second reply is sealed and riding", bool(rep2) and bool(pledged2), str(inv2))
            if rep2 and pledged2:
                pe.set_state(conn, rep2, "purloined", purloined_by=SN)
                pe._made_known_to(conn, pe.load_letter(conn, rep2["id"]), SN, t0 + 1200)
                check("the interceptor learns the PLEDGED deed (the vassal's treason is in his hands)", _knows(conn, SN, pledged2))
                check("... the pretender never gets it and the vassal is NOT in the plot",
                      not _knows(conn, L2, pledged2) and V2 not in [m["cid"] for m in plots.members_of(conn, pid2)])
        finally:
            plot_schemes.decide_invite_offscreen = real_dec

        # ================================================================ P3. more mouths, more leaks
        X = dict(conn=conn, open_copy=open_copy, d_ord=d_ord, gd=gd, t0=t0, adult=adult, R=R, Rt=Rt, fortR=fortR,
                 FARR=FARR, FARt=FARt, fortFar=fortFar, pid_pl=pid_pl, base_nodes=base_nodes)
        p3_leaks(X)
        p4_vassal(X)
        p5_council(X)
        p6_catchup(X)
        p8_truce_coup_and_restyle(X)
        p7_null_audit(X)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("depose_probe ran without crashing", False, str(exc))
    finally:
        for db_, conn_ in dbs:
            ph.close_world(db_, conn_)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    try:
        run_probe()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("probe crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
