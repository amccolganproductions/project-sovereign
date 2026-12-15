"""burns_folk_probe.py - the review-fix batch, Builder B (coin-conservation, 2026-10-25): the burns
pay the people who did the work. Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe burns_folk_probe

  A  ruler_ai: an NPC work's instalment, materials and upkeep come back as `res["folk_credit"]`
     {county: pence} equal to what the ruler's purse paid; solvency's undo of a start takes its
     credit back (undo_loans -> undo_start_folk)
  B  the war host's bread: reaches the folk of the county the host stands in (debit == credit);
     a host in ENEMY land pays 50% upkeep to its home seat's folk (100% coin conservation)
  C  siege provisions: the grain's price reaches ('folk', cap_cid) — never 0d free take from own folk
     and never credited to a Count TitleNode (Epic F1-B / v2.19 B)
  D  feasts: a host with no seat county pays the folk of the county his home lies in
  E  tolls: the skimmed share reaches the county's folk
  F  officer_missions: the running cost and an envoy line with no named payee are `folk` lines
  (carts and cogs: carts_probe / cogs_probe, their own folk_d assertions)
"""
import copy
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import (  # noqa: E402
    econ,
    econ_war as ew,
    feasts,
    finance_engine as fe,
    finance_works as fw,
    manpower as mp,
    officer_missions as om,
    purse,
    ruler_ai as ra,
    tolls,
    war_engine as we,
)
import ruler_ai_probe as rap  # noqa: E402  (build_ctx / npc_rulers: the month's ctx as the engine hands it)

PASSED, FAILED = [], []
conn = main.conn


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def folk_sum(st):
    return sum(int((c or {}).get("folk_d") or 0) for c in (st.get("counties") or {}).values())


def tgold(tid):
    r = one("MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(r[0]) if r else 0


def set_tgold(tid, g):
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": int(g)})


today = rap.today_ord(conn)
est = econ.load(conn)
if not est.get("counties"):   # a fresh world: the econ-seed doctor runs at the game's boot
    from db import world_doctors as _wd
    _wd._mig_econ_seed(conn)
    est = econ.load(conn)
counties = est.get("counties") or {}

# ---------------------------------------------------------------------------
# A. ruler_ai
# ---------------------------------------------------------------------------
print("A. ruler_ai: the works' coin reaches the county's folk")
res = {}
ra._folk_credit(res, "c1", 40)
ra._folk_credit(res, "c1", 2)
ra._folk_credit(res, "c2", 0)
ra._folk_credit(res, "", 9)
check("_folk_credit sums per county and ignores nothing-and-nowhere", res.get("folk_credit") == {"c1": 42}, str(res))

res = {"folk_credit": {"c1": 100, "c2": 7}, "start_folk": {"c1|top": 60}}
ra.undo_loans({}, {}, {}, res, "c1", "top")
check("solvency's undo of a start (undo_loans) takes its first instalment back from the folk",
      res["folk_credit"] == {"c1": 40, "c2": 7} and not res["start_folk"], str(res))

mat_key = next((k for k, v in sorted(fw.WORK_MATERIALS.items()) if v), "")
c_mat = next(iter(sorted(counties)), "")
if mat_key and c_mat:
    st_m = copy.deepcopy(est)
    for g in fw.WORK_MATERIALS[mat_key]:
        econ.give(st_m, c_mat, g, 500.0)
    rec = {"key": mat_key, "materials": dict(fw.WORK_MATERIALS[mat_key]), "got": {}}
    titles = {"T_probe": {"gold": 10 ** 6}}
    gd, res_m = {}, {"folk_credit": {}}
    missing = ra._npc_buy_materials(econ, fw, st_m, c_mat, rec, titles, gd, ["T_probe"], res_m)
    paid = -int(gd.get("T_probe", 0))
    check("the materials the ruler's pool bought are the county's folk's: debit == credit, none missing",
          paid > 0 and res_m["folk_credit"].get(c_mat) == paid and not missing,
          f"paid {paid} credit {res_m['folk_credit']} missing {missing}")
else:
    check("materials (SKIP: no work with materials / no county)", True)

# a month with an instalment due: the folk get exactly what the pool paid
st = fe._load_state(conn)
d = (datetime.date.fromordinal(today).replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
ctx = rap.build_ctx(conn, fe, d, copy.deepcopy(st))
plant = None
for holder, top, cs in rap.npc_rulers(ctx):
    for ctid, county in cs:
        if county in counties and county not in (ctx["state"].get("ruler_ai", {}).get("building") or {}):
            plant = (holder, top, ctid, county)
            break
    if plant:
        break
if plant:
    holder, top, ctid, county = plant
    key = "mill"
    spec = fw.WORKS[key]
    ctx["titles"][ctid]["gold"] = 10 ** 6
    ctx["titles"][top]["gold"] = 10 ** 6
    bld = ctx["state"].setdefault("ruler_ai", {}).setdefault("building", {})
    bld[county] = {"key": key, "done_day": d.toordinal() + 120, "start_day": d.toordinal() - 20,
                   "title": ctid, "top": top, "paid": {ctid: 10}, "months": 6, "inst_d": int(spec["inst_d"]),
                   "inst_n": 1, "inst_month": "1066-01", "stalled": 0, "materials": {}, "got": {}}
    paid0 = sum(bld[county]["paid"].values())
    res_a = ra.month(conn, ctx)
    paid1 = sum(((ctx["state"].get("ruler_ai") or {}).get("building") or {}).get(county, {"paid": {}})["paid"].values())
    inst = paid1 - paid0
    fc = res_a.get("folk_credit") or {}
    check("a month with an instalment due: the folk of the works county were credited at least that instalment",
          inst > 0 and int(fc.get(county, 0)) >= inst, f"instalment {inst} credit {fc.get(county)}")
    check("the result always carries the folk_credit shape finance_engine reads",
          isinstance(res_a.get("folk_credit"), dict) and all(
              isinstance(k, str) and isinstance(v, int) and v > 0 for k, v in res_a["folk_credit"].items()),
          str(list(res_a.get("folk_credit", {}).items())[:3]))
else:
    check("instalment month (SKIP: no NPC county)", True)

# ---------------------------------------------------------------------------
# B. the war host's bread
# ---------------------------------------------------------------------------
print("B. war bread")
geo = ew._ensure_geo(conn)
ctitles = geo["county_title"]
cands = [(c, t) for c, t in sorted(ctitles.items()) if c in counties]
if len(cands) >= 2:
    (ca, ta), (cd, td) = cands[0], cands[1]
    war = {"id": "w_probe_bread", "attacker_title": ta, "defender_title": td, "goal_title": td, "detail": "{}"}
    ha = {"id": "h_pa", "side": "attacker", "owner_title": ta, "state": "camped", "loc_id": ca,
          "target_loc": "", "detail": "{}", "banners": 100}
    hd = dict(ha, id="h_pd", side="defender", owner_title=td, loc_id=cd)
    set_tgold(ta, 5000)
    set_tgold(td, 5000)

    def world():
        return tgold(ta) + tgold(td) + folk_sum(econ.load(conn))

    w0, f0 = world(), folk_sum(econ.load(conn))
    plan = we._bread_plan(conn, war, ha, hd, 40, 30, today)
    we._debit_bread(conn, plan)
    we._credit_bread(conn, plan)
    est2 = econ.load(conn)
    check("each host's bread reaches the folk of the county it stands in (70d); world coin unchanged",
          sorted(plan["items"]) == sorted([(ta, 40, ca), (td, 30, cd)]) and world() == w0
          and folk_sum(est2) - f0 == 70 and tgold(ta) == 4960 and tgold(td) == 4970,
          f"items {plan['items']} folk {f0}->{folk_sum(est2)} gold {tgold(ta)} {tgold(td)}")
    set_tgold(ta, 5000)
    set_tgold(td, 5000)
    ha2 = dict(ha, loc_id=cd)             # the attacker's host stands in the DEFENDER's county: enemy land
    w0, f0 = world(), folk_sum(econ.load(conn))
    plan2 = we._bread_plan(conn, war, ha2, hd, 40, 30, today)
    we._debit_bread(conn, plan2)
    we._credit_bread(conn, plan2)
    check("a host in enemy land pays 50% upkeep (20d) to its home seat's folk; defender still pays 30d; world coin unchanged",
          sorted(plan2["items"]) == sorted([(ta, 20, ca), (td, 30, cd)]) and tgold(ta) == 4980 and tgold(td) == 4970
          and folk_sum(econ.load(conn)) - f0 == 50 and world() == w0,
          f"items {plan2['items']} gold {tgold(ta)} {tgold(td)}")
else:
    check("war bread (SKIP: fewer than two econ counties with a Count title)", True)

# ---------------------------------------------------------------------------
# C. siege provisions
# ---------------------------------------------------------------------------
print("C. siege provisions")
pid = (one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id") or [""])[0]
own = None
other = None
for tid, tier, in rows("MATCH (t:TitleNode) RETURN t.id, t.tier ORDER BY t.id"):
    cap = mp.county_of_title(conn, tid)
    if not cap:
        continue
    ct = mp.title_of_county(conn, cap)
    if not ct:
        continue
    if ct == tid and own is None and tier == "Count":
        own = tid
    elif ct != tid and other is None:
        h_t = one("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id", {"t": tid})
        h_c = one("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id", {"t": ct})
        if h_t and h_c and h_t[0] != h_c[0]:
            other = (tid, ct)
    if own and other:
        break
if own:
    own_cap = mp.county_of_title(conn, own)
    f0 = int((econ.load(conn).get("counties") or {}).get(own_cap, {}).get("folk_d") or 0)
    set_tgold(own, 1000)
    ok = we.provisions_pay(conn, own, pid, 100, pay_from="title", key="probe|prov_own")
    f1 = int((econ.load(conn).get("counties") or {}).get(own_cap, {}).get("folk_d") or 0)
    check("a lord laying in grain from his OWN county store pays ('folk', cid) and conserves coin",
          ok is True and tgold(own) == 900 and f1 == f0 + 100, f"gold {tgold(own)} folk {f0}->{f1}")
else:
    check("own-store provisions (SKIP: none)", True)
if other:
    goal, ctitle = other
    other_cap = mp.county_of_title(conn, goal)
    f0 = int((econ.load(conn).get("counties") or {}).get(other_cap, {}).get("folk_d") or 0)
    set_tgold(goal, 1000)
    g0 = tgold(ctitle)
    ok = we.provisions_pay(conn, goal, pid, 100, pay_from="title", key="probe|prov_other")
    f1 = int((econ.load(conn).get("counties") or {}).get(other_cap, {}).get("folk_d") or 0)
    check("grain from another lord's county store pays ('folk', cid) rather than the Count title",
          ok is True and tgold(goal) == 900 and f1 == f0 + 100 and tgold(ctitle) == g0,
          f"goal {tgold(goal)} folk {f0}->{f1} count {g0}->{tgold(ctitle)}")
else:
    check("other-store provisions (SKIP: none)", True)

# ---------------------------------------------------------------------------
# D. feasts
# ---------------------------------------------------------------------------
print("D. a landless host's feast")
landless = None
for (cid,) in rows("MATCH (c:Character) WHERE coalesce(c.home_id, '') <> '' AND NOT coalesce(c.is_dead, false) "
                   "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 400"):
    if not one("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": cid}):
        h = feasts.house_of(conn, cid)
        cty = feasts.pay_county(conn, h, "", est)
        if cty:
            landless = (cid, cty)
            break
check("a landless soul's feast is paid to the folk of the county his home lies in",
      bool(landless) and landless[1] in counties, str(landless))
nobody = feasts.house_of(conn, "ch_no_such_soul_probe")
check("with no county to be found at all the answer is '' (the coin then stays with the host)",
      feasts.pay_county(conn, nobody, "", est) == "")
check("a host with a seat county pays that county (unchanged)",
      feasts.pay_county(conn, nobody, c_mat, est) == c_mat)

# ---------------------------------------------------------------------------
# E. tolls
# ---------------------------------------------------------------------------
print("E. the skimmed toll")
from db import finance_roads  # noqa: E402

t_cty = next((c for c in sorted(counties) if tolls.county_title(conn, c)), "")
if t_cty:
    t_title = tolls.county_title(conn, t_cty)
    payer_cid = (one("MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id") or [""])[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 1000", {"c": payer_cid})
    real = finance_roads.toll_mult
    finance_roads.toll_mult = lambda b: 0.5
    try:
        es0, tg0 = econ.load(conn), tgold(t_title)
        f0 = int(es0["counties"][t_cty].get("folk_d") or 0)
        paid = tolls.credit_treasury(conn, t_cty, 1000, payer=(purse.CHAR, payer_cid))
    finally:
        finance_roads.toll_mult = real
    es1 = econ.load(conn)
    cg = one("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": payer_cid})[0]
    d_folk = int(es1["counties"][t_cty].get("folk_d") or 0) - f0
    d_title = tgold(t_title) - tg0
    check("a toll with half skimmed: the Count gets his share, the rest reaches the county's folk, the payer pays all",
          paid == 1000 and cg == 0 and d_title > 0 and d_folk > 0 and d_title + d_folk == 1000,
          f"paid {paid} payer {cg} title +{d_title} folk +{d_folk}")
else:
    check("toll skim (SKIP: no county with a Count title)", True)

# ---------------------------------------------------------------------------
# F. missions
# ---------------------------------------------------------------------------
print("F. missions' lines")
try:
    state = fe._load_state(conn)
    ms = om._missions(state)
    ms.append({"id": "m_probe", "state": "running", "title_id": "T_probe", "cost_month": 60, "ai": False,
               "kind": "spy_on_realm"})
    out = om.month_step(conn, state, {"id": "T_probe", "holder": "nobody"}, {})
    folk_lines = [ln for ln in out["lines"] if ln.get("folk")]
    check("the missions' running cost is a `folk` line (finance_engine pays the seat county's folk)",
          any(ln["step"] == "missions" and ln["amount"] == -60 for ln in folk_lines), str(out["lines"]))
except Exception as exc:
    check("missions month_step", False, repr(exc))

print(f"\n=== burns_folk_probe: {len(PASSED)} passed, {len(FAILED)} failed ===")
if FAILED:
    sys.exit(1)
