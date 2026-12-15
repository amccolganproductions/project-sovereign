"""Scarcity P3 probe (db/wants_probe.py) - wants and prosperity, the two domestic luxuries and
the court's table (scarcity v2.5). Verifies:

A. pure rolls - named wants (1-2 for towns, none for villages, keyed and replayable), the yearly
   drift (~1 in 4), the x3 demand and target of a named want (even under the luxury floor), the
   comfort demand, the render modifier (boon only, +5% / +10%, none in dearth, clamped), the
   vineyard land rule, hunting lodge and vineyard seeded at level 0 (one each, no duplicates).
B. the pull - a county that craves a good prices it dearer and `wanted_goods` lists it, which is
   what the merchants rank on.
C. weekly history - comforts and named wants keep a four-week history ("met in 2 of the last 4").
D. the month - unrest -1 (comforts) / -2 (a named want), extra growth, the render modifier,
   nothing in dearth, replay-safe; yearly wants are stamped (replay no-op, catch-up).
E. the court eats - lean draws nothing, customary draws ale and cloth, lordly adds wine, spices and
   winter furs; a short luxury is bought at 1.5x or the renown is forfeit; replay-safe; no coin made.
H. prosperous commons buy more (v2.19 item 5) - the folk's purse above their reserve (people x
   FOLK_D_PER_HEAD) lifts their household, comfort and luxury demand smoothly and without a cap,
   under it no luxury is wanted; a rich county prices cloth and wine dearer (the merchants' pull)
   and draws more of them from its store in a week than the same county at its reserve.
F. the world - a seeded world's wants and sites, the Stores payload and the Economy map payload,
   the lodge and vineyard works, and two real months (the +10% wants modifier shows in the folk's wage, not the render).

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe wants_probe
"""
import copy
import datetime
import io
import math
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="wants_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    opened = []
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "wants_probe"))
            opened.append((db, conn))
            ph.assert_single_identity()
            section_a()
            section_b()
            section_c()
            section_h()
            section_d(conn)
            section_e()
            st = section_f(conn)
            section_g(work, src, opened)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        for db, conn in opened:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


# ---------------------------------------------------------------------------
# A. pure
# ---------------------------------------------------------------------------

def section_a():
    from db import econ_catalog as ec
    print("A. pure rolls")

    ids = [f"cty_{i}" for i in range(400)]
    check("A1 a village-sized county craves nothing",
          all(ec.roll_named_wants(c, 1066, 560) == [] for c in ids[:50]))
    towns = [ec.roll_named_wants(c, 1066, 900) for c in ids]
    cities = [ec.roll_named_wants(c, 1066, 2000) for c in ids]
    check("A2 every town craves 1 or 2 luxuries, all of them luxuries",
          all(1 <= len(w) <= 2 and all(g in ec.LUXURY_GOODS for g in w) for w in towns))
    two_t = sum(1 for w in towns if len(w) == 2) / len(ids)
    two_c = sum(1 for w in cities if len(w) == 2) / len(ids)
    check("A3 about 40% of towns crave two, about 70% of cities",
          0.30 <= two_t <= 0.50 and 0.60 <= two_c <= 0.80, f"town {two_t:.2f} city {two_c:.2f}")
    firsts = {}
    for w in towns:
        for g in w:
            firsts[g] = firsts.get(g, 0) + 1
    check("A4 every luxury is craved by someone (wine, furs, spices all spread)",
          set(firsts) == set(ec.LUXURY_GOODS) and min(firsts.values()) > 40, str(firsts))
    check("A5 the roll is keyed: the same county and year give the same wants",
          towns == [ec.roll_named_wants(c, 1066, 900) for c in ids])

    # the yearly drift: ~1 in 4 of single wants change, and only to a luxury not already held
    changed = held_same = 0
    ok_new = True
    for c in ids:
        cur = ec.roll_named_wants(c, 1066, 900)
        nxt = ec.drift_named_wants(c, 1067, cur, 900)
        if sorted(nxt) != sorted(cur):
            changed += 1
        else:
            held_same += 1
        if len(set(nxt)) != len(cur):
            ok_new = False
    frac = changed / len(ids)
    check("A6 the drift changes about 1 in 4 counties' wants a year",
          0.12 <= frac <= 0.45, f"changed {frac:.2f}")
    check("A7 a drifted county never holds a good twice and keeps its count", ok_new)
    check("A8 the drift is keyed (same inputs, same wants)",
          ec.drift_named_wants("cty_7", 1070, ["wine_cask"], 900)
          == ec.drift_named_wants("cty_7", 1070, ["wine_cask"], 900))
    check("A9 a county that fell under the keep floor loses its wants; one that grew rolls afresh",
          ec.drift_named_wants("cty_7", 1067, ["wine_cask"], ec.LUX_WANT_KEEP_PEOPLE - 1) == []
          and ec.drift_named_wants("cty_7", 1067, [], 900) == ec.roll_named_wants("cty_7", 1067, 900)
          and ec.drift_named_wants("cty_7", 1067, ["wine_cask"], 500) != [])

    # x3 demand and target
    base = ec.weekly_nonfood_demand(900, 90)
    wanted = ec.weekly_nonfood_demand(900, 90, wants=("furs_bale",))
    check("A10 a named want triples that good's demand and no other",
          abs(wanted["furs_bale"] - 3.0 * base["furs_bale"]) < 1e-9
          and abs(wanted["wine_cask"] - base["wine_cask"]) < 1e-9
          and abs(wanted["spice_box"] - base["spice_box"]) < 1e-9)
    small_base = ec.weekly_nonfood_demand(400, 40)
    small_want = ec.weekly_nonfood_demand(400, 40, wants=("spice_box",))
    check("A11 a craved luxury is demanded even under the luxury floor, and only that one",
          small_base.get("spice_box", 0.0) == 0.0 and small_want["spice_box"] > 0.0
          and small_want.get("wine_cask", 0.0) == 0.0)
    t_base = ec.raw_target("furs_bale", 900, 90)
    t_want = ec.raw_target("furs_bale", 900, 90, wants=("furs_bale",))
    check("A12 the target of a craved good is x3 (so is its price pull)",
          abs(t_want - 3.0 * t_base) < 1e-9 and t_base > 0.0, f"{t_base} {t_want}")
    check("A13 the catalog target helpers carry the wants through",
          abs(ec.target_for_good("furs_bale", 900, 90, wants=("furs_bale",)) - t_want) < 1e-9
          and abs(ec.targets_for_county(900, 90, wants=("furs_bale",))["furs_bale"] - t_want) < 1e-9)

    check("A14 comfort demand: bread, ale and salt fish only",
          all(ec.comfort_week_demand(g, 900) > 0.0 for g in ec.COMFORT_GOODS)
          and ec.comfort_week_demand("grain_sack", 900) == 0.0
          and ec.comfort_week_demand("ale_cask", 0) == 0.0)

    rm = ec.render_mod_of
    check("A15 the render modifier: nothing unmet, +5% for a named want, +10% for all",
          rm(0, False, ec.BAND_ENOUGH) == 0.0 and rm(1, False, ec.BAND_ENOUGH) == 0.05
          and rm(2, True, ec.BAND_PLENTY) == 0.10 and rm(0, True, ec.BAND_ENOUGH) == 0.10)
    check("A16 none in dearth or famine, and never above +/-10% or below zero for want of a want",
          rm(2, True, ec.BAND_DEARTH) == 0.0 and rm(1, False, ec.BAND_FAMINE) == 0.0
          and all(-0.10 <= rm(n, a, b) <= 0.10
                  for n in (0, 1, 2, 9) for a in (False, True) for b in ec.FOOD_BANDS))

    south_low = {"north_frac": 0.1, "elevation": 0.1}
    check("A17 the vineyard rule: warm southern low land only",
          not ec.vine_land({"north_frac": 0.9, "elevation": 0.1}, "c1")
          and not ec.vine_land({"north_frac": 0.1, "elevation": 0.8}, "c1")
          and not ec.vine_land(None, "c1")
          and 0.65 <= sum(1 for i in range(400) if ec.vine_land(south_low, f"c{i}")) / 400 <= 0.95)

    # seeding: lodge for forest, vineyard for warm land, level 0, one each
    def vil(sid, **flags):
        return {"id": sid, "type": "Village", "blob": {"kind": "Village", **flags}}
    forest2 = [vil("v1", has_forest=True), vil("v2", has_forest=True, has_river=True)]
    rows = ec.seed_industries("cx", forest2, {}, (), [])
    lodges = [r for r in rows if r["kind"] == "hunting_lodge"]
    check("A18 a forest county seeds exactly one hunting lodge, level 0, no vineyard",
          len(lodges) == 1 and lodges[0]["level"] == 0
          and not any(r["kind"] == "vineyard" for r in rows), str(rows))
    cabin = {"id": "hc", "name": "Hunter's Cabin", "blob": {"charter_subcategory": "Hunter's Cabin"}}
    rows2 = ec.seed_industries("cx", forest2, {}, (), [cabin, dict(cabin, id="hc2")])
    check("A19 Hunter's Cabins in the wild add no second lodge row",
          sum(1 for r in rows2 if r["kind"] == "hunting_lodge") == 1)
    rows3 = ec.seed_industries("cx", [vil("v9", has_plains=True)], {}, (), [cabin])
    check("A20 a Hunter's Cabin alone still makes the county's lodge site (a potential)",
          [r["level"] for r in rows3 if r["kind"] == "hunting_lodge"] == [0])
    rows4 = ec.seed_industries("cx", [vil("v9", has_plains=True)], {}, (), [], warm_land=True)
    vin = [r for r in rows4 if r["kind"] == "vineyard"]
    check("A21 warm land seeds exactly one vineyard, level 0; cold land none",
          len(vin) == 1 and vin[0]["level"] == 0
          and not any(r["kind"] == "vineyard"
                      for r in ec.seed_industries("cx", [vil("v9", has_plains=True)], {}, (), [])))
    check("A22 Hunter's Cabin and Vineyard are their industries' faces",
          ec.kind_for_face("Hunter's Cabin") == "hunting_lodge"
          and ec.kind_for_face("Vineyard") == "vineyard"
          and ec.INDUSTRIES["vineyard"]["faces"] == ("Vineyard",)
          and ec.INDUSTRIES["hunting_lodge"]["recipes"][0][1] == {"furs_bale": 1.0}
          and ec.INDUSTRIES["vineyard"]["recipes"][0][1] == {"wine_cask": 1.0})

    from db import finance_works as fw
    check("A23 the lodge and vineyard works carry their costs (1,500d / 5 weeks, 3,000d / 8 weeks)",
          fw.WORKS["ind:hunting_lodge"]["cost_d"] == 1500 and fw.WORKS["ind:hunting_lodge"]["weeks"] == 5
          and fw.WORKS["ind:vineyard"]["cost_d"] == 3000 and fw.WORKS["ind:vineyard"]["weeks"] == 8)


# ---------------------------------------------------------------------------
# helpers for synthetic county state
# ---------------------------------------------------------------------------

def _state(**counties):
    """An in-memory econ state: {cid: dict(people=, stock=, wants=)} with no industries."""
    from db import econ
    st = econ._fill_defaults({})
    for cid, spec in sorted(counties.items()):
        c = econ.county(st, cid)
        c["stock"] = dict(spec.get("stock") or {})
        c["lux_wants"] = list(spec.get("wants") or [])
        c["wants_year"] = 1066
        people = int(spec.get("people", 1500))
        econ._PEOPLE_CACHE[cid] = (people, people // 10, False)
        econ.reprice_county(st, cid)
    return st


# ---------------------------------------------------------------------------
# B. the pull
# ---------------------------------------------------------------------------

def section_b():
    from db import econ
    print("B. the pull of a want")
    st = _state(want={"people": 1500, "stock": {"furs_bale": 5.0}, "wants": ["furs_bale"]},
                plain={"people": 1500, "stock": {"furs_bale": 5.0}})
    p_want = econ.price_d(st, "want", "furs_bale")
    p_plain = econ.price_d(st, "plain", "furs_bale")
    check("B1 a county that craves furs prices them dearer than one that does not",
          p_want > p_plain * 1.3, f"{p_want} vs {p_plain}")
    check("B2 the craving county LISTS furs as wanted (the merchants' ranking), the other does not",
          "furs_bale" in econ.wanted_goods(st, "want") and "furs_bale" not in econ.wanted_goods(st, "plain"))
    check("B3 and it is no surplus there: a stock that is a glut elsewhere is not",
          "furs_bale" not in econ.surplus_goods(st, "want"))
    st["counties"]["want"]["stock"]["furs_bale"] = 0.0
    econ.reprice_county(st, "want")
    check("B4 a stripped craving town sits near the price ceiling for it (x3.98 of base 120)",
          econ.price_d(st, "want", "furs_bale") >= int(120 * 3.9),
          str(econ.price_d(st, "want", "furs_bale")))


# ---------------------------------------------------------------------------
# H. prosperous commons buy more (v2.19 item 5)
# ---------------------------------------------------------------------------

def section_h():
    from db import econ, econ_step
    from db import econ_catalog as ec
    print("H. prosperous commons buy more")
    ph_ = econ.FOLK_D_PER_HEAD
    fp = ec.folk_prosperity
    steps = [fp(1500 * ph_ * k, 1500, ph_) for k in (1, 2, 4, 8, 16, 32, 64)]
    check("H1 the folk's means: 0 under their reserve, 1 at it, rising smoothly and without end above it "
          "(no cap: twice the reserve ~x1.35, a fortune ~x2.6 and still climbing)",
          fp(1500 * ph_ - 1, 1500, ph_) == 0.0 and steps[0] == 1.0
          and all(b > a for a, b in zip(steps, steps[1:])) and 1.3 < steps[1] < 1.4
          and 2.4 < fp(1500 * ph_ * 25, 1500, ph_) < 2.8 and fp(0, 0, ph_) == 1.0, str(steps))
    plain = ec.weekly_nonfood_demand(1500, 150, works_n=2, month=1, wants=("wine_cask",))
    rich = ec.weekly_nonfood_demand(1500, 150, works_n=2, month=1, wants=("wine_cask",), prosper=2.0)
    poor = ec.weekly_nonfood_demand(1500, 150, works_n=2, month=1, wants=("wine_cask",), prosper=0.0)
    check("H2 a folk twice as prosperous wants twice the household goods and luxuries; the arms and the works' "
          "upkeep in kind are not the households' and do not move",
          abs(rich["cloth_bolt"] - 2 * plain["cloth_bolt"]) < 1e-9 and abs(rich["wine_cask"] - 2 * plain["wine_cask"]) < 1e-9
          and abs(rich["arms_crate"] - plain["arms_crate"]) < 1e-9
          and abs(rich["stone_load"] - plain["stone_load"]) < 1e-9 and plain["stone_load"] > 0, str((plain, rich)))
    check("H3 folk under their reserve want no luxury at all (not even a craved one), but still their staples "
          "(needs never fall below the plain need)",
          poor["wine_cask"] == 0.0 and poor["furs_bale"] == 0.0
          and abs(poor["cloth_bolt"] - plain["cloth_bolt"]) < 1e-9 and abs(poor["salt_sack"] - plain["salt_sack"]) < 1e-9)
    check("H4 their comforts likewise: twice as prosperous, twice the ale; under the reserve, none afforded",
          abs(ec.comfort_week_demand("ale_cask", 1500, 2.0) - 2 * ec.comfort_week_demand("ale_cask", 1500)) < 1e-9
          and ec.comfort_week_demand("ale_cask", 1500, 0.0) == 0.0)
    stock = {"cloth_bolt": 30.0, "wine_cask": 20.0, "ale_cask": 60.0, "grain_sack": 2000.0,
             "salt_sack": 300.0, "timber_load": 300.0, "tools_crate": 300.0}
    st = _state(rich={"people": 1500, "stock": dict(stock), "wants": ["wine_cask"]},
                mid={"people": 1500, "stock": dict(stock), "wants": ["wine_cask"]},
                poor={"people": 1500, "stock": dict(stock), "wants": ["wine_cask"]})
    st["counties"]["rich"]["folk_d"] = 1500 * ph_ * 20
    st["counties"]["mid"]["folk_d"] = 1500 * ph_
    st["counties"]["poor"]["folk_d"] = 0
    for c_ in ("rich", "mid", "poor"):
        econ.reprice_county(st, c_)
    check("H5 the rich county prices cloth, wine and ale dearer at the same stock (its want is greater): the pull "
          "that sends the merchants' trains to it",
          econ.price_d(st, "rich", "cloth_bolt") > econ.price_d(st, "mid", "cloth_bolt")
          and econ.price_d(st, "rich", "wine_cask") > econ.price_d(st, "mid", "wine_cask")
          and econ.price_d(st, "rich", "ale_cask") >= econ.price_d(st, "mid", "ale_cask")
          and econ.target_of(st, "poor", "wine_cask") < econ.target_of(st, "mid", "wine_cask"),
          str({c_: (econ.price_d(st, c_, "cloth_bolt"), econ.price_d(st, c_, "wine_cask")) for c_ in st["counties"]}))
    d0 = datetime.date(1067, 3, 3)
    econ_step.week_step(None, st, {}, d0.toordinal(), d0)
    used = {c_: {g: st["counties"][c_]["flow"][g][1] for g in ("cloth_bolt", "wine_cask")} for c_ in st["counties"]}
    nf = {c_: float(st["counties"][c_]["folk_acc"]["nf"]) for c_ in st["counties"]}
    check("H6 in a week the rich county draws more cloth and wine from its store than the same county at its "
          "reserve, and the poor one no wine at all - more wares sold, more market dues to the lord",
          used["rich"]["cloth_bolt"] > used["mid"]["cloth_bolt"] and used["rich"]["wine_cask"] > used["mid"]["wine_cask"]
          and used["poor"]["wine_cask"] == 0.0 and nf["rich"] > nf["mid"] > nf["poor"], str((used, nf)))


# ---------------------------------------------------------------------------
# C. weekly history
# ---------------------------------------------------------------------------

def _weeks(st, cid, plan, d0=datetime.date(1067, 3, 3)):
    """Run one week_step per plan entry; each entry is a dict of stock to set BEFORE the week."""
    from db import econ_step
    d_ord = d0.toordinal()
    for i, stock in enumerate(plan):
        st["counties"][cid]["stock"] = {g: float(u) for g, u in stock.items()}
        d = d0 + datetime.timedelta(days=7 * i)
        econ_step.week_step(None, st, {}, d.toordinal(), d)


def section_c():
    from db import econ_step
    from db import econ_catalog as ec
    print("C. weekly history")
    full = {"bread_batch": 300.0, "ale_cask": 300.0, "fish_barrel": 300.0, "wine_cask": 100.0,
            "furs_bale": 40.0, "grain_sack": 400.0, "timber_load": 300.0, "salt_sack": 300.0,
            "cloth_bolt": 300.0, "tools_crate": 300.0}
    empty = {"grain_sack": 400.0}
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [full] * 4)
    w = econ_step.wants_status(st["counties"]["t"])
    check("C1 four stocked weeks: comforts met, the craved wine met",
          w["comforts"]["met"] and w["luxuries_met"] == 1 and w["luxuries"][0]["good"] == "wine_cask"
          and all(it["met"] for it in w["comforts"]["items"]), str(w))
    check("C2 only the craved luxury is tracked (furs, uncraved, keep no history)",
          "furs_bale" not in (st["counties"]["t"].get("wm_hist") or {}))

    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [empty] * 4)
    w = econ_step.wants_status(st["counties"]["t"])
    check("C3 four bare weeks: comforts unmet, wine unmet, not all-met",
          not w["comforts"]["met"] and w["luxuries_met"] == 0 and not w["all_met"], str(w))

    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [full, full, empty, empty])
    w = econ_step.wants_status(st["counties"]["t"])
    check("C4 met in 2 of the last 4 weeks counts as met",
          w["comforts"]["met"] and w["luxuries_met"] == 1, str(w))
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [full, empty, empty, empty])
    w = econ_step.wants_status(st["counties"]["t"])
    check("C5 met in only 1 of the last 4 does not",
          not w["comforts"]["met"] and w["luxuries_met"] == 0, str(w))

    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    two = dict(full, fish_barrel=0.0)          # an inland town: no salt fish, ale and bread yes
    _weeks(st, "t", [two] * 4)
    w = econ_step.wants_status(st["counties"]["t"])
    check("C6 two comforts of three suffice (a want no road can meet must not block the boon)",
          w["comforts"]["met"] and not w["comforts"]["items"][2]["met"], str(w["comforts"]))
    one = dict(full, fish_barrel=0.0, ale_cask=0.0)
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [one] * 4)
    check("C7 one of three does not", not econ_step.wants_status(st["counties"]["t"])["comforts"]["met"])

    st = _state(t={"people": 1500, "wants": ["wine_cask", "furs_bale"]})
    _weeks(st, "t", [full] * 4)
    w = econ_step.wants_status(st["counties"]["t"])
    check("C8 every craved luxury must be met for all-met; the staples (default met) and comforts too",
          w["luxuries_met"] == 2 and w["all_met"] and w["needs"]["met"] == 4, str(w))
    st = _state(t={"people": 1500, "wants": ["wine_cask", "furs_bale"]})
    _weeks(st, "t", [dict(full, furs_bale=0.0)] * 4)
    w = econ_step.wants_status(st["counties"]["t"])
    check("C9 one craved luxury unmet: a named want is met, but not all-met",
          w["luxuries_met"] == 1 and not w["all_met"], str(w))
    st = _state(t={"people": 1500, "wants": []})
    _weeks(st, "t", [full] * 4)
    check("C10 a county with no named want is never all-met (the full ladder is the town's)",
          not econ_step.wants_status(st["counties"]["t"])["all_met"])

    # the half-supplied rule: a luxury stock of a third of the (tripled) weekly demand is not met
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    dem = ec.weekly_nonfood_demand(1500, 150, wants=("wine_cask",))["wine_cask"]
    _weeks(st, "t", [dict(full, wine_cask=0.3 * dem)] * 4)
    check("C11 under half the craving's weekly demand on the shelf is unmet",
          econ_step.wants_status(st["counties"]["t"])["luxuries_met"] == 0)
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [dict(full, wine_cask=0.6 * dem)] * 4)
    check("C12 over half is met",
          econ_step.wants_status(st["counties"]["t"])["luxuries_met"] == 1)

    # the week guard: a replayed week adds no bit
    st = _state(t={"people": 1500, "wants": ["wine_cask"]})
    _weeks(st, "t", [full])
    bits = dict(st["counties"]["t"]["wm_hist"])
    d = datetime.date(1067, 3, 3)
    econ_step.week_step(None, st, {}, d.toordinal(), d)
    check("C13 a replayed week is a no-op for the histories", st["counties"]["t"]["wm_hist"] == bits)


# ---------------------------------------------------------------------------
# D. the month
# ---------------------------------------------------------------------------

def section_d(conn):
    from db import econ, econ_catalog as ec, econ_step, manpower as mp
    print("D. the month")
    w_ord, w_date = econ.world_date(conn)
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, today_ord=w_ord, d=w_date)
    mst0 = mp.load_state(conn)
    mp.ensure_all(conn, mst0)
    tmap = econ_step._county_titles_map(conn)
    cands = [cid for cid in sorted(tmap)
             if cid in st0["counties"] and cid in (mst0.get("counties") or {})]
    if not cands:
        check("D0 a county with a Count title exists", False)
        return
    cid = max(cands, key=lambda k: (int(mst0["counties"][k].get("total") or 0), k))
    tid = tmap[cid]
    total0 = int(mst0["counties"][cid].get("total") or 0)
    check("D0 the test county is a town-sized one", total0 >= ec.LUXURY_MIN_PEOPLE, f"{total0}")
    d = w_date + datetime.timedelta(days=40)
    year = d.year

    def month(comforts, named, band=ec.BAND_ENOUGH, wants=("wine_cask", "furs_bale"), replay=False):
        st = copy.deepcopy(st0)
        mst = copy.deepcopy(mst0)
        c = st["counties"][cid]
        c["band"] = band
        c["lux_wants"] = list(wants)
        c["wants_year"] = year
        c.pop("lux_met_prev", None)
        c["goods_met"] = 4
        c["econ_first"] = 1                       # the staples' grace is long past
        c["gm_hist"] = {g: 0xF for g in ec.STAPLE_GOODS}
        c["wm_hist"] = {g: (0xF if comforts else 0) for g in ec.COMFORT_GOODS}
        for g in wants:
            c["wm_hist"][g] = 0xF if named else 0
        p = mst["counties"][cid]
        p["cap"] = 10 ** 7
        p.pop("econ_month", None)
        p.pop("demo_month", None)
        p.pop("_month_grow", None)
        # F5 + economy round 2 (B, f96e58a1 / fff19efd): comforts met add births
        # (mp.COMFORT_BIRTH_BONUS) on top of BIRTH_RATE + LAND_BIRTH_BONUS * vacancy. Preset the
        # fractional carry against the exact plain rate (including vacancy, after drift and cohort
        # ageing) so the plain month sits just under a whole birth and the comfort bonus tips it
        # over - the same carry in every variant, so only the comforts differ. Give the barn
        # headroom so Pass 2/3 flight or settlement cannot clamp differently on the extra newborn.
        mp.ensure_cohorts(p)
        p_pre = copy.deepcopy(p)
        p_pre.setdefault("jobs", {})
        for q in mp.POOLS:
            p_pre["jobs"].setdefault(q, 0)
        p_pre.setdefault("target", dict(mp.DEFAULT_TARGET))
        mkey = d.strftime("%Y-%m")
        if (p_pre.get("last_month") or "") < mkey:
            mp._drift(p_pre)
        arable_b = mp.ensure_arable(conn, p_pre, cid)
        vacancy_b = 0.0 if arable_b <= 0 else max(0.0, 1.0 - float(p_pre["jobs"].get("fields", 0) or 0) / arable_b)
        mp.age_cohorts(p_pre, year)
        ad = mp.adults_of(p_pre)
        plain_rate = mp.BIRTH_RATE["enough"] + mp.LAND_BIRTH_BONUS * max(0.0, min(1.0, vacancy_b))
        plain = ad * plain_rate / 12.0
        bonus = ad * mp.COMFORT_BIRTH_BONUS / 12.0
        b_int = int(math.floor(bonus))
        b_frac = bonus - b_int
        if b_frac > 1e-6:
            p["birth_rem"] = (1.0 - (plain % 1.0) - b_frac / 2.0) % 1.0
            expect_add = b_int + 1
        else:
            p["birth_rem"] = (0.5 - (plain % 1.0)) % 1.0
            expect_add = b_int
        c["stock"] = dict(c.get("stock") or {})
        c["stock"]["grain_sack"] = max(float(c["stock"].get("grain_sack") or 0.0), 10 ** 6)
        fin = {"unrest": {tid: 50}}
        res = econ_step.month_people(conn, st, mst, fin, d)
        out = {"unrest": fin["unrest"][tid], "total": int(p["total"]), "mod": c.get("render_mod"),
               "expect_add": expect_add, "res": res, "st": st, "mst": mst, "fin": fin}
        if replay:
            before = (dict(fin["unrest"]), int(p["total"]), c.get("render_mod"))
            econ_step.month_people(conn, st, mst, fin, d)
            out["replayed_same"] = before == (dict(fin["unrest"]), int(p["total"]), c.get("render_mod"))
        return out

    none = month(False, False)
    both = month(True, True, replay=True)
    comf_only = month(True, False)
    named_only = month(False, True)
    check("D1 comforts met: unrest -1",
          comf_only["unrest"] - none["unrest"] == ec.WANT_UNREST_COMFORTS == -1,
          f"{comf_only['unrest']} vs {none['unrest']}")
    check("D2 a named want met: unrest -2",
          named_only["unrest"] - none["unrest"] == ec.WANT_UNREST_NAMED == -2,
          f"{named_only['unrest']} vs {none['unrest']}")
    check("D3 both (with the staples' own -2 on top): held by the one clamp at -4 a month, not -5",
          both["unrest"] == 50 - 4 and none["unrest"] == 50 - 2, f"{both['unrest']} vs {none['unrest']}")
    check("D4 comforts met: a few more births (F5 COMFORT_BIRTH_BONUS; a named want alone adds none)",
          comf_only["total"] - none["total"] == comf_only["expect_add"] > 0
          and named_only["total"] == none["total"],
          f"{comf_only['total']} {none['total']} {named_only['total']} expect +{comf_only['expect_add']}")
    check("D5 render modifier: none unmet, +5% for a named want, +10% when every want is met",
          none["mod"] == 0.0 and named_only["mod"] == 0.05 and both["mod"] == 0.10
          and comf_only["mod"] == 0.0,
          f"{none['mod']} {named_only['mod']} {both['mod']} {comf_only['mod']}")
    check("D6 the modifier stays inside +/-10% whatever is met",
          all(-0.10 <= m["mod"] <= 0.10 for m in (none, both, comf_only, named_only)))
    check("D7 a replayed month changes nothing", both.get("replayed_same") is True)
    one_want = month(True, True, wants=("wine_cask",))
    check("D8 with a single craving all met earns +10% too", one_want["mod"] == 0.10, str(one_want["mod"]))
    no_want = month(True, True, wants=())
    check("D9 a county with no named want earns the comfort ease only: no render modifier",
          no_want["mod"] == 0.0 and no_want["unrest"] - none["unrest"] == ec.WANT_UNREST_COMFORTS)

    for band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
        m_met = month(True, True, band=band)
        m_none = month(False, False, band=band)
        check(f"D10 in {band}: no ease and no render boon, however well the wants are met",
              m_met["unrest"] == m_none["unrest"] and m_met["mod"] == 0.0, f"{m_met['unrest']} {m_none['unrest']}")

    # the unmet costs nothing: a missing want never lowers unrest or the render below the plain figures
    check("D11 unmet wants cost nothing (unrest and render no worse than the plain month)",
          none["mod"] == 0.0 and none["unrest"] >= 0)

    # the one clamp: staples + comforts + named wants together move unrest within [-4, +3]
    def with_staples(n_met, comforts, named):
        st = copy.deepcopy(st0)
        mst = copy.deepcopy(mst0)
        c = st["counties"][cid]
        c["band"] = ec.BAND_ENOUGH
        c["lux_wants"] = ["wine_cask"]
        c["wants_year"] = year
        c["goods_met"] = n_met
        c["econ_first"] = 1
        c["gm_hist"] = {g: (0xF if i < n_met else 0) for i, g in enumerate(ec.STAPLE_GOODS)}
        c["wm_hist"] = {g: (0xF if comforts else 0) for g in ec.COMFORT_GOODS}
        c["wm_hist"]["wine_cask"] = 0xF if named else 0
        p = mst["counties"][cid]
        p["cap"] = 10 ** 7
        p.pop("econ_month", None)
        p.pop("_month_grow", None)
        fin = {"unrest": {tid: 50}}
        econ_step.month_people(conn, st, mst, fin, d)
        return fin["unrest"][tid] - 50
    check("D11a the best case (4 staples, comforts, a named want: -2-1-2) is held at -4",
          with_staples(4, True, True) == -4, str(with_staples(4, True, True)))
    check("D11b the worst case (no staples, nothing met) is GOODS_MET_UNREST[0] and never above +3",
          with_staples(0, False, False) == ec.GOODS_MET_UNREST[0]
          and with_staples(0, False, False) <= ec.WANTS_UNREST_MAX)
    check("D11c an unmet luxury adds no unrest: the same month with and without the craving differs only by the boon",
          with_staples(2, True, False) == -1 and with_staples(2, True, True) == -3)

    # tidings only for the player's county, and a changed craving is announced there
    meta = econ_step._county_meta(conn)
    is_player = bool(meta.get(cid, (cid, False))[1])
    lines = both["res"].get("tidings") or []
    check("D12 month_people returns tidings as a list of fixed narration lines",
          isinstance(lines, list) and all(isinstance(x, str) for x in lines))

    # yearly drift, stamped and replay-safe
    st = copy.deepcopy(st0)
    c = st["counties"][cid]
    c["lux_wants"] = ["wine_cask"]
    c["wants_year"] = 1066
    a1 = econ.roll_wants(st, cid, 1066, total0)
    check("D13 the same year again is a no-op", a1 == ((), ()) and c["lux_wants"] == ["wine_cask"])
    st_b = copy.deepcopy(st)
    econ.roll_wants(st, cid, 1070, total0)
    econ.roll_wants(st_b, cid, 1070, total0)
    check("D14 a world last played years ago catches up deterministically, and stamps the year",
          st["counties"][cid]["lux_wants"] == st_b["counties"][cid]["lux_wants"]
          and st["counties"][cid]["wants_year"] == 1070
          and econ.roll_wants(st, cid, 1070, total0) == ((), ()))
    st = copy.deepcopy(st0)
    st["counties"][cid].pop("wants_year", None)
    st["counties"][cid].pop("lux_wants", None)
    econ.roll_wants(st, cid, 1066, total0)
    check("D15 an older world with no record rolls its wants on the first month",
          1 <= len(st["counties"][cid]["lux_wants"]) <= 2
          and st["counties"][cid]["wants_year"] == 1066)
    # a new craving starts with a clean history
    st = copy.deepcopy(st0)
    c = st["counties"][cid]
    c["lux_wants"] = []
    c["wants_year"] = 1066
    c["wm_hist"] = {g: 0xF for g in ec.LUXURY_GOODS}
    added, _ = econ.roll_wants(st, cid, 1067, total0)
    check("D16 a good newly craved starts with an empty met history",
          all(c["wm_hist"].get(g) == 0 for g in added) and bool(added))


# ---------------------------------------------------------------------------
# E. the court eats
# ---------------------------------------------------------------------------

def section_e():
    from db import econ, econ_catalog as ec, econ_step
    print("E. the court eats")
    rich = {"ale_cask": 400.0, "cloth_bolt": 400.0, "wine_cask": 400.0, "spice_box": 400.0,
            "furs_bale": 400.0}
    heads = 35

    def draw(table, month, stock, purse=100000, scale=1.0, key=""):
        st = _state(t={"people": 1500, "stock": stock})
        res = econ_step.court_table_draw(st, "t", table, heads, month, scale=scale,
                                         purse_d=purse, month_key=key)
        return st, res

    st, res = draw("lean", 1, rich)
    check("E1 a lean table draws nothing", res["drew"] == {} and res["cost_d"] == 0
          and st["counties"]["t"]["stock"] == rich)
    st, res = draw("customary", 1, rich)
    check("E2 a customary table draws ale and cloth only, scaled by heads",
          set(res["drew"]) == {"ale_cask", "cloth_bolt"}
          and abs(res["drew"]["ale_cask"] - round(heads * 0.30, 2)) < 0.011
          and abs(res["drew"]["cloth_bolt"] - round(heads * 0.08, 2)) < 0.011
          and res["cost_d"] == 0 and not res["forfeit"], str(res))
    st, res = draw("lordly", 1, rich)
    check("E3 a lordly table in winter also draws wine, spices and furs",
          set(res["drew"]) == {"ale_cask", "cloth_bolt", "wine_cask", "spice_box", "furs_bale"}, str(res["drew"]))
    st, res = draw("lordly", 7, rich)
    check("E4 in summer no furs", "furs_bale" not in res["drew"] and "wine_cask" in res["drew"])
    st, res = draw("customary", 1, rich, scale=2.0)
    check("E5 a hall of greater means draws more",
          abs(res["drew"]["ale_cask"] - round(heads * 0.30 * 2.0, 2)) < 0.011)

    thin = {"ale_cask": 10.0, "cloth_bolt": 2.0}
    st, res = draw("customary", 1, thin)
    check("E6 the court never strips more than half a good from the county's store",
          res["drew"]["ale_cask"] <= 5.0 + 1e-9 and res["drew"]["cloth_bolt"] <= 1.0 + 1e-9
          and st["counties"]["t"]["stock"]["ale_cask"] >= 5.0 - 1e-9)
    check("E7 a short ale or cloth is simply short: nothing bought, no renown lost", res["cost_d"] == 0
          and not res["forfeit"])

    st, res = draw("lordly", 1, {"ale_cask": 400.0, "cloth_bolt": 400.0})
    check("E8 a store without luxuries: no phantom 1.5x buy — lordly name is forfeit, 0d spent",
          res["cost_d"] == 0 and res["bought"] == {} and res["forfeit"], str(res))
    check("E9 no phantom luxuries enter the county's store",
          st["counties"]["t"]["stock"].get("wine_cask", 0.0) == 0.0)
    st_cel = _state(t={"people": 1500, "stock": {"ale_cask": 400.0, "cloth_bolt": 400.0, "furs_bale": 100.0}})
    st_cel["barns"] = {"fort_t": {"wine_cask": 10.0, "spice_box": 5.0}}
    r_cel = econ_step.court_table_draw(st_cel, "t", "lordly", heads, 1, purse_d=10 ** 6, fort_id="fort_t")
    check("E9b castle cellar barn supplies wine and spices first without forfeit",
          not r_cel["forfeit"] and r_cel["cost_d"] == 0
          and econ.barn_stock(st_cel, "fort_t", "wine_cask") < 10.0
          and econ.barn_stock(st_cel, "fort_t", "spice_box") < 5.0, str(r_cel))
    st, res = draw("lordly", 1, {"ale_cask": 400.0, "cloth_bolt": 400.0}, purse=50)
    check("E10 a store lacking luxuries forfeits the lordly name and spends nothing",
          res["forfeit"] and res["cost_d"] == 0, str(res))
    st, res = draw("lordly", 1, {"ale_cask": 400.0, "cloth_bolt": 400.0}, purse=0)
    check("E11 a bare chest: forfeit, no cost", res["forfeit"] and res["cost_d"] == 0)

    st = _state(t={"people": 1500, "stock": dict(rich)})
    r1 = econ_step.court_table_draw(st, "t", "lordly", heads, 1, purse_d=10 ** 6, month_key="1067-01")
    snap = copy.deepcopy(st["counties"]["t"]["stock"])
    r2 = econ_step.court_table_draw(st, "t", "lordly", heads, 1, purse_d=10 ** 6, month_key="1067-01")
    r3 = econ_step.court_table_draw(st, "t", "lordly", heads, 2, purse_d=10 ** 6, month_key="1067-02")
    check("E12 a replayed month draws nothing twice; the next month draws again",
          r1["drew"] and not r2["drew"] and r2["cost_d"] == 0 and r3["drew"]
          and st["counties"]["t"]["stock"] != snap)
    check("E13 the court only ever removes goods: no stock rises, no coin is made",
          all(st["counties"]["t"]["stock"].get(g, 0.0) <= rich[g] + 1e-9 for g in rich)
          and r1["cost_d"] >= 0)
    st = _state(t={"people": 1500, "stock": dict(rich)})
    res = econ_step.court_table_draw(st, "nowhere", "lordly", heads, 1)
    check("E14 no seat county, no draw", res["drew"] == {} and res["cost_d"] == 0)

    # E15-E17 (v2.19 P3 + F1 live econ.price_d): the stock is the county's folk's, so the table PAYS for what it draws
    st = _state(t={"people": 1500, "stock": dict(rich)})
    p_before = {g: float(econ.price_d(st, "t", g)) for g in ("ale_cask", "cloth_bolt")}
    res = econ_step.court_table_draw(st, "t", "customary", heads, 1, purse_d=10 ** 6, price_drawn=True)
    want_d = sum(q * p_before[g] for g, q in res["drew"].items())
    check("E15 with price_drawn the draw is priced at live econ.price_d: drew_d is the pence the table owes, "
          "rounded up; the same draw without it owes nothing (the old free table)",
          res["drew_d"] > 0 and abs(res["drew_d"] - want_d) < 1.0 + 1e-6
          and econ_step.court_table_draw(_state(t={"people": 1500, "stock": dict(rich)}), "t", "customary", heads, 1,
                                         purse_d=10 ** 6)["drew_d"] == 0, f"{res['drew_d']} vs {want_d:.2f}")
    full_draw = dict(res["drew"])
    st = _state(t={"people": 1500, "stock": dict(rich)})
    res = econ_step.court_table_draw(st, "t", "customary", heads, 1, purse_d=20, price_drawn=True)
    check("E16 a chest that can pay for little draws little: the table takes only what its chest can buy",
          0 < res["drew_d"] <= 20 and all(res["drew"].get(g, 0.0) < full_draw[g] for g in full_draw), str(res))
    st = _state(t={"people": 1500, "stock": dict(rich)})
    res = econ_step.court_table_draw(st, "t", "customary", heads, 1, purse_d=0, price_drawn=True)
    check("E17 a bare chest draws nothing and owes nothing", res["drew"] == {} and res["drew_d"] == 0)

    # E18 (v2.19 P3 item 4): the wants modifier raises the workshops' OUTPUT (no wage, no render)
    from collections import defaultdict
    outs_by_mod = {}
    for mod in (0.0, 0.05, 0.10):
        st = _state(t={"people": 1500, "stock": {"wool_sack": 100.0}})
        st["counties"]["t"]["render_mod"] = mod
        made, used = defaultdict(float), defaultdict(float)
        econ_step._apply_recipe(st, "t", {"wool_sack": 1.0}, {"cloth_bolt": 1.0}, 10.0, made, used)
        outs_by_mod[mod] = (float(made["cloth_bolt"]), float(st["counties"]["t"]["stock"].get("cloth_bolt", 0.0)),
                            float(used["wool_sack"]))
    check("E18 a content county's workshops turn out more from the same inputs: +5% and +10% of the goods made, "
          "the same wool eaten, the extra wares in the folk's stock",
          outs_by_mod[0.0] == (10.0, 10.0, 10.0) and outs_by_mod[0.05] == (10.5, 10.5, 10.0)
          and outs_by_mod[0.10] == (11.0, 11.0, 10.0), str(outs_by_mod))


# ---------------------------------------------------------------------------
# F. a seeded world
# ---------------------------------------------------------------------------

def section_f(conn):
    from db import econ, econ_catalog as ec, econ_step, finance_works as fw
    print("F. a seeded world")
    w_ord, w_date = econ.world_date(conn)
    st = econ.load(conn)
    # The probe world copy may have been seeded long ago (before named wants, lodges and vineyards
    # existed); ensure_seeded is then a no-op and F tests nothing. Section F is about what a FRESH
    # seed rolls, so seed afresh in this throwaway copy.
    st["seeded_day"] = 0
    st["counties"] = {}
    econ.ensure_seeded(conn, st, today_ord=w_ord, d=w_date)
    econ.save(conn, st)
    counties = st["counties"]
    towns = [cid for cid, c in counties.items() if (econ._PEOPLE_CACHE.get(cid) or (0,))[0] >= ec.LUXURY_MIN_PEOPLE]
    small = [cid for cid in counties if cid not in towns]
    check("F1 the world has town-sized counties", bool(towns), f"{len(towns)} of {len(counties)}")
    check("F2 every town-sized county craves 1-2 luxuries, no village-only county craves any",
          all(1 <= len(counties[c].get("lux_wants") or []) <= 2 for c in towns)
          and all(not counties[c].get("lux_wants") for c in small),
          f"towns {[len(counties[c].get('lux_wants') or []) for c in towns][:12]}")
    check("F3 every record is stamped with its wants' year",
          all(int(c.get("wants_year") or 0) == w_date.year for c in counties.values()))
    from db import sites
    forged = sites.world_has_forged_sites(conn)
    lod = [(cid, i) for cid, c in counties.items() for i in c["industries"] if i["kind"] == "hunting_lodge"]
    vin = [(cid, i) for cid, c in counties.items() for i in c["industries"] if i["kind"] == "vineyard"]
    print(f"    {len(lod)} hunting-lodge sites, {len(vin)} vineyard sites in {len(counties)} counties")
    # P5 fix H4 (9daa5629): a forged world seeds one level-0 lodge row per Hunter's Cabin (each
    # carrying its site_id, replacing any forest placeholder), or at most one untagged placeholder
    # when a forest county has no cabin; an old world keeps at most one untagged lodge a county.
    # Vineyards remain at most one a county in all worlds.
    bad_lod = []
    for cid, c in counties.items():
        c_lod = [i for i in c["industries"] if i["kind"] == "hunting_lodge"]
        c_sites = sites.county_sites(conn, cid)
        is_forged_c = any(sites.has_forge_site_markers(s) for s in c_sites) if c_sites else forged
        if is_forged_c:
            cabins = {s["id"] for s in c_sites if s["kind"] == "Hunter's Cabin"}
            if cabins:
                sids = [i.get("site_id") or "" for i in c_lod]
                if not (all(sids) and len(sids) == len(cabins) and set(sids) == cabins):
                    bad_lod.append((cid, len(c_lod), len(cabins)))
            elif len(c_lod) > 1 or any(i.get("site_id") for i in c_lod):
                bad_lod.append((cid, len(c_lod), 0))
        elif len(c_lod) > 1 or any(i.get("site_id") for i in c_lod):
            bad_lod.append((cid, len(c_lod), 0))
    check("F4 every lodge and vineyard is an unbuilt potential (at most one vineyard a county; "
          "one lodge per Hunter's Cabin in forged worlds, at most one a county in old worlds)",
          all(int(i["level"]) == 0 for _c, i in lod + vin)
          and not bad_lod and len({c for c, _i in vin}) == len(vin),
          f"levels={[(c, i['kind'], i['level']) for c, i in lod + vin if int(i['level']) != 0][:6]} "
          f"bad_lod={bad_lod[:6]} vin={len(vin)}/{len({c for c, _i in vin})}")
    check("F5 the world has lodge sites (forest) and the vineyards are southern",
          len(lod) >= 1 and (len(vin) == 0 or all(
              ec.vine_land(__import__("db.weather", fromlist=["x"]).climate_table(conn)["counties"].get(c), c)
              for c, _i in vin)))
    # a craving county's target really is x3 in the live state
    cid = next((c for c in towns if counties[c].get("lux_wants")), None)
    if cid:
        g = counties[cid]["lux_wants"][0]
        saved = counties[cid]["lux_wants"]
        t_with = econ.raw_target_of(st, cid, g)
        counties[cid]["lux_wants"] = [x for x in saved if x != g]
        t_without = econ.raw_target_of(st, cid, g)
        counties[cid]["lux_wants"] = saved
        check("F6 the live target of a craved good is 3x what it would be", t_without > 0
              and abs(t_with - 3.0 * t_without) < 1e-6, f"{t_with} vs {t_without}")

    # the Stores payload
    ids = sorted(counties)[:6]
    rows = econ_step.stores_view_for_counties(conn, st, ids, d=w_date)
    check("F7 the Stores payload carries each settlement's wants: needs, comforts, luxuries",
          rows and all(set(r["wants"]) >= {"needs", "comforts", "luxuries", "all_met", "render_pct"}
                       for r in rows)
          and all(r["wants"]["needs"]["of"] == 4 and len(r["wants"]["comforts"]["items"]) == 3
                  for r in rows))
    craving = [r for r in rows if r["wants"]["luxuries"]]
    check("F8 each craved luxury is listed with its name, whether it is met and where it could be made",
          all(set(it) >= {"good", "name", "met", "site"} for r in craving for it in r["wants"]["luxuries"])
          and all(it["site"] == "" for r in craving for it in r["wants"]["luxuries"]
                  if it["good"] == "spice_box"))

    # the works: only a county the land seeded a site in can raise a lodge or a vineyard
    fw_state = {"_econ": st}
    lodge_c = lod[0][0] if lod else None
    no_lodge_c = next((c for c in sorted(counties) if all(i["kind"] != "hunting_lodge" for i in counties[c]["industries"])), None)
    vine_c = vin[0][0] if vin else None
    no_vine_c = next((c for c in sorted(counties) if all(i["kind"] != "vineyard" for i in counties[c]["industries"])), None)
    check("F8a the lodge works start only where the land seeded a site (no_site elsewhere)",
          lodge_c and no_lodge_c
          and fw.WORKS["ind:hunting_lodge"]["needs"](None, fw_state, lodge_c) is None
          and fw.WORKS["ind:hunting_lodge"]["needs"](None, fw_state, no_lodge_c) == "no_site")
    check("F8b the vineyard works likewise",
          vine_c and no_vine_c
          and fw.WORKS["ind:vineyard"]["needs"](None, fw_state, vine_c) is None
          and fw.WORKS["ind:vineyard"]["needs"](None, fw_state, no_vine_c) == "no_site")
    if lodge_c:
        st_b = copy.deepcopy(st)
        row = econ.add_industry_level(st_b, lodge_c, "hunting_lodge")
        check("F8c a finished lodge work raises the seeded site to level 1 (one row, no duplicate)",
              row["level"] == 1 and sum(1 for i in st_b["counties"][lodge_c]["industries"]
                                        if i["kind"] == "hunting_lodge") == 1)

    # the Economy map payload (KNOWN shows the craving; REAL adds whether it is met)
    try:
        import finance_api
        finance_api.configure(conn)
        out = finance_api.get_econ_map()["counties"]
        shown = {c: e for c, e in out.items() if e.get("wants")}
        print(f"    econ_map: {len(out)} counties known, {len(shown)} with wants")
        check("F9 the Economy map lists a known town's craving by good and name",
              all(w.get("good") in ec.LUXURY_GOODS and w.get("name") for e in shown.values() for w in e["wants"]))
        real = [e for e in shown.values() if e.get("tier", 0) >= 2]
        known_only = [e for e in shown.values() if e.get("tier", 0) < 2]
        check("F10 whether it is met rides only the REAL tier",
              all("met" in w for e in real for w in e["wants"])
              and all("met" not in w for e in known_only for w in e["wants"]))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("F9 the Economy map payload ran", False, str(exc))
    return st


# ---------------------------------------------------------------------------
# G. two real months on two copies of the world: the wants modifier moves the folk's wage, not the render
# ---------------------------------------------------------------------------

def _ledger_render(conn, after_day):
    """{(title, day): the render line's pence} of the accounts struck AFTER `after_day`."""
    rows = ph.rows(conn, "MATCH (l:LedgerNode {kind: 'month'}) WHERE l.day > $d "
                         "RETURN l.title_id, l.day, l.lines ORDER BY l.day, l.title_id", {"d": int(after_day)})
    import json
    out = {}
    for tid, day, lines in rows:
        for ln in json.loads(lines or "[]"):
            if str(ln.get("label", "")).startswith("Render of"):
                out[(tid, int(day))] = int(ln.get("amount") or 0)
    return out


def section_g(work, src, opened):
    from db import econ, finance_engine as fe
    print("G. a real month, with and without the wants' render")
    results = {}
    for tag, mod in (("wA", 0.10), ("wB", 0.0)):
        db, conn = ph.open_world(ph.fresh_world(work, src, tag))
        opened.append((db, conn))
        cur = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        start = (cur.date() if hasattr(cur, "date") else cur).toordinal()
        buf = io.StringIO()
        with redirect_stdout(buf):
            fe.daily_pass(conn, start, [])
            st = econ.load(conn)
            for c in st["counties"].values():
                c["render_mod"] = mod
            econ.save(conn, st)
            fe.daily_pass(conn, start + 40, [])
        out = buf.getvalue()
        bad = [ln for ln in out.splitlines() if "skipped" in ln and ("court" in ln.lower() or "econ" in ln.lower())]
        st2 = econ.load(conn)
        gold = sum(int(r[0] or 0) for r in ph.rows(
            conn, "MATCH (t:TitleNode) WHERE t.tier = 'Count' RETURN t.gold"))
        stamped = sum(1 for c in st2["counties"].values() if c.get("court_month"))
        results[tag] = {"render": _ledger_render(conn, start), "gold": gold, "stamped": stamped, "bad": bad}
    a, b = results["wA"], results["wB"]
    common = sorted(set(a["render"]) & set(b["render"]))
    print(f"    ledger render lines: {len(common)}; Count gold A {a['gold']} vs B {b['gold']}; "
          f"court stamps A {a['stamped']} B {b['stamped']}")
    check("G1 the month ran without a skipped econ step", not a["bad"] and not b["bad"],
          str(a["bad"][:2] + b["bad"][:2]))
    # G2 retired as an assertion (fix1 B1, 2026-10-25): the commons now PAY the render out of their own
    # purse, so a +10% render where they are short only moves their coin from board to render; the
    # coffers need not be fuller. The modifier's rise is G3; whether contentment should raise what the
    # commons EARN is an open design question (docs/OPEN_ITEMS.md, SCARCITY).
    print(f"INFO G2 the Counts' coffers with the +10% wants render {a['gold']} vs without {b['gold']}")
    ratios = [a["render"][k] / b["render"][k] for k in common if b["render"][k] > 100]
    # G3 (changed 10-25, user: a content county should EARN more, the lord's take should not simply
    # rise): the wants modifier no longer multiplies the RENDER. (v2.19 B: nor a wage - the works' output
    # is the folk's and pays them as it sells; a content, prosperous county earns more by buying and
    # selling more, econ.prosperity, so the settlement moves no wage whatever the modifier.)
    check("G3a the render line no longer carries the wants modifier (the same month, the same world)",
          bool(ratios) and all(0.99 <= r <= 1.01 for r in ratios), str(ratios[:4]))
    from db import econ_step, purse
    _db_x, conn_x = opened[-1]
    st_x = econ.load(conn_x)
    cmap = econ_step._county_titles_map(conn_x)
    cid_x = next((c for c in sorted(cmap) if c in st_x["counties"] and cmap[c]), None)
    wages = {}
    if cid_x:
        purse.transfer(conn_x, None, (purse.TITLE, cmap[cid_x]), 100000, "probe G3 seed")
        for tag_x, mod in (("mod", 0.10), ("none", 0.0), ("over", 0.50)):
            cx = st_x["counties"][cid_x]
            cx["render_mod"] = mod
            cx["folk_acc"] = {"va": 10000.0, "food": 0.0, "nf": 0.0}
            cx["folk_mo"] = ""
            wages[tag_x] = econ_step.settle_folk_month(conn_x, st_x, cid_x, cmap[cid_x],
                                                       f"probe-g3-{tag_x}", 1)["wage_d"]
    check("G3b no lord's chest pays the folk a wage on the works' value added, content county or not (v2.19 B: "
          "the wares are theirs and pay them when they sell)",
          bool(wages) and wages["none"] == 0 and wages["mod"] == 0 and wages["over"] == 0, str(wages))
    check("G4 the court's table drew in the household counties (court_month stamped, replay guard)",
          a["stamped"] >= 1 and b["stamped"] >= 1, f"{a['stamped']} {b['stamped']}")


if __name__ == "__main__":
    sys.exit(main())
