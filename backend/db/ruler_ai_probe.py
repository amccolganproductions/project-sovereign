"""
ruler_ai_probe.py - the ruler AI (Realm Statecraft wave 3, plan 3.3; Argon
F10-F13; db/ruler_ai.py, its hooks in finance_engine, the war engine's cause
order and host_orders.ai_week). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe ruler_ai_probe

  A  the pure rules: cause weights (mean 1, fealty for the bold and ambitious
     only), reserve, arms target, works weights, the tax choice
  B  determinism: the month judged twice from the same world is identical; a
     replayed month is a no-op; perf - the AI's month <= 1 s on this world
  C  budgets by archetype: one ruler, two tempers - the greedy rational one
     hoards (no start, no arms, harsh tax), the bold ambitious one builds a war
     work and raises the arms share (five points a month)
  D  tax hysteresis: a swinging unrest never flips the rate twice in three
     months
  E  solvency: the AI's own start is undone first, then the clamp; after a
     real month (skim included) no NPC treasury is below nothing
  F  works complete on done_day through finance_works.mark_built and earn a
     render (render_adders > 0); walls raise the wall level and mint no
     garrison for an NPC
  G  host orders: an attacker beaten two to one (rational) withdraws, a rash
     one does not; a cautious defender takes stance avoid before any siege; a
     bold one does not; the player's own host is never ordered; Tier B none
  H  council swaps: <= 3 a month world-wide, each >= 4 skill better, through
     the appoint door with the caller's state (the door saves nothing itself)
  I  AI-vs-AI priced peace (flag forced on here): a losing leader at demand
     <= -40 strikes the cheapest basket the winner accepts; off by default
  J  dearth/famine & wrecks by temper (Commodities W2, C1): in-memory month
     applies econ_open_barn (compassion), nothing + hoard_in_dearth (greed),
     econ_buy_grain when treasury allows (rationality), and claims or returns
     open wrecks by temper, queuing deeds for after_commit

  SOVEREIGN_RULER_AI_DECADE=1 adds Z: war_probe's pacing decade with the
  finance month running beside the war pass (the ruler AI live), wars/yr,
  mean length and the NPC treasuries at every month end. Long (~18 min).
  SOVEREIGN_RULER_AI_OFF=1 runs it with the AI's month skipped (the control);
  SOVEREIGN_Z_LOG=<file> tees every line to a file (a native crash leaves
  the runner's pipe unread).

  THE NATIVE CRASH (B3b, 2026-10-15; OPEN, pre-existing, NOT the ruler AI):
  with ONE kuzu.Database for the whole finance+war decade the process dies
  with 0xC0000005 in _kuzu (fault offset 0x565f77) inside war_engine's
  _make_peace transaction, on the OCCUPIED_BY delete (or B3's PRISONER_OF
  read) - with the AI OFF too, and the same offset is in the event log on
  2026-10-13, before ruler_ai.py and before the statement cache. The crashed
  world replays that peace cleanly from disk, so it is in-process state:
  reopening the Database every 360 days still crashed (~220 days after a
  reopen), every 30 days did not. So the harness REOPENS EVERY 30 DAYS BY
  DEFAULT (SOVEREIGN_Z_REOPEN_DAYS, a save-and-reload: the pacing figures
  are identical - the trajectory was measured equal stride for stride), and
  SOVEREIGN_Z_REOPEN_DAYS=0 REPRODUCES THE CRASH (~day 1575 AI off, ~day
  3100 AI on). SOVEREIGN_Z_SNAPSHOT_DIR keeps the world at the last two
  reopens for a one-stride replay.
"""
import copy
import datetime
import json
import os
import sys
import time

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


def today_ord(conn):
    r = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return r[0].toordinal() if r and r[0] else datetime.date(1066, 1, 1).toordinal()


GREEDY_RATIONAL = {"boldness": -20, "compassion": -10, "greed": 60, "honour": 0,
                   "rationality": 60, "sociability": 0, "vengefulness": 0,
                   "zeal": 0, "ambition": -10}
BOLD_AMBITIOUS = {"boldness": 60, "compassion": 0, "greed": 0, "honour": 0,
                  "rationality": -20, "sociability": 0, "vengefulness": 0,
                  "zeal": 0, "ambition": 60}
EVEN = {a: 0 for a in GREEDY_RATIONAL}


class _Vals:
    """temperament.values_for patched: chosen tempers for chosen souls."""

    def __init__(self, temperament, table):
        self.t = temperament
        self.real = temperament.values_for
        self.table = table

    def __enter__(self):
        real, table = self.real, self.table

        def fake(conn, cids):
            out = real(conn, [c for c in cids if c not in table]) if cids else {}
            for c in cids:
                if c in table:
                    out[c] = dict(table[c])
            return out
        self.t.values_for = fake
        return self

    def __exit__(self, *a):
        self.t.values_for = self.real


def build_ctx(conn, fe, d, state):
    """The month's ctx exactly as finance_engine._run_month hands it to the
    ruler AI at Step 2b (the renders' gold left out: gold_delta starts at 0;
    the wages' _wages/_lights stamped on each top as Step 2 does)."""
    from db import finance_sweep as fsw
    titles, lieges, demesne = fe._bulk_world(conn)
    county_blobs = {}
    for tid, drow in demesne.items():
        if drow.get("county"):
            county_blobs[drow["county"]] = fsw._blob(drow)
    by_holder = {}
    for t in sorted(titles.values(), key=lambda t: t["id"]):
        if t["holder"]:
            by_holder.setdefault(t["holder"], []).append(t)
    for holder, held in by_holder.items():
        # Match finance_engine._run_month / ruler_ai.month (5f26c94f): tier, then greatest title id
        top = max(held, key=lambda t: (fe._TIER_ORDER.get(t["tier"], 0), t["id"]))
        tier_n = fe.fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        wages, _heads = fe._wage_quota(tier_n)
        wages += fe.herald_wage(conn, holder)       # as Step 2 bills it
        top["_wages"] = wages
        top["_lights"] = fe.fm.lighting_cost(tier_n, d.month)
    return {"titles": titles, "lieges": lieges, "demesne": demesne,
            "gold_delta": {tid: 0 for tid in titles}, "county_blobs": county_blobs,
            "module_stmts": [], "state": state, "day": d,
            "today_ord": d.toordinal()}


def npc_rulers(ctx):
    """[(holder, top_tid, [(county_title, county_loc)])] for NPC holders."""
    by = {}
    for tid in sorted(ctx["titles"]):
        t = ctx["titles"][tid]
        if t.get("holder") and not t.get("is_player"):
            by.setdefault(t["holder"], []).append(t)
    out = []
    for h, held in sorted(by.items()):
        top = max(held, key=lambda t: ({"Count": 1, "Duke": 2, "King": 3,
                                        "Emperor": 4}.get(t["tier"], 0), t["id"]))
        cs = [(t["id"], ctx["demesne"][t["id"]]["county"]) for t in held
              if t["tier"] == "Count" and t["id"] in ctx["demesne"]
              and ctx["demesne"][t["id"]].get("county")]
        out.append((h, top["id"], cs))
    return out


# ---------------------------------------------------------------------------
def section_a():
    print("A. the pure rules")
    from db import ruler_ai as ra
    from db import war_engine as we
    check("an even temper leaves every cause's p as it was",
          all(we.cause_weight(cb, EVEN, rival) == 1.0
              for cb in ("cb_holy_war", "cb_excommunicated", "cb_de_jure",
                         "cb_succession", "cb_claim", "cb_border_raid")
              for rival in (False, True)))
    check("a zealot weighs the holy war up, a worldly soul down",
          we.cause_weight("cb_holy_war", {"zeal": 60}) > 1.0
          > we.cause_weight("cb_holy_war", {"zeal": -60}))
    check("the border raid weighs vengefulness only against a rival",
          we.cause_weight("cb_border_raid", {"vengefulness": 80}, False) == 1.0
          and we.cause_weight("cb_border_raid", {"vengefulness": 80}, True) > 1.0)
    check("demand fealty: nothing for the meek, weighted for the bold and ambitious",
          we.cause_weight("cb_demand_fealty", EVEN) == 0.0
          and we.cause_weight("cb_demand_fealty", {"boldness": 60, "ambition": 0}) == 0.0
          and we.cause_weight("cb_demand_fealty", BOLD_AMBITIOUS) > 1.0)
    from db import war_catalog as wc
    check("cb_claim 0.145, cb_demand_fealty <= 0.04, cb_independence 0",
          wc.CBS["cb_claim"]["base_p"] == 0.145
          and 0 < wc.CBS["cb_demand_fealty"]["base_p"] <= 0.04
          and wc.CBS["cb_independence"]["base_p"] == 0.0)
    check("the greedy rational keep a deeper reserve than the bold",
          ra.reserve_of(GREEDY_RATIONAL, 1000) > ra.reserve_of(BOLD_AMBITIOUS, 1000),
          f"{ra.reserve_of(GREEDY_RATIONAL, 1000)} vs {ra.reserve_of(BOLD_AMBITIOUS, 1000)}")
    check("reserve months clamp to 1..8",
          ra.reserve_of({"rationality": 100, "greed": 100}, 100) == 800
          and ra.reserve_of({"rationality": -100, "greed": -100}, 100) == 100)
    check("the reserve is measured against income: a month's surplus over the "
          "household deepens it, a loss does not shrink it below the household's",
          ra.reserve_of(EVEN, 500, net=500) == 2 * ra.reserve_of(EVEN, 500)
          and ra.reserve_of(EVEN, 500, net=-300) == ra.reserve_of(EVEN, 500))
    check("and never under the realm's war chest (the war engine's own gate)",
          ra.reserve_of(EVEN, 500, chest=10 ** 5) == 10 ** 5
          and ra.war_chest_of(1000) > ra.war_chest_of(100) > 0 == ra.war_chest_of(0))
    p_g, p_e = ra.start_chance(GREEDY_RATIONAL), ra.start_chance(EVEN)
    p_m = ra.start_chance({"greed": -100, "rationality": -100, "ambition": -100})
    p_x = ra.start_chance({"greed": 100, "rationality": 100, "ambition": 100})
    check("the monthly start chance: 5..25 %, the greedy/rational/ambitious higher",
          p_m == 0.05 and p_x == 0.25 and p_m < p_e < p_g < p_x,
          f"{p_m} {p_e} {p_g} {p_x}")
    hits = sum(1 for m in range(1200)
               if ra.wants_to_build("t_probe", f"m{m}", EVEN))
    check("an even temper turns to building about one month in eight",
          0.08 <= hits / 1200.0 <= 0.16, f"{hits}/1200")
    # Knights II K10: an ordinary soul's martial is the new skill mean, 8.
    check("arms target: 10 for the even and the meek, 30 for the bold ambitious",
          ra.arms_target(EVEN, 8) == 10 and ra.arms_target(GREEDY_RATIONAL, 8) == 10
          and ra.arms_target(BOLD_AMBITIOUS, 8) == 30)
    e_g, w_g = ra.works_weights(GREEDY_RATIONAL, 8)
    e_b, w_b = ra.works_weights(BOLD_AMBITIOUS, 8)
    check("works weights: the greedy lean economic, the bold lean to war",
          e_g > w_g and w_b > e_b, f"{(e_g, w_g)} {(e_b, w_b)}")
    check("tax: harsh for the greedy at low unrest, light under a hot three months",
          ra.tax_choice(GREEDY_RATIONAL, 10, [10], 10 ** 6, 0) == "harsh"
          and ra.tax_choice(GREEDY_RATIONAL, 10, [70, 60, 55], 10 ** 6, 0) == "light"
          and ra.tax_choice({"greed": 60, "compassion": 60}, 10, [10], 10 ** 6, 0)
          == "customary")
    check("tax hysteresis: light stays light until the county is calm (mean under "
          "TAX_LIGHT_UNTIL), and a lord who relented does not squeeze again",
          ra.tax_choice(GREEDY_RATIONAL, 10, [50, 40, 30], 10 ** 6, 0, cur="light") == "light"
          and ra.tax_choice(GREEDY_RATIONAL, 10, [30, 20, 10], 10 ** 6, 0, cur="light")
          == "harsh"
          and ra.tax_choice(GREEDY_RATIONAL, 10, [30, 20, 10], 10 ** 6, 0, cur="light",
                            relented=True) == "customary"
          and ra.tax_choice(GREEDY_RATIONAL, 10, [50, 40, 30], 10 ** 6, 0) == "harsh")


def section_b(conn, fe):
    print("B. determinism, replay, perf")
    from db import ruler_ai as ra
    d0 = today_ord(conn)
    d = datetime.date.fromordinal(d0)
    d = (d.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    base_state = fe._load_state(conn)
    outs = []
    for _ in range(2):
        st = copy.deepcopy(base_state)
        ctx = build_ctx(conn, fe, d, st)
        t0 = time.time()
        res = ra.month(conn, ctx)
        dt = time.time() - t0
        outs.append((json.dumps(ctx["gold_delta"], sort_keys=True),
                     json.dumps(st.get("ruler_ai"), sort_keys=True),
                     json.dumps(st.get("tax_next"), sort_keys=True),
                     json.dumps(res["descriptors"], sort_keys=True),
                     sorted(res["blobs"]), dt, ctx, st, res))
    check("the month judged twice from the same world is identical",
          outs[0][:5] == outs[1][:5])
    n_rulers = len(outs[0][7].get("ruler_ai", {}).get("rulers") or {})
    check("every NPC ruler was judged (a focus each)", n_rulers > 0
          and all(r.get("focus") for r in outs[0][7]["ruler_ai"]["rulers"].values()),
          f"{n_rulers} rulers")
    ctx, st = outs[0][6], outs[0][7]
    gd_before = json.dumps(ctx["gold_delta"], sort_keys=True)
    res2 = ra.month(conn, ctx)
    check("a replayed month is a no-op (monotonic month cursor)",
          not res2["descriptors"] and not res2["starts"]
          and json.dumps(ctx["gold_delta"], sort_keys=True) == gd_before)
    worst = max(outs[0][5], outs[1][5])
    print(f"    the ruler AI's month: {outs[0][5]*1000:.0f} / {outs[1][5]*1000:.0f} ms "
          f"for {n_rulers} rulers")
    check("perf: the ruler AI's month <= 1 s on this world", worst <= 1.0,
          f"{worst:.2f} s")
    focus = {}
    for r in st["ruler_ai"]["rulers"].values():
        focus[r["focus"]] = focus.get(r["focus"], 0) + 1
    starts = len(outs[0][8]["starts"])
    arms = sum(1 for x in outs[0][8]["descriptors"] if x["kind"] == "arms")
    print(f"    focus spread {focus}; {starts} works started, {arms} arms moves, "
          f"{len(st.get('tax_next') or {})} tax changes queued")
    return d


def _pick_fort_ruler(conn, ctx):
    """An NPC ruler with a demesne county whose seat has a fort."""
    from db import finance_works as fw
    for holder, top, cs in npc_rulers(ctx):
        for ctid, county in cs:
            if fw._seat_fort_of(conn, county):
                return holder, top, ctid, county
    return None


def section_c(conn, fe, d):
    print("C. budgets by archetype")
    from db import ruler_ai as ra
    from db import temperament
    base_state = fe._load_state(conn)
    ctx0 = build_ctx(conn, fe, d, copy.deepcopy(base_state))
    pick = _pick_fort_ruler(conn, ctx0)
    if not pick:
        check("an NPC ruler with a fort county (SKIP: none)", True)
        return
    holder, top, ctid, county = pick
    # The month the bold ruler's keyed roll turns him to building (the start
    # is a monthly chance now): the first such month from d, the same month
    # for both tempers.
    for _i in range(48):
        if ra.wants_to_build(top, f"{d.year:04d}-{d.month:02d}", BOLD_AMBITIOUS):
            break
        d = (d + datetime.timedelta(days=32)).replace(day=1)
    check("a month the bold ruler turns to building exists",
          ra.wants_to_build(top, f"{d.year:04d}-{d.month:02d}", BOLD_AMBITIOUS),
          str(d))
    ctx0 = build_ctx(conn, fe, d, copy.deepcopy(base_state))
    t = ctx0["titles"][top]
    house = int(t.get("_wages") or 0) + int(t.get("_lights") or 0)
    # The household reserve by temper (the realm's war chest set aside here -
    # its banners zeroed - so the temper's depth shows; the chest is checked
    # on its own below).
    res_b = ra.reserve_of(BOLD_AMBITIOUS, house)
    res_g = ra.reserve_of(GREEDY_RATIONAL, house)
    print(f"    ruler {holder} ({top}); household {house}/month; reserves "
          f"bold {res_b}, greedy {res_g}")
    results = {}
    for name, vals, strength in (("greedy", GREEDY_RATIONAL, None),
                                 ("bold", BOLD_AMBITIOUS, None),
                                 ("bold_chest", BOLD_AMBITIOUS, "chest")):
        st = copy.deepcopy(base_state)
        st.setdefault("unrest", {})[ctid] = 0
        st.pop("ruler_ai", None)
        ctx = build_ctx(conn, fe, d, st)
        for t_ in ctx["titles"].values():
            t_["military_strength"] = 0
        # the same chest for both: the bold ruler can afford the walls
        holder_cs = next(cs for h, tt, cs in npc_rulers(ctx) if h == holder)
        pool = [top] + [c for c, _ in holder_cs if c != top]
        for p in pool:
            ctx["titles"][p]["gold"] = 0
        ctx["titles"][top]["gold"] = res_b + 5000
        if strength == "chest":
            # banners enough that the war engine's chest gate asks for his
            # whole treasury: nothing is spendable
            ctx["titles"][top]["military_strength"] = int(
                (res_b + 5000) / 4.0 * fe.fm.GARRISON_BANDITRY_SCALE)
        # The county's arms share starts at the people's default ten (a world
        # may carry another figure there, or on an unplayed world have not yet
        # seeded GameState.manpower_state's county rows: the check is the
        # five-point step off ten, not whatever share the picked county holds).
        from db import manpower as _mp
        _real_load = _mp.load_state

        def _load_default_arms(c_, *a_, **k_):
            ms_ = _real_load(c_, *a_, **k_)
            for _ctid, _cty in holder_cs:
                ent_ = _mp.ensure_people(c_, ms_, _cty)
                if isinstance(ent_, dict):
                    ent_.setdefault("target", {})["arms"] = 10
            return ms_
        _mp.load_state = _load_default_arms
        # The check is about TEMPER, so the holder's skill sits at the mean
        # (Knights II K10: 8) - a world soul's own martial would tilt the arms
        # target off the people's ten on its own.
        conn.execute("MATCH (c:Character {id: $h}) SET c.martial = 8",
                     {"h": holder})
        try:
            with _Vals(temperament, {holder: vals}):
                res = ra.month(conn, ctx)
        finally:
            _mp.load_state = _real_load
        mine = [s for s in res["starts"] if s["top"] == top]
        key = (st["ruler_ai"]["building"].get(county) or {}).get("key") if mine else None
        arms = [x for x in res["descriptors"] if x["kind"] == "arms" and x["top"] == top]
        results[name] = {"starts": mine, "key": key, "arms": arms,
                         "focus": st["ruler_ai"]["rulers"][top]["focus"],
                         "tax": (st.get("tax_next") or {}).get(ctid),
                         "spend": -sum(ctx["gold_delta"].get(p, 0) for p in pool)}
    g, b, bc = results["greedy"], results["bold"], results["bold_chest"]
    print(f"    greedy: {g}\n    bold:   {b}\n    bold, war chest: {bc}")
    check("the greedy rational ruler hoards: what he spends leaves his deeper "
          "reserve whole", res_g > res_b and res_b + 5000 - g["spend"] >= res_g,
          f"reserve {res_g} vs {res_b}; spent {g['spend']}")
    check("a ruler whose war chest asks for his whole treasury starts nothing",
          not bc["starts"], str(bc["starts"]))
    check("and raises no war work (a mill or a mine at most)",
          g["key"] is None or g["key"] in ra.ECON_WORKS, str(g["key"]))
    check("the greedy rational ruler raises no arms", not g["arms"], str(g["arms"]))
    check("the greedy ruler at low unrest taxes harsh next month", g["tax"] == "harsh",
          str(g["tax"]))
    check("the bold ambitious ruler builds a war work",
          bool(b["starts"]) and b["key"] in ra.WAR_WORKS, str(b["key"]))
    check("and raises the arms share five points (10 -> 15)",
          bool(b["arms"]) and all(x["pct"] == 15 for x in b["arms"]), str(b["arms"]))
    check("his focus is building; the hoarder's the treasury (or a mill)",
          b["focus"] == "building"
          and (g["focus"] == "treasury" or g["key"] in ra.ECON_WORKS),
          f"{b['focus']} / {g['focus']}")
    from db import finance_works as fw
    check("the start pays its first instalment at once (cost // months; scarcity v2.4)",
          b["key"] is not None and b["spend"] >= fw.WORKS[b["key"]]["inst_d"],
          str(b["spend"]))


def section_d(conn, fe):
    print("D. tax hysteresis")
    from db import ruler_ai as ra
    from db import temperament
    state = {}
    titles = {"t_probe_c": {"id": "t_probe_c", "name": "County of Probe",
                            "tier": "Count", "gold": 0, "holder": "c_probe_greedy",
                            "is_player": False, "military_strength": 0,
                            "_wages": 100, "_lights": 10}}
    demesne = {"t_probe_c": {"county": "loc_probe_c", "blob": "{}",
                             "Settlement": 0, "Village": 0}}
    unrest_seq = [10, 70, 70, 70, 10, 10, 10, 75, 10, 80, 10, 10, 70, 10, 10]
    rates, changes = [], []
    d = datetime.date(1070, 1, 1)
    with _Vals(temperament, {"c_probe_greedy": GREEDY_RATIONAL}):
        for i, u in enumerate(unrest_seq):
            tax = state.setdefault("tax", {})
            for tid_n, rate_n in sorted((state.get("tax_next") or {}).items()):
                tax[tid_n] = rate_n
            state["tax_next"] = {}
            state["unrest"] = {"t_probe_c": u}
            ctx = {"titles": copy.deepcopy(titles), "lieges": {}, "demesne": demesne,
                   "gold_delta": {"t_probe_c": 0}, "county_blobs": {"loc_probe_c": {}},
                   "module_stmts": [], "state": state, "day": d, "today_ord": d.toordinal()}
            ra.month(conn, ctx)
            nxt = (state.get("tax_next") or {}).get("t_probe_c")
            if nxt:
                changes.append(i)
            rates.append(tax.get("t_probe_c", "customary"))
            d = (d + datetime.timedelta(days=32)).replace(day=1)
    gaps = [b - a for a, b in zip(changes, changes[1:])]
    print(f"    unrest {unrest_seq}\n    rate   {rates}\n    changes at months {changes}")
    check("the rate does change under the swing", len(changes) >= 2, str(changes))
    check("never twice within three months", all(g >= ra.TAX_HOLD_MONTHS for g in gaps),
          str(gaps))


def section_e(conn, fe):
    print("E. solvency")
    from db import ruler_ai as ra
    titles = {"t_top": {"id": "t_top", "gold": 100, "is_player": False},
              "t_cty": {"id": "t_cty", "gold": 50, "is_player": False},
              "t_pl": {"id": "t_pl", "gold": 10, "is_player": True}}
    gold_delta = {"t_top": -600, "t_cty": -50, "t_pl": -40}   # wages, a skim, a start
    state = {"ruler_ai": {"building": {"loc_x": {"key": "walls", "top": "t_top",
                                                 "paid": {"t_top": 300}}},
                          "rulers": {"t_top": {"focus": "building"}}}}
    res = {"starts": [{"county": "loc_x", "top": "t_top", "paid": {"t_top": 300}}]}
    clamped = ra.solvency(titles, gold_delta, state, res)
    check("the AI's own start is undone first (the cost comes back)",
          "loc_x" not in state["ruler_ai"]["building"] and not res["starts"])
    check("then the clamp: the NPC chest ends at nothing, not below",
          titles["t_top"]["gold"] + gold_delta["t_top"] == 0 and "t_top" in clamped,
          str(gold_delta))
    check("a title already at nothing is left alone; the player's is not the AI's",
          gold_delta["t_cty"] == -50 and gold_delta["t_pl"] == -40, str(gold_delta))
    check("the undone start's focus falls back to the treasury",
          state["ruler_ai"]["rulers"]["t_top"]["focus"] == "treasury")

    # A real month on the world: drain a few NPC tops to nothing first, so the
    # wages would drive them under; the skim runs as it always does.
    d0 = today_ord(conn)
    fe.daily_pass(conn, d0, [])
    ctx = build_ctx(conn, fe, datetime.date.fromordinal(d0), {})
    drained = [top for _h, top, _cs in npc_rulers(ctx)][:12]
    for tid in drained:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": tid})
    d1 = (datetime.date.fromordinal(d0).replace(day=1)
          + datetime.timedelta(days=32)).replace(day=1).toordinal()
    fe.daily_pass(conn, d1, [])
    st = fe._load_state(conn)
    ran = (st.get("ruler_ai") or {}).get("last_month") == \
        datetime.date.fromordinal(d1).strftime("%Y-%m")
    check("the month ran the ruler AI (its month cursor moved)", ran,
          str((st.get("ruler_ai") or {}).get("last_month")))
    neg = rows(conn, "MATCH (t:TitleNode) OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
                     "WITH t, h WHERE t.gold < 0 AND (h IS NULL OR NOT 'Player' IN h.roles) "
                     "RETURN t.id, t.gold")
    check("after a real month no NPC treasury is below nothing", not neg, str(neg[:5]))
    return d1


def section_f(conn, fe, d1):
    print("F. AI works complete and earn renders")
    from db import ruler_ai as ra
    from db import finance_works as fw
    from db import finance_sweep as fsw
    st = fe._load_state(conn)
    d = datetime.date.fromordinal(d1)
    ctx0 = build_ctx(conn, fe, d, copy.deepcopy(st))
    mem = {}
    econ = walls = None
    for holder, top, cs in npc_rulers(ctx0):
        for ctid, county in cs:
            blob = ctx0["county_blobs"].get(county) or {}
            built = fw.works_of(blob)["built"]
            vil = int(ctx0["demesne"][ctid].get("Village") or 0)
            if econ is None and "mill" not in built and vil > 0 \
                    and not ra._needs(conn, mem, st, county, "mill", 0):
                econ = (ctid, county, "mill", vil)
            if econ is None and "mine_works" not in built \
                    and not ra._needs(conn, mem, st, county, "mine_works", 0):
                econ = (ctid, county, "mine_works", vil)
            # (a county of its own: one work at a time stands in a county, so the
            # walls are never planted in the county the mill/mine already took)
            if walls is None and "walls" not in built                     and (econ is None or county != econ[1]) \
                    and not ra._needs(conn, mem, st, county, "walls", 0) \
                    and not isinstance((st.get("military") or {}).get(ctid), dict):
                walls = (ctid, county)
        if econ and walls:
            break
    # plant two finished AI works into the store, then strike the next month
    nxt = (d + datetime.timedelta(days=32)).replace(day=1)
    bld = st.setdefault("ruler_ai", {}).setdefault("building", {})
    if econ:
        # (a work whose instalments are all in: the last has nothing owed)
        bld[econ[1]] = {"key": econ[2], "done_day": nxt.toordinal() - 3,
                        "start_day": d1, "title": econ[0], "top": econ[0],
                        "paid": {econ[0]: fw.WORKS[econ[2]]["cost_d"]}}
    if walls and walls[1] != (econ or (0, None))[1]:
        bld[walls[1]] = {"key": "walls", "done_day": nxt.toordinal() - 1,
                         "start_day": d1, "title": walls[0], "top": walls[0],
                         "paid": {walls[0]: fw.WORKS["walls"]["cost_d"]}}
    fe._save_state(conn, st)
    fe.daily_pass(conn, nxt.toordinal(), [])
    st2 = fe._load_state(conn)
    if econ:
        ctid, county, key, vil = econ
        blob = json.loads(one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob",
                              {"c": county})[0] or "{}")
        built = fw.works_of(blob)["built"]
        check(f"the AI's {key} is built on done_day, in the player's shape",
              built.get(key, {}).get("condition") == 100
              and int(built[key].get("day_done") or 0) == nxt.toordinal() - 3,
              str(built.get(key)))
        add = fsw.render_adders(conn, blob, vil, county)
        check("and it earns a render (the month's base grows)", add > 0, str(add))
        check("the building record is gone",
              county not in ((st2.get("ruler_ai") or {}).get("building") or {}))
    else:
        check("an NPC county where a mill or mine works may stand (SKIP: none)", True)
    if walls:
        ctid, county = walls
        m = (st2.get("military") or {}).get(ctid) or {}
        check("walls raise the NPC county's wall level", int(m.get("walls", 0)) >= 1,
              str(m))
        check("and mint no garrison (the NPC book's retinue is 0)",
              int(m.get("retinue", -1)) == 0, str(m))
    else:
        check("an NPC county with a fort and no walls (SKIP: none)", True)


class _HostRig:
    def __init__(self, ho, we):
        self.ho, self.we = ho, we
        self.writes = []
        self.vals = {}

    def __enter__(self):
        ho, we = self.ho, self.we
        self._s = (ho._write_detail, ho._values, ho._ruler_of, we._player_and_titles,
                   we._upkeep_quote, ho.ai_relieves)
        ho._write_detail = lambda conn, hid, det: self.writes.append((hid, det))
        ho._values = lambda conn, cid: self.vals.get(cid, {})
        ho._ruler_of = lambda conn, top: "r_" + top
        we._player_and_titles = lambda conn: ("pid", self.player_titles)
        we._upkeep_quote = lambda conn, top, banners: (10, self.broke.get(top, False))
        ho.ai_relieves = lambda conn, war, day: (False, {})
        self.player_titles = []
        self.broke = {}
        return self

    def __exit__(self, *a):
        ho, we = self.ho, self.we
        (ho._write_detail, ho._values, ho._ruler_of, we._player_and_titles,
         we._upkeep_quote, ho.ai_relieves) = self._s


def section_g(conn):
    print("G. host orders")
    from db import host_orders as ho
    from db import war_engine as we

    def war(tier="A"):
        return {"id": "war_probe_ai", "tier": tier, "attacker_title": "ta",
                "defender_title": "td", "goal_title": "td", "detail": "{}",
                "status": "raging", "started_day": 0, "score": 0}

    def host(side, banners, owner):
        return {"id": f"h_{side}", "side": side, "banners": banners, "state": "camped",
                "owner_title": owner, "detail": "{}", "loc_id": ""}
    with _HostRig(ho, we) as rig:
        rig.vals = {"r_ta": {"rationality": 30}, "r_td": {"boldness": 10}}
        wrote = ho.ai_week(conn, war(), host("attacker", 100, "ta"),
                           host("defender", 300, "td"), 500)
        kinds = [(h, d["order"]["kind"], d["order"]["stance"]) for h, d in rig.writes]
        check("a rational attacker beaten two to one withdraws",
              wrote and ("h_attacker", "withdraw", "seek") in kinds, str(kinds))
        rig.writes.clear()
        rig.vals = {"r_ta": {"rationality": -30}, "r_td": {"boldness": 10}}
        ho.ai_week(conn, war(), host("attacker", 100, "ta"), host("defender", 300, "td"), 500)
        check("a rash attacker stays in the field", not rig.writes, str(rig.writes))
        rig.vals = {"r_ta": {"rationality": 30}, "r_td": {"boldness": 10}}
        ho.ai_week(conn, war(), host("attacker", 300, "ta"), host("defender", 300, "td"), 500)
        check("an even field keeps the attacker advancing", not rig.writes)
        rig.broke = {"ta": True}
        ho.ai_week(conn, war(), host("attacker", 300, "ta"), host("defender", 300, "td"), 500)
        check("a broke chest turns a rational attacker for home",
              any(d["order"]["kind"] == "withdraw" for _h, d in rig.writes))
        rig.writes.clear()
        rig.broke = {}
        rig.vals = {"r_ta": {"rationality": -30}, "r_td": {"boldness": -60}}
        ho.ai_week(conn, war(), host("attacker", 300, "ta"), host("defender", 300, "td"), 500)
        kinds = [(h, d["order"]["kind"], d["order"]["stance"]) for h, d in rig.writes]
        check("a cautious defender takes stance avoid before any siege",
              kinds == [("h_defender", "hold", "avoid")], str(kinds))
        rig.writes.clear()
        hd = host("defender", 300, "td")
        hd["detail"] = json.dumps({"order": {"kind": "hold", "stance": "avoid",
                                             "effective_day": 1, "by": "ai"}})
        ho.ai_week(conn, war(), host("attacker", 300, "ta"), hd, 507)
        check("and is not re-ordered every week", not rig.writes, str(rig.writes))
        rig.vals = {"r_ta": {"rationality": -30}, "r_td": {"boldness": 20}}
        ho.ai_week(conn, war(), host("attacker", 300, "ta"), host("defender", 300, "td"), 500)
        check("a bold defender keeps to the field", not rig.writes, str(rig.writes))
        rig.vals = {"r_ta": {"rationality": 30}, "r_td": {"boldness": -60}}
        rig.player_titles = ["td"]
        ho.ai_week(conn, war(), host("attacker", 100, "ta"), host("defender", 300, "td"), 500)
        kinds = [h for h, _d in rig.writes]
        check("the player's own host is never ordered; the AI's facing him still is",
              kinds == ["h_attacker"], str(kinds))
        rig.writes.clear()
        rig.player_titles = []
        ho.ai_week(conn, war("B"), host("attacker", 100, "ta"), host("defender", 300, "td"), 500)
        check("Tier B wars get no orders", not rig.writes)


def section_h(conn, fe, d1):
    print("H. AI council swaps")
    from db import ruler_ai as ra
    from db import skills
    st = fe._load_state(conn)
    before_fs = one(conn, "MATCH (g:GameState) RETURN g.finance_state")[0]
    ctx = build_ctx(conn, fe, datetime.date.fromordinal(d1), {})
    rulers = [(h, top) for h, top, _cs in npc_rulers(ctx)]
    have_col = True
    try:
        from db.outfit_store import has_column
        have_col = has_column(conn, "Character", "stewardship")
    except Exception:
        pass
    # Make the steward of every NPC court the worst man for the seat.
    stewards = rows(conn, "MATCH (c:Character) WHERE c.council_of IN $r AND "
                          "coalesce(c.is_dead, false) = false RETURN c.id, c.roles, "
                          "c.council_of", {"r": [h for h, _t in rulers]})
    n_st = 0
    for cid, roles, _ru in stewards:
        if any(str(r).strip().lower() == "steward" for r in (roles or [])) and have_col:
            conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 0", {"c": cid})
            n_st += 1
    reviews = [{"kind": "council_review", "ruler": h, "top": t} for h, t in rulers]
    from db import council_engine as ce
    t0 = time.time()
    ce.appoint_candidates(conn, rulers[0][0], "steward", day=d1, state=st, cap=10 ** 6)
    t1 = time.time()
    ce.appoint_candidates(conn, rulers[0][0], "steward", day=d1, state=st, cap=10 ** 6)
    print(f"    one appoint_candidates: {(t1 - t0)*1000:.0f} ms cold, "
          f"{(time.time() - t1)*1000:.0f} ms warm")
    timing = {}

    def timed(mod, name):
        real = getattr(mod, name)

        def w(*a, **k):
            t = time.time()
            try:
                return real(*a, **k)
            finally:
                timing[name] = timing.get(name, 0.0) + time.time() - t
        setattr(mod, name, w)
        return real
    reals = [(ce, "appoint", timed(ce, "appoint")),
             (ce, "appoint_candidates", timed(ce, "appoint_candidates")),
             (skills, "skills_of", timed(skills, "skills_of"))]
    t0 = time.time()
    try:
        swaps = ra.council_swaps(conn, st, reviews, d1, datetime.date.fromordinal(d1).year)
    finally:
        for mod, name, real in reals:
            setattr(mod, name, real)
    dt = time.time() - t0
    print(f"    council timing: " + ", ".join(f"{k} {v*1000:.0f} ms"
                                               for k, v in sorted(timing.items())))
    print(f"    {n_st} stewards zeroed; {len(swaps)} swaps in {dt*1000:.0f} ms: "
          f"{[(s['ruler'][-6:], s['seat'], s['swap']) for s in swaps]}")
    check("at most COUNCIL_SWAPS_PER_MONTH (6, raised from 3 by the macro-economy "
          "acute reviews) swaps a month world-wide",
          len(swaps) <= ra.COUNCIL_SWAPS_PER_MONTH, str(len(swaps)))
    if not swaps:
        check("a swap happened (SKIP: no court held a better man)", True)
        return
    sk = skills.skills_of(conn, [s["in"] for s in swaps] + [s["out"] for s in swaps])
    ok = all(sk[s["in"]][skills.SEAT_SKILL[s["seat"]]]
             - sk[s["out"]][skills.SEAT_SKILL[s["seat"]]] >= ra.COUNCIL_SKILL_GAP
             for s in swaps)
    check("each swap seats a man >= 4 better at the seat's skill", ok)
    seated = all(any(str(r).strip().lower() == s["seat"] for r in (one(
        conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": s["in"]})[0] or []))
        for s in swaps)
    check("the new man carries the seat's role", seated)
    after_fs = one(conn, "MATCH (g:GameState) RETURN g.finance_state")[0]
    check("the door saved nothing itself (the caller's state holds the change)",
          after_fs == before_fs)
    yrs = [((st.get("ruler_ai") or {}).get("rulers") or {}).get(t, {}).get("council_year")
           for h, t in rulers]
    check("the reviewed rulers are marked for the year",
          any(y == datetime.date.fromordinal(d1).year for y in yrs))


def section_i(conn, d1):
    print("I. AI-vs-AI priced peace")
    from db import ruler_ai as ra
    from db import war_engine as we
    from db import peace_terms as pt
    ctx = we.WarContext(conn, d1)
    _pid, ptitles = we._player_and_titles(conn)
    p_tops = {ctx.realm_top(t) for t in ptitles or []}
    tops = [t for t in we._evaluators(conn)
            if ctx.realm_top(t) not in p_tops and ctx.strength(t) > 0
            and ctx.ruler_of(t)]
    pair = None
    for a in tops:
        for b in tops:
            if a != b and ctx.realm_top(a) != ctx.realm_top(b) \
                    and ctx.border_pair(a, b):
                pair = (a, b)
                break
        if pair:
            break
    if not pair:
        check("two AI realms to fight (SKIP: none)", True)
        return
    a, b = pair
    goal = ctx.border_pair(a, b)[1]
    # A cause with a main term (a raid's whole price is a sum of gold, never
    # enough for a winner at demand +50 - the AI cannot buy that peace).
    we._declare_war(conn, ctx, "cb_de_jure", a, b,
                    {"goal_title": goal, "claimant_cid": ""}, d1, [])
    war = next((w for w in we.active_wars(conn) if w["attacker_title"] == a
                and w["defender_title"] == b), None)
    if not war:
        check("the probe war was declared (SKIP: refused)", True)
        return
    score = int(we.SCORE_CAPITULATE * 0.5)        # the defender at demand -50
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging', w.score = $s",
                 {"id": war["id"], "s": score})
    war = next(w for w in we.active_wars(conn) if w["id"] == war["id"])
    check("the defender stands at demand <= -40",
          pt.demand_for(war, "defender") <= ra.AI_PEACE_DEMAND)
    saved = ra.AI_PRICED_PEACE
    try:
        ra.AI_PRICED_PEACE = False
        check("off by default: nothing is struck", not ra.peace_week(conn, war, d1 + 200, []))
        ra.AI_PRICED_PEACE = True
        baskets = ra._baskets(conn, war, "attacker")
        check("the baskets run cheapest first",
              [p for p, _b in baskets] == sorted(p for p, _b in baskets))
        struck = False
        for day in range(d1 + 200, d1 + 260, 7):
            if ra.peace_week(conn, war, day, []):
                struck = True
                break
        row = one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome",
                  {"id": war["id"]})
        check("the loser's offer is taken within a few weeks and the war ends",
              struck and row and row[0] == "ended" and row[1] == "attacker", str(row))
    finally:
        ra.AI_PRICED_PEACE = saved


def section_j(conn, fe, d1):
    print("J. dearth/famine & wrecks by temper (Commodities W2, C1)")
    from db import deeds
    from db import econ
    from db import econ_catalog as ec
    from db import econ_edicts
    from db import finance_works as fw
    from db import merchant_travel as mt
    from db import ruler_ai as ra
    from db import temperament

    check("dearth_choice: compassion -> open_barn, greed -> None, rational -> buy_grain if solvent",
          ra.dearth_choice({"compassion": 50}) == "econ_open_barn"
          and ra.dearth_choice(GREEDY_RATIONAL) is None
          and ra.dearth_choice({"greed": 50}) is None
          and ra.dearth_choice({"rationality": 50}, can_afford=True) == "econ_buy_grain"
          and ra.dearth_choice({"rationality": 50}, can_afford=False) is None)
    check("wreck_choice: greed or low compassion -> claim_wreck, else return_wreck",
          ra.wreck_choice({"greed": 50}) == "econ_claim_wreck"
          and ra.wreck_choice({"compassion": -30}) == "econ_claim_wreck"
          and ra.wreck_choice(EVEN) == "econ_return_wreck"
          and ra.wreck_choice({"compassion": 40, "greed": -20}) == "econ_return_wreck")

    base_state = fe._load_state(conn)
    d_j = (datetime.date.fromordinal(d1).replace(day=1)
           + datetime.timedelta(days=65)).replace(day=1)
    d_j_ord = d_j.toordinal()
    base_econ = econ.load(conn)
    econ.ensure_seeded(conn, base_econ, d_j_ord, d_j)

    ctx0 = build_ctx(conn, fe, d_j, copy.deepcopy(base_state))
    pick = _pick_fort_ruler(conn, ctx0)
    if not pick:
        check("an NPC ruler with a fort county for C1 (SKIP: none)", True)
        return
    holder, top, ctid, county = pick
    ruler_counties = [c for _t, c in next(cs for h, _tt, cs in npc_rulers(ctx0) if h == holder)]
    pool = [top] + [t_ for t_, _c in next(cs for h, _tt, cs in npc_rulers(ctx0) if h == holder)
                    if t_ != top]
    fort_id = fe._seat_fort(conn, top) or fw._seat_fort_of(conn, county)
    c_fort = fw._seat_fort_of(conn, county)

    # Ensure every county starts at BAND_ENOUGH and wrecks is empty so only `county` triggers C1
    for cid_k in sorted(base_econ.get("counties") or {}):
        base_econ["counties"][cid_k]["band"] = ec.BAND_ENOUGH
    base_econ["wrecks"] = {}
    base_econ["edicts"] = {}
    base_econ["deed_marks"] = {}

    hops = (mt.hop_table(conn).get("hops") or {}).get(county) or {}
    reach = [other for other, h in sorted(hops.items())
             if 0 < int(h) <= 3 and other != county and other not in ruler_counties]
    src_cid = (reach[0] if reach else
               next((c for c in sorted(base_econ["counties"]) if c not in ruler_counties), county))
    econ.give(base_econ, src_cid, "grain_sack", 800.0)
    econ.county(base_econ, src_cid)["band"] = ec.BAND_PLENTY
    econ.reprice_county(base_econ, src_cid)
    econ.save(conn, base_econ)

    # 1) Compassionate ruler in Dearth opens his barn (in memory) and queues open_granary
    st_c = copy.deepcopy(base_state)
    st_c.pop("ruler_ai", None)
    ec_c = copy.deepcopy(base_econ)
    for g in list(econ.county(ec_c, county)["stock"]):
        if ec.is_food(g):
            econ.county(ec_c, county)["stock"][g] = 0.0
    econ.county(ec_c, county)["band"] = ec.BAND_DEARTH
    econ.county(ec_c, county)["band_since"] = d_j_ord - 35
    for fid in {f for f in (fort_id, c_fort) if f}:
        b = econ.barn(ec_c, fid)
        b.clear()
        b["grain_sack"] = 120.0
    barn_before = econ.barn_food_pd(ec_c, fort_id)
    store_before = econ.food_pd(econ.county(ec_c, county)["stock"])
    disk_econ_before = one(conn, "MATCH (g:GameState) RETURN g.econ_state")[0]

    ctx_c = build_ctx(conn, fe, d_j, st_c)
    ctx_c["econ"] = ec_c
    with _Vals(temperament, {holder: {"compassion": 60, "greed": -20, "rationality": 0}}):
        res_c = ra.month(conn, ctx_c)
    barn_after = econ.barn_food_pd(ec_c, fort_id)
    store_after = econ.food_pd(econ.county(ec_c, county)["stock"])
    disk_econ_after = one(conn, "MATCH (g:GameState) RETURN g.econ_state")[0]
    queued_open = any(
        x.get("kind") == "deed" and x.get("deed_kind") == "open_granary"
        and x.get("actor_id") == holder
        for x in res_c["descriptors"]
    )
    check("compassionate NPC ruler in dearth opens his barn in memory",
          barn_after < barn_before and store_after > store_before
          and (barn_before - barn_after) == (store_after - store_before),
          f"barn {barn_before}->{barn_after}, store {store_before}->{store_after}")
    check("month() never saves econ_state to disk",
          disk_econ_after == disk_econ_before)
    check("open_granary deed is queued on descriptors for after_commit",
          queued_open, str(res_c["descriptors"]))
    ra.after_commit(conn, st_c, res_c, d_j)
    has_open_deed = any(dd.get("kind") == "open_granary"
                        for dd in deeds.deeds_of(conn, holder, limit=50))
    check("after_commit flushes and records open_granary", has_open_deed)

    # 2) Greedy ruler in Dearth does nothing; month_check finds him with hoard_in_dearth
    st_g = copy.deepcopy(base_state)
    st_g.pop("ruler_ai", None)
    ec_g = copy.deepcopy(base_econ)
    for g in list(econ.county(ec_g, county)["stock"]):
        if ec.is_food(g):
            econ.county(ec_g, county)["stock"][g] = 0.0
    econ.county(ec_g, county)["band"] = ec.BAND_DEARTH
    econ.county(ec_g, county)["band_since"] = d_j_ord - 35
    ec_g["deed_marks"] = {}
    for fid in {f for f in (fort_id, c_fort) if f}:
        b = econ.barn(ec_g, fid)
        b.clear()
        b["grain_sack"] = 500.0
    barn_g0 = econ.barn_food_pd(ec_g, fort_id)
    ctx_g = build_ctx(conn, fe, d_j, st_g)
    ctx_g["econ"] = ec_g
    for rc in ruler_counties:
        ctx_g["county_blobs"][rc] = {"works": {"active": {"key": "walls"}, "built": {}}}
    with _Vals(temperament, {holder: GREEDY_RATIONAL}):
        res_g = ra.month(conn, ctx_g)
    check("greedy NPC ruler does nothing in dearth (barn and store untouched)",
          econ.barn_food_pd(ec_g, fort_id) == barn_g0
          and econ.food_pd(econ.county(ec_g, county)["stock"]) == 0
          and all(ctx_g["gold_delta"].get(p, 0) == 0 for p in pool)
          and not any(x.get("kind") == "deed" and x.get("actor_id") == holder
                      for x in res_g["descriptors"]))
    mc_g = econ_edicts.month_check(conn, ec_g, st_g, d_j)
    has_hoard_deed = any(dd.get("kind") == "hoard_in_dearth"
                         for dd in deeds.deeds_of(conn, holder, limit=50))
    check("month_check catches the greedy NPC ruler with hoard_in_dearth",
          has_hoard_deed and bool(mc_g.get("hoard_deeds")), str(mc_g))

    # 3) Rational ruler in Dearth buys grain when treasury allows, and not when broke
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 12000", {"t": top})
    st_r = copy.deepcopy(base_state)
    st_r.pop("ruler_ai", None)
    ec_r = copy.deepcopy(base_econ)
    for g in list(econ.county(ec_r, county)["stock"]):
        if ec.is_food(g):
            econ.county(ec_r, county)["stock"][g] = 0.0
    econ.county(ec_r, county)["band"] = ec.BAND_DEARTH
    econ.county(ec_r, county)["band_since"] = d_j_ord - 35
    src_grain_0 = float(econ.county(ec_r, src_cid)["stock"].get("grain_sack", 0.0))
    ctx_r = build_ctx(conn, fe, d_j, st_r)
    ctx_r["econ"] = ec_r
    for p in pool:
        ctx_r["titles"][p]["gold"] = 12000 if p == top else 0
    for rc in ruler_counties:
        ctx_r["county_blobs"][rc] = {"works": {"active": {"key": "walls"}, "built": {}}}
    with _Vals(temperament, {holder: {"rationality": 60, "greed": 0, "compassion": 0}}):
        ra.month(conn, ctx_r)
    dst_grain_1 = float(econ.county(ec_r, county)["stock"].get("grain_sack", 0.0))
    src_grain_1 = float(econ.county(ec_r, src_cid)["stock"].get("grain_sack", 0.0))
    db_gold_after = int(one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": top})[0])
    check("rational NPC ruler buys emergency grain in memory when treasury allows",
          dst_grain_1 > 0.0 and src_grain_1 < src_grain_0
          and econ.edict_active(ec_r, county, "buy_grain", d_j_ord)
          and sum(ctx_r["gold_delta"].get(p, 0) for p in pool) < 0
          and db_gold_after == 12000,
          f"dst={dst_grain_1}, src={src_grain_0}->{src_grain_1}, gd={ctx_r['gold_delta'].get(top)}")

    st_rb = copy.deepcopy(base_state)
    st_rb.pop("ruler_ai", None)
    ec_rb = copy.deepcopy(base_econ)
    for g in list(econ.county(ec_rb, county)["stock"]):
        if ec.is_food(g):
            econ.county(ec_rb, county)["stock"][g] = 0.0
    econ.county(ec_rb, county)["band"] = ec.BAND_DEARTH
    ctx_rb = build_ctx(conn, fe, d_j, st_rb)
    ctx_rb["econ"] = ec_rb
    for p in pool:
        ctx_rb["titles"][p]["gold"] = 0
    for rc in ruler_counties:
        ctx_rb["county_blobs"][rc] = {"works": {"active": {"key": "walls"}, "built": {}}}
    with _Vals(temperament, {holder: {"rationality": 60, "greed": 0, "compassion": 0}}):
        ra.month(conn, ctx_rb)
    check("broke rational NPC ruler does not buy grain",
          float(econ.county(ec_rb, county)["stock"].get("grain_sack", 0.0)) == 0.0
          and all(ctx_rb["gold_delta"].get(p, 0) == 0 for p in pool))

    # 4) Wrecks: greedy/low-compassion claims; even/compassionate returns
    st_wc = copy.deepcopy(base_state)
    st_wc.pop("ruler_ai", None)
    ec_wc = copy.deepcopy(base_econ)
    ec_wc["wrecks"] = {
        "wreck_ai_claim": {
            "county": county,
            "goods": {"grain_sack": 10.0, "wine_cask": 4.0},
            "day": d_j_ord - 2,
            "owner_title": "",
            "bound_for": src_cid,
            "status": "open",
        }
    }
    barn_wc0 = econ.barn_food_pd(ec_wc, fort_id)
    wine_wc0 = float(econ.county(ec_wc, county)["stock"].get("wine_cask", 0.0))
    ctx_wc = build_ctx(conn, fe, d_j, st_wc)
    ctx_wc["econ"] = ec_wc
    with _Vals(temperament, {holder: {"greed": 50, "compassion": -20}}):
        res_wc = ra.month(conn, ctx_wc)
    ra.after_commit(conn, st_wc, res_wc, d_j)
    has_claim = any(dd.get("kind") == "claim_wreck"
                    for dd in deeds.deeds_of(conn, holder, limit=50))
    check("greedy/low-compassion NPC ruler claims open wreck and records claim_wreck",
          ec_wc["wrecks"]["wreck_ai_claim"]["status"] == "claimed"
          and econ.barn_food_pd(ec_wc, fort_id) > barn_wc0
          and float(econ.county(ec_wc, county)["stock"].get("wine_cask", 0.0)) > wine_wc0
          and has_claim)

    st_wr = copy.deepcopy(base_state)
    st_wr.pop("ruler_ai", None)
    ec_wr = copy.deepcopy(base_econ)
    ec_wr["wrecks"] = {
        "wreck_ai_return": {
            "county": county,
            "goods": {"wool_sack": 8.0},
            "day": d_j_ord - 2,
            "owner_title": "",
            "bound_for": src_cid,
            "status": "open",
        }
    }
    wool_wr0 = float(econ.county(ec_wr, src_cid)["stock"].get("wool_sack", 0.0))
    ctx_wr = build_ctx(conn, fe, d_j, st_wr)
    ctx_wr["econ"] = ec_wr
    with _Vals(temperament, {holder: {"greed": 0, "compassion": 30}}):
        res_wr = ra.month(conn, ctx_wr)
    ra.after_commit(conn, st_wr, res_wr, d_j)
    has_ret = any(dd.get("kind") == "return_wreck"
                  for dd in deeds.deeds_of(conn, holder, limit=50))
    check("compassionate/even NPC ruler returns open wreck and records return_wreck",
          ec_wr["wrecks"]["wreck_ai_return"]["status"] == "returned"
          and float(econ.county(ec_wr, src_cid)["stock"].get("wool_sack", 0.0)) > wool_wr0
          and has_ret)


# ---------------------------------------------------------------------------
class _Tee:
    """stdout to the console AND a file, flushed every write: a native crash
    kills the process with the runner's pipe unread, so the decade's own
    log (SOVEREIGN_Z_LOG) is the only record of the day it died on."""

    def __init__(self, stream, path):
        self.stream = stream
        self.f = open(path, "a", encoding="utf-8", buffering=1)

    def write(self, s):
        self.stream.write(s)
        self.f.write(s)
        self.f.flush()
        return len(s)

    def flush(self):
        self.stream.flush()
        self.f.flush()


def _private_mb():
    """This process's private bytes in MB (Windows; 0 elsewhere)."""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        gpmi = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        gpmi.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        gpmi(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return int(pmc.PrivateUsage // (1024 * 1024))
    except Exception:
        return 0


class _ReopenableConn:
    """A Connection the decade can close and reopen on the same world file
    (SOVEREIGN_Z_REOPEN_DAYS): every caller holds this object, the real
    kuzu Connection behind it is swapped (every 30 days by default - see
    the module docstring, THE NATIVE CRASH)."""

    def __init__(self, path):
        self.path = path
        self.db = kuzu.Database(path)
        self.real = kuzu.Connection(self.db)

    def execute(self, *a, **k):
        return self.real.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def shut(self):
        try:
            # the prepared statements die BEFORE their connection does
            self.real.__dict__.pop("_sov_stmt_cache", None)
            import gc
            gc.collect()
            self.real.close()
            self.db.close()
        except Exception:
            pass

    def reopen(self, snap_tag=None):
        self.shut()
        snap_dir = os.environ.get("SOVEREIGN_Z_SNAPSHOT_DIR")
        if snap_dir and snap_tag is not None:
            # the closed world, kept for a replay of the next stride in a
            # fresh process (the last two only)
            import glob
            import shutil
            os.makedirs(snap_dir, exist_ok=True)
            dst = os.path.join(snap_dir, f"snap_{snap_tag:06d}")
            os.makedirs(dst, exist_ok=True)
            for f in glob.glob(self.path + "*"):
                shutil.copyfile(f, os.path.join(dst, os.path.basename(f)))
            for old in sorted(glob.glob(os.path.join(snap_dir, "snap_*")))[:-2]:
                shutil.rmtree(old, ignore_errors=True)
        self.db = kuzu.Database(self.path)
        self.real = kuzu.Connection(self.db)


def section_z():
    """The decade with the finance month live (the ruler AI in it, unless
    SOVEREIGN_RULER_AI_OFF=1 - the bisect's control)."""
    if os.environ.get("SOVEREIGN_Z_LOG"):
        sys.stdout = _Tee(sys.stdout, os.environ["SOVEREIGN_Z_LOG"])
    from db import ruler_ai as rai
    print("Z. the war decade with the ruler AI "
          + ("OFF (control)" if rai.AI_OFF else "live")
          + " (finance month beside the war pass)")
    from db import war_probe as wp
    from db import war_engine as we
    from db import finance_engine as fe
    db_path = world_paths.db_file()
    pristine = wp.pacing_world_copy(db_path)
    # The AI's month, timed and counted (the gate: <= 1 s; the appetite:
    # starts per month).
    ai_stats = {"months": 0, "max_s": 0.0, "sum_s": 0.0, "starts": [],
                "clamped": 0}
    real_month = rai.month
    real_solv = rai.solvency

    def timed_month(conn_, ctx):
        t_ = time.time()
        r_ = real_month(conn_, ctx)
        dt_ = time.time() - t_
        ai_stats["months"] += 1
        ai_stats["max_s"] = max(ai_stats["max_s"], dt_)
        ai_stats["sum_s"] += dt_
        ai_stats["starts"].append(len((r_ or {}).get("starts") or []))
        return r_

    def counted_solv(titles_, gd_, st_, res_):
        n0 = len((res_ or {}).get("starts") or [])
        out_ = real_solv(titles_, gd_, st_, res_)
        ai_stats["clamped"] += len(out_ or [])
        if ai_stats["starts"]:
            ai_stats["starts"][-1] -= n0 - len((res_ or {}).get("starts") or [])
        return out_
    rai.month = timed_month
    rai.solvency = counted_solv
    pconn = _ReopenableConn(pristine)
    # 30 by default: see the module docstring (THE NATIVE CRASH); 0 = one
    # Database for the whole decade, which reproduces it.
    reopen_days = int(os.environ.get("SOVEREIGN_Z_REOPEN_DAYS", "30") or 0)
    last_open = [None]
    from db import drama_engine, death_engine
    drama_engine.ensure_schema(pconn)
    death_engine.ensure_schema(pconn)
    fe.ensure_schema(pconn)
    fe.ensure_money_scale(pconn)
    neg_months = []
    fin_errors = []
    real = we.daily_pass
    d_start = today_ord(pconn)
    fe.daily_pass(pconn, d_start, [])     # prime the finance cursor

    def both(conn_, d, events):
        if reopen_days and last_open[0] is None:
            last_open[0] = d
        if reopen_days and d - last_open[0] >= reopen_days:
            # a save and a reload: the same world on disk, a fresh Database
            # (the native crash in the peace transaction is in-process state
            # - the crashed world replays the same peace cleanly)
            conn_.reopen(snap_tag=d - d_start)
            last_open[0] = d
            print(f"    [z] database reopened at day {d - d_start}", flush=True)
        n = real(conn_, d, events)
        try:
            fe.daily_pass(conn_, d, events)
        except Exception as exc:          # a month's error must not end the run
            import traceback
            fin_errors.append((d, repr(exc)))
            traceback.print_exc()
        bad = rows(conn_, "MATCH (t:TitleNode) OPTIONAL MATCH (h:Character)-"
                          "[:HOLDS_TITLE]->(t) WITH t, h WHERE t.gold < 0 AND "
                          "(h IS NULL OR NOT 'Player' IN h.roles) RETURN t.id, t.gold")
        if bad:
            neg_months.append((d, bad[:3]))
        ws = rows(conn_, "MATCH (w:WarNode) WHERE w.started_day >= $d0 RETURN "
                         "w.status, w.started_day, w.ended_day", {"d0": d_start})
        done = [int(e) - int(s) for st_, s, e in ws if st_ == "ended" and int(e) > 0]
        try:
            wal_mb = os.path.getsize(pristine + ".wal") / 1e6
        except OSError:
            wal_mb = 0.0
        fs_len = len((one(conn_, "MATCH (g:GameState) RETURN g.finance_state")
                      or [""])[0] or "")
        print(f"    [z] day {d - d_start}: {len(ws)} wars, {len(done)} ended, mean "
              f"{(sum(done) / len(done)) if done else 0:.0f} d, neg titles {len(bad)}, "
              f"fin errors {len(fin_errors)}; AI starts {sum(ai_stats['starts'])} "
              f"(last month {ai_stats['starts'][-1] if ai_stats['starts'] else 0}), "
              f"max month {ai_stats['max_s']:.2f} s; wal {wal_mb:.1f} MB, "
              f"finance_state {fs_len // 1000} KB, private {_private_mb()} MB",
              flush=True)
        return n
    t0 = time.time()
    we.daily_pass = both
    try:
        res = wp.pacing_decade(pconn, we)
    finally:
        we.daily_pass = real
        rai.month = real_month
        rai.solvency = real_solv
    st = fe._load_state(pconn)
    focus = {}
    for r in ((st.get("ruler_ai") or {}).get("rulers") or {}).values():
        focus[r.get("focus")] = focus.get(r.get("focus"), 0) + 1
    built = 0
    by_key = {}
    for (blob,) in rows(pconn, "MATCH (l:LocationNode {type: 'County'}) RETURN l.blob"):
        try:
            b_ = ((json.loads(blob or "{}").get("works") or {}).get("built")) or {}
            built += len(b_)
            for k_ in b_:
                by_key[k_] = by_key.get(k_, 0) + 1
        except Exception:
            pass
    print(f"    works standing by kind {dict(sorted(by_key.items()))}")
    pconn.shut()
    print(f"    {res['wars_started']} wars ({res['wars_per_year']:.2f}/yr), "
          f"{res['sample_wars']} finished, mean {res['mean_days']:.1f} d, median "
          f"{res['median_days']:.0f}, end kinds {res['end_kinds']}")
    print(f"    days {res['days']}")
    print(f"    focus at the end {focus}; {built} works stand in the counties; "
          f"{time.time() - t0:.0f} s")
    s_ = ai_stats["starts"]
    if ai_stats["months"]:
        print(f"    AI: {ai_stats['months']} months, mean "
              f"{ai_stats['sum_s'] / ai_stats['months']:.3f} s, max "
              f"{ai_stats['max_s']:.3f} s; starts {sum(s_)} (month 1: "
              f"{s_[0] if s_ else 0}, first year {sum(s_[:12])}, by year "
              f"{[sum(s_[i:i + 12]) for i in range(0, len(s_), 12)]}); "
              f"titles clamped {ai_stats['clamped']}")
        check("Z the ruler AI's month <= 1 s", ai_stats["max_s"] <= 1.0,
              f"{ai_stats['max_s']:.3f}")
    check("Z wars/yr within 2..3", 2.0 <= res["wars_per_year"] <= 3.0,
          f"{res['wars_per_year']}")
    check("Z mean war length within +-25 % of 161 days",
          abs(res["mean_days"] - 161.0) <= 0.25 * 161.0, f"{res['mean_days']}")
    check("Z no NPC treasury negative at a stride's end", not neg_months,
          str(neg_months[:3]))
    check("Z every finance stride ran without an error", not fin_errors,
          str(fin_errors[:3]))


def section_k(conn, fe, d1):
    print("K. sponsored trains (scarcity v2.3): the month leaves a mandate, the weekly builds the train")
    from db import econ
    from db import ruler_ai as ra
    from db import temperament

    p_lo = ra.sponsor_chance({"greed": -100, "rationality": -100})
    p_hi = ra.sponsor_chance({"greed": 100, "rationality": 100})
    p_ev = ra.sponsor_chance(EVEN)
    check("the monthly sponsor chance: 3..30 %, 15 % for an even temper, the greedy and rational higher",
          p_lo == 0.03 and p_hi == 0.30 and abs(p_ev - 0.15) < 1e-9 and p_lo < p_ev < ra.sponsor_chance(GREEDY_RATIONAL) < p_hi,
          f"{p_lo} {p_ev} {p_hi}")
    base_state = fe._load_state(conn)
    d1 = d1 if isinstance(d1, datetime.date) else datetime.date.fromordinal(int(d1))
    d1 = (d1.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    ctx0 = build_ctx(conn, fe, d1, copy.deepcopy(base_state))
    pick = next(((h, t, cs) for h, t, cs in npc_rulers(ctx0) if cs), None)
    if not pick:
        check("an NPC ruler with a county (SKIP: none)", True)
        return
    holder, top, cs = pick
    ctid, county = cs[0]
    d = d1
    for _i in range(60):
        if ra.h01(f"ruler_ai_sponsor|{top}|{d.year:04d}-{d.month:02d}") < ra.sponsor_chance(GREEDY_RATIONAL):
            break
        d = (d + datetime.timedelta(days=32)).replace(day=1)
    mkey = f"{d.year:04d}-{d.month:02d}"
    check("a month exists in which the greedy rational ruler's keyed roll sends a train",
          ra.h01(f"ruler_ai_sponsor|{top}|{mkey}") < ra.sponsor_chance(GREEDY_RATIONAL), mkey)

    def run(rich, glut):
        st = copy.deepcopy(base_state)
        st.pop("ruler_ai", None)
        st.pop("train_mandates", None)
        ctx = build_ctx(conn, fe, d, st)
        e = econ.load(conn)
        econ.ensure_seeded(conn, e)
        for c_ in e["counties"].values():
            for g_ in list(c_["stock"]):
                c_["stock"][g_] = 0.0
        if glut:
            econ.give(e, county, "wool_sack", 3000.0)
        ctx["econ"] = e
        for t_ in ctx["titles"].values():
            t_["military_strength"] = 0
        pool = [top] + [c for c, _ in cs if c != top]
        for p in pool:
            ctx["titles"][p]["gold"] = 0
        ctx["titles"][top]["gold"] = 10 ** 6 if rich else 10
        with _Vals(temperament, {holder: GREEDY_RATIONAL}):
            ra.month(conn, ctx)
        return st, ctx

    st, ctx = run(True, True)
    m_ = (st.get("train_mandates") or {}).get(top)
    house = int(ctx["titles"][top].get("_wages") or 0) + int(ctx["titles"][top].get("_lights") or 0)
    res_ = ra.reserve_of(GREEDY_RATIONAL, house, 0, ra.war_chest_of(0))
    check("a solvent ruler with a glut in a held county, whose roll passes, leaves a mandate",
          bool(m_) and county in m_["counties"] and m_["holder"] == holder
          and m_["until"] == d.toordinal() + ra.SPONSOR_MANDATE_DAYS, str(m_))
    check("...naming his reserve and the most he may stake: what he holds above it",
          bool(m_) and m_["reserve"] >= res_ and 0 < m_["max_d"] <= 10 ** 6 - m_["reserve"] + 1,
          str(m_))
    st2, _c2 = run(True, False)
    check("no glut in a held county, no mandate", top not in (st2.get("train_mandates") or {}))
    st3, _c3 = run(False, True)
    check("a ruler with nothing above his reserve leaves no mandate",
          top not in (st3.get("train_mandates") or {}))


def section_l(conn, fe, d1):
    print("L. scarcity v2.4: the NPC pays by instalments, draws the store's materials, "
          "saves toward the best work, and a finished harbour drops the port cache")
    from db import econ
    from db import finance_works as fw
    from db import ruler_ai as ra
    from db import temperament

    base_state = fe._load_state(conn)
    d1 = d1 if isinstance(d1, datetime.date) else datetime.date.fromordinal(int(d1))
    d0 = (d1.replace(day=1) + datetime.timedelta(days=64)).replace(day=1)
    ctx0 = build_ctx(conn, fe, d0, copy.deepcopy(base_state))
    pick = next(((h, t, cs) for h, t, cs in npc_rulers(ctx0) if cs), None)
    if not pick:
        check("an NPC ruler with a county (SKIP: none)", True)
        return
    holder, top, cs = pick
    ctid, county = cs[0]
    pool = [top] + [c for c, _ in cs if c != top]

    def months_on(n):
        d = d0
        for _ in range(n):
            d = (d + datetime.timedelta(days=32)).replace(day=1)
        return d

    def rec_of(key, paid_n, **kw):
        spec = fw.WORKS[key]
        rec = {"key": key, "done_day": months_on(40).toordinal(), "start_day": d0.toordinal() - 30,
               "title": ctid, "top": top, "paid": {ctid: spec["inst_d"] * paid_n},
               "months": spec["months"], "inst_d": spec["inst_d"], "inst_n": paid_n,
               "inst_month": "1000-01", "stalled": 0, "materials": {}, "got": {}}
        rec.update(kw)
        return rec

    def run_months(st, e, n, gold=None, start=0, patch=None, wants=False):
        """n successive months from d0 + start on one state; returns [(ctx, res)]."""
        out = []
        for i in range(n):
            ctx = build_ctx(conn, fe, months_on(start + i), st)
            ctx["econ"] = e
            for t_ in ctx["titles"].values():
                t_["military_strength"] = 0
            for p in pool:
                ctx["titles"][p]["gold"] = 0
            if gold is not None:
                ctx["titles"][ctid]["gold"] = gold
            real_wants = ra.wants_to_build
            ra.wants_to_build = (lambda tid, mkey, vals: wants and tid == top)
            try:
                with _Vals(temperament, {holder: GREEDY_RATIONAL}):
                    res = ra.month(conn, ctx)
            finally:
                ra.wants_to_build = real_wants
            out.append((ctx, res))
        return out

    def fresh(rec=None, key="mine_works"):
        st = copy.deepcopy(base_state)
        st["ruler_ai"] = {"building": {county: rec} if rec else {}}
        st["npc_debt"] = {}                  # solvent: a debtor builds nothing
        e = econ.load(conn)
        c_ = econ.county(e, county)
        c_["industries"] = c_.get("industries") or []
        return st, e

    # --- L1: a three-month work pays a middle instalment on the new month, none after ------------
    inst = fw.WORKS["mine_works"]["inst_d"]
    st, e = fresh(rec_of("mine_works", 1))
    (c1, r1), (c2, r2) = run_months(st, e, 2, gold=20000)
    b = st["ruler_ai"]["building"].get(county) or {}
    check("L1 a new month spanned: the NPC pays the next instalment (2 of 3), once",
          b.get("inst_n") == 2 and sum(b.get("paid", {}).values()) == 2 * inst
          and c1["gold_delta"][ctid] <= -inst and b.get("stalled") == 0, str(b))
    check("L1 ... and the month after pays none (the last is the finish's)",
          c2["gold_delta"][ctid] > c1["gold_delta"][ctid] - 1
          and b.get("inst_n") == 2 and sum(b.get("paid", {}).values()) == 2 * inst,
          f"{c2['gold_delta'][ctid]} {b}")

    # --- L2: the finish pays the remainder, writes the work in the player's shape ----------------
    st, e = fresh(rec_of("mine_works", 2, done_day=d0.toordinal() - 1))
    (c1, r1), = run_months(st, e, 1, gold=20000)
    blob = c1["county_blobs"][county]
    built = fw.works_of(blob)["built"]
    spec = fw.WORKS["mine_works"]
    check("L2 the finished work is built (mine_works), the record gone, the remainder paid "
          "(cost - 2 instalments, not a second full price)",
          "mine_works" in built and county not in st["ruler_ai"]["building"]
          and county in r1["blobs"]
          and c1["gold_delta"][ctid] <= -(spec["cost_d"] - 2 * inst)
          and c1["gold_delta"][ctid] > -(spec["cost_d"]), f"{built} {c1['gold_delta'][ctid]}")

    # --- L3: a broke ruler misses: the work is pushed back, 3 misses in a row abandon it ---------
    st, e = fresh(rec_of("mine_works", 1))
    runs = run_months(st, e, 3, gold=0)
    b1 = None
    st_b, e_b = fresh(rec_of("mine_works", 1))
    one_run = run_months(st_b, e_b, 1, gold=0)
    b1 = st_b["ruler_ai"]["building"].get(county) or {}
    due_day0 = months_on(40).toordinal()
    check("L3 a missed instalment: the miss is counted, the work pushed back a month, "
          "what was paid is kept",
          b1.get("stalled") == 1 and b1.get("due") == inst
          and b1.get("done_day") == due_day0 + ra.NPC_PAUSE_DAYS
          and sum(b1.get("paid", {}).values()) == inst, str(b1))
    log = [x for x in (st.get("npc_ai_log") or []) if x.get("kind") == "work_abandoned"]
    check("L3 the third miss in a row abandons the work (paid instalments lost, a log line)",
          county not in st["ruler_ai"]["building"] and len(log) == 1
          and log[0].get("lost") == inst, str(log))
    st, e = fresh(rec_of("mine_works", 1))
    run_months(st, e, 1, gold=0)
    run_months(st, e, 1, gold=20000, start=1)
    b = st["ruler_ai"]["building"].get(county) or {}
    check("L3 a late payment clears the misses and the work goes on",
          b.get("stalled") == 0 and b.get("inst_n") == 2 and not b.get("due"), str(b))

    # --- L4: materials come out of the county store at its price, or the work waits --------------
    mk = "ind:fishery"
    mats = {g: int(u) for g, u in fw.WORK_MATERIALS[mk].items()}
    st, e = fresh(rec_of(mk, 1, done_day=d0.toordinal() - 1, materials=dict(mats)))
    c_ = econ.county(e, county)
    c_["stock"]["timber_load"] = 100.0
    econ.reprice_county(e, county)
    price = econ.price_d(e, county, "timber_load")
    (c1, r1), = run_months(st, e, 1, gold=20000)
    built = fw.works_of(c1["county_blobs"][county])["built"]
    left = float(econ.county(e, county)["stock"].get("timber_load", 0.0))
    check("L4 an NPC work buys its materials from the county store (stock falls, the pool pays "
          "at the county price) and is built when they are in",
          mk in built and abs(left - (100.0 - mats["timber_load"])) < 1e-6
          and c1["gold_delta"][ctid] <= -(mats["timber_load"] * price
                                          + (fw.WORKS[mk]["cost_d"] - fw.WORKS[mk]["inst_d"])),
          f"{mk in built} left={left} price={price} gd={c1['gold_delta'][ctid]}")
    st, e = fresh(rec_of(mk, 1, done_day=d0.toordinal() - 1, materials=dict(mats)))
    econ.county(e, county)["stock"]["timber_load"] = 0.0
    econ.reprice_county(e, county)
    (c1, r1), = run_months(st, e, 1, gold=20000)
    b = st["ruler_ai"]["building"].get(county) or {}
    ew = (econ.county(e, county).get("extra_want") or {}).get("work:" + mk)
    check("L4 no timber in the store: the finished days wait for it - not built, the missing "
          "good is put on the county's extra_want so the land answers, no coin leaves",
          mk not in fw.works_of(c1["county_blobs"][county])["built"] and b.get("mat_wait") == 1
          and ew == {"timber_load": mats["timber_load"]}
          and c1["gold_delta"][ctid] > -fw.WORKS[mk]["cost_d"], f"{b} {ew}")

    # --- L5: he saves toward the best work (payback per penny) rather than whatever the roll lands on
    real_needs, real_ret, real_score = ra._needs, fw.monthly_return_d, fw._work_need_score
    real_wars = ra._wars_by_top
    ra._wars_by_top = lambda c_: set()       # nobody is at war: the chest is his to spend
    real_unmet = ra._makes_unmet_want
    # L5 tests the saving rule alone: the folk's wants (tuning 2's staple bonus) are checked in L6
    ra._makes_unmet_want = lambda *a, **k: False
    ra._needs = lambda *a, **k: ""
    fw._work_need_score = lambda e_, c_, k_: 1.0
    fw.monthly_return_d = lambda e_, c_, k_, v_=0, hidden=(): {"mine_works": 500.0,
                                                     "ind:woodcutter": 40.0}.get(k_, 0.0)
    try:
        blobw = fw.works_of(ctx0["county_blobs"].get(county))
        if "mine_works" in blobw["built"] or "ind:woodcutter" in blobw["built"]:
            check("L5 (SKIP: the county already has the two fixture works)", True)
        else:
            ctxp = build_ctx(conn, fe, d0, copy.deepcopy(base_state))
            house = int(ctxp["titles"][top].get("_wages") or 0) + int(ctxp["titles"][top].get("_lights") or 0)

            def saving_run(spendable, net):
                st_, e_ = fresh()
                ctx = build_ctx(conn, fe, d0, st_)
                ctx["econ"] = e_
                for t_ in ctx["titles"].values():
                    t_["military_strength"] = 0
                for p in pool:
                    ctx["titles"][p]["gold"] = 0
                ctx["gold_delta"][top] = int(net)
                reserve = ra.reserve_of(GREEDY_RATIONAL, house, net, ra.war_chest_of(0))
                ctx["titles"][top]["gold"] = reserve + int(spendable) - int(net)
                real_w = ra.wants_to_build
                ra.wants_to_build = lambda tid, mkey, vals: tid == top
                try:
                    with _Vals(temperament, {holder: GREEDY_RATIONAL}):
                        res = ra.month(conn, ctx)
                finally:
                    ra.wants_to_build = real_w
                return st_, ctx, res

            st_a, ctx_a, res_a = saving_run(3000, 500)
            goal = ra.goal_of(st_a, top)
            check("L5 a ruler who cannot yet afford the best return SAVES for it: a goal is kept "
                  "and logged, and he builds nothing cheaper in the meantime",
                  goal is not None and goal["key"] == "mine_works"
                  and not [s for s in res_a["starts"] if s["top"] == top]
                  and any(x.get("kind") == "goal" and x.get("key") == "mine_works"
                          for x in st_a.get("npc_ai_log") or []), f"{goal} {res_a['starts']}")
            st_b, ctx_b, res_b = saving_run(7000, 500)
            sb = [s for s in res_b["starts"] if s["top"] == top]
            check("L5 once his chest covers the cost he starts it, and the goal is cleared",
                  bool(sb) and (st_b["ruler_ai"]["building"].get(sb[0]["county"]) or {}).get("key") == "mine_works"
                  and ra.goal_of(st_b, top) is None, str(sb))
            st_c, ctx_c, res_c = saving_run(3000, 5)
            sc = [s for s in res_c["starts"] if s["top"] == top]
            check("L5 a goal further off than NPC_SAVE_MAX_MONTHS is dropped for the best he can "
                  "afford now (the logging camp)",
                  bool(sc) and (st_c["ruler_ai"]["building"].get(sc[0]["county"]) or {}).get("key")
                  == "ind:woodcutter", str(sc))
    finally:
        ra._needs, fw.monthly_return_d, fw._work_need_score = real_needs, real_ret, real_score
        ra._makes_unmet_want = real_unmet
        ra._wars_by_top = real_wars

    # --- L6: a finished harbour drops the port cache AFTER the commit ----------------------------
    st, e = fresh(rec_of("harbour", fw.WORKS["harbour"]["months"], done_day=d0.toordinal() - 1,
                         materials={}))
    st["ruler_ai"]["building"][county]["paid"] = {ctid: fw.WORKS["harbour"]["cost_d"]}
    # Harness: a forged world may already stand a harbour in this county (the build below
    # then rightly says nothing - the port was already there); take it out of the probe's copy.
    _res = conn.execute("MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": county})
    _b = json.loads(_res.get_next()[0] or "{}")
    ((_b.get("works") or {}).get("built") or {}).pop("harbour", None)
    conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b",
                 {"c": county, "b": json.dumps(_b)})
    (c1, r1), = run_months(st, e, 1, gold=20000)
    built = fw.works_of(c1["county_blobs"][county])["built"]
    ports_d = [x for x in r1["descriptors"] if x.get("kind") == "ports_changed"]
    calls = []
    real_inv = fw._invalidate_ports
    fw._invalidate_ports = lambda c: calls.append(1)
    try:
        ra.after_commit(conn, st, {"descriptors": ports_d}, d0)
    finally:
        fw._invalidate_ports = real_inv
    check("L6 an NPC harbour is built, says ports_changed, and after_commit drops the "
          "port cache exactly once (not during the month)",
          "harbour" in built and len(ports_d) == 1 and len(calls) == 1,
          f"{list(built)} {ports_d} {calls}")

    # --- L7: the savings goal reads back through goal_of, a replayed month changes nothing ------
    st, e = fresh(rec_of("mine_works", 1))
    run_months(st, e, 1, gold=20000)
    snap = json.dumps(st["ruler_ai"], sort_keys=True)
    ctx = build_ctx(conn, fe, months_on(0), st)
    ctx["econ"] = e
    ra.month(conn, ctx)
    check("L7 a replayed month changes nothing (the month cursor)",
          json.dumps(st["ruler_ai"], sort_keys=True) == snap)


def section_m(conn, fe, d1):
    """M. a short lord lays the tallage on his richest county's folk, in memory (scarcity v2.19 P3)."""
    print("M. the NPC tallage")
    from db import econ, finance_policy as fp, ruler_ai as ra, temperament
    check("M1 a greedy lord is likelier to lay a tallage than a just and tender one, both inside the bounds",
          fp.npc_tallage_p(GREEDY_RATIONAL) > fp.npc_tallage_p({"honour": 80, "compassion": 70})
          and fp.NPC_TALLAGE_P_MIN <= fp.npc_tallage_p({"honour": 100, "compassion": 100})
          and fp.npc_tallage_p({"greed": 100}) <= fp.NPC_TALLAGE_P_MAX)
    d = (datetime.date.fromordinal(d1).replace(day=1) + datetime.timedelta(days=64)).replace(day=1)
    st = copy.deepcopy(fe._load_state(conn))
    # section_j runs ra.after_commit at d_j (d1+65d, same month as d), where court_loans ->
    # finance_loans.take (ec622abf) persists st_c with last_month == mkey; clear the cursor on our
    # in-memory copy so M2 is not skipped as a replay (M5 still tests replay on the second call).
    (st.get("ruler_ai") or {}).pop("last_month", None)
    ctx = build_ctx(conn, fe, d, st)
    est = econ.load(conn)
    w_ord, w_date = econ.world_date(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    # Counties with enough folk that ppl*50 exceeds the staged 100d render; pick from the tail of
    # sorted rulers so h_poor's tallage log entry cannot be pushed out of the AI_LOG_KEEP=300 ring
    # buffer by subsequent rulers' entries in the same month.
    rulers = [(h, top, [(ct, c) for ct, c in cs
                        if c in est["counties"] and econ.folk_people(est, c) >= 10])
              for h, top, cs in npc_rulers(ctx)]
    rulers = [r for r in rulers if r[2]]
    check("M setup: two NPC rulers with a county the economy keeps", len(rulers) >= 2)
    if len(rulers) < 2:
        return
    (h_poor, top_p, cs_p), (h_rich, top_r, cs_r) = rulers[-1], rulers[-2]
    ctid_p, cty_p = cs_p[0]
    ctid_r, cty_r = cs_r[0]
    for h, tops in ((h_poor, 0), (h_rich, 10 ** 7)):
        for t in ctx["titles"].values():
            if t.get("holder") == h:
                t["gold"] = tops
    ppl = max(1, int(econ.folk_people(est, cty_p)))
    est["counties"][cty_p]["folk_d"] = ppl * 50
    est["counties"][cty_r]["folk_d"] = ppl * 50
    ctx["econ"] = est
    ctx["folk_taken"] = {cty_p: 100}            # the render has already asked 100 of the poor lord's folk
    ctx["tallage_paid"] = {}
    ctx["render_of"] = {ctid_p: {"due_d": 400}, ctid_r: {"due_d": 400}}
    st.setdefault("unrest", {})[ctid_p] = 5
    st["unrest"][ctid_r] = 5
    st.pop("tallaged", None)
    p0 = fp.npc_tallage_p
    fp.npc_tallage_p = lambda v: 1.0
    try:
        with _Vals(temperament, {h_poor: GREEDY_RATIONAL, h_rich: GREEDY_RATIONAL}):
            ra.month(conn, ctx)
    finally:
        fp.npc_tallage_p = p0
    got = int(ctx["tallage_paid"].get(cty_p, 0))
    log = [e for e in (st.get("npc_ai_log") or []) if e.get("kind") == "tallage"]
    # this month only: the state the earlier sections saved carries their own tallage entries
    mine_ = [e for e in log if e.get("ruler") == h_poor and int(e.get("day", 0)) == d.toordinal()]
    check("M2 a lord whose chest is under his reserve lays the tallage on his county's folk: the month's tally holds "
          "the render's 100 AND the tallage (never more than the folk's purse less what the render took), the "
          "county's day is noted, the unrest rises, and it is in his log",
          len(mine_) == 1 and got > 0 and ctx["folk_taken"][cty_p] == 100 + got
          and got <= 400 and 100 + got <= ppl * 50
          and int((st.get("tallaged") or {}).get(cty_p, 0)) == d.toordinal()
          and int(st["unrest"][ctid_p]) >= 5 + fp.TALLAGE_UNREST and mine_[0]["taken"] == got,
          f"{mine_} paid {ctx['tallage_paid']} taken {ctx['folk_taken']}")
    check("M3 the coin is credited to the county's title in the month's deltas",
          int(ctx["gold_delta"].get(ctid_p, 0)) >= got - 5000, str(ctx["gold_delta"].get(ctid_p)))
    rich_ = [e for e in log if e.get("ruler") == h_rich and int(e.get("day", 0)) == d.toordinal()]
    check("M4 a lord with a full chest lays none", not rich_
          and cty_r not in ctx["tallage_paid"], str(rich_))
    snap = json.dumps(ctx["folk_taken"], sort_keys=True)
    ra.month(conn, ctx)
    check("M5 a replayed month lays nothing twice", json.dumps(ctx["folk_taken"], sort_keys=True) == snap)
    # a ctx with no month tally (an older caller) lays none: the helper never loads and saves state of its own
    st2 = copy.deepcopy(fe._load_state(conn))
    (st2.get("ruler_ai") or {}).pop("last_month", None)
    ctx2 = build_ctx(conn, fe, d, st2)
    for t in ctx2["titles"].values():
        if t.get("holder") == h_poor:
            t["gold"] = 0
    ctx2["econ"] = est
    n_before = len([e for e in (st2.get("npc_ai_log") or []) if e.get("kind") == "tallage"])
    fp.npc_tallage_p = lambda v: 1.0
    try:
        with _Vals(temperament, {h_poor: GREEDY_RATIONAL}):
            ra.month(conn, ctx2)
    finally:
        fp.npc_tallage_p = p0
    check("M6 with no month tally in the ctx the ruler AI lays no tallage", len([
        e for e in (st2.get("npc_ai_log") or []) if e.get("kind") == "tallage"]) == n_before)


def section_n(conn, fe, d1):
    """N. Knights II K2: NPC household-knight target, delta lance wage billing,
    visited fort morning reconciliation (<= 1 hire/morning, 30-day captive replacement,
    released captive above target), unvisited forts abstract, player fort never auto-refills."""
    print("N. NPC household knights target & morning hire reconciliation (Knights II K2)")
    from db import (
        death_engine,
        drama_engine,
        econ,
        econ_catalog as ec,
        finance_military as fmil,
        household_generator as hg,
        knights as kn,
        ruler_ai as ra,
        temperament,
    )

    # 1) Static _wage_quota and quota_knight_wage remain pure and static; lance_wage is 75d/mo
    lw = ra.lance_wage()
    check("N1 _wage_quota and quota_knight_wage stay pure and static; lance_wage is RETINUE_WAGE + 3 guards",
          lw == int(fmil.RETINUE_WAGE) + 3 * int(fe.fm.WAGE_BY_ROLE["guard"])
          and fmil.quota_knight_wage(2) == 30
          and fmil.quota_knight_wage(3) == 90
          and fe._wage_quota(2) == fe._wage_quota(2))

    # 2) Pure knights_target_choice rules: rich rises above quota, poor stays at quota,
    #    12-month chest cover bounds target, and thin chest steps down toward quota (never below)
    q_c = int(fmil.base_retinue_cap("Count"))
    t_poor = ra.knights_target_choice(EVEN, "Count", gold=500, reserve=2000)
    t_rich = ra.knights_target_choice(EVEN, "Count", gold=12000, reserve=2000)
    t_chest_cap = ra.knights_target_choice(EVEN, "Count", gold=q_c * 12 * lw + 100, reserve=500)
    t_step_down = ra.knights_target_choice(EVEN, "Count", gold=5000, reserve=8000, cur=q_c + 2)
    t_floor = ra.knights_target_choice(EVEN, "Count", gold=0, reserve=8000, cur=q_c)
    check("N2 rich NPC target rises above static quota and 12 months of wages never empty the chest",
          t_rich > q_c and t_rich * 12 * lw < 12000 and t_chest_cap == q_c,
          f"q={q_c} rich={t_rich} chest_cap={t_chest_cap}")
    check("N3 poor NPC target stays at static quota; thin chest shrinks target toward quota, never below",
          t_poor == q_c and t_step_down == q_c + 1 and t_floor == q_c,
          f"poor={t_poor} step_down={t_step_down} floor={t_floor}")

    # 3) In ruler_ai.month: rich NPC rises above quota and pays the delta bill,
    #    poor NPC stays at quota and pays 0 delta, AI_OFF gives static quota
    d_n = (datetime.date.fromordinal(int(d1)).replace(day=1)
           + datetime.timedelta(days=96)).replace(day=1)
    base_state = fe._load_state(conn)
    st = copy.deepcopy(base_state)
    st.pop("ruler_ai", None)
    st["npc_debt"] = {}
    ctx = build_ctx(conn, fe, d_n, st)
    est = econ.load(conn)
    w_ord, w_date = econ.world_date(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    for cid_k in sorted(est.get("counties") or {}):
        est["counties"][cid_k]["band"] = ec.BAND_ENOUGH
    ctx["econ"] = est
    rulers = [r for r in npc_rulers(ctx)
              if r[2] and ctx["titles"][r[1]]["tier"] in ("Count", "Duke", "King")]
    check("N4 setup: at least two landed NPC rulers", len(rulers) >= 2)
    if len(rulers) < 2:
        return
    (h_rich, top_r, cs_r), (h_poor, top_p, cs_p) = rulers[0], rulers[1]
    tier_r = ctx["titles"][top_r]["tier"]
    tier_p = ctx["titles"][top_p]["tier"]
    q_r = int(fmil.base_retinue_cap(tier_r))
    q_p = int(fmil.base_retinue_cap(tier_p))
    pool_r = [top_r] + [c for c, _ in cs_r if c != top_r]
    pool_p = [top_p] + [c for c, _ in cs_p if c != top_p]
    for t_ in ctx["titles"].values():
        t_["military_strength"] = 0
    for ctid_, cty_ in cs_r + cs_p:
        st.setdefault("unrest", {})[ctid_] = 10
        ctx["county_blobs"][cty_] = {"works": {"active": {"key": "walls"}, "built": {}}}
    house_r = int(ctx["titles"][top_r].get("_wages") or 0) + int(ctx["titles"][top_r].get("_lights") or 0)
    res_r = ra.reserve_of(EVEN, house_r, 0, 0)
    gold_rich = max(res_r + 3 * 12 * lw + 5000, (q_r + 3) * 12 * lw + 2000)
    for p in pool_r:
        ctx["titles"][p]["gold"] = gold_rich if p == top_r else 0
    for p in pool_p:
        ctx["titles"][p]["gold"] = 100 if p == top_p else 0

    from db import manpower as _mp
    _real_mp_load = _mp.load_state

    def _mp_default_arms(c_, *a_, **k_):
        ms_ = _real_mp_load(c_, *a_, **k_)
        for _t, cty_ in cs_r + cs_p:
            ent_ = (ms_.get("counties") or {}).get(cty_)
            if isinstance(ent_, dict):
                ent_.setdefault("target", {})["arms"] = 10
        return ms_

    _mp.load_state = _mp_default_arms
    try:
        with _Vals(temperament, {h_rich: EVEN, h_poor: EVEN}):
            res_m = ra.month(conn, ctx)
    finally:
        _mp.load_state = _real_mp_load

    target_r = ra.knights_target_of(st, top_r, tier_r)
    target_p = ra.knights_target_of(st, top_p, tier_p)
    expected_bill_r = (target_r - q_r) * lw
    paid_r = int((res_m.get("knight_wages") or {}).get(top_r, 0))
    paid_p = int((res_m.get("knight_wages") or {}).get(top_p, 0))
    check("N5 in month(): rich NPC's knights_target rises above static quota; poor NPC's stays at quota",
          target_r > q_r and st["ruler_ai"]["rulers"][top_r].get("knights_target") == target_r
          and target_p == q_p and st["ruler_ai"]["rulers"][top_p].get("knights_target") == q_p,
          f"rich {target_r}>{q_r}, poor {target_p}=={q_p}")
    check("N6 the delta bill moves (target - quota) * lance_wage from the rich NPC top title, 0 for the poor",
          expected_bill_r > 0 and paid_r == expected_bill_r
          and ra.knight_delta_wage(st, top_r, tier_r) == expected_bill_r
          and fe.npc_knight_delta_wage(st, top_r, tier_r) == expected_bill_r
          and ctx["gold_delta"][top_r] == -expected_bill_r
          and paid_p == 0 and ra.knight_delta_wage(st, top_p, tier_p) == 0
          and ctx["gold_delta"][top_p] == 0,
          f"expected={expected_bill_r} paid_r={paid_r} gd_r={ctx['gold_delta'][top_r]} gd_p={ctx['gold_delta'][top_p]}")

    old_ai_off = ra.AI_OFF
    ra.AI_OFF = True
    try:
        check("N7 when AI_OFF is True, target equals static quota and delta wage is 0",
              ra.knights_target_of(st, top_r, tier_r) == q_r
              and ra.knights_target_choice(EVEN, tier_r, gold_rich, res_r) == q_r
              and ra.knight_delta_wage(st, top_r, tier_r) == 0)
    finally:
        ra.AI_OFF = old_ai_off

    # 4) Unvisited NPC fort stays abstract and mints nothing on morning hire pass
    from db import finance_works as fw
    unvisited_fort, unvisited_top, unvisited_tier = None, None, None
    for _h, top_u, cs_u in rulers:
        for _ctid, cty_u in cs_u:
            fid_u = fw._seat_fort_of(conn, cty_u)
            if fid_u and not ra._is_player_fort(conn, fid_u) and not ra.fort_is_visited_npc(conn, fid_u):
                unvisited_fort = fid_u
                unvisited_top = top_u
                unvisited_tier = ctx["titles"][top_u]["tier"]
                break
        if unvisited_fort:
            break
    if unvisited_fort:
        st_u = fe._load_state(conn)
        st_u.setdefault("ruler_ai", {}).setdefault("rulers", {}).setdefault(
            unvisited_top, {})["knights_target"] = int(fmil.base_retinue_cap(unvisited_tier)) + 2
        fe._save_state(conn, st_u)
        hired_unv = drama_engine._process_pending_hires(conn, unvisited_fort, d_n)
        check("N8 unvisited NPC fort stays abstract and mints nothing on the morning hire pass",
              hired_unv == 0 and kn.count_at_fort(conn, unvisited_fort) == 0,
              f"fort={unvisited_fort} hired={hired_unv}")
    else:
        check("N8 unvisited NPC fort (SKIP: none found)", True)

    # 5) Visited NPC fort reconciles toward target at most 1 household_knight per morning,
    #    stops at target, replaces captives held >= 30 days, and leaves released captives above target
    visited_fort, visited_top, visited_tier = None, None, None
    for _h, top_v, cs_v in rulers:
        for _ctid, cty_v in cs_v:
            fid_v = fw._seat_fort_of(conn, cty_v)
            if fid_v and not ra._is_player_fort(conn, fid_v) and ra.fort_is_visited_npc(conn, fid_v):
                visited_fort = fid_v
                visited_top = top_v
                visited_tier = ctx["titles"][top_v]["tier"]
                break
        if visited_fort:
            break
    if not visited_fort:
        for _h, top_v, cs_v in rulers:
            for _ctid, cty_v in cs_v:
                fid_v = fw._seat_fort_of(conn, cty_v)
                if fid_v and not ra._is_player_fort(conn, fid_v):
                    hg.ensure_castle_household(conn, fid_v)
                    visited_fort = fid_v
                    visited_top = top_v
                    visited_tier = ctx["titles"][top_v]["tier"]
                    break
            if visited_fort:
                break

    check("N9 setup: a visited NPC fort exists", bool(visited_fort), str(visited_fort))
    if visited_fort:
        day_m1 = d_n + datetime.timedelta(days=10)
        base_active = ra.fort_active_knights(conn, visited_fort, day_m1.toordinal())
        want_target = max(int(fmil.base_retinue_cap(visited_tier)), base_active) + 2

        st_v = fe._load_state(conn)
        st_v.setdefault("ruler_ai", {}).setdefault("rulers", {}).setdefault(
            visited_top, {})["knights_target"] = want_target
        fe._save_state(conn, st_v)

        vblob = drama_engine._fort_blob(conn, visited_fort)
        vblob["pending_hire_queue"] = []
        vblob["pending_hires"] = {}
        vblob.pop("last_knight_hire_day", None)
        drama_engine._write_fort_blob(conn, visited_fort, vblob)

        # If want_target is more than base_active + 2, trim test target to base_active + 2
        # by temporarily setting base_active to want_target - 2 or testing 1-per-morning step
        steps_needed = want_target - base_active
        h1 = drama_engine._process_pending_hires(conn, visited_fort, day_m1)
        h1_repeat = drama_engine._process_pending_hires(conn, visited_fort, day_m1)
        act_after_m1 = ra.fort_active_knights(conn, visited_fort, day_m1.toordinal())
        check("N10 visited NPC fort below target hires exactly ONE knight on a morning (no second hire same day)",
              h1 == 1 and h1_repeat == 0 and act_after_m1 == base_active + 1,
              f"h1={h1} repeat={h1_repeat} active={base_active}->{act_after_m1} target={want_target}")

        cur_day = day_m1
        for _step in range(steps_needed - 1):
            cur_day = cur_day + datetime.timedelta(days=1)
            drama_engine._process_pending_hires(conn, visited_fort, cur_day)
        act_at_target = ra.fort_active_knights(conn, visited_fort, cur_day.toordinal())
        cur_day_next = cur_day + datetime.timedelta(days=1)
        h_stop = drama_engine._process_pending_hires(conn, visited_fort, cur_day_next)
        check("N11 morning hire pass reaches target and stops (0 hired once at target)",
              act_at_target == want_target and h_stop == 0,
              f"active={act_at_target} target={want_target} h_stop={h_stop}")

        # Captive < 30 days vs >= 30 days and release above target
        homes_v = kn.seat_homes(conn, visited_fort)
        k_rows = rows(
            conn,
            "MATCH (c:Character) WHERE c.home_id IN $homes "
            "AND coalesce(c.is_dead, false) = false "
            "AND 'Household Knight' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1",
            {"homes": homes_v},
        )
        k_cap = k_rows[0][0] if k_rows else None
        check("N12 visited fort has a living household knight for the captive test", bool(k_cap))
        if k_cap:
            day_cap_check = cur_day_next + datetime.timedelta(days=1)
            ord_cap = day_cap_check.toordinal()
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 50}]->(t)",
                {"c": k_cap, "t": top_p, "d": ord_cap - 10},
            )
            act_short = ra.fort_active_knights(conn, visited_fort, ord_cap)
            h_short = drama_engine._process_pending_hires(conn, visited_fort, day_cap_check)
            check("N13 a captive held < 30 days still counts toward target (no replacement hired)",
                  act_short == want_target and h_short == 0,
                  f"act_short={act_short} target={want_target} h_short={h_short}")

            day_long = day_cap_check + datetime.timedelta(days=1)
            ord_long = day_long.toordinal()
            conn.execute(
                "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) "
                "SET p.since_day = $d",
                {"c": k_cap, "d": ord_long - 35},
            )
            act_long_before = ra.fort_active_knights(conn, visited_fort, ord_long)
            h_long = drama_engine._process_pending_hires(conn, visited_fort, day_long)
            act_long_after = ra.fort_active_knights(conn, visited_fort, ord_long)
            check("N14 a captive held >= 30 days is replaced on the next morning pass",
                  act_long_before == want_target - 1 and h_long == 1 and act_long_after == want_target,
                  f"before={act_long_before} h_long={h_long} after={act_long_after} target={want_target}")

            conn.execute(
                "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p",
                {"c": k_cap},
            )
            day_rel = day_long + datetime.timedelta(days=1)
            ord_rel = day_rel.toordinal()
            act_rel = ra.fort_active_knights(conn, visited_fort, ord_rel)
            h_rel = drama_engine._process_pending_hires(conn, visited_fort, day_rel)
            act_rel_after = ra.fort_active_knights(conn, visited_fort, ord_rel)
            needs_refill_above = ra.fort_needs_knight_refill(
                conn, visited_fort, ord_rel, exclude_cid=k_cap
            )
            check("N15 a replaced captive later released stands above target until natural attrition (no extra mint, no removal)",
                  act_rel == want_target + 1 and h_rel == 0 and act_rel_after == want_target + 1
                  and not needs_refill_above,
                  f"act_rel={act_rel} h_rel={h_rel} after={act_rel_after} needs_refill_on_1_loss={needs_refill_above}")

    # 6) Player's fort never auto-refills
    prow = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    pid = prow[0] if prow else None
    p_fort = hg._fort_around(conn, pid) if pid else None
    if p_fort:
        p_homes = kn.seat_homes(conn, p_fort)
        pk_rows = rows(
            conn,
            "MATCH (c:Character) WHERE c.home_id IN $homes "
            "AND coalesce(c.is_dead, false) = false "
            "AND 'Household Knight' IN c.roles AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"homes": p_homes},
        )
        pk_cid = pk_rows[0][0] if pk_rows else None
        check("N16 player fort has target 0 and never needs knight refill",
              ra.fort_knights_target(conn, p_fort) == 0
              and not ra.fort_needs_knight_refill(conn, p_fort))
        if pk_cid:
            p_before = kn.count_at_fort(conn, p_fort)
            kill_abs = (d_n.toordinal() - datetime.date(1066, 1, 1).toordinal()) * 1440 + 600
            death_engine.kill(conn, pk_cid, "battle", kill_abs, events_out=[])
            pblob = drama_engine._fort_blob(conn, p_fort)
            p_queued_k = [
                q for q in (pblob.get("pending_hire_queue") or [])
                if q.get("role") == "household_knight"
            ]
            h_pl = drama_engine._process_pending_hires(
                conn, p_fort, d_n + datetime.timedelta(days=20)
            )
            p_after = kn.count_at_fort(conn, p_fort)
            check("N17 player's fort never auto-refills on knight death or morning hire pass",
                  not p_queued_k and h_pl == 0 and p_after == p_before - 1,
                  f"queued={p_queued_k} h_pl={h_pl} count={p_before}->{p_after}")
    else:
        check("N16 player fort (SKIP: none found)", True)


def main():
    db_path = world_paths.db_file()
    print(f"ruler_ai probe against {db_path}")
    if os.environ.get("SOVEREIGN_RULER_AI_DECADE") == "1":
        section_z()
        print(f"\n=== {PASS} passed, {FAIL} failed ===")
        sys.exit(1 if FAIL else 0)
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine as fe
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    fe.ensure_schema(conn)
    fe.ensure_money_scale(conn)
    from db import war_engine as we
    we._configured["done"] = False
    we.configure(conn)
    section_a()
    d = section_b(conn, fe)
    section_c(conn, fe, d)
    section_d(conn, fe)
    d1 = section_e(conn, fe)
    section_f(conn, fe, d1)
    section_g(conn)
    section_h(conn, fe, d1)
    section_i(conn, d1)
    section_j(conn, fe, d1)
    section_k(conn, fe, d1)
    section_l(conn, fe, d1)
    section_m(conn, fe, d1)
    section_n(conn, fe, d1)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
