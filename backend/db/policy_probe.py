"""
policy_probe.py — Finances II, P3a: policy envelopes, unrest with teeth,
tallage, the treasury band, the officers' standing asks (finance_policy.py).

Run via run_probes.py --probe policy_probe (a pristine world copy; the live
world is never touched).

Sections:
  A. pure — unrest_mult thresholds, the combined drain floor, the flight
     hold, treasury_band boundaries, one fixed line per band
  B. set_policy — a diligent steward grumbles at a lean table, policy_next is
     set and policy unchanged until promote; a harsh tax is refused until the
     council; a pious steward minds "no alms"; bad values and foreign seals
  C. month_step — table multipliers, the alms charge and its step, the
     unrest / renown / opinion / piety flags, apply_flags, replay identity
  D. tallage — once, a month's coin render into the county title, unrest +15,
     the county line set; the cooldown and the unrest gate refuse; week_step
     puts the line back after a season
  E. unrest teeth — the 70 and 85 flags, the quarter's flight hold, and
     consume_flags minting exactly one deed and one case per county per month
     (replay-safe)
  F. officer_goals and view
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_policy as fp  # noqa: E402
from db import opening_hook, purse  # noqa: E402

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


# ---------------------------------------------------------------------------
# A. pure
# ---------------------------------------------------------------------------

def section_a():
    print("\nA. pure — unrest teeth, the floor, the band")
    for u, want in ((0, 1.0), (49, 1.0), (50, 0.9), (69, 0.9), (70, 0.75),
                    (84, 0.75), (85, 0.5), (100, 0.5)):
        check(f"unrest_mult({u}) == {want}", fp.unrest_mult(u) == want,
              str(fp.unrest_mult(u)))
    check("the combined drain is the product above the floor",
          abs(fp.combined_drain(0.75, 0.9) - 0.675) < 1e-9)
    check("the combined drain never takes more than half",
          fp.combined_drain(0.5, 0.5) == 0.5 and fp.combined_drain(0.5, 0.8) == 0.5)
    state = {"flight_until": {"c1": 200}}
    check("a riot's flight holds x0.5 after the number has fallen",
          fp.county_unrest_mult(state, "c1", 10, 199) == 0.5)
    check("...and lets go on the quarter's last day",
          fp.county_unrest_mult(state, "c1", 10, 200) == 1.0)
    check("a county never in flight is just unrest_mult",
          fp.county_unrest_mult(state, "c2", 72, 100) == 0.75)

    for gold, want in ((0, "empty"), (49, "empty"), (50, "lean"), (199, "lean"),
                       (200, "sound"), (599, "sound"), (600, "rich"),
                       (10 ** 6, "rich")):
        got = fp.treasury_band(gold, 100)
        check(f"treasury_band({gold}, 100) == {want}", got == want, got)
    check("no bills and some coin is rich; no bills and none is empty",
          fp.treasury_band(5, 0) == "rich" and fp.treasury_band(0, 0) == "empty")
    lines = [fp.band_facts(b) for b in ("empty", "lean", "sound", "rich")]
    check("one fixed, distinct line per band",
          all(lines) and len(set(lines)) == 4)
    check("an unknown band has no line", fp.band_facts("bogus") == "")


# ---------------------------------------------------------------------------
# B. set_policy
# ---------------------------------------------------------------------------

def _player_title(conn):
    return _one(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                      "WHERE 'Player' IN p.roles RETURN p.id, t.id, t.tier "
                      "ORDER BY t.id LIMIT 1")


def _set_steward(conn, tid, stw, traits=()):
    state = fe._load_state(conn)
    state.setdefault("steward", {})[tid] = {"cid": "probe_stw", "stw": stw,
                                            "traits": list(traits)}
    fe._save_state(conn, state)


def section_b(conn, pid, tid):
    print("\nB. set_policy — the lord's hand, the steward's stance")
    _set_steward(conn, tid, 14, ["Diligent"])
    r = fp.set_policy(conn, pid, tid, table="lean")
    check("a lean table with a diligent steward grumbles",
          r.get("ok") and r.get("objection") == "grumbles"
          and r.get("objector") == "steward", str(r))
    state = fe._load_state(conn)
    check("policy_next is set",
          (state.get("policy_next") or {}).get(tid, {}).get("table") == "lean")
    check("policy is unchanged until promote",
          fp.policy_of(state, tid)["table"] == "customary")
    r2 = fp.set_policy(conn, pid, tid, repairs="deferred")
    nxt = r2.get("policy_next") or {}
    check("a second change keeps the first pending",
          nxt.get("table") == "lean" and nxt.get("repairs") == "deferred",
          str(nxt))
    state = fe._load_state(conn)
    check("promote moves policy_next into force",
          fp.promote(state, tid) is True
          and fp.policy_of(state, tid)["table"] == "lean"
          and fp.policy_of(state, tid)["repairs"] == "deferred"
          and tid not in (state.get("policy_next") or {}))
    check("promote with nothing pending is a no-op", fp.promote(state, tid) is False)
    fe._save_state(conn, state)

    _set_steward(conn, tid, 8, [])
    r = fp.set_policy(conn, pid, tid, table="lean")
    check("a slack steward lets a lean table pass",
          r.get("ok") and r.get("objection") == "none", str(r))
    r = fp.set_policy(conn, pid, tid, alms="none")
    check("no alms with an unpious steward passes", r.get("objection") == "none")
    _set_steward(conn, tid, 8, ["Pious"])
    r = fp.set_policy(conn, pid, tid, alms="none")
    check("no alms while the steward is pious grumbles",
          r.get("objection") == "grumbles", str(r))

    r = fp.set_policy(conn, pid, tid, tax="harsh")
    state = fe._load_state(conn)
    check("a harsh tax is refused until the council",
          r.get("objection") == "refuses_until_council" and not r.get("ok")
          and (state.get("tax_next") or {}).get(tid) != "harsh", str(r))
    r = fp.set_policy(conn, pid, tid, tax="light")
    state = fe._load_state(conn)
    check("a light tax goes through the steward's own door",
          r.get("ok") and (state.get("tax_next") or {}).get(tid) == "light",
          str(r))
    r = fp.set_policy(conn, pid, tid, tax="harsh", table="lordly")
    state = fe._load_state(conn)
    check("a refused tax does not stop the rest of the request",
          r.get("objection") == "refuses_until_council"
          and (state.get("policy_next") or {}).get(tid, {}).get("table") == "lordly")

    r = fp.set_policy(conn, pid, tid, wage_cap=120)
    check("a wage cap draws the marshal's grumble",
          r.get("ok") and r.get("objection") == "grumbles"
          and r.get("objector") == "marshal", str(r))
    for bad in ({"table": "ruinous"}, {"wage_cap": -5}, {"wage_cap": True},
                {"wage_cap": "100"}, {"nonsense": 1}, {"tax": "ruinous"}):
        check(f"bad value refused: {bad}", not fp.set_policy(conn, pid, tid, **bad).get("ok"))
    check("a seal that is not yours is refused",
          not fp.set_policy(conn, "nobody", tid, table="lean").get("ok"))


# ---------------------------------------------------------------------------
# C. month_step
# ---------------------------------------------------------------------------

def _ctx(day=1000, **over):
    ctx = {"day_ord": day, "year": 1066, "month": 3, "week": 1,
           "is_player": True, "county_ids": ["cx"], "county_titles": {"cx": "tx"},
           "county_blobs": {"cx": {"name": "Probeshire", "banditry": 10}},
           "coin_render": {"cx": 1000}, "treasury_start": 5000,
           "expenses_est": 800, "steward": {"cid": "s1", "stw": 10},
           "marshal": {"cid": "m1"}, "h01": lambda k: 0.5}
    ctx.update(over)
    return ctx


def section_c():
    print("\nC. month_step — multipliers, alms, flags")
    title = {"id": "tx", "tier": "Count", "gold": 5000, "holder_cid": "lord1"}
    ctx = _ctx()

    for table, board, light, nudge, ren in (("lean", 0.7, 0.6, -1, -1),
                                            ("customary", 1.0, 1.0, 0, 0),
                                            ("lordly", 1.5, 1.5, 1, 1)):
        st = {"policy": {"tx": {"table": table, "alms": "none"}}}
        out = fp.month_step(None, st, title, ctx)
        f = out["flags"]
        check(f"table {table}: board x{board}, lighting x{light}",
              f["board_mult"] == board and f["lighting_mult"] == light, str(f))
        check(f"table {table}: renown {ren:+d}, opinion nudge {nudge:+d}",
              f.get("renown_delta", 0) == ren
              and (f.get("opinion_nudges") or []) ==
              ([("s1", nudge), ("m1", nudge)] if nudge else []), str(f))
        check(f"table {table}: no alms, no charge",
              out["lines"] == [] and out["gold_delta"] == 0)

    for alms, charge, ud, piety in (("customary", 10, -1, 1), ("open", 30, -2, 2)):
        st = {"policy": {"tx": {"alms": alms}}}
        out = fp.month_step(None, st, title, ctx)
        check(f"alms {alms}: charge {charge}d at step 'alms'",
              out["gold_delta"] == -charge and len(out["lines"]) == 1
              and out["lines"][0]["step"] == "alms"
              and out["lines"][0]["amount"] == -charge, str(out["lines"]))
        check(f"alms {alms}: unrest {ud:+d} and piety {piety:+d}",
              out["flags"].get("unrest_delta") == {"cx": ud}
              and out["flags"].get("piety") == [("lord1", piety)], str(out["flags"]))
    st = {"policy": {"tx": {"alms": "open"}}}
    two = _ctx(county_ids=["cx", "cy"], coin_render={"cx": 1000, "cy": 500},
               county_titles={"cx": "tx", "cy": "ty"})
    out = fp.month_step(None, st, title, two)
    check("the alms are a share of the whole coin render, eased in every county",
          out["gold_delta"] == -45
          and out["flags"]["unrest_delta"] == {"cx": -2, "cy": -2},
          f"{out['gold_delta']} {out['flags'].get('unrest_delta')}")

    st = {"policy": {"tx": {"table": "lordly", "alms": "open"}},
          "unrest": {"tx": 10}, "renown": {"tx": 4}}
    out = fp.month_step(None, st, title, ctx)
    fp.apply_flags(st, title, ctx, out["flags"])
    check("apply_flags: renown is a plain int and unrest eases (clamped at 0)",
          st["renown"]["tx"] == 5 and st["unrest"]["tx"] == 8
          and isinstance(st["renown"]["tx"], int), str(st))
    st2 = {"unrest": {"tx": 1}}
    fp.apply_flags(st2, title, ctx, {"unrest_delta": {"cx": -2}})
    check("unrest never goes below zero", st2["unrest"]["tx"] == 0)
    st3 = {"unrest": {"tx": 99}}
    fp.apply_flags(st3, title, ctx, {"unrest_delta": {"cx": 5}})
    check("unrest never goes above a hundred", st3["unrest"]["tx"] == 100)

    a = {"policy": {"tx": {"table": "lordly", "alms": "open"}}, "unrest": {"tx": 90}}
    b = json.loads(json.dumps(a))
    o1 = fp.month_step(None, a, title, ctx)
    o2 = fp.month_step(None, b, title, ctx)
    o3 = fp.month_step(None, a, title, ctx)
    check("month_step is deterministic across states", o1 == o2)
    check("a replayed month_step lands the same output and the same state",
          o1 == o3 and a == b)
    check("month_step writes no statements", o1["stmts"] == [])


# ---------------------------------------------------------------------------
# D. tallage
# ---------------------------------------------------------------------------

def _set_date(conn, day_ord):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(int(day_ord))})


def _title_gold(conn, tid):
    return int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                    {"t": tid})[0])


def _blob(conn, county):
    return json.loads(_one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob",
                           {"c": county})[0] or "{}")


def section_d(conn, pid, tid):
    print("\nD. tallage — once, then refused")
    realm = fp._realm_counties(conn, tid)
    check("the player's realm has a county to levy", bool(realm), str(realm))
    if not realm:
        return None
    county = sorted(realm)[0]
    ctitle = realm[county]
    day0 = purse._today_ord(conn)
    state = fe._load_state(conn)
    state.setdefault("unrest", {})[ctitle] = 10
    (state.get("tallaged") or {}).pop(county, None)
    fe._save_state(conn, state)

    before_line = opening_hook.live_issue(conn, _blob(conn, county))
    # The world's county may carry a feud hook with an expiry (issue_until): a season later
    # the hook can have lapsed on its own, so "the old line" is judged on the stored keys
    # and on what the ORIGINAL blob reads as on the later date - not on today's reading of it.
    blob_before = dict(_blob(conn, county))
    expect = fp._coin_month(conn, state, county, ctitle, day0)
    gold0 = _title_gold(conn, ctitle)
    r = fp.tallage(conn, pid, tid, county)
    check("tallage takes a month's coin render", r.get("ok")
          and r["taken_d"] == expect > 0, f"{r} expect {expect}")
    check("...into the county title", _title_gold(conn, ctitle) == gold0 + expect)
    state = fe._load_state(conn)
    check("...and costs 15 unrest", state["unrest"][ctitle] == 25,
          str(state["unrest"].get(ctitle)))
    check("...and stamps the cooldown", state["tallaged"][county] == day0)
    led = _one(conn, "MATCH (l:LedgerNode {title_id: $t, kind: 'purse'}) "
                     "WHERE l.net = $n RETURN l.lines ORDER BY l.id LIMIT 1",
               {"t": ctitle, "n": expect})
    check("...with a ledger line 'tallage'", led and "tallage" in led[0], str(led))
    check("the county line becomes the tallage",
          opening_hook.live_issue(conn, _blob(conn, county)) == fp.TALLAGE_LINE)

    r = fp.tallage(conn, pid, tid, county)
    check("a second tallage is refused (cooldown)", not r.get("ok")
          and "lately" in r["reason"] and r["taken_d"] == 0, str(r))

    # The cooldown is 180 days to the day, and nothing double-books.
    _set_date(conn, day0 + fp.TALLAGE_COOLDOWN_D - 1)
    state = fe._load_state(conn)
    state["unrest"][ctitle] = 10
    fe._save_state(conn, state)
    check("day 179 is still too soon",
          "lately" in fp.tallage(conn, pid, tid, county)["reason"])
    _set_date(conn, day0 + fp.TALLAGE_COOLDOWN_D)
    state = fe._load_state(conn)
    state["unrest"][ctitle] = fp.TALLAGE_UNREST_MAX
    fe._save_state(conn, state)
    r = fp.tallage(conn, pid, tid, county)
    check("unrest 40 refuses even after the cooldown", not r.get("ok")
          and "restless" in r["reason"], str(r))
    state["unrest"][ctitle] = fp.TALLAGE_UNREST_MAX - 1
    fe._save_state(conn, state)
    r = fp.tallage(conn, pid, tid, county)
    check("day 180 at unrest 39 is allowed again", r.get("ok"), str(r))
    check("a county outside the realm is refused",
          not fp.tallage(conn, pid, tid, "no_such_county").get("ok"))
    check("a seal that is not yours is refused",
          not fp.tallage(conn, "nobody", tid, county).get("ok"))

    # week_step lifts the grievance after a season, and only then.
    day1 = day0 + fp.TALLAGE_COOLDOWN_D
    blob = _blob(conn, county)
    check("the stash records the line it replaced",
          blob.get("tallage_prev", {}).get("until") == day1 + fp.TALLAGE_ISSUE_D)
    ctx = {"day_ord": day1 + 7, "county_ids": [county],
           "county_blobs": {county: dict(blob)}}
    fp.week_step(conn, fe._load_state(conn), {"id": tid}, ctx)
    check("a week on, the tallage line stands",
          opening_hook.live_issue(conn, _blob(conn, county)) == fp.TALLAGE_LINE)
    ctx["day_ord"] = day1 + fp.TALLAGE_ISSUE_D
    fp.week_step(conn, fe._load_state(conn), {"id": tid}, ctx)
    after = _blob(conn, county)
    check("a season on, the old line is put back",
          all(after.get(k) == blob_before.get(k) for k in ("issue", "issue_plain"))
          and opening_hook.live_issue(conn, after) == opening_hook.live_issue(conn, blob_before)
          and "tallage_prev" not in after,
          f"{opening_hook.live_issue(conn, after)!r} vs "
          f"{opening_hook.live_issue(conn, blob_before)!r} (was {before_line!r} on day 0)")
    fp.week_step(conn, fe._load_state(conn), {"id": tid}, ctx)
    check("week_step replays as a no-op", _blob(conn, county) == after)
    return county, ctitle


# ---------------------------------------------------------------------------
# E. unrest teeth
# ---------------------------------------------------------------------------

def section_e(conn, pid, tid, county, ctitle):
    print("\nE. unrest teeth — flags, flight, one case per county per month")
    title = {"id": ctitle, "tier": "Count", "gold": 0, "holder_cid": pid}
    ctx = _ctx(day=purse._today_ord(conn), county_ids=[county],
               county_titles={county: ctitle},
               county_blobs={county: {"name": "Probeshire"}})

    st = {"unrest": {ctitle: 69}}
    out = fp.month_step(None, st, title, ctx)
    check("unrest 69: no crime flag, no queue",
          "unrest_crime" not in out["flags"] and not st.get("unrest_crime_q"))
    st = {"unrest": {ctitle: 70}}
    out = fp.month_step(None, st, title, ctx)
    check("unrest 70: the unrest_crime flag names the county",
          out["flags"].get("unrest_crime") == [county]
          and "riot" not in out["flags"] and not st.get("flight_until"),
          str(out["flags"]))
    st = {"unrest": {ctitle: 85}}
    out = fp.month_step(None, st, title, ctx)
    check("unrest 85: a riot, and the quarter's flight hold is armed",
          out["flags"].get("riot") == [county]
          and st["flight_until"][county] == ctx["day_ord"] + fp.FLIGHT_DAYS
          and out["tidings"], str(out))
    st["unrest"][ctitle] = 20
    check("...and it holds after the number falls",
          fp.county_unrest_mult(st, county, 20, ctx["day_ord"] + 89) == 0.5
          and fp.county_unrest_mult(st, county, 20, ctx["day_ord"] + 90) == 1.0)

    # consume_flags: a keyed commoner of the county, one deed, one case.
    thieves = fp._county_commoners(conn, county, ctx["day_ord"])
    if not thieves:
        probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_pol_thief', name: "
                     "'Probe Thief', gold: 0, is_noble: false, home_id: $h})",
                     {"h": county})
        thieves = fp._county_commoners(conn, county, ctx["day_ord"])
    check("the county has a commoner to take the blame", bool(thieves))

    def counts(mkey):
        d = _one(conn, "MATCH (d:Deed {id: $i}) RETURN count(d)",
                 {"i": f"deed_theft_unrest_{county}_{mkey}"})[0]
        k = _one(conn, "MATCH (k:CaseNode {id: $i}) RETURN count(k)",
                 {"i": f"case_unrest_{county}_{mkey}"})[0]
        return int(d), int(k)

    state = {"unrest": {ctitle: 72}}
    fp.month_step(None, state, title, ctx)
    check("the thieving county is queued for the daily pass",
          state["unrest_crime_q"] == {county: "1066-03"}, str(state))
    res = fp.consume_flags(conn, state, ctx["day_ord"])
    check("consume_flags mints one deed and one case",
          len(res) == 1 and counts("1066-03") == (1, 1), f"{res} {counts('1066-03')}")
    case = _one(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.crime, k.state, "
                      "k.court, k.accused_id, k.deed_id",
                {"i": f"case_unrest_{county}_1066-03"})
    check("it is a theft against a commoner, on the lord's docket",
          case and case[0] == "theft" and case[1] == "accused"
          and case[2] == "hall" and case[3] in thieves
          and case[4] == f"deed_theft_unrest_{county}_1066-03", str(case))
    check("the queue is drained", not state["unrest_crime_q"])

    # Replay: the same month queued again (a crash-replayed month) and drained
    # again, and the daily pass called twice, change nothing.
    fp.month_step(None, state, title, ctx)
    res2 = fp.consume_flags(conn, state, ctx["day_ord"])
    res3 = fp.consume_flags(conn, state, ctx["day_ord"])
    check("a replayed month mints nothing more",
          res2 == [] and res3 == [] and counts("1066-03") == (1, 1),
          f"{res2} {res3} {counts('1066-03')}")
    # A fresh state that lost its cursor still cannot double the case: the
    # ids are keyed on (county, month) and both doors check before creating.
    lost = {"unrest_crime_q": {county: "1066-03"}}
    fp.consume_flags(conn, lost, ctx["day_ord"])
    check("even a lost cursor cannot double the deed or the case",
          counts("1066-03") == (1, 1), str(counts("1066-03")))
    # The next month is a new offence.
    nxt = _ctx(day=ctx["day_ord"] + 31, month=4, county_ids=[county],
               county_titles={county: ctitle})
    fp.month_step(None, state, title, nxt)
    res4 = fp.consume_flags(conn, state, ctx["day_ord"] + 31)
    check("the next month's theft is a new case",
          len(res4) == 1 and counts("1066-04") == (1, 1), str(res4))


# ---------------------------------------------------------------------------
# F. officer goals and the view
# ---------------------------------------------------------------------------

def section_f(conn, tid):
    print("\nF. officer goals and the Economy page")
    title = {"id": "tx", "tier": "Count", "gold": 0, "holder_cid": "lord1"}
    quiet = _ctx()
    check("a quiet realm asks for nothing",
          fp.officer_goals({}, title, quiet, None) == [])
    wg = {"kind": "start_work", "args": {"key": "mill", "county_id": "cx"},
          "why": "payback"}
    g = fp.officer_goals({}, title, quiet, wg)
    check("the steward carries the works pick",
          g == [{"officer": "steward", "kind": "start_work",
                 "args": {"key": "mill", "county_id": "cx"}, "why": "payback"}],
          str(g))
    st = {"unrest": {"tx": 55}}
    g = fp.officer_goals(st, title, quiet, None)
    check("high unrest makes the steward ask for open alms",
          g == [{"officer": "steward", "kind": "set_policy",
                 "args": {"alms": "open"}, "why": "unrest"}], str(g))
    st = {"unrest": {"tx": 55}, "policy": {"tx": {"alms": "open"}}}
    check("...unless the alms are already open",
          fp.officer_goals(st, title, quiet, None) == [])

    bandit = _ctx(county_blobs={"cx": {"banditry": 45}})
    st = {"military": {"tx": {"retinue": 2, "cap": 4, "walls": 1}}}
    g = fp.officer_goals(st, title, bandit, None)
    kinds = [(x["officer"], x["kind"]) for x in g]
    check("banditry 45 with room in the retinue: the marshal asks for men and a patrol",
          kinds == [("marshal", "raise_retinue"), ("marshal", "patrol_road")]
          and g[1]["args"] == {"county_id": "cx"}, str(g))
    # No cap (Knights II K1): a chest that cannot carry the whole hall plus one
    # more knight for MARSHAL_RAISE_MONTHS asks only for the patrol.
    st = {"military": {"tx": {"retinue": 4, "walls": 1}}}
    poor = dict(bandit, treasury_start=0)
    check("a chest that cannot carry one more knight asks only for the patrol",
          [x["kind"] for x in fp.officer_goals(st, title, poor, None)]
          == ["patrol_road"])
    calm = _ctx(county_blobs={"cx": {"banditry": 39}})
    check("banditry 39 asks for nothing",
          fp.officer_goals({"military": {"tx": {"retinue": 0, "cap": 4}}},
                           title, calm, None) == [])
    hostile = _ctx(hostile_neighbour=True)
    g = fp.officer_goals({}, title, hostile, None)
    check("a hostile neighbour with no walls: the marshal wants walls",
          g == [{"officer": "marshal", "kind": "start_work",
                 "args": {"key": "walls"}, "why": "hostile_neighbour"}], str(g))
    check("...but not when walls stand",
          fp.officer_goals({"military": {"tx": {"walls": 1}}}, title, hostile,
                           None) == [])

    pid, ptid = _player_title(conn)[0], tid
    realm = fp._realm_counties(conn, ptid)
    day = purse._today_ord(conn)
    state = {"policy_next": {ptid: {"table": "lean"}}, "renown": {ptid: 3},
             "officer_goals": {ptid: [{"officer": "steward"}]},
             "tallaged": {}, "unrest": {}}
    v = fp.view(conn, state, {"id": ptid, "gold": 1000},
                {"expenses_est": 500, "day_ord": day})
    check("view: policy, pending policy, renown, band, goals",
          v["policy"] == fp.POLICY_DEFAULTS and v["policy_next"] == {"table": "lean"}
          and v["renown"] == 3 and v["band"] == "sound"
          and v["band_fact"] == fp.band_facts("sound")
          and v["officer_goals"] == [{"officer": "steward"}], str(v))
    check("view: tallage availability per county",
          set(v["tallage"]) == set(realm)
          and all(t["available"] for t in v["tallage"].values()), str(v["tallage"]))
    if realm:
        c = sorted(realm)[0]
        state["tallaged"][c] = day - 10
        v = fp.view(conn, state, {"id": ptid, "gold": 0}, {"day_ord": day})
        check("view: a levied county shows its days left",
              v["tallage"][c] == {"available": False, "reason": "cooldown",
                                  "days_left": fp.TALLAGE_COOLDOWN_D - 10,
                                  "unrest": 0}, str(v["tallage"][c]))
        check("view: no expenses estimate, no band", v["band"] is None)


def section_g(conn, pid, tid):
    """Review F4: the steward's survey is ordered once, and not again within the shortest survey interval
    of the last (the player could else order one a month and compound the render by up to SURVEY_STEP_MAX each)."""
    print("\nG. the survey order: one at a time, none too soon")
    from db import purse
    realm = fp._realm_counties(conn, tid)
    if not realm:
        print("SKIP G: the player's title has no county")
        return
    c = sorted(realm)[0]
    day = purse._today_ord(conn)
    d0 = datetime.date.fromordinal(day)
    state = fe._load_state(conn)
    state.get("survey_order", {}).pop(c, None)
    fe._save_state(conn, state)
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                 {"c": c, "b": json.dumps(dict(json.loads(_one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob",
                                                              {"c": c})[0] or "{}"), survey_last=""))})
    v = fp.view(conn, fe._load_state(conn), {"id": tid, "gold": 0}, {"day_ord": day})
    check("view: a county never surveyed may be ordered",
          v["survey"][c] == {"ordered": False, "available": True, "reason": ""}, str(v["survey"][c]))
    r1 = fp.order_survey(conn, pid, tid, c)
    r2 = fp.order_survey(conn, pid, tid, c)
    v = fp.view(conn, fe._load_state(conn), {"id": tid, "gold": 0}, {"day_ord": day})
    check("an order stands: a second is refused, and the view says it is ordered",
          r1["ok"] and not r2["ok"] and v["survey"][c] == {"ordered": True, "available": False, "reason": "ordered"},
          f"{r1} {r2} {v['survey'][c]}")
    state = fe._load_state(conn)
    state["survey_order"].pop(c, None)                     # (the month's render carried it out)
    fe._save_state(conn, state)

    def last_surveyed(months_ago):
        y, m = divmod(d0.year * 12 + (d0.month - 1) - months_ago, 12)
        blob = json.loads(_one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": c})[0] or "{}")
        blob["survey_last"] = f"{y:04d}-{m + 1:02d}"
        conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": c, "b": json.dumps(blob)})

    last_surveyed(1)
    r3 = fp.order_survey(conn, pid, tid, c)
    v = fp.view(conn, fe._load_state(conn), {"id": tid, "gold": 0}, {"day_ord": day})
    check("a county surveyed last month cannot be surveyed again: refused, nothing ordered, the view says cooldown",
          not r3["ok"] and v["survey"][c] == {"ordered": False, "available": False, "reason": "cooldown"}
          and not (fe._load_state(conn).get("survey_order") or {}).get(c), f"{r3} {v['survey'][c]}")
    last_surveyed(min(fp.SURVEY_INTERVALS))
    r4 = fp.order_survey(conn, pid, tid, c)
    check("...but one the shortest interval ago may be", r4["ok"], str(r4))


def main():
    print("=== policy probe (P3a envelopes, unrest, tallage, band, goals) ===")
    section_a()
    section_c()

    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        fe.configure(conn)
        from db import econ as _econ, world_doctors as _wd
        if not _econ.load(conn).get("counties"):   # a fresh world: the econ-seed doctor runs at the game's boot
            _wd._mig_econ_seed(conn)
        pt = _player_title(conn)
        if not pt:
            check("a player title exists in the probe world", False)
        else:
            pid, tid = pt[0], pt[1]
            section_b(conn, pid, tid)
            got = section_d(conn, pid, tid)
            if got:
                section_e(conn, pid, tid, got[0], got[1])
            section_f(conn, tid)
            section_g(conn, pid, tid)
    finally:
        del conn
        db.close()

    from db.probe_harness import assert_single_identity
    assert_single_identity()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
