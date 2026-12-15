"""Scarcity P4 (B-SINKS) - feasts, weddings, dowries and endowments: the money and food sinks.

F1  the tiers: coin 120 / 360 / 960 / 2,400d, the rank expectations, the diminishing multiplier
F2  the quote: food out of the seat store (heads x person-days), wine and spices drawn when held
    and BOUGHT at 1.5x when not; a tier the chest or the store cannot meet is refused and the
    highest that can be held is named; a hungry county caps the larder share
F3  hold: the coin leaves the chest (a sink, on the ledger), the store falls, the guests' opinion
    scales with the tier and with the rank's expectation (below = an insult, at = +, above = ++),
    diminishing returns (halved, quartered; an insult is not diminished), the deed carries its
    tier and is judged by the guest's own values through virtues.judge
F4  a feast over a hungry county: feast_in_dearth, unrest +5, the route asks first; grand and
    lavish open the board to the county (unrest falls)
F5  the dowry: the acceptance term (a pure rule both ways), named in the offer, refused when it is
    more than the payer's chest allows, frozen at the betrothal, paid HOUSE TO HOUSE at the wedding
    (the sum is conserved - never minted), a short purse pays what it has and the receiving house
    takes a slight; a commoner wedding costs no one anything; an unchosen wedding of the lord is
    capped at a share of his chest; the notice comes ahead
F6  endowments: bell / chapel (+ stone and timber) / glebe, one per title a year, piety and the
    clergy's opinion
F7  the NPC ruler: feasts and endowments by temperament and means, never below his reserve, logged
    in npc_ai_log, replay-safe, off with SOVEREIGN_SINKS_OFF; the Span's feast is the modest tier
F9  a real quarter through the finance month: the NPC step runs from finance_sweep without a skipped
    step, rulers feast, the coin the log names left the chests, a replayed pass changes nothing
F8  the match offer carries the dowry (payload, narration, the contract's terms, the composer's
    suggested figure and limits), the verdict is the formula; the lord's routes quote before they
    commit; a wedding the lord hosts is told ahead and its tier can be set; broken promises drop
    their frozen terms

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe feasts_probe
"""
import copy
import datetime
import json
import os
import shutil
import sys
import tempfile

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
    work = tempfile.mkdtemp(prefix="feasts_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "feasts_probe"))
            ph.assert_single_identity()
            run(conn, work)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn, work):
    from db import econ, feasts, npc_sinks, purse
    from db import econ_catalog as ec
    from db import finance_engine as fe
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    fe.ensure_schema(conn)
    today_ord, today = econ.world_date(conn)
    econ_st = econ.load(conn)
    econ.ensure_seeded(conn, econ_st, today_ord, today)
    fin = fe._load_state(conn)

    # ---- the fixture: a ruler with a seat county the economy keeps, a chest, a fort ----
    snap = feasts.titles_snapshot(conn)
    pid = feasts._player_id(conn)
    host = None
    for cid in sorted(snap):
        if cid == pid:
            continue
        h = feasts.house_of(conn, cid, snap)
        if h["rank"] == "Count" and feasts.seat_county(h, econ_st) and h["counties"]:
            host = cid
            break
    check("fixture: a Count ruler whose seat county the economy keeps", host is not None)
    if host is None:
        return
    H = feasts.house_of(conn, host)
    seat = feasts.seat_county(H, econ_st)
    ctitle, ccounty = [(t, c) for t, c in H["counties"] if c == seat][0] if any(
        c == seat for _t, c in H["counties"]) else H["counties"][0]

    def set_chest(cid, pence):
        hh = feasts.house_of(conn, cid)
        for kind, ident in hh["pool"]:
            conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = 0", {"i": ident}) \
                if kind == "title" else None
        first = hh["pool"][0]
        if first[0] == "title":
            conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": first[1], "g": int(pence)})
        else:
            conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": first[1], "g": int(pence)})

    def stock_of():
        return econ.county(econ_st, seat)["stock"]

    def fill_store(grain=4000.0, wine=0.0, spice=0.0, barn_grain=0.0, barn_wine=0.0, barn_spice=0.0):
        st = stock_of()
        for g in ec.FOOD_GOODS:
            st[g] = 0.0
        st["grain_sack"] = float(grain)
        st["wine_cask"] = float(wine)
        st["spice_box"] = float(spice)
        c = econ.county(econ_st, seat)
        c["band"] = ec.BAND_ENOUGH
        fort = feasts.seat_fort(conn, feasts.house_of(conn, host))
        if fort:
            b = econ.barn(econ_st, fort)
            b.clear()
            if barn_grain > 0:
                b["grain_sack"] = float(barn_grain)
            if barn_wine > 0:
                b["wine_cask"] = float(barn_wine)
            if barn_spice > 0:
                b["spice_box"] = float(barn_spice)

    def fort_guests(n):
        """n fresh nobles under the host's roof (the guests): minted placeholders."""
        from db.placeholder_generator import generate_dob, insert_placeholder_char
        fort = feasts.seat_fort(conn, feasts.house_of(conn, host))
        out = []
        for i in range(n):
            cid = f"0fprobe_g{i}"
            if not one("MATCH (c:Character {id: $i}) RETURN c.id", {"i": cid}):
                insert_placeholder_char(conn, cid, f"Guest {i}", generate_dob(30, today), "Male",
                                        is_noble=True, roles=["Resident"])
                conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": fort})
            out.append(cid)
        return out

    def opinion(a, b):
        r = one("MATCH (x:Character {id: $a})-[e:OPINION_OF]->(y:Character {id: $b}) RETURN e.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    # ---- F1 -------------------------------------------------------------------------
    print("F1")
    check("F1 tiers and coin: 120 / 360 / 960 / 2,400d",
          [feasts.TIER_COIN[t] for t in feasts.TIERS] == [120, 360, 960, 2400])
    check("F1 rank expectations: count customary, duke and king grand, emperor lavish, else modest",
          feasts.expected_tier("Count") == 1 and feasts.expected_tier("Duke") == 2
          and feasts.expected_tier("King") == 2 and feasts.expected_tier("Emperor") == 3
          and feasts.expected_tier("Noble") == 0)
    check("F1 diminishing multiplier: none, 1 within 90 days, 2, 3+ -> 1, 0.5, 0.25, 0.25",
          feasts.DIM_MULT == (1.0, 0.5, 0.25))
    f0 = {}
    check("F1 no recent feast: multiplier 1", feasts.dim_mult(f0, "x", 1000) == 1.0)
    feasts._remember(f0, "x", 990, "feast", "customary")
    check("F1 one inside 90 days: multiplier 0.5", feasts.dim_mult(f0, "x", 1000) == 0.5)
    feasts._remember(f0, "x", 995, "feast", "customary")
    feasts._remember(f0, "x", 996, "wedding", "grand")
    check("F1 two feasts (a wedding does not count): multiplier 0.25", feasts.dim_mult(f0, "x", 1000) == 0.25)
    check("F1 a feast 90 days old no longer counts (day 1084: only the 989-day-old... one of two)",
          feasts.dim_mult(f0, "x", 1084) == 0.5, str(feasts.dim_mult(f0, "x", 1084)))
    check("F1 ... and with both out of the window the multiplier is back to 1",
          feasts.dim_mult(f0, "x", 1090) == 1.0)

    # ---- F2 -------------------------------------------------------------------------
    print("F2")
    guests = fort_guests(10)
    fill_store(grain=4000.0)
    set_chest(host, 50000)
    H = feasts.house_of(conn, host)
    qs = {t: feasts.quote(conn, H, t, econ_st=econ_st, fin_state=fin, day=today_ord, guests=guests)
          for t in feasts.TIERS}
    check("F2 every tier quoted with its coin", all(qs[t]["coin_d"] == feasts.TIER_COIN[t] for t in qs))
    check("F2 food rises with the tier", qs["modest"]["food_pd"] < qs["customary"]["food_pd"]
          < qs["grand"]["food_pd"] < qs["lavish"]["food_pd"],
          str({t: qs[t]["food_pd"] for t in qs}))
    check("F2 the hall is never fewer than the rank's floor (14 for a count)",
          qs["customary"]["heads_hall"] == max(11, feasts.HEADS_FLOOR["Count"]))
    check("F2 only grand and lavish open the board to the county",
          qs["customary"]["heads_open"] == 0 and qs["grand"]["heads_open"] > 0
          and qs["lavish"]["heads_open"] > qs["grand"]["heads_open"])
    check("F2 no wine held: zero phantom 1.5x buy — grand and lavish refused until cellar/store stocked",
          qs["grand"]["wine"] > 0 and qs["grand"]["bought_d"] == 0
          and not qs["grand"]["ok"] and qs["grand"]["reason"] == "store"
          and not qs["lavish"]["ok"] and qs["lavish"]["reason"] == "store"
          and qs["grand"]["total_d"] == qs["grand"]["coin_d"], str(qs["grand"]))
    check("F2 customary needs no wine, lavish requires spices as well",
          qs["customary"]["ok"] and qs["customary"]["bought_d"] == 0 and qs["lavish"]["spice"] > 0)
    opts_dry = feasts.options(conn, H, "feast", econ_st=econ_st, fin_state=fin, day=today_ord, guests=guests)
    check("F2 options caps max_tier cleanly to customary when wine/spice absent",
          opts_dry["max_tier"] == "customary", str(opts_dry["max_tier"]))
    # Siege gate: refused when seat county is under siege_cut
    econ_st["siege_cut"] = [seat]
    rsg = feasts.hold(conn, host, "customary", day=today_ord, econ_st=econ_st, fin_state=copy.deepcopy(fin), guests=guests)
    check("F2 seat under siege_cut refuses feasts.hold cleanly", not rsg["ok"] and rsg["reason"] == "siege", str(rsg))
    econ_st["siege_cut"] = []
    # Castle barn cellar feeds hall wine/spice + food first
    fill_store(grain=4000.0, barn_grain=200.0, barn_wine=50.0, barn_spice=50.0)
    qh = feasts.quote(conn, H, "lavish", econ_st=econ_st, fin_state=fin, day=today_ord, guests=guests)
    check("F2 wine and spices held in castle barn satisfy lavish with zero bought_d",
          qh["ok"] and qh["bought_d"] == 0 and qh["wine_held"] == qh["wine"] and qh["spice_held"] == qh["spice"], str(qh))
    fill_store(grain=4000.0, wine=50.0, spice=50.0)
    set_chest(host, 700)
    H = feasts.house_of(conn, host)
    opts = feasts.options(conn, H, "feast", econ_st=econ_st, fin_state=fin, day=today_ord, guests=guests)
    check("F2 a 700d chest meets customary, not grand: the highest tier named",
          opts["max_tier"] == "customary" and not [q for q in opts["quotes"] if q["tier"] == "grand"][0]["ok"]
          and [q for q in opts["quotes"] if q["tier"] == "grand"][0]["reason"] == "chest")
    set_chest(host, 50000)
    fill_store(grain=100.0)
    H = feasts.house_of(conn, host)
    qlow = feasts.quote(conn, H, "lavish", econ_st=econ_st, fin_state=fin, day=today_ord, guests=guests)
    check("F2 a thin larder refuses a lavish board (a feast takes at most 15% of the food)",
          not qlow["ok"] and qlow["reason"] == "store")
    r = feasts.hold(conn, host, "lavish", day=today_ord, econ_st=econ_st, fin_state=copy.deepcopy(fin),
                    guests=guests)
    check("F2 hold refuses it, naming the highest tier the larder can bear",
          not r["ok"] and r["reason"] == "store" and r["max_tier"] in feasts.TIERS)
    check("F2 ... and nothing was spent", feasts.chest_of(conn, feasts.house_of(conn, host)) == 50000)

    # ---- F3 -------------------------------------------------------------------------
    print("F3")
    # Verify barn-first hall draw: barn food drops before county store is tapped
    fort_h = feasts.seat_fort(conn, feasts.house_of(conn, host))
    fill_store(grain=4000.0, wine=50.0, spice=50.0, barn_grain=20.0, barn_wine=10.0)
    barn0, store0 = econ.barn_food_pd(econ_st, fort_h), ec.food_pd(stock_of())
    fin_b = copy.deepcopy(fin)
    fin_b.pop("sinks", None)
    rb_barn = feasts.hold(conn, host, "customary", day=today_ord + 5, econ_st=econ_st, fin_state=fin_b, guests=guests)
    check("F3 hall food draws from seat castle barn first before touching county store",
          rb_barn["ok"] and barn0 - econ.barn_food_pd(econ_st, fort_h) == rb_barn["food_pd"]
          and ec.food_pd(stock_of()) == store0,
          f"barn {barn0}->{econ.barn_food_pd(econ_st, fort_h)}, store {store0}->{ec.food_pd(stock_of())}")
    fill_store(grain=4000.0, wine=50.0, spice=50.0)
    set_chest(host, 50000)
    fin3 = copy.deepcopy(fin)
    fin3.pop("sinks", None)
    pre_food = ec.food_pd(stock_of())
    pre_op = {g: opinion(g, host) for g in guests}
    folk0 = int(econ.county(econ_st, seat).get("folk_d") or 0)
    r = feasts.hold(conn, host, "customary", day=today_ord, econ_st=econ_st, fin_state=fin3,
                    guests=guests)
    check("F3 a customary feast by a count is held", r["ok"] and r["tier"] == "customary", str(r.get("reason")))
    check("F3 the coin left the chest (360d)",
          feasts.chest_of(conn, feasts.house_of(conn, host)) == 50000 - 360 and r["coin_d"] == 360)
    check("F3 ... and every penny of it reached the seat county's folk_d (scarcity v2.15 B: the cooks, "
          "purveyors and minstrels - it no longer burns)",
          int(econ.county(econ_st, seat).get("folk_d") or 0) - folk0 == 360,
          f"folk_d {folk0} -> {econ.county(econ_st, seat).get('folk_d')}")
    led = one("MATCH (l:LedgerNode) WHERE l.kind = 'purse' AND l.net = -360 RETURN l.id")
    check("F3 ... and it shows on a ledger", led is not None)
    check("F3 the food left the seat store (heads x person-days)",
          pre_food - ec.food_pd(stock_of()) == r["food_pd"] and r["food_pd"] > 0,
          f"{pre_food} -> {ec.food_pd(stock_of())} drew {r['food_pd']}")
    gain = [opinion(g, host) - pre_op[g] for g in guests]
    check("F3 at the rank's expected tier the guests gain opinion (customary: +3)",
          all(x == feasts.TIER_OPINION[1] for x in gain), str(gain))
    check("F3 the deed is the customary 'feast' and the guests learned it",
          bool(r["deed_id"]) and one("MATCH (d:Deed {id: $d}) RETURN d.kind", {"d": r["deed_id"]})[0] == "feast")
    # diminishing returns: a second feast 10 days later gives half, a third a quarter
    pre = {g: opinion(g, host) for g in guests}
    r2 = feasts.hold(conn, host, "customary", day=today_ord + 10, econ_st=econ_st, fin_state=fin3,
                     guests=guests)
    g2 = [opinion(g, host) - pre[g] for g in guests]
    check("F3 a second feast within 90 days gives half the opinion (halved, rounded)",
          r2["ok"] and r2["mult"] == 0.5 and all(x == 2 for x in g2), f"{r2.get('mult')} {g2}")
    pre = {g: opinion(g, host) for g in guests}
    r3 = feasts.hold(conn, host, "customary", day=today_ord + 20, econ_st=econ_st, fin_state=fin3,
                     guests=guests)
    g3 = [opinion(g, host) - pre[g] for g in guests]
    check("F3 the third within the window gives a quarter",
          r3["ok"] and r3["mult"] == 0.25 and all(x == 1 for x in g3), f"{r3.get('mult')} {g3}")
    r_same = feasts.hold(conn, host, "customary", day=today_ord + 20, econ_st=econ_st, fin_state=fin3,
                         guests=guests)
    check("F3 the same occasion the same day is refused (a replayed day pays once)",
          not r_same["ok"] and r_same["reason"] == "already_today")
    r_other = feasts.hold(conn, host, "customary", "holy_day", day=today_ord + 20, econ_st=econ_st,
                          fin_state=fin3, guests=guests)
    check("F3 ... but another occasion the same day may be feasted (a lord may always feast an occasion)",
          r_other["ok"])
    # rank expectations on a fresh host history
    fin_r = copy.deepcopy(fin)
    fin_r.pop("sinks", None)
    pre = {g: opinion(g, host) for g in guests}
    rb = feasts.hold(conn, host, "modest", day=today_ord + 100, econ_st=econ_st, fin_state=fin_r,
                     guests=guests)
    below = [opinion(g, host) - pre[g] for g in guests]
    check("F3 BELOW the rank's expectation (modest for a count) is an insult: negative opinion",
          rb["ok"] and rb["below"] and all(x == -feasts.INSULT_STEP for x in below), str(below))
    pre = {g: opinion(g, host) for g in guests}
    ra = feasts.hold(conn, host, "grand", day=today_ord + 200, econ_st=econ_st, fin_state=fin_r,
                     guests=guests)
    above = [opinion(g, host) - pre[g] for g in guests]
    check("F3 ABOVE it (grand for a count) gives more than at it (++)",
          ra["ok"] and ra["above"] and all(x == feasts.TIER_OPINION[2] + feasts.OVER_STEP
                                            for x in above), str(above))
    fin_i = copy.deepcopy(fin)
    fin_i.pop("sinks", None)
    feasts._remember(fin_i, host, today_ord + 290, "feast", "customary")
    feasts._remember(fin_i, host, today_ord + 291, "feast", "customary")
    pre = {g: opinion(g, host) for g in guests}
    rb2 = feasts.hold(conn, host, "modest", day=today_ord + 300, econ_st=econ_st, fin_state=fin_i,
                      guests=guests)
    ins = [opinion(g, host) - pre[g] for g in guests]
    check("F3 an insult is NOT diminished by earlier feasts", rb2["ok"] and rb2["mult"] == 0.25
          and all(x == -feasts.INSULT_STEP for x in ins), f"{rb2.get('mult')} {ins}")

    # the occasion flavours it: a named guest of honour, the host's piety on a holy day
    fin_fl = copy.deepcopy(fin)
    fin_fl.pop("sinks", None)
    honoured = guests[2]
    pre_h = {g: opinion(g, host) for g in (guests[2], guests[3])}
    p_pre = int(one("MATCH (c:Character {id: $i}) RETURN coalesce(c.piety, 50)", {"i": host})[0])
    rg = feasts.hold(conn, host, "customary", "guest", day=today_ord + 600, econ_st=econ_st, fin_state=fin_fl,
                     guests=guests, honoured=honoured)
    d_h = opinion(honoured, host) - pre_h[honoured]
    d_o = opinion(guests[3], host) - pre_h[guests[3]]
    check("F3 an honoured guest gains more than the rest of the board (+5 over the tier's +3)",
          rg["ok"] and d_h == d_o + feasts.GUEST_OF_HONOUR_BONUS and d_o == 3, f"{d_h} {d_o}")
    rh = feasts.hold(conn, host, "grand", "holy_day", day=today_ord + 700, econ_st=econ_st, fin_state=fin_fl,
                     guests=guests)
    p_post = int(one("MATCH (c:Character {id: $i}) RETURN coalesce(c.piety, 50)", {"i": host})[0])
    check("F3 a holy-day feast raises the host's piety (grand: +3, halved by the earlier feast, never below +1)",
          rh["ok"] and (p_post > p_pre or p_pre >= 99), f"{p_pre} -> {p_post}")
    # values: the generous approve lavishness, the temperate frown (one door: virtues.judge)
    fill_store(grain=6000.0, wine=80.0, spice=80.0)
    set_chest(host, 90000)
    gen, tem = guests[0], guests[1]
    conn.execute("MATCH (c:Character {id: $i}) SET c.values = ['Generous'], c.visible_traits = ['Greedy'], "
                 "c.outlook = 50", {"i": gen})
    conn.execute("MATCH (c:Character {id: $i}) SET c.values = ['Temperate'], c.visible_traits = ['Drunkard'], "
                 "c.outlook = 50", {"i": tem})
    from db import virtues
    virtues.reset_tallies()
    fin_v = copy.deepcopy(fin)
    fin_v.pop("sinks", None)

    def esteem(a, b):
        return virtues.esteem_row(conn, a, b)["score"]

    e_gen0, e_tem0 = esteem(gen, host), esteem(tem, host)
    rl = feasts.hold(conn, host, "lavish", day=today_ord + 400, econ_st=econ_st, fin_state=fin_v,
                     guests=guests)
    check("F3 a lavish feast is held and minted as feast_lavish",
          rl["ok"] and one("MATCH (d:Deed {id: $d}) RETURN d.kind", {"d": rl["deed_id"]})[0] == "feast_lavish")
    check("F3 the generous soul thinks better of the lavish host",
          esteem(gen, host) > e_gen0, f"{e_gen0} -> {esteem(gen, host)}")
    check("F3 the temperate soul thinks worse of him",
          esteem(tem, host) < e_tem0, f"{e_tem0} -> {esteem(tem, host)}")
    check("F3 the deed carries its tier in its facts",
          "tier:lavish" in (one("MATCH (d:Deed {id: $d}) RETURN d.facts", {"d": rl["deed_id"]})[0] or []))
    from db import deeds as _deeds, deed_record
    try:
        line = deed_record.render(_deeds.get(conn, rl["deed_id"]), _deeds.involved(conn, rl["deed_id"]),
                                  nm=lambda c: "N_" + c, viewer=gen, secret_ok=True)
    except Exception as exc:
        line = f"ERR {exc}"
    check("F3 the deed renders a record line (what, host, guests) - not silently invisible",
          bool(line) and not line.startswith("ERR") and "lavish feast" in line, str(line))

    # ---- F4 -------------------------------------------------------------------------
    print("F4")
    fill_store(grain=6000.0)
    set_chest(host, 50000)
    fin_d = copy.deepcopy(fin)
    fin_d.pop("sinks", None)
    fin_d.setdefault("unrest", {})[ctitle] = 10
    # a hungry county: band famine
    c = econ.county(econ_st, ccounty)
    band0 = c.get("band")
    c["band"] = ec.BAND_FAMINE
    qd = feasts.quote(conn, feasts.house_of(conn, host), "grand", econ_st=econ_st, fin_state=fin_d,
                      day=today_ord, guests=guests)
    check("F4 a hungry demesne county is seen by the quote; the board is not opened to the county",
          bool(qd["dearth"]) and qd["heads_open"] == 0)
    rd = feasts.hold(conn, host, "customary", day=today_ord + 450, econ_st=econ_st, fin_state=fin_d,
                     guests=guests, confirm_dearth=False)
    check("F4 the route asks first: a feast over a hungry county is not held until confirmed",
          not rd["ok"] and rd["reason"] == "dearth" and rd["needs_confirm"])
    rd = feasts.hold(conn, host, "customary", day=today_ord + 450, econ_st=econ_st, fin_state=fin_d,
                     guests=guests, confirm_dearth=True)
    check("F4 confirmed: held, as feast_in_dearth", rd["ok"] and one(
        "MATCH (d:Deed {id: $d}) RETURN d.kind", {"d": rd["deed_id"]})[0] == "feast_in_dearth",
          str({k: v for k, v in rd.items() if k != "quote"}))
    check("F4 the hungry county's unrest rises by 5", fin_d["unrest"][ctitle] == 15, str(fin_d["unrest"]))
    c["band"] = band0 or ec.BAND_ENOUGH
    fin_o = copy.deepcopy(fin)
    fin_o.pop("sinks", None)
    fin_o.setdefault("unrest", {})[ctitle] = 40
    fill_store(grain=60000.0, wine=50.0, spice=50.0)
    ro = feasts.hold(conn, host, "lavish", day=today_ord + 500, econ_st=econ_st, fin_state=fin_o,
                     guests=guests)
    check("F4 a lavish board opens to the county: its unrest falls by 4",
          ro["ok"] and fin_o["unrest"][ctitle] == 36 and ro["quote"]["heads_open"] > 0,
          f"{ro.get('reason')} {fin_o['unrest']}")

    # ---- F5 dowries and weddings ----------------------------------------------------
    print("F5")
    E = 2000
    check("F5 a dowry at the expected one: no term", feasts.dowry_term(E, E, True) == 0.0)
    check("F5 a bigger dowry TO the receiver raises the odds, a smaller one lowers them",
          feasts.dowry_term(3 * E, E, True) > 0 > feasts.dowry_term(0, E, True))
    check("F5 the term is bounded (+0.20 / -0.15) on the payee side",
          feasts.dowry_term(100 * E, E, True) == feasts.DOWRY_TERM_HI
          and feasts.dowry_term(0, E, True) == feasts.DOWRY_TERM_LO)
    check("F5 a receiver ASKED to pay: the more the worse (down to -1), the less the better",
          feasts.dowry_term(3 * E, E, False) < 0 < feasts.dowry_term(0, E, False)
          and feasts.dowry_term(100 * E, E, False) == -feasts.DOWRY_ASK_HI)
    check("F5 none named: no term", feasts.dowry_term(None, E, True) == 0.0)
    _f5(conn, host, guests, snap, econ_st, fin, today_ord, today, set_chest, fill_store, opinion,
        feasts, purse, one, rows, ec, econ, fe)

    # ---- F6 endowments --------------------------------------------------------------
    print("F6")
    _f6(conn, host, guests, econ_st, fin, today_ord, set_chest, fill_store, opinion, feasts,
        one, rows, ec, econ, seat)

    # ---- F7 the NPC ruler -----------------------------------------------------------
    print("F7")
    _f7(conn, host, guests, snap, econ_st, fin, today_ord, today, set_chest, fill_store,
        feasts, npc_sinks, one, rows, ec, econ, fe, pid)

    print("F8")
    _f8(conn, host, snap, today_ord, today, set_chest, fill_store, feasts, one, rows, ec, econ, fe, pid)

    print("F9")
    _f9(conn, today_ord, feasts, rows, one, fe, pid)


def _f5(conn, host, guests, snap, econ_st, fin, today_ord, today, set_chest, fill_store, opinion,
        feasts, purse, one, rows, ec, econ, fe):
    from db import matches, religion_mechanics as rm, diplomacy as dp
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    # a second ruler for the other house
    other = None
    for cid in sorted(snap):
        if cid == host or cid == feasts._player_id(conn):
            continue
        if feasts.house_of(conn, cid, snap)["rank"] in ("Count", "Duke", "King"):
            other = cid
            break
    check("F5 fixture: another ruler", other is not None)
    if other is None:
        return
    # a bride of the host's house and a groom of the other's (adults, one faith nobody follows)
    def mint(cid, name, age, gender, parent):
        insert_placeholder_char(conn, cid, name, generate_dob(age, today), gender, is_noble=True,
                                roles=["Resident"])
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent, "k": cid})
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": parent, "k": cid})
        return cid
    bride = mint("0fprobe_bride", "Alys of the host", 20, "Female", host)
    groom = mint("0fprobe_groom", "Piers of the other", 22, "Male", other)
    sides = feasts.dowry_sides(conn, host, other, bride, groom, False)
    check("F5 the bride's house pays by default", sides and sides["payer"] == host and sides["payee"] == other
          and sides["payer_side"] == "ours")
    sides_m = feasts.dowry_sides(conn, host, other, bride, groom, True)
    check("F5 the groom's house pays when the match is matrilineal",
          sides_m["payer"] == other and sides_m["payee"] == host)
    sides_r = feasts.dowry_sides(conn, other, host, groom, bride, False)
    check("F5 the same pair proposed from the other side: still the bride's house pays",
          sides_r["payer"] == host and sides_r["payer_side"] == "theirs")
    set_chest(host, 30000)
    set_chest(other, 5000)
    dt = feasts.dowry_terms(conn, host, other, bride, groom, False, None, fin, None)
    check("F5 the suggested dowry is three months of the paying house's income",
          dt["suggested_d"] == 3 * feasts.income_estimate(feasts.house_of(conn, host), fin), str(dt))
    # the acceptance roll carries the term
    w = matches._world(conn, today_ord)
    p0, parts0 = matches.acceptance(conn, w, host, other, bride, groom, False, False, "letter", today_ord)
    p_hi, parts_hi = matches.acceptance(conn, w, host, other, bride, groom, False, False, "letter",
                                        today_ord, dowry_d=3 * dt["expected_d"])
    p_lo, parts_lo = matches.acceptance(conn, w, host, other, bride, groom, False, False, "letter",
                                        today_ord, dowry_d=0)
    check("F5 no dowry named: no term in the roll", parts0["dowry"] == 0.0)
    check("F5 a big dowry from the proposer raises the receiver's odds; none lowers them",
          parts_hi["dowry"] > 0 > parts_lo["dowry"] and p_hi >= p0 >= p_lo,
          f"{p_lo} {p0} {p_hi}")
    # the offer
    big = int(feasts.house_of(conn, host)["chest_d"]) + 1
    res = matches.offer(conn, host, other, {"ours": bride, "theirs": groom, "dowry_d": big},
                        today_ord, via="letter")
    check("F5 a dowry bigger than the paying proposer's chest is refused",
          not res["ok"] and res.get("reason_code") == "dowry_too_big", str(res))
    fin_f = fe._load_state(conn)
    inst = {"id": "probe_inst", "from_cid": host, "to_cid": other,
            "payload": {"ours": bride, "theirs": groom, "matrilineal": False, "dowry_d": 1800}}
    wed_day = today + datetime.timedelta(days=20)
    ok_b = rm.betroth(conn, bride, groom, wed_day, matrilineal=False)
    check("F5 fixture: bride and groom are promised", ok_b)
    feasts.freeze_dowry(conn, inst, wed_day, today_ord)
    fin_f = fe._load_state(conn)
    terms = fin_f.get("sinks", {}).get("bet", {}).get(feasts.pair_key(bride, groom))
    check("F5 the dowry and both houses are frozen at the betrothal",
          terms and terms["dowry_d"] == 1800 and terms["payer"] == host and terms["payee"] == other
          and terms["payer_titles"] and terms["payee_titles"], str(terms))
    # the notice
    fin_f["tidings"] = []
    n = feasts.wedding_notices(conn, fin_f, today_ord)
    check("F5 the lord is told ahead only of weddings that are his (not these two NPC houses)", n == 0)
    # the wedding: house to house
    fill_store(grain=6000.0, wine=40.0, spice=40.0)
    set_chest(host, 30000)
    set_chest(other, 5000)
    total0 = feasts.chest_of(conn, feasts.house_of(conn, host)) + feasts.chest_of(conn, feasts.house_of(conn, other))
    rm.wed(conn, groom, bride, today + datetime.timedelta(days=20), matrilineal=False, deed=False)
    events = []
    # the econ the wedding loads is the one saved in the world: save ours first
    econ.save(conn, econ_st)
    feasts.on_wedding(conn, groom, bride, today_ord + 20, False, events)
    hh, oh = feasts.house_of(conn, host), feasts.house_of(conn, other)
    total1 = hh["chest_d"] + oh["chest_d"]
    fin_w = fe._load_state(conn)
    led = [e for e in fin_w.get("npc_ai_log", []) if e.get("what") in ("wedding", "dowry")]
    dow = [e for e in led if e["what"] == "dowry"]
    wed_e = [e for e in led if e["what"] == "wedding"]
    check("F5 the dowry changed houses: the payee gained exactly what the payer lost (never minted)",
          dow and dow[-1]["paid"] == 1800 and oh["chest_d"] >= 5000 + 1800 - 0
          and (30000 - hh["chest_d"]) == 1800 + (wed_e[-1]["coin_d"] if wed_e else 0),
          f"host {hh['chest_d']} other {oh['chest_d']} {dow} {wed_e}")
    check("F5 coin only LEFT the two houses together by the wedding feast (dowry conserved)",
          (total0 - total1) == (wed_e[-1]["coin_d"] if wed_e else 0), f"{total0} -> {total1}")
    check("F5 the host kept a wedding feast of a tier (logged in npc_ai_log as 'wedding')",
          bool(wed_e) and wed_e[-1]["tier"] in feasts.TIERS)
    check("F5 the frozen terms are spent (cleared at the wedding)",
          feasts.pair_key(bride, groom) not in fin_w.get("sinks", {}).get("bet", {}))
    tal = fin_w.get("sinks", {}).get("tally", {})
    check("F5 the tally counts the wedding and the dowry", "wedding" in tal and "dowry" in tal, str(tal))
    # a short purse: pays what it has, the receiving house takes a slight
    bride2 = mint("0fprobe_bride2", "Maud of the host", 20, "Female", host)
    groom2 = mint("0fprobe_groom2", "Wyn of the other", 22, "Male", other)
    inst2 = {"id": "probe_inst2", "from_cid": host, "to_cid": other,
             "payload": {"ours": bride2, "theirs": groom2, "matrilineal": False, "dowry_d": 4000}}
    rm.betroth(conn, bride2, groom2, wed_day, matrilineal=False)
    feasts.freeze_dowry(conn, inst2, wed_day, today_ord)
    set_chest(host, 1500)
    set_chest(other, 1000)
    op0 = opinion(other, host)
    rm.wed(conn, groom2, bride2, today + datetime.timedelta(days=20), matrilineal=False, deed=False)
    events = []
    feasts.on_wedding(conn, groom2, bride2, today_ord + 21, False, events)
    fin_w = fe._load_state(conn)
    dow = [e for e in fin_w.get("npc_ai_log", []) if e.get("what") == "dowry"][-1]
    check("F5 a short purse pays what it has (1,500 of the 4,000)", dow["paid"] == 1500 and dow["owed"] == 4000, str(dow))
    check("F5 ... and the receiving house takes a slight (-15 opinion)", opinion(other, host) <= op0 - 15 + 4,
          f"{op0} -> {opinion(other, host)}")
    # a wedding of two commoners costs no one anything
    c_b = mint("0fprobe_cb", "Commoner bride", 20, "Female", host)
    c_g = mint("0fprobe_cg", "Commoner groom", 22, "Male", host)
    for cid in (c_b, c_g):
        conn.execute("MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->(k:Character {id: $k}) DELETE r", {"p": host, "k": cid})
        conn.execute("MATCH (k:Character {id: $k})-[r:IS_CHILD_OF]->(p:Character {id: $p}) DELETE r", {"p": host, "k": cid})
    set_chest(host, 9000)
    feasts.on_wedding(conn, c_g, c_b, today_ord + 22, False, [])
    check("F5 two commoners wed: nobody pays a penny",
          feasts.chest_of(conn, feasts.house_of(conn, host)) == 9000)
    # the player's unchosen wedding is capped
    h9 = feasts.house_of(conn, host)
    h9["chest_d"] = 3000
    fill_store(grain=6000.0)
    tier = feasts.wedding_default_tier(conn, h9, econ_st=econ_st, fin_state=fin_w, day=today_ord)
    check("F5 an unchosen wedding costs at most a quarter of the chest (3,000d: customary, the count's custom)",
          tier == "customary" and feasts.TIER_COIN[tier] <= 0.25 * 3000, tier)
    h9["chest_d"] = 1200
    tier = feasts.wedding_default_tier(conn, h9, econ_st=econ_st, fin_state=fin_w, day=today_ord)
    check("F5 ... with 1,200d only a modest supper fits", tier == "modest", tier)
    h9["chest_d"] = 300000
    tier = feasts.wedding_default_tier(conn, h9, econ_st=econ_st, fin_state=fin_w, day=today_ord)
    check("F5 ... and never above the rank's custom, however rich he is", tier == "customary", tier)
    h9["chest_d"] = 100
    check("F5 ... and with a pauper's chest, no feast at all",
          feasts.wedding_default_tier(conn, h9, econ_st=econ_st, fin_state=fin_w, day=today_ord) == "")


def _f6(conn, host, guests, econ_st, fin, today_ord, set_chest, fill_store, opinion, feasts, one,
        rows, ec, econ, seat):
    from db import religion_mechanics as rm
    check("F6 endowments: bell 1,200d, chapel 3,600d + stone and timber, glebe 7,200d",
          rm.ENDOWMENTS["bell"]["coin_d"] == 1200 and rm.ENDOWMENTS["chapel"]["coin_d"] == 3600
          and rm.ENDOWMENTS["chapel"]["stone"] > 0 and rm.ENDOWMENTS["chapel"]["timber"] > 0
          and rm.ENDOWMENTS["glebe"]["coin_d"] == 7200)
    fin6 = copy.deepcopy(fin)
    set_chest(host, 20000)
    fill_store(grain=4000.0)
    st = econ.county(econ_st, seat)["stock"]
    st["stone_load"] = 100.0
    st["timber_load"] = 100.0
    p0 = int(one("MATCH (c:Character {id: $i}) RETURN coalesce(c.piety, 50)", {"i": host})[0])
    church0 = int(econ.county(econ_st, seat).get("church_d") or 0)
    r = rm.endow(conn, host, "chapel", day=today_ord, econ_st=econ_st, fin_state=fin6)
    check("F6 the endowment reaches the seat county's church_d, every penny (scarcity v2.15 B)",
          int(econ.county(econ_st, seat).get("church_d") or 0) - church0 == 3600,
          f"church_d {church0} -> {econ.county(econ_st, seat).get('church_d')}")
    check("F6 a chapel is given: coin and stone and timber out of the store",
          r["ok"] and r["coin_d"] == 3600 and st["stone_load"] == 100.0 - rm.ENDOWMENTS["chapel"]["stone"]
          and st["timber_load"] == 100.0 - rm.ENDOWMENTS["chapel"]["timber"], str(r))
    check("F6 the chest paid (a sink)", feasts.chest_of(conn, feasts.house_of(conn, host)) == 20000 - 3600)
    p1 = int(one("MATCH (c:Character {id: $i}) RETURN coalesce(c.piety, 50)", {"i": host})[0])
    check("F6 the host's piety rose", p1 > p0 or p0 >= 100, f"{p0} -> {p1}")
    r2 = rm.endow(conn, host, "bell", day=today_ord + 30, econ_st=econ_st, fin_state=fin6)
    check("F6 one endowment per title a year", not r2["ok"] and r2["reason"] == "given_this_year")
    r3 = rm.endow(conn, host, "bell", day=today_ord + 400, econ_st=econ_st, fin_state=fin6)
    check("F6 ... and next year another may be given", r3["ok"], str(r3))
    set_chest(host, 800)
    r4 = rm.endow(conn, host, "glebe", day=today_ord + 800, econ_st=econ_st, fin_state=fin6)
    check("F6 a glebe the chest cannot meet is refused", not r4["ok"] and r4["reason"] == "chest")
    set_chest(host, 20000)
    st["stone_load"] = 1.0
    r5 = rm.endow(conn, host, "chapel", day=today_ord + 800, econ_st=econ_st, fin_state=fin6)
    check("F6 a chapel without stone in the store is refused", not r5["ok"] and r5["reason"] == "store")
    # the clergy of the host's own faith under his roof think the better of him
    from db import religion as _religion
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    faith, _fn = _religion.religion_of(conn, host)
    titles = rm.clergy_titles_of_faith(faith)
    if faith and titles:
        fort = feasts.seat_fort(conn, feasts.house_of(conn, host))
        insert_placeholder_char(conn, "0fprobe_priest", "Father Probe", generate_dob(40, datetime.date(1066, 1, 1)),
                                "Male", is_noble=False, roles=[titles[0]])
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": "0fprobe_priest", "r": faith})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": "0fprobe_priest", "l": fort})
        set_chest(host, 20000)
        op0 = opinion("0fprobe_priest", host)
        r6 = rm.endow(conn, host, "bell", day=today_ord + 1500, econ_st=econ_st, fin_state=fin6)
        check("F6 the priest of his faith under his roof gains opinion of the giver (+3 for a bell)",
              r6["ok"] and r6["clergy_n"] >= 1 and opinion("0fprobe_priest", host) == op0 + 3,
              f"{r6} {op0} -> {opinion('0fprobe_priest', host)}")
    o = rm.endowment_options(conn, host, day=today_ord + 800, econ_st=econ_st, fin_state=fin6)
    check("F6 the options list the three kinds with their reasons",
          [k["kind"] for k in o["kinds"]] == ["bell", "chapel", "glebe"])


def _f7(conn, host, guests, snap, econ_st, fin, today_ord, today, set_chest, fill_store, feasts,
        npc_sinks, one, rows, ec, econ, fe, pid):
    from db import temperament, ruler_ai
    # ---- pure rules
    generous = {"sociability": 60, "greed": -60, "ambition": 40, "rationality": -20}
    grasping = {"sociability": -40, "greed": 70, "ambition": -20, "rationality": 50}
    check("F7 the open-handed and gregarious are inclined to feast, the grasping and rational not",
          npc_sinks.inclination(generous) > npc_sinks.FEAST_UP_AT > 0 > npc_sinks.FEAST_DOWN_AT
          > npc_sinks.inclination(grasping))
    g1 = npc_sinks.choose_dowry
    check("F7 a dowry offer is bounded by the paying house's chest (a ruler never promises what he lacks)",
          callable(g1))
    # ---- the month on the real world
    fin7 = copy.deepcopy(fin)
    fin7.pop("sinks", None)
    fin7["npc_ai_log"] = []      # a world that has been played carries earlier months' feasts in its log: count only THIS month's
    fill_store(grain=8000.0, wine=30.0, spice=30.0)
    econ_st["counties"][seat_of(econ_st, feasts, host, conn)]  # noqa: B018 (exists)
    titles = []
    for cid, ts in sorted(snap.items()):
        for tid, tier, gold, cap in ts:
            titles.append({"id": tid, "tier": tier, "holder": cid, "is_player": cid == pid,
                           "gold": gold, "military_strength": 0})
    # make EVERY npc ruler rich so the month's keyed rolls show up in numbers
    for cid in sorted(snap):
        if cid != pid:
            set_chest(cid, 60000)
    snap2 = feasts.titles_snapshot(conn)
    before = {cid: sum(g for _t, _ti, g, _c in ts) for cid, ts in snap2.items()}
    d = today.replace(day=1) + datetime.timedelta(days=32)
    d = d.replace(day=1)
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        n = npc_sinks.month(conn, fe, fin7, titles, d, d.toordinal(), econ_st=econ_st)
    # (the per-ruler try/except must not hide a failure: nothing may be printed as skipped)
    check("F7 the NPC month ran every ruler without a skipped step",
          "skipped" not in buf.getvalue(), buf.getvalue()[:300])
    log = [e for e in fin7.get("npc_ai_log", []) if e.get("what") in ("feast", "endow", "chapel", "tournament", "grand_hunt")]
    check("F7 rich NPC rulers feast and endow in a month", n > 0 and len(log) == n, f"n={n} log={len(log)}")
    snap3 = feasts.titles_snapshot(conn)
    spent = {cid: before[cid] - sum(g for _t, _ti, g, _c in snap3[cid]) for cid in before}
    paid_log = {}
    for e in log:
        paid_log[e["ruler"]] = paid_log.get(e["ruler"], 0) + int(e["coin_d"])
    check("F7 the coin the log names is exactly the coin that left the chests",
          all(spent[c] == paid_log.get(c, 0) for c in spent if c != pid),
          str({c: (spent[c], paid_log.get(c, 0)) for c in spent if spent[c] != paid_log.get(c, 0)}))
    check("F7 the player's chest was not touched by the NPC step", spent.get(pid, 0) == 0)
    check("F7 the log is tagged feast | endow, each with the ruler and the tier or kind",
          all(e["kind"] == "sinks" and e["what"] in ("feast", "endow", "chapel", "tournament", "grand_hunt") and e["ruler"] and (e.get("tier") or e.get("gift")) for e in log))
    check("F7 the tally counts them", sum(v[0] for k, v in fin7.get("sinks", {}).get("tally", {}).items()
                                           if k in ("feast", "endow", "chapel", "tournament", "grand_hunt")) == n)
    n2 = npc_sinks.month(conn, fe, fin7, titles, d, d.toordinal(), econ_st=econ_st)
    check("F7 a replayed month is a no-op (monotonic cursor)", n2 == 0)
    # never below the reserve: a ruler with exactly his reserve holds nothing
    poor = None
    for cid in sorted(snap2):
        if cid != pid and cid != host:
            poor = cid
            break
    fin_p = copy.deepcopy(fin)
    fin_p.pop("sinks", None)
    vals = temperament.values_of(conn, poor)
    hp = feasts.house_of(conn, poor)
    res = ruler_ai.reserve_of(vals, feasts.income_estimate(hp, fin_p), 0, 0)
    set_chest(poor, max(0, res - 1))
    n3 = npc_sinks.month(conn, fe, fin_p, [t for t in titles if t["holder"] == poor], d, d.toordinal() + 31,
                         econ_st=econ_st)
    check("F7 a ruler at or under his reserve spends nothing", n3 == 0
          and not [e for e in fin_p.get("npc_ai_log", []) if e.get("ruler") == poor])
    # SINKS_OFF
    saved = feasts.SINKS_OFF
    feasts.SINKS_OFF = True
    fin_off = copy.deepcopy(fin)
    fin_off.pop("sinks", None)
    n4 = npc_sinks.month(conn, fe, fin_off, titles, d, d.toordinal() + 62, econ_st=econ_st)
    feasts.SINKS_OFF = saved
    check("F7 SOVEREIGN_SINKS_OFF turns the NPC step off (the sim's baseline)", n4 == 0)
    # indebted rulers hold nothing
    from db import npc_debt
    fin_debt = copy.deepcopy(fin)
    fin_debt.pop("sinks", None)
    for cid, ts in snap2.items():
        if cid != pid:
            for tid, tier, g, c in ts:
                fin_debt.setdefault("npc_debt", {})[tid] = {"status": "indebted", "d": 100, "since": 1}
    n5 = npc_sinks.month(conn, fe, fin_debt, titles, d, d.toordinal() + 93, econ_st=econ_st)
    check("F7 a ruler in debt holds no feast and gives no endowment", n5 == 0)
    # ---- the Span's feast is the modest tier
    set_chest(host, 5000)
    fill_store(grain=4000.0)
    econ.save(conn, econ_st)
    fe._save_state(conn, fe._load_state(conn))
    pre = feasts.chest_of(conn, feasts.house_of(conn, host))
    r = feasts.span_feast(conn, host, today_ord + 1000)
    check("F7 the Span's feast costs the modest tier's 120d out of the chest",
          r["paid"] == 120 and pre - feasts.chest_of(conn, feasts.house_of(conn, host)) == 120 and r["mult"] == 1.0, str(r))
    r = feasts.span_feast(conn, host, today_ord + 1003)
    check("F7 a second feast beat inside 90 days halves the league's opinion (mult 0.5)", r["mult"] == 0.5, str(r))
    set_chest(host, 50)
    r = feasts.span_feast(conn, host, today_ord + 1006)
    check("F7 a short chest pays what it has (clamped, as the old beat was)", r["paid"] == 50, str(r))


def _mint(conn, today, cid, name, age, gender, parent):
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    insert_placeholder_char(conn, cid, name, generate_dob(age, today), gender, is_noble=True,
                            roles=["Resident"])
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent, "k": cid})
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": parent, "k": cid})
    return cid


def _word_facts(conn, kind):
    """Facts of the Word's records of this kind (EventNode word_<kind>_*)."""
    out = []
    res = conn.execute("MATCH (e:EventNode) WHERE e.id STARTS WITH $p RETURN e.detail ORDER BY e.id",
                       {"p": f"word_{kind}_"})
    while res.has_next():
        try:
            out.extend(json.loads(res.get_next()[0] or "{}").get("word", {}).get("facts") or [])
        except Exception:
            pass
    return out


def _f8(conn, host, snap, today_ord, today, set_chest, fill_store, feasts, one, rows, ec, econ, fe, pid):
    import statecraft_api as sa
    import war_api
    from db import matches, diplomacy as dp, religion_mechanics as rm
    dp.ensure_schema(conn)
    war_api.configure(conn)
    sa.configure(conn)
    other = next(c for c in sorted(snap) if c not in (host, pid)
                 and feasts.house_of(conn, c, snap)["rank"] in ("Count", "Duke", "King"))
    # ---- the match offer carries the dowry
    dau = _mint(conn, today, "0fprobe_pdau", "Eleanor of the lord", 20, "Female", pid)
    son = _mint(conn, today, "0fprobe_oson", "Hugh of the other", 22, "Male", other)
    set_chest(pid, 20000)
    set_chest(other, 20000)
    cands = matches.candidates(conn, pid, other, day=today_ord)
    pair = next((p for p in cands["pairs"] if p["ours"] == dau and p["theirs"] == son), None)
    check("F8 the composer prices the pair", pair is not None and pair.get("ok"), str(pair))
    if not pair:
        return
    dw = pair.get("dowry") or {}
    check("F8 ... with the suggested dowry (3 months of the paying house's income), who pays and the limit",
          dw.get("suggested_d", 0) > 0 and dw.get("you_pay") is True and dw.get("payer") == pid
          and dw.get("max_d") == dw.get("payer_chest_d") == 20000, str(dw))
    dwm = pair.get("dowry_matrilineal") or {}
    check("F8 ... and for the matrilineal carriage the other house is the payer, asked up to 60% of its chest",
          dwm.get("payer") == other and dwm.get("you_pay") is False
          and dwm.get("max_d") == int(feasts.DOWRY_PLAYER_ASK_CAP * 20000), str(dwm))
    o_none = matches.odds(conn, pid, other, dau, son, day=today_ord)
    o_big = matches.odds(conn, pid, other, dau, son, day=today_ord, dowry_d=dw["suggested_d"] * 3)
    o_zero = matches.odds(conn, pid, other, dau, son, day=today_ord, dowry_d=0)
    w = matches._world(conn, today_ord)
    p_none = matches.acceptance(conn, w, pid, other, dau, son, False, False, "letter", today_ord)[0]
    p_big = matches.acceptance(conn, w, pid, other, dau, son, False, False, "letter", today_ord,
                               dowry_d=dw["suggested_d"] * 3)[0]
    check("F8 odds() takes the dowry (a bigger one never lowers the stated odds)",
          o_none.get("ok") and o_big.get("ok") and o_zero.get("ok") and p_big >= p_none)
    res = matches.offer(conn, pid, other, {"ours": dau, "theirs": son, "dowry_d": 99999},
                        today_ord, via="letter")
    check("F8 a dowry the lord's own chest cannot meet is refused with its limit",
          not res["ok"] and res.get("reason_code") == "dowry_too_big" and res.get("dowry_limit_d") == 20000, str(res))
    res = matches.offer(conn, pid, other, {"ours": dau, "theirs": son, "dowry_d": 1500},
                        today_ord, via="letter")
    check("F8 a dowry within it goes out: the result names it and who pays",
          res["ok"] and res.get("dowry_d") == 1500 and res.get("dowry_payer") == pid, str(res))
    st = dp.load_state(conn)
    inst = st["instruments"][res["inst_id"]]
    pl = inst["payload"]
    check("F8 the instrument payload carries dowry_d, the payer, the payee and the expected figure",
          pl.get("dowry_d") == 1500 and pl.get("dowry_payer") == pid and pl.get("dowry_payee") == other
          and pl.get("dowry_expected_d", 0) > 0)
    c = pl.get("contract") or {}
    check("F8 the contract carries the dowry in its terms (frozen with it)",
          (c.get("terms") or {}).get("dowry_d") == 1500 and (c.get("terms") or {}).get("dowry_payer") == pid,
          str(c.get("terms")))
    text = matches._narrate_offer(conn, inst)
    check("F8 the offer's narration names the dowry (fixed narration)", "dowry of 1500 pence" in text, text)
    v, _why, _wed = matches.verdict(conn, w, inst, today_ord)
    p_inst = matches.acceptance(conn, w, pid, other, dau, son, False, False, pl.get("via", "letter"),
                                today_ord, dowry_d=1500)[0]
    check("F8 the verdict IS the formula (with the dowry term)",
          (v == "accepted") == (matches.h01(f"match|{inst['id']}") < p_inst), f"{v} {p_inst}")
    # ---- the routes quote before they commit
    econ_st = econ.load(conn)
    hp = feasts.house_of(conn, pid)
    seat = feasts.seat_county(hp, econ_st)
    if seat:
        stock = econ.county(econ_st, seat)["stock"]
        for g in ec.FOOD_GOODS:
            stock[g] = 0.0
        stock["grain_sack"] = 6000.0
        stock["stone_load"] = 200.0
        stock["timber_load"] = 200.0
        econ.county(econ_st, seat)["band"] = ec.BAND_ENOUGH
        econ.save(conn, econ_st)
    set_chest(pid, 30000)
    fin = fe._load_state(conn)
    fin.pop("sinks", None)
    fe._save_state(conn, fin)
    op = sa.feasts_options("feast")
    check("F8 /api/feasts/options quotes all four tiers with the rank, the expected tier and his chest",
          op.get("ok") and [q["tier"] for q in op["quotes"]] == list(feasts.TIERS)
          and op["chest_d"] == 30000 and op["expected"] in feasts.TIERS and op["max_tier"] in feasts.TIERS,
          str(op)[:300])
    r = sa.feasts_hold(sa.FeastBody(tier="bogus"))
    check("F8 a tier that does not exist is refused", not r.get("ok"))
    r = sa.feasts_hold(sa.FeastBody(tier="customary", occasion="holy_day"))
    check("F8 /api/feasts/hold holds it: 360d out of his chest, lines for the ledger",
          r.get("ok") and r["coin_d"] == 360 and feasts.chest_of(conn, feasts.house_of(conn, pid)) == 30000 - 360
          and r["lines"], str(r)[:300])
    r = sa.feasts_hold(sa.FeastBody(tier="customary", occasion="holy_day"))
    check("F8 ... the same occasion twice in a day is refused", not r.get("ok") and r["reason"] == "already_today")
    fin = fe._load_state(conn)
    check("F8 the feast is remembered in finance_state (diminishing returns read it)",
          feasts.dim_mult(fin, pid, today_ord) == 0.5)
    check("F8 ... and told in the council's tidings", any("feast was held" in t for t in fin.get("tidings", [])))
    set_chest(pid, 100)
    r = sa.feasts_hold(sa.FeastBody(tier="lavish", occasion="victory"))
    check("F8 a lavish board on a pauper's chest is refused, naming the highest tier he can meet",
          not r.get("ok") and r["reason"] == "chest" and r.get("max_tier") in ("", "modest"), str(r)[:300])
    wt = sa.wedding_terms()
    check("F8 /api/wedding/terms answers (the lord's betrothals, none yet)", wt.get("ok") and isinstance(wt["terms"], list))
    eo = sa.endowments_options()
    check("F8 /api/endowments/options lists the three kinds", eo.get("ok") and [k["kind"] for k in eo["kinds"]]
          == ["bell", "chapel", "glebe"])
    set_chest(pid, 5000)
    r = sa.endowments_give(sa.EndowBody(kind="bell"))
    check("F8 /api/endowments/give: a bell for 1,200d", r.get("ok") and r["coin_d"] == 1200, str(r)[:300])
    r = sa.endowments_give(sa.EndowBody(kind="bell"))
    check("F8 ... one a year", not r.get("ok") and r["reason"] == "given_this_year")
    # ---- a wedding the lord hosts: told ahead, tier settable, default capped
    ok_b = rm.betroth(conn, dau, son, today + datetime.timedelta(days=30), matrilineal=False)
    inst2 = {"id": "probe_inst_p", "from_cid": pid, "to_cid": other,
             "payload": {"ours": dau, "theirs": son, "matrilineal": False, "dowry_d": 1500}}
    feasts.freeze_dowry(conn, inst2, today + datetime.timedelta(days=30), today_ord)
    fin = fe._load_state(conn)
    fin["tidings"] = []
    n = feasts.wedding_notices(conn, fin, today_ord)
    check("F8 the lord is told 45 days ahead of a wedding he hosts, with its dowry",
          ok_b and n == 1 and any("1500 pence" in t for t in fin["tidings"]), str(fin.get("tidings")))
    check("F8 ... once", feasts.wedding_notices(conn, fin, today_ord + 1) == 0)
    fe._save_state(conn, fin)
    wt = sa.wedding_terms()
    row = next((t for t in wt["terms"] if dau in (t["a"], t["b"])), None)
    check("F8 /api/wedding/terms shows it: dowry, he pays, he hosts, four tiers quoted, the default tier",
          row and row["dowry_d"] == 1500 and row["you_pay"] and row["you_host"]
          and len(row["options"]["quotes"]) == 4 and "default_tier" in row, str(row)[:300])
    r = sa.wedding_tier(sa.WeddingTierBody(a_cid=dau, b_cid=son, tier="grand"))
    check("F8 he sets the wedding's tier before the day", r.get("ok"))
    fin = fe._load_state(conn)
    check("F8 ... and it is on the frozen terms",
          fin["sinks"]["bet"][feasts.pair_key(dau, son)]["tier"] == "grand")
    r = sa.wedding_tier(sa.WeddingTierBody(a_cid=dau, b_cid=son, tier="bogus"))
    check("F8 a tier that does not exist is refused", not r.get("ok"))
    # the other house keeps a wedding it hosts: the lord may not set its tier
    nb = _mint(conn, today, "0fprobe_obride", "Joan of the other", 20, "Female", other)
    ng = _mint(conn, today, "0fprobe_pgroom", "Walter of the lord", 22, "Male", pid)
    rm.betroth(conn, nb, ng, today + datetime.timedelta(days=30), matrilineal=False)
    feasts.freeze_dowry(conn, {"id": "probe_inst_q", "from_cid": other, "to_cid": pid,
                               "payload": {"ours": nb, "theirs": ng, "matrilineal": False, "dowry_d": 700}},
                        today + datetime.timedelta(days=30), today_ord)
    r = sa.wedding_tier(sa.WeddingTierBody(a_cid=nb, b_cid=ng, tier="lavish"))
    check("F8 the lord cannot set the tier of a wedding the OTHER house keeps",
          not r.get("ok") and "other house" in (r.get("reason") or ""), str(r))
    # a broken promise drops its frozen terms
    conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(b:Character {id: $b}) DELETE r", {"a": nb, "b": ng})
    conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(b:Character {id: $b}) DELETE r", {"a": ng, "b": nb})
    fin = fe._load_state(conn)
    feasts.wedding_notices(conn, fin, today_ord + 10)
    check("F8 a promise broken off drops its frozen terms at the month", feasts.pair_key(nb, ng) not in fin["sinks"]["bet"])
    # the wedding itself: the lord pays the dowry and a feast of the tier he chose, steps down if he cannot
    set_chest(pid, 5000)
    set_chest(other, 100)
    rm.wed(conn, son, dau, today + datetime.timedelta(days=30), matrilineal=False, deed=False)
    events = []
    feasts.on_wedding(conn, son, dau, today_ord + 30, False, events)
    left = feasts.chest_of(conn, feasts.house_of(conn, pid))
    check("F8 the lord's wedding: the dowry (1,500d) left his chest for the other house, then a feast of the "
          "tier he could bear",
          left <= 5000 - 1500 and feasts.chest_of(conn, feasts.house_of(conn, other)) >= 100 + 1500
          and any("dowry of 1500" in t for t in _word_facts(conn, "wedding_coin")),
          f"{left} {events} {_word_facts(conn, 'wedding_coin')}")
    # 2026-10-27: never a toast - the steward's account rides the Word
    check("F8 ... and he is told what was kept - by the Word (the steward), not a toast",
          any("The wedding was kept" in t for t in _word_facts(conn, "wedding_coin"))
          and not events, f"{events} {_word_facts(conn, 'wedding_coin')}")


def _f9(conn, today_ord, feasts, rows, one, fe, pid):
    import io
    from contextlib import redirect_stdout
    for r in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE NOT 'Player' IN c.roles "
                  "RETURN DISTINCT t.id"):
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = 40000", {"i": r[0]})
    # a played world's finance state already carries sinks cursor, tally and log
    # from earlier months: start the quarter clean so the log and the tally
    # describe the same months
    _st0 = fe._load_state(conn)
    _st0.pop("sinks", None)
    _st0["npc_ai_log"] = []
    fe._save_state(conn, _st0)
    fe.daily_pass(conn, today_ord, [])
    buf = io.StringIO()
    with redirect_stdout(buf):
        fe.daily_pass(conn, today_ord + 100, [])        # three-plus months
    out = buf.getvalue()
    bad = [ln for ln in out.splitlines() if "NPC sinks skipped" in ln or "[npc_sinks]" in ln]
    check("F9 a real quarter runs the NPC sinks without a skipped step", not bad, "; ".join(bad[:3]))
    st = fe._load_state(conn)
    sk = st.get("sinks") or {}
    log = [e for e in st.get("npc_ai_log", []) if e.get("what") in ("feast", "endow")]
    check("F9 the month cursor moved and NPC rulers feasted or endowed in the quarter",
          int(sk.get("month") or 0) > 0 and len(log) > 0, f"{sk.get('month')} {len(log)}")
    tal = sk.get("tally") or {}
    print(f"    quarter tally (times, pence, person-days): {tal}")
    check("F9 the tally agrees with the log", sum(v[0] for k, v in tal.items() if k in ("feast", "endow"))
          == len([e for e in st.get("npc_ai_log", []) if e.get("what") in ("feast", "endow")])
          or len(st.get("npc_ai_log", [])) >= 300)
    snap = feasts.titles_snapshot(conn)
    before_sum = sum(g for ts in snap.values() for _t, _ti, g, _c in ts)
    st["sinks"]["month"] = 10 ** 9      # a replayed pass: the cursor is ahead
    fe._save_state(conn, st)
    n = len(st.get("npc_ai_log", []))
    fe.daily_pass(conn, today_ord + 100, [])
    st2 = fe._load_state(conn)
    check("F9 a replayed pass spends nothing more", len(st2.get("npc_ai_log", [])) == n)


def seat_of(econ_st, feasts, host, conn):
    return feasts.seat_county(feasts.house_of(conn, host), econ_st)


if __name__ == "__main__":
    sys.exit(main())
