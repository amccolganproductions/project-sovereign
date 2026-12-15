"""
military_probe.py - THE MILITARY PLACEHOLDER (Finances II, phase P4a).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe military_probe

Sections:
  A. the quota - base cap per tier is the ROLE_CATALOG household_knight count,
     barracks +4, the defaults military_of fills, the quota wage the
     orchestrator must stop billing
  B. the readers - pure, neutral for an untracked title, the D6 numbers
  C. the acts, on the real world - set_retinue (cap, affordability, hire at
     once, lower binds next), set_drill, assign, and the seal check
  D. month_step - 30d a man, the larder flag, drill slots, no writes, the
     pending values bind only at promote
  E. the steward's wage cap - men paid off at promote, once
  F. arrears - sullen at 1, a man leaves at 2, patrol/escort trimmed
  G. the Arms tab view
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_military as mil  # noqa: E402
from db.household_generator import ROLE_CATALOG  # noqa: E402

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


def _title(tid="t_probe", tier="Count", gold=100000):
    return {"id": tid, "tier": tier, "gold": gold, "holder_cid": "c_probe"}


def _step(state, title, **kw):
    return mil.month_step(None, state, title, kw)


# ---------------------------------------------------------------------------

def section_a():
    print("\nA. the quota")
    counts = ROLE_CATALOG["household_knight"]["counts"]
    for tier, tier_n in sorted(fm.HOUSEHOLD_TIER.items()):
        want = int(counts[tier_n - 1])
        check(f"base_retinue_cap({tier}) == the quota ({want})",
              mil.base_retinue_cap(tier) == want, str(mil.base_retinue_cap(tier)))
        check(f"base_retinue_cap({tier_n}) takes a household tier too",
              mil.base_retinue_cap(tier_n) == want)
    check("a bigger court keeps more knights",
          mil.base_retinue_cap("Duke") > mil.base_retinue_cap("Count"))
    check("player retinue_cap is None (uncapped across all tiers, with or without barracks)",
          mil.retinue_cap({}, "t", "Count", False) is None
          and mil.retinue_cap({}, "t", "Count", True) is None
          and mil.retinue_cap({}, "t", "Duke", False) is None
          and mil.retinue_cap({}, "t", "Duke", True) is None
          and mil.retinue_cap({}, "t", "King", False) is None
          and mil.retinue_cap({}, "t", "Emperor", False) is None)
    check("quota_knight_wage == quota x WAGE_BY_ROLE",
          mil.quota_knight_wage("Duke")
          == mil.base_retinue_cap("Duke") * fm.WAGE_BY_ROLE["household_knight"])
    # the quota wage is genuinely inside _wage_quota (what the orchestrator subtracts)
    w_all, _ = fe._wage_quota(fm.HOUSEHOLD_TIER["Duke"])
    check("_wage_quota still contains the knight wage",
          w_all >= mil.quota_knight_wage("Duke"), f"{w_all}")

    st = {}
    m = mil.military_of(st, "t1", "Duke")
    check("defaults: retinue = quota, drill none, no walls/patrol/escort",
          m == {"retinue": mil.base_retinue_cap("Duke"), "drill": "none",
                "walls": 0, "patrol": 0, "escort": 0}, str(m))
    m["retinue"] = 7
    check("military_of fills only what is missing",
          mil.military_of(st, "t1", "Count")["retinue"] == 7)
    check("the entry lives in state['military'][tid]",
          st["military"]["t1"] is m)
    check("state stays JSON-clean", bool(json.dumps(st)))
    check("add_walls raises by one", mil.add_walls(st, "t1") == 1)
    for _ in range(5):
        mil.add_walls(st, "t1")
    check("walls cap at 3", st["military"]["t1"]["walls"] == 3)


def section_b():
    print("\nB. the readers")
    st = {}
    check("untracked: every bonus is neutral",
          (mil.drill_edge(st, "x"), mil.garrison_bonus(st, "x"),
           mil.supply_bonus(st, "x"), mil.walls_bonus(st, "x"),
           mil.men_away(st, "x")) == (0.0, 0, 0, 0.0, 0))
    check("untracked: knight_cap defers to the caller's own cap",
          mil.knight_cap(st, "x") is None and mil.knight_cap(st, "x", 9) == 9)
    check("a reader does not create the entry", "military" not in st)
    st["military"] = {"t": {"retinue": 4, "drill": "some", "walls": 2,
                            "patrol": 1, "escort": 2}}
    check("drill_edge some == 0.5", mil.drill_edge(st, "t") == 0.5)
    st["military"]["t"]["drill"] = "hard"
    check("drill_edge hard == 1.0", mil.drill_edge(st, "t") == 1.0)
    st["military"]["t"]["drill"] = "none"
    check("drill_edge none == 0", mil.drill_edge(st, "t") == 0.0)
    check("garrison_bonus counts 25 per knight on duty 'hall' only",
          mil.garrison_bonus(st, "t") == 25)
    st["military"]["t"]["patrol"] = 0
    st["military"]["t"]["escort"] = 0
    check("garrison_bonus with all knights in hall == 25 x retinue",
          mil.garrison_bonus(st, "t") == 100)
    st["military"]["t"]["patrol"] = 1
    st["military"]["t"]["escort"] = 2
    check("supply_bonus == 15 x walls", mil.supply_bonus(st, "t") == 30)
    check("walls_bonus == 0.25 x walls", mil.walls_bonus(st, "t") == 0.5)
    check("knight_cap == retinue", mil.knight_cap(st, "t") == 4)
    check("men_away == patrol + escort", mil.men_away(st, "t") == 3)
    check("away men earn a FACTS line",
          mil.facts_lines(st, "t") == [mil.AWAY_LINE], str(mil.facts_lines(st, "t")))


def section_c(conn):
    print("\nC. the acts, on the real world")
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                     "WHERE 'Player' IN c.roles "
                     "RETURN c.id, t.id, t.tier ORDER BY t.id")
    pid, tid, tier = row[0], row[1], row[2] or "Count"
    # the player's retinue lives on his TOP title (knights.migrate_player reads
    # lieges.top_title), not the alphabetical first of several he may hold
    from db import lieges
    top = lieges.top_title(conn, pid)
    if top and top != tid:
        trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top})
        tid, tier = top, (trow[0] if trow and trow[0] else "Count")
    other = _one(conn, "MATCH (t:TitleNode) WHERE t.id <> $t "
                       "RETURN t.id ORDER BY t.id", {"t": tid})
    fe.ensure_schema(conn)
    barracks = mil.has_barracks(conn, tid)
    old_base = int(mil.RETINUE_CAP_BY_TIER[mil._household_tier(tier) - 1])
    old_cap = old_base + mil.BARRACKS_CAP_BONUS
    print(f"  (player title {tid}, {tier}, old cap {old_cap}, barracks {barracks})")

    def st():
        return fe._load_state(conn)

    def gold(v):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                     {"t": tid, "g": int(v)})

    check("no barracks on a fresh world", not barracks)
    r = mil.set_retinue(conn, pid, tid, -1)
    check("set_retinue negative refused", not r["ok"], str(r))
    r = mil.set_retinue(conn, pid, tid, "many")
    check("set_retinue non-number refused", not r["ok"], str(r))
    r = mil.set_retinue(conn, other, tid, 0)
    check("a seal that is not yours is refused", not r["ok"], str(r))

    # Put a barracks in the capital county's works book.
    # (the seat COUNTY: a Duke/King title's capital location is a polygon, and
    # has_barracks reads the county that holds the seat fort)
    from db import knights as _kn
    _sf = _kn.seat_fort_of(conn, tid)
    loc = _one(conn, "MATCH (l:LocationNode {type: 'County'})-[:CONTAINS]->"
                     "(f:LocationNode {id: $f}) RETURN l.id, l.blob ORDER BY l.id",
               {"f": _sf}) if _sf else None
    loc = loc or _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                            "(l:LocationNode) RETURN l.id, l.blob ORDER BY l.id",
                      {"t": tid})
    blob = json.loads(loc[1] or "{}")
    blob.setdefault("works", {}).setdefault("built", {})["barracks"] = {
        "condition": 100, "day_done": 1}
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                 {"i": loc[0], "b": json.dumps(blob)})
    check("a built barracks is found", mil.has_barracks(conn, tid))
    check("retinue_cap stays None with or without barracks",
          mil.retinue_cap({}, tid, tier, True) is None
          and mil.retinue_cap({}, tid, tier, False) is None)
    blob["works"]["built"]["barracks"]["condition"] = 0
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                 {"i": loc[0], "b": json.dumps(blob)})
    check("a barracks at condition 0 is lost", not mil.has_barracks(conn, tid))
    blob["works"]["built"]["barracks"]["condition"] = 100
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                 {"i": loc[0], "b": json.dumps(blob)})

    # Duke/King top title finds its seat county's barracks via seat_fort_of
    import datetime
    from db import placeholder_generator as pg
    from db import knights
    duke_row = _one(conn, "MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King'] "
                          "RETURN t.id, t.tier ORDER BY (t.tier = 'Duke') DESC, t.id LIMIT 1")
    if duke_row:
        duke_tid = duke_row[0]
        duke_fort = knights.seat_fort_of(conn, duke_tid)
        duke_cty = _one(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {id: $f}) "
            "RETURN c.id, c.blob ORDER BY c.id LIMIT 1",
            {"f": duke_fort},
        ) if duke_fort else None
        if duke_cty:
            d_cid, d_raw = duke_cty[0], duke_cty[1]
            d_blob = json.loads(d_raw or "{}")
            d_blob.setdefault("works", {}).setdefault("built", {})["barracks"] = {
                "condition": 100, "day_done": 1}
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": d_cid, "b": json.dumps(d_blob)})
            check("a Duke's barracks in his seat fort's county is found",
                  mil.has_barracks(conn, duke_tid), f"duke={duke_tid} county={d_cid}")
            d_blob["works"]["built"]["barracks"]["condition"] = 0
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": d_cid, "b": json.dumps(d_blob)})
            check("a Duke's ruined barracks (condition 0) is not counted",
                  not mil.has_barracks(conn, duke_tid), f"duke={duke_tid}")
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": d_cid, "b": d_raw or "{}"})

    fort_id = knights.seat_fort_of(conn, tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id)
    home_loc = keep_id or fort_id
    knights.backfill_fort_knight_homes(conn, fort_id)
    knights._ensure_home_col(conn)
    ros_existing = knights.roster(conn, tid)
    have_cids = {k["cid"] for k in ros_existing}
    for i in range(len(have_cids), old_cap):
        cid = f"ch_probe_mil_k_{i}"
        if cid not in have_cids:
            pg.insert_placeholder_char(
                conn, cid, f"Sir Knight {i}", datetime.date(1040, 1, 1), "Male",
                is_noble=True,
                roles=["Resident", "Household", "Household Knight"],
                dynasty="of Testkeep",
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": cid, "l": home_loc},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = 12",
                {"c": cid, "h": home_loc},
            )
    knights.sync(conn, None, tid)

    # Raising past the old cap is allowed when coin covers a month's wages
    wage = mil.RETINUE_WAGE
    gold((old_cap + 1) * wage)
    r_above = mil.set_retinue(conn, pid, tid, old_cap + 1)
    check("set_retinue above the old cap succeeds when coffers hold a month's wages",
          r_above["ok"] and r_above.get("cap") is None and "offer" in r_above, str(r_above))
    # Close the pending hedge knight offer so the later raise test starts clean
    offer_above_cid = (r_above.get("offer") or {}).get("cid")
    if offer_above_cid:
        from db import knights_make as km
        km.send_off_hedge_knight(conn, pid, offer_above_cid, mil._today_ord(conn))

    r = mil.set_retinue(conn, pid, tid, old_cap - 1)
    s = st()["military"][tid]
    check("lowering lets the least-regarded knight in the hall go at once",
          r["ok"] and s["retinue"] == old_cap - 1 and "let_go" in r
          and "retinue_next" not in s, str(r))
    r = mil.set_retinue(conn, pid, tid, old_cap - 1)
    check("naming the present number again leaves hall as it is",
          r["ok"] and r["retinue"] == old_cap - 1 and r.get("retinue_next") is None)
    gold(0)
    r = mil.set_retinue(conn, pid, tid, old_cap - 2)
    check("lowering needs no coin", r["ok"] and r["retinue"] == old_cap - 2, str(r))

    gold(old_cap * wage - 1)
    r = mil.set_retinue(conn, pid, tid, old_cap)
    check("raising beyond a month's wages in the coffers is refused",
          not r["ok"], str(r))
    gold(old_cap * wage)
    r = mil.set_retinue(conn, pid, tid, old_cap)
    check("raising sends for a hedge knight (an offer that arrives later)",
          r["ok"] and "offer" in r and "The marshal sends word" in (r.get("note") or ""), str(r))
    check("raising does not immediately inflate retinue",
          st()["military"][tid]["retinue"] == old_cap - 2)

    # Marshal's raise motion in finance_policy.officer_goals is gated by coin, not a
    # cap: the chest must carry the WHOLE hall plus one more knight for 6 months.
    from db import finance_policy as fp
    from db import council_division as cd
    bandit_ctx = {"county_ids": ["cx"], "county_titles": {"cx": tid},
                  "county_blobs": {"cx": {"banditry": 45}}}
    need = fp.MARSHAL_RAISE_MONTHS * (10 + 1) * wage
    g_rich = fp.officer_goals(
        {"military": {tid: {"retinue": 10}}},
        {"id": tid, "tier": tier, "gold": need},
        dict(bandit_ctx, treasury_start=need),
        None,
    )
    g_poor = fp.officer_goals(
        {"military": {tid: {"retinue": 10}}},
        {"id": tid, "tier": tier, "gold": need - 1},
        dict(bandit_ctx, treasury_start=need - 1),
        None,
    )
    check("Marshal tables raise_retinue when the chest carries the whole hall + one more knight for 6 months",
          any(x["kind"] == "raise_retinue" for x in g_rich)
          and not any(x["kind"] == "raise_retinue" for x in g_poor),
          f"rich={g_rich} poor={g_poor}")
    tf_line = cd.table_facts(conn, {"kind": "raise_retinue"})
    check("council_division raise_retinue fact line reports count without cap",
          tf_line.startswith("The hall keeps ") and " of " not in tf_line,
          repr(tf_line))

    # drill
    r = mil.set_drill(conn, pid, tid, "furious")
    check("set_drill with no such level refused", not r["ok"], str(r))
    r = mil.set_drill(conn, pid, tid, "hard")
    s = st()["military"][tid]
    check("set_drill binds next month: drill stays, drill_next set",
          r["ok"] and s["drill"] == "none" and s["drill_next"] == "hard", str(s))
    mil.set_drill(conn, pid, tid, "none")
    check("naming the present drill clears the pending one",
          "drill_next" not in st()["military"][tid])
    check("set_drill: a seal that is not yours refused",
          not mil.set_drill(conn, other, tid, "some")["ok"])

    # assign
    r = mil.assign(conn, pid, tid, old_cap, 1)
    check("assign beyond the retinue refused", not r["ok"], str(r))
    r = mil.assign(conn, pid, tid, -1, 0)
    check("assign negative refused", not r["ok"], str(r))
    s = st()["military"][tid]
    check("a refused assign writes nothing", s["patrol"] == 0 and s["escort"] == 0)
    avail = len([k for k in knights.roster(conn, tid)
                 if k["duty"] not in ("captive", "riding", "with_lord")])
    r = mil.assign(conn, pid, tid, avail - 1, 1)
    s = st()["military"][tid]
    check("assign within the retinue is immediate",
          r["ok"] and s["patrol"] == avail - 1 and s["escort"] == 1
          and r["in_hall"] == 0, str(r))
    check("assign: a seal that is not yours refused",
          not mil.assign(conn, other, tid, 0, 0)["ok"])
    mil.assign(conn, pid, tid, 0, 0)
    return pid, tid, tier


def section_d():
    print("\nD. month_step")
    st = {"military": {"t_probe": {"retinue": 4, "drill": "none", "walls": 0,
                                   "patrol": 0, "escort": 0}}}
    before = json.dumps(st, sort_keys=True)
    out = _step(st, _title())
    check("returns the contract's keys",
          set(out) == {"lines", "gold_delta", "stmts", "flags", "tidings"},
          str(sorted(out)))
    check("30d a man: 4 men -> -120",
          out["gold_delta"] == -120 and out["lines"][0]["amount"] == -120
          and out["lines"][0]["step"] == "retinue", str(out))
    check("the larder flag is 15 person-days a man",
          out["flags"]["larder_days"] == 60, str(out["flags"]))
    check("no writes of its own", out["stmts"] == [])
    check("a plain month changes no state", json.dumps(st, sort_keys=True) == before)
    check("no drill, no drill line",
          all(l["step"] != "drill" for l in out["lines"]))

    st["military"]["t_probe"]["drill"] = "some"
    out = _step(st, _title())
    steps = {l["step"]: l["amount"] for l in out["lines"]}
    check("drill some: 120d in the drill slot",
          steps == {"retinue": -120, "drill": -120} and out["gold_delta"] == -240,
          str(out))
    st["military"]["t_probe"]["drill"] = "hard"
    out = _step(st, _title())
    check("drill hard: 360d", out["gold_delta"] == -480, str(out))

    m = st["military"]["t_probe"]
    m["drill"], m["retinue_next"], m["drill_next"] = "none", 2, "some"
    out = _step(st, _title())
    check("the charge is for the month in force, not the pending values",
          out["gold_delta"] == -120 and "drill" not in
          {l["step"] for l in out["lines"]}, str(out))
    check("month_step does not promote",
          m["retinue"] == 4 and m["drill"] == "none")
    mil.promote(st, "t_probe")
    check("promote binds retinue and drill",
          m["retinue"] == 2 and m["drill"] == "some"
          and "retinue_next" not in m and "drill_next" not in m, str(m))
    out = _step(st, _title())
    check("next month charges the new values", out["gold_delta"] == -(60 + 120))

    st["military"]["t_probe"]["retinue"] = 0
    out = _step(st, _title())
    check("no men: no lines, no larder flag, no charge",
          out["lines"] == [] and out["gold_delta"] == 0
          and "larder_days" not in out["flags"], str(out))

    st2 = {}
    out = _step(st2, _title(tier="Duke"))
    check("a first month starts from the quota",
          st2["military"]["t_probe"]["retinue"] == mil.base_retinue_cap("Duke"))

    # promote trims the men out when the hall shrinks
    m = {"retinue": 5, "drill": "none", "walls": 0, "patrol": 3, "escort": 2,
         "retinue_next": 3}
    st3 = {"military": {"t": m}}
    mil.promote(st3, "t")
    check("promote trims escort then patrol to the new retinue",
          m["retinue"] == 3 and m["patrol"] + m["escort"] <= 3
          and m["escort"] == 0 and m["patrol"] == 3, str(m))


def section_e():
    print("\nE. the steward's wage cap")
    st = {"military": {"t_probe": {"retinue": 5, "drill": "none", "walls": 0,
                                   "patrol": 0, "escort": 0}},
          "policy": {"t_probe": {"wage_cap": 90}}}
    out = _step(st, _title())
    m = st["military"]["t_probe"]
    check("over the cap: retinue_next = cap // 30",
          m["retinue_next"] == 3, str(m))
    check("the tiding names the men paid off",
          out["tidings"] == ["the steward has paid off 2 household knights"],
          str(out["tidings"]))
    check("this month is still charged in full", out["gold_delta"] == -150)
    check("the men go at promote, not before", m["retinue"] == 5)
    mil.promote(st, "t_probe")
    check("promote pays them off", m["retinue"] == 3)
    out = _step(st, _title())
    check("under the cap now: no tiding, no change",
          out["tidings"] == [] and "retinue_next" not in m, str(out["tidings"]))

    st["military"]["t_probe"].update({"retinue": 2})
    st["policy"]["t_probe"]["wage_cap"] = 0
    out = _step(st, _title())
    check("cap 0 means no cap", out["tidings"] == [])

    st["policy"]["t_probe"]["wage_cap"] = 29
    st["military"]["t_probe"]["retinue"] = 1
    out = _step(st, _title())
    check("a cap under one man's wage pays the last man off, singular",
          st["military"]["t_probe"]["retinue_next"] == 0
          and out["tidings"] == ["the steward has paid off 1 household knight"],
          str(out["tidings"]))

    st["policy"]["t_probe"]["wage_cap"] = 60
    m = st["military"]["t_probe"]
    m.update({"retinue": 4, "retinue_next": 2})
    out = _step(st, _title())
    check("a lowering already pending under the cap raises no tiding",
          out["tidings"] == [] and m["retinue_next"] == 2, str(out["tidings"]))


def section_f():
    print("\nF. arrears")
    base = {"retinue": 4, "drill": "none", "walls": 0, "patrol": 2, "escort": 2}
    st = {"military": {"t_probe": dict(base)}, "arrears": {}}
    out = _step(st, _title())
    check("no arrears: no facts line", out["flags"]["facts"] == [])

    st["arrears"]["t_probe"] = 1
    out = _step(st, _title())
    check("arrears 1: the sullen FACTS line",
          out["flags"]["facts"] == ["the knights sit sullen in the hall"],
          str(out["flags"]))
    check("arrears 1: nobody leaves",
          st["military"]["t_probe"]["retinue"] == 4 and out["tidings"] == [])

    st["arrears"]["t_probe"] = 2
    out = _step(st, _title())
    m = st["military"]["t_probe"]
    check("arrears 2: one man leaves", m["retinue"] == 3, str(m))
    check("...with a tiding", out["tidings"] == ["a household knight has left the hall unpaid"],
          str(out["tidings"]))
    check("...bill is built from the knights who remain", out["gold_delta"] == -90,
          str(out["gold_delta"]))
    check("...and the men out are trimmed to the men left",
          m["patrol"] + m["escort"] <= 3, str(m))
    check("...the sullen line rides too",
          out["flags"]["facts"] == [mil.SULLEN_LINE])

    st["arrears"]["t_probe"] = 5
    _step(st, _title())
    check("arrears 3+ still costs one man a month", m["retinue"] == 2, str(m))

    m.update({"retinue": 0, "patrol": 0, "escort": 0})
    out = _step(st, _title())
    check("an empty hall cannot lose a man or sit sullen",
          m["retinue"] == 0 and out["tidings"] == []
          and out["flags"]["facts"] == [], str(out))

    st = {"military": {"t_probe": {"retinue": 3, "drill": "none", "walls": 0,
                                   "patrol": 0, "escort": 0, "retinue_next": 2}},
          "arrears": {"t_probe": 2}}
    _step(st, _title())
    check("a pending lowering the desertion already met is dropped",
          "retinue_next" not in st["military"]["t_probe"]
          and st["military"]["t_probe"]["retinue"] == 2)
    st = {"military": {"t": {"retinue": 3}}, "arrears": {"t": 1}}
    check("facts_lines: sullen in arrears", mil.facts_lines(st, "t") == [mil.SULLEN_LINE])


def section_g(conn, tid, tier):
    print("\nG. the Arms tab")
    from db import knights
    st = fe._load_state(conn)
    st.setdefault("officer_goals", {})[tid] = {"marshal": "the marshal wants spears"}
    m = mil.military_of(st, tid, tier)
    m.update({"retinue": 4, "drill": "some", "patrol": 1, "escort": 1,
              "retinue_next": 2, "drill_next": "hard", "walls": 1})
    active_ros = [k for k in knights.roster(conn, tid, state=st) if k.get("duty") != "captive"]
    exp_lance_sum = sum(knights.lance_wage(conn, k["cid"]) for k in active_ros)
    v = mil.view(conn, st, {"id": tid, "tier": tier, "gold": 777,
                            "holder_cid": "x"})
    check("view: retinue / cap is None / cost_month (sum of lance wages) / next",
          v["retinue"] == len(active_ros) and v["retinue_next"] == 2 and v["cap"] is None
          and v["cost_month"] == exp_lance_sum, str(v))
    check("view: drill / next", v["drill"] == "some" and v["drill_next"] == "hard")
    check("view: walls / patrol / escort / in the hall",
          (v["walls"], v["patrol"], v["escort"], v["in_hall"]) == (1, 1, 1, len(active_ros) - 2),
          str(v))
    check("view: the next account strikes the lance wages in force",
          v["bill"] == {"retinue": exp_lance_sum, "drill": 120,
                        "total": exp_lance_sum + 120}, str(v["bill"]))
    check("view: the bill after the pending drill binds",
          v["bill_after"] == {"retinue": exp_lance_sum, "drill": 360,
                              "total": exp_lance_sum + 360},
          str(v["bill_after"]))
    check("view: the marshal's standing ask passes through",
          v["marshal_ask"] == "the marshal wants spears")
    check("view: treasury and away FACTS line",
          v["treasury"] == 777 and v["facts"] == [mil.AWAY_LINE], str(v))
    check("view is JSON-clean", bool(json.dumps(v)))
    del st["officer_goals"]
    check("view without officer goals: marshal_ask None",
          mil.view(conn, st, {"id": tid, "tier": tier, "gold": 0})["marshal_ask"]
          is None)


def section_h(conn, pid, tid, tier):
    print("\nH. K1b — lance wages, barracks top-up & larder save, steward pay_off, garrison from lances")
    from db import knights
    # the seat COUNTY (has_barracks reads the county holding the seat fort)
    _sf = knights.seat_fort_of(conn, tid)
    loc = _one(conn, "MATCH (l:LocationNode {type: 'County'})-[:CONTAINS]->"
                     "(f:LocationNode {id: $f}) RETURN l.id, l.blob ORDER BY l.id",
               {"f": _sf}) if _sf else None
    loc = loc or _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                            "(l:LocationNode) RETURN l.id, l.blob ORDER BY l.id",
                      {"t": tid})
    loc_id = loc[0]
    raw_blob = loc[1] or "{}"

    def _set_barracks_cond(cond):
        b = json.loads(raw_blob)
        if cond is None:
            b.get("works", {}).get("built", {}).pop("barracks", None)
        else:
            b.setdefault("works", {}).setdefault("built", {})["barracks"] = {
                "condition": int(cond), "day_done": 1,
            }
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                     {"i": loc_id, "b": json.dumps(b)})

    # 1. No barracks: check 3-man lance wage = 30 + 3*15 = 75, then restore settled lances
    #    and verify account line == view()["cost_month"] and larder_days.
    _set_barracks_cond(None)
    st = fe._load_state(conn)
    st["arrears"] = {}
    st.pop("policy", None)
    m = mil.military_of(st, tid, tier)
    m.update({"drill": "none", "patrol": 0, "escort": 0, "patrol_cids": [], "escort_cids": []})
    m.pop("drill_next", None)
    m.pop("retinue_next", None)
    active = [k for k in knights.roster(conn, tid, state=st) if k.get("duty") != "captive"]
    for k in active:
        knights.set_lance_men(conn, k["cid"], 3, why="probe_3man")
    one_3man_wage = fm.WAGE_BY_ROLE["household_knight"] + 3 * fm.WAGE_BY_ROLE["guard"]
    check("a three-man lance costs knight + 3 x man-at-arms (75d)",
          all(knights.lance_wage(conn, k["cid"]) == one_3man_wage for k in active)
          and one_3man_wage == 75)
    for k in active:
        knights.set_lance_men(conn, k["cid"], knights._initial_lance_men(k["cid"]), why="probe_settled")
    exp_settled_wage = sum(knights.lance_wage(conn, k["cid"]) for k in active)
    exp_settled_larder = sum(
        (1 + knights._initial_lance_men(k["cid"])) * mil.LARDER_DAYS_PER_MAN
        for k in active
    )
    v_no_bar = mil.view(conn, st, {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True})
    out_no_bar = mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 100},
    )
    check("month_step bills sum of lance_wage and account line equals view cost_month",
          out_no_bar["lines"][0]["amount"] == -exp_settled_wage
          and v_no_bar["cost_month"] == exp_settled_wage
          and out_no_bar["lines"][0]["amount"] == -v_no_bar["cost_month"]
          and out_no_bar["flags"]["larder_days"] == exp_settled_larder,
          f"out={out_no_bar} view_cost={v_no_bar['cost_month']}")

    # 1b. K3: No-barracks monthly lance top-up when a knight lost men in the field,
    #     blocked while in arrears or at the steward's wage cap.
    k0_cid = active[0]["cid"]
    k0_settled = knights._initial_lance_men(k0_cid)
    knights.set_lance_men(conn, k0_cid, max(0, k0_settled - 2), why="field_loss")
    st["arrears"] = {tid: 1}
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 105},
    )
    check("no lance top-up while title is in arrears",
          knights.lance_men(conn, k0_cid) == max(0, k0_settled - 2))
    st["arrears"] = {}
    cur_depressed_wages = sum(knights.lance_wage(conn, k["cid"]) for k in active)
    st["policy"] = {tid: {"wage_cap": cur_depressed_wages}}
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 110},
    )
    check("no lance top-up when at the steward's wage cap",
          knights.lance_men(conn, k0_cid) == max(0, k0_settled - 2))
    st.pop("policy", None)
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 115},
    )
    check("with no barracks and no arrears, a depleted lance tops up by +1 man per month",
          knights.lance_men(conn, k0_cid) == max(0, k0_settled - 2) + 1)
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 120},
    )
    check("a second clean month completes the top-up back to settled size",
          knights.lance_men(conn, k0_cid) == k0_settled)

    # 2. Damaged barracks (condition 30 < 40): tops up nobody (lance_men_add == 0),
    #    saves 2 larder days per lance man.
    _set_barracks_cond(30)
    out_dmg = mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 130},
    )
    check("a damaged barracks (condition < 40) tops up nobody",
          all(knights.lance_men(conn, k["cid"]) == knights._initial_lance_men(k["cid"]) for k in active),
          str([(k["cid"], knights.lance_men(conn, k["cid"]), knights._initial_lance_men(k["cid"])) for k in active]))

    # 3. Intact barracks (condition 100): tops up each knight below settled + 1 by one man,
    #    and saves 4 larder days per lance man.
    _set_barracks_cond(100)
    out_intact = mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 160},
    )
    exp_larder_intact = sum(
        (1 + (knights._initial_lance_men(k["cid"]) + 1)) * mil.LARDER_DAYS_PER_MAN
        - 4 * (knights._initial_lance_men(k["cid"]) + 1)
        for k in active
    )
    check("an intact barracks tops up each knight's lance to settled + 1 and saves 4 larder days per lance man",
          all(knights.lance_men(conn, k["cid"]) == knights._initial_lance_men(k["cid"]) + 1 for k in active)
          and out_intact["flags"]["larder_days"] == exp_larder_intact,
          f"larder={out_intact['flags'].get('larder_days')} exp={exp_larder_intact}")
    # Second month with intact barracks does not exceed settled + lance_men_add
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 190},
    )
    check("intact barracks top-up stops at settled + lance_men_add",
          all(knights.lance_men(conn, k["cid"]) == knights._initial_lance_men(k["cid"]) + 1 for k in active))

    # 3b. K3: Damaging the barracks steps knights at settled + 1 back down to settled.
    _set_barracks_cond(30)
    mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 200},
    )
    check("when barracks is damaged, knights above settled step back down to settled",
          all(knights.lance_men(conn, k["cid"]) == knights._initial_lance_men(k["cid"]) for k in active))
    _set_barracks_cond(None)

    # 4. K1b: Steward wage_cap trim runs BEFORE building payees/bill, and pay_off pays
    #    owed wage_arrears from the title chest (partial if short).
    from db import purse
    victim = knights.least_regarded_knight(conn, tid, state=st, hall_only=False)
    victim_cid = victim["cid"]
    rem_wages = sum(knights.lance_wage(conn, k["cid"]) for k in active if k["cid"] != victim_cid)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 300", {"t": tid})
    v_gold_before = purse.balance(conn, (purse.CHAR, victim_cid))
    st.setdefault("wage_arrears", {})[victim_cid] = {"by": pid, "owed": 90}
    st["policy"] = {tid: {"wage_cap": rem_wages}}
    out_trim = mil.month_step(
        conn, st,
        {"id": tid, "tier": tier, "gold": 300, "holder": pid, "is_player": True},
        {"day_ord": 210},
    )
    v_gold_after = purse.balance(conn, (purse.CHAR, victim_cid))
    t_gold_after = purse.balance(conn, (purse.TITLE, tid))
    tr_cost = mil.tier_retinue_cost_month(conn, st, tid, tier, holder_id=pid)
    check("wage-cap trim runs BEFORE building payees/bill and pays owed arrears from chest",
          out_trim["lines"][0]["amount"] == -rem_wages
          and out_trim["gold_delta"] == -(rem_wages + tr_cost)
          and victim_cid not in (out_trim["lines"][0].get("payees") or {})
          and v_gold_after == v_gold_before + 90
          and t_gold_after == 210
          and victim_cid not in (st.get("wage_arrears") or {}),
          f"out={out_trim} tr_cost={tr_cost} v_gold={v_gold_before}->{v_gold_after} t_gold={t_gold_after}")
    st.pop("policy", None)


def section_i(conn, pid, tid, tier):
    print("\nI. Batch 1 — 1d arrears cliff fix & paid adjustable standing tier retinues")
    from db import manpower as mp, officer_proposals as op, ruler_ai as ra, wages_pay as wp

    # 1. Partial repayment decays rec["months"] (preserving exact owed balance & coin conservation)
    plan_h = {"holder": "h1", "is_player": False, "named": {
        "c1": {"due": 100, "line": 0, "kind": "servant", "name": "A", "role": "", "origin": "", "share": 0.0, "rank": ""},
        "c2": {"due": 0, "line": 40, "kind": "knight", "name": "B", "role": "", "origin": "", "share": 0.0, "rank": ""},
    }}
    st_w = {"wage_arrears": {"c1": {"by": "h1", "owed": 50, "months": 3, "last": "1066-03"}}}
    out_h = wp.new_out()
    rem_h = wp.settle_household(plan_h, 120, st_w, "1066-04", out_h)
    check("partial back-pay in settle_household decays months 3->2 and conserves every penny",
          st_w["wage_arrears"]["c1"]["owed"] == 30 and st_w["wage_arrears"]["c1"]["months"] == 2
          and sum(out_h["credits"].values()) + rem_h == 120, str((st_w, out_h, rem_h)))

    st_l = {"wage_arrears": {"c2": {"by": "h1", "owed": 50, "months": 3, "last": "1066-03"}}}
    out_l = wp.new_out()
    rem_l = wp.settle_line(plan_h, {"c2": 40}, 60, st_l, "1066-04", out_l)
    check("partial back-pay in settle_line decays months 3->2 and conserves every penny",
          st_l["wage_arrears"]["c2"]["owed"] == 30 and st_l["wage_arrears"]["c2"]["months"] == 2
          and out_l["credits"].get("c2") == 60 and rem_l == 0, str((st_l, out_l, rem_l)))

    # 2. Dust arrears threshold in missed_wage_months
    check("dust arrears (<15d row or <60d total) do not trigger missed_wage_months; >=60d does",
          mp.missed_wage_months(None, "t_d", fin_state={"wage_arrears": {"a": {"by": "h1", "owed": 1, "months": 3}}}, holder_id="h1") == 0
          and mp.missed_wage_months(None, "t_d", fin_state={"wage_arrears": {
              "a": {"by": "h1", "owed": 20, "months": 3}, "b": {"by": "h1", "owed": 20, "months": 3}}}, holder_id="h1") == 0
          and mp.missed_wage_months(None, "t_d", fin_state={"wage_arrears": {"a": {"by": "h1", "owed": 120, "months": 2}}}, holder_id="h1") == 2)

    # 3. Standing tier retinue hysteresis, month_step billing, and sibling view() block
    st_tr = {"military": {"t_duke": {"retinue": 0, "drill": "none", "walls": 0, "patrol": 0, "escort": 0,
                                     "tier_retinue_pct_next": 50}}}
    o1 = _step(st_tr, _title("t_duke", "Duke"))
    v1 = mil.view(conn, st_tr, _title("t_duke", "Duke"))
    tr1 = v1["tier_retinue"]
    check("Duke standing retinue bills 280d before promote with folk=True, view exposes sibling block",
          o1["lines"] == [{"step": "retinue", "label": "Standing retinue", "amount": -280, "folk": True}]
          and tr1["pct"] == 100 and tr1["pct_next"] == 50 and tr1["cost_month"] == 280
          and tr1["cost_month_after"] == 140 and tr1["max_banners"] == 140 and tr1["banners"] == 140,
          str((o1["lines"], tr1)))
    mil.promote(st_tr, "t_duke")
    o2 = _step(st_tr, _title("t_duke", "Duke"))
    check("promote binds tier_retinue_pct_next -> tier_retinue_pct and bills 140d",
          mil.tier_retinue_pct_of(st_tr, "t_duke") == 50 and mil.tier_retinue_pct_next_of(st_tr, "t_duke") is None
          and o2["gold_delta"] == -140, str((st_tr, o2)))
    st_tr["military"]["t_duke"]["tier_retinue_pct"] = 0
    check("tier_retinue_pct=0 emits no Standing retinue line", _step(st_tr, _title("t_duke", "Duke"))["lines"] == [])

    # 4. Live set_tier_retinue (snap, hysteresis, apply_now) & marshal proposal op
    d_row = ((pid, tid, tier) if tier in ("Duke", "King", "Emperor")
             else _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                             "WHERE t.tier IN ['Duke','King','Emperor'] AND coalesce(c.is_dead, false) = false "
                             "RETURN c.id, t.id, t.tier ORDER BY t.id LIMIT 1"))
    if d_row:
        dh, dt, dtier = str(d_row[0]), str(d_row[1]), str(d_row[2])
        r_bad = mil.set_tier_retinue(conn, dh, dt, -5)
        r_snap = mil.set_tier_retinue(conn, dh, dt, 60)
        r_now = mil.set_tier_retinue(conn, dh, dt, 25, apply_now=True)
        check("set_tier_retinue refuses invalid, snaps 60->50 pending, apply_now sets 25 immediately",
              not r_bad["ok"] and r_snap["ok"] and r_snap["tier_retinue_pct_next"] == 50
              and r_now["ok"] and r_now["tier_retinue_pct"] == 25 and r_now["tier_retinue_pct_next"] is None,
              str((r_bad, r_snap, r_now)))
        ap_n, ap_err = op.apply_ops(conn, dh, dt, [{"kind": "tier_retinue", "args": {"title_id": dt, "pct": 75}}])
        check("marshal proposal tier_retinue op is in MARSHAL_OPS and applies via set_tier_retinue",
              "tier_retinue" in op.MARSHAL_OPS and ap_n == 1 and not ap_err
              and mil.tier_retinue_pct_next_of(fe._load_state(conn), dt) == 75, str((ap_n, ap_err)))
        mil.set_tier_retinue(conn, dh, dt, 100, apply_now=True)

    # 5. NPC _npc_host standing retinue pay, coin conservation, auto-scale, and fighting shortfall
    st_ai, gd_ai, res_ai = {}, {"t_npc": 0}, {}
    t_ai = {"t_npc": {"id": "t_npc", "tier": "Duke", "gold": 2000}}
    h_base = {"titles": t_ai, "gold_delta": gd_ai, "state": st_ai, "res": res_ai, "econ_st": None, "blobs": {},
              "tid": "t_npc", "holder": "h_npc", "tier": "Duke", "rm": {}, "counties": [("", "c_seat")],
              "pool": ["t_npc"], "amb": None, "fighting": False, "net": 150, "gold": 2000, "reserve": 1000, "d_ord": 100}
    ho1 = ra._npc_host(None, h_base)
    check("NPC peacetime Duke pays standing retinue to seat folk_credit and scales down to surplus (50%)",
          ho1["spent"] == 280 and gd_ai["t_npc"] == -280 and res_ai.get("folk_credit", {}).get("c_seat") == 280
          and mil.tier_retinue_pct_of(st_ai, "t_npc") == 50, str((ho1, gd_ai, res_ai, st_ai)))
    ho2 = ra._npc_host(None, dict(h_base, fighting=True, net=0, gold=1720))
    check("NPC fighting solvent Duke targets 100% standing retinue",
          ho2["spent"] == 140 and mil.tier_retinue_pct_of(st_ai, "t_npc") == 100, str((ho2, st_ai)))
    t_broke, gd_b, res_b = {"t_npc": {"id": "t_npc", "tier": "Duke", "gold": 50}}, {"t_npc": 0}, {}
    ho3 = ra._npc_host(None, dict(h_base, titles=t_broke, gold_delta=gd_b, res=res_b, fighting=True, net=0, gold=50))
    check("NPC fighting short-pay conserves partial coin and adds shortfall to top['_wshort']",
          ho3["spent"] == 50 and gd_b["t_npc"] == -50 and res_b.get("folk_credit", {}).get("c_seat") == 50
          and t_broke["t_npc"].get("_wshort") == 230, str((ho3, gd_b, res_b, t_broke)))


def main():
    print("=== military probe (Finances II P4a) ===")
    section_a()
    section_b()
    section_d()
    section_e()
    section_f()

    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        pid, tid, tier = section_c(conn)
        section_g(conn, tid, tier)
        section_h(conn, pid, tid, tier)
        section_i(conn, pid, tid, tier)
    finally:
        del conn
        db.close()

    from db.probe_harness import assert_single_identity
    assert_single_identity()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
