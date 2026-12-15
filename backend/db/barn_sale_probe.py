"""The barns sold at market (scarcity v2.19, user 10-26): the lords sell their barn surplus to their county.

The multure and the render in kind filled the lords' barns and nothing ever left them but the dearth gift: the
grain rotted, earned nothing, and famine got WORSE. Now each month, at the render strike, a lord's steward offers
the food a barn holds above its household's reserve to the barn's county store; the folk buy what the store lacks
of its target and what they can afford, and pay the lord (the Count's dues going to the Count where he is another
lord). The PLAYER's steward sells only on his standing order (finance_policy "barn_sales") and he may sell by hand.

Verifies:
A  castellans.sell_surplus (pure, on an econ copy): a full barn sells its surplus above the reserve; perishables
   first; the store fills only to its target; poor folk buy less (and a county pledged out buys less); the folk's
   purse pays exactly the goods' price; a barn under its reserve sells nothing and a 'stores' steward keeps twice
   the reserve; a replayed month sells nothing twice.
B  finance_engine._sell_barns: the folk's coin reaches the lord's top title, less the market dues which reach the
   Count when he is another lord and stay when he is not; the lord's income tally; coin is conserved.
C  The player's month (_run_month): 'keep' (the default) sells nothing; 'surplus_12' sells only above a year;
   'surplus_6' sells more than 'surplus_12'; a 'stores' steward keeps twice; the book line is real coin.
D  castellans.sell_from_barn (the lord's hand): sells up to the units asked at the store's price; the folk pay his
   top title; bounded by the store's room and the folk's means; a double click the same day sells once; not his
   barn, a bad quantity, an empty barn are refused with a reason.
E  The steward's envelope: 'barn_sales' defaults to keep, binds from the next account (set_policy -> promote),
   refuses an unknown value; the Economy view's barns payload carries the barns and both settings.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe barn_sale_probe
"""
import copy
import datetime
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

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="barn_sale_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "barn_sale_probe"))
            ph.assert_single_identity()
            run(conn)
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


def run(conn):
    from db import castellans, econ, finance_engine as fe

    _live_locs = {}
    tick_engine.configure(conn, None, lambda: _live_locs)
    w_ord, w_date = econ.world_date(conn)
    est0 = econ.load(conn)
    econ.ensure_seeded(conn, est0, today_ord=w_ord, d=w_date)
    econ.save(conn, est0)
    fe.ensure_schema(conn)

    _pure(econ, castellans, est0)
    _split(conn, econ, castellans, fe, est0)
    _player_month(conn, econ, castellans, fe)
    _npc_month(conn, econ, castellans, fe)
    _by_hand(conn, econ, castellans, fe)
    _envelope(conn, econ, castellans, fe)


# --------------------------------------------------------------------------------------------------
# A  the pure sale
# --------------------------------------------------------------------------------------------------

FOOD = ("bread_batch", "flour_sack", "grain_sack", "ale_cask", "fish_barrel", "fresh_fish_load")


def _fresh(est0, cid, barn=None, folk_extra=2_000_000, fort="bs_fort"):
    """An econ copy: the county's food stores emptied (room to the whole target), its folk rich, one barn."""
    from db import econ
    st = copy.deepcopy(est0)
    c = st["counties"][cid]
    for g in FOOD:
        c["stock"][g] = 0.0
    c["folk_d"] = econ.folk_reserve(st, cid) + int(folk_extra)
    st.pop("barn_sold", None)
    st.setdefault("barns", {})[fort] = dict(barn or {})
    econ.reprice_county(st, cid)
    return st, c


def _room(econ, st, cid, g):
    return max(0.0, econ.raw_target_of(st, cid, g) - float(st["counties"][cid]["stock"].get(g, 0.0) or 0.0))


def _pure(econ, castellans, est0):
    import datetime as _dt
    from db import econ_catalog as ec
    cid = sorted(est0["counties"])[0]
    fort = "bs_fort"
    heads = 20
    res12 = castellans.barn_reserve_pd(heads, 12)
    check("A0 the reserve is heads x the month's board x months (and a 'stores' steward keeps twice)",
          res12 == heads * 15 * 12 and castellans.barn_reserve_pd(heads, 12, True) == 2 * res12, str(res12))

    # A1 a full barn sells its surplus above the reserve; the store fills only to its target
    st, c = _fresh(est0, cid)
    room_g = _room(econ, st, cid, "grain_sack")
    check("A1.0 setup: the county's store has room for grain", room_g > 50.0, str(room_g))
    want = round(room_g / 2.0, 2)
    barn_g = round(res12 / 25.0 + want, 2)              # the reserve, plus half the store's room
    st["barns"][fort] = {"grain_sack": barn_g}
    folk0 = int(c["folk_d"])
    out = castellans.sell_surplus(st, cid, fort, res12, "1067-03")
    sold_g = dict((g, u) for g, u, _v in out["lots"]).get("grain_sack", 0.0)
    check("A1a a full barn sells exactly its surplus above the reserve (the store had the room)",
          abs(sold_g - want) < 0.05 and out["value"] > 0, f"sold {sold_g} want {want} {out}")
    left_pd = econ.barn_food_pd(st, fort)
    check("A1b the barn keeps its household's reserve (real goods: the barn lost what the store gained)",
          abs(left_pd - res12) <= 30 and abs(float(c["stock"]["grain_sack"]) - sold_g) < 0.02,
          f"left {left_pd} vs reserve {res12}")
    check("A1c the folk's purse paid exactly the goods' price (coin moves, none is made)",
          folk0 - int(c["folk_d"]) == out["value"] > 0, f"{folk0} -> {c['folk_d']} value {out['value']}")
    again = castellans.sell_surplus(st, cid, fort, res12, "1067-03")
    check("A1d a replayed month sells nothing twice", again["value"] == 0 and not again["lots"]
          and folk0 - int(c["folk_d"]) == out["value"])

    # A2 the store fills only to its target, however much the barn holds
    st, c = _fresh(est0, cid, {"grain_sack": 100000.0})
    out = castellans.sell_surplus(st, cid, fort, res12, "1067-03")
    tgt = econ.raw_target_of(st, cid, "grain_sack")
    check("A2 a barn of 100000 sacks fills the store to its target and no further",
          abs(float(c["stock"]["grain_sack"]) - tgt) < 0.05 and out["value"] > 0,
          f"stock {c['stock']['grain_sack']} target {tgt}")

    # A3 perishables first: the folk can pay for a little only - it is bread, never grain
    st, c = _fresh(est0, cid, {"bread_batch": 50.0, "flour_sack": 50.0, "grain_sack": 5000.0}, folk_extra=0)
    price_b = econ.price_d(st, cid, "bread_batch")
    c["folk_d"] = econ.folk_reserve(st, cid) + int(16 * price_b / 0.25)       # the means for ~16 loaves
    rb = _room(econ, st, cid, "bread_batch")
    out = castellans.sell_surplus(st, cid, fort, 0, "1067-03")
    goods = [g for g, _u, _v in out["lots"]]
    check("A3 the folk's means run out on the perishables: bread (then flour) is sold, the grain stays",
          goods and goods[0] == "bread_batch" and "grain_sack" not in goods
          and float(st["barns"][fort].get("grain_sack", 0.0)) == 5000.0, f"{out['lots']} bread room {rb}")
    order = [ec.EAT_ORDER.index(g) for g in goods]
    check("A3b the lots follow the eating order (perishables first)", order == sorted(order), str(goods))

    # A4 poor folk buy less; folk at their reserve buy nothing; a county pledged out (render, tallage) buys less
    vals = {}
    for tag, extra in (("poor", 400), ("middling", 40000), ("rich", 2_000_000)):
        st, c = _fresh(est0, cid, {"grain_sack": 100000.0}, folk_extra=extra)
        vals[tag] = castellans.sell_surplus(st, cid, fort, res12, "1067-03")["value"]
    check("A4a the poorer the folk, the less they buy", 0 < vals["poor"] < vals["middling"] < vals["rich"], str(vals))
    st, c = _fresh(est0, cid, {"grain_sack": 100000.0}, folk_extra=0)
    check("A4b folk at their reserve buy nothing",
          castellans.sell_surplus(st, cid, fort, res12, "1067-03")["value"] == 0)
    st, c = _fresh(est0, cid, {"grain_sack": 100000.0}, folk_extra=40000)
    pledged = {cid: 39000}
    v_pl = castellans.sell_surplus(st, cid, fort, res12, "1067-03", pending=pledged)["value"]
    check("A4c coin already pledged out of the folk's purse (the render, the tallage) is not spent twice",
          v_pl < vals["middling"], f"{v_pl} vs {vals['middling']}")

    # A5 a barn under its reserve sells nothing; a stores steward keeps twice the reserve
    pd_have = int(res12 * 1.5)
    st, c = _fresh(est0, cid, {"grain_sack": pd_have / 25.0})
    below = castellans.sell_surplus(st, cid, fort, res12 * 2, "1067-03")["value"]
    st, c = _fresh(est0, cid, {"grain_sack": pd_have / 25.0})
    above = castellans.sell_surplus(st, cid, fort, res12, "1067-03")["value"]
    check("A5 a barn under its reserve sells nothing (a 'stores' steward's doubled reserve holds 1.5 years back); "
          "over it, it sells", below == 0 and above > 0, f"{below} {above}")
    st, c = _fresh(est0, cid, {"grain_sack": 100.0})
    check("A5b a barn in a county the economy does not keep sells nothing",
          castellans.sell_surplus(st, "no_such_county", fort, 0, "1067-03")["value"] == 0
          and castellans.sell_surplus(st, cid, "", 0, "1067-03")["value"] == 0)


# --------------------------------------------------------------------------------------------------
# B  who pays whom
# --------------------------------------------------------------------------------------------------

def _split(conn, econ, castellans, fe, est0):
    from db import merchant_travel as mt
    cid = sorted(est0["counties"])[0]
    fort = "bs_fort"
    heads = {fort: 20}
    for tag, count_title in (("another lord's county", "T_B"), ("his own county", "T_A")):
        st, c = _fresh(est0, cid, {"grain_sack": 100000.0})
        titles = {"T_A": {"id": "T_A", "holder": "A", "is_player": False},
                  "T_B": {"id": "T_B", "holder": "B", "is_player": False}}
        top = {"id": "T_A", "is_player": False}
        gd = {"T_A": 0, "T_B": 0}
        inc = {}
        folk0 = int(c["folk_d"])
        sacks, took = fe._sell_barns(conn, {}, st, titles, {cid: count_title}, top, "A", {fort: cid}, heads, 12, False,
                                     "1067-03", {}, gd, inc)
        paid = folk0 - int(c["folk_d"])
        mult = mt.dues_mult(conn, {}, "T_B", cid, econ_st=st)
        dues = mt.market_dues(paid, mult)
        if count_title == "T_B":
            ok = (paid > 0 and gd["T_B"] == dues > 0 and gd["T_A"] == paid - dues and took == paid - dues
                  and inc.get("B") == dues and inc.get("A") == paid - dues)
        else:
            ok = paid > 0 and gd["T_A"] == paid and gd["T_B"] == 0 and took == paid and inc.get("A") == paid
        check(f"B {tag}: the folk pay the lord's top title"
              + (", the market dues go to the Count" if count_title == "T_B" else ", the dues stay his own (none paid)")
              + "; every penny the folk paid reached a title (coin conserved)",
              ok and sum(gd.values()) == paid and sacks > 0, f"paid {paid} dues {dues} {gd} {inc} sacks {sacks}")


# --------------------------------------------------------------------------------------------------
# C  the player's month
# --------------------------------------------------------------------------------------------------

def _player(conn):
    return ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0][0]


def _player_month(conn, econ, castellans, fe):
    pid = _player(conn)
    st = fe._load_state(conn)
    barns, top = castellans.player_barns(conn, st, pid)
    check("C0 setup: the player holds a seat barn", bool(barns) and bool(top))
    if not barns:
        return
    b = barns[0]
    fort, cid, heads = b["fort"], b["county"], b["heads"]
    r12 = castellans.barn_reserve_pd(heads, 12)
    w_ord, w_date = econ.world_date(conn)
    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    calls = []
    orig = castellans.sell_surplus

    def spy(econ_, cid_, dest, reserve_pd, mk, **kw):
        got = orig(econ_, cid_, dest, reserve_pd, mk, **kw)
        calls.append((cid_, dest, int(reserve_pd), mk, got))
        return got
    castellans.sell_surplus = spy
    results = {}
    try:
        for i, (tag, order, focus) in enumerate((("keep", "keep", "accounts"), ("12", "surplus_12", "accounts"),
                                                 ("6", "surplus_6", "accounts"), ("6stores", "surplus_6", "stores"))):
            day = datetime.date(w_date.year + 2, 3 + i, 1)
            calls.clear()
            # the barn holds three quarters of a year's reserve, the county's store has room, its folk the coin;
            # the render in kind is remitted so nothing else moves the barn before the sale
            c = est["counties"][cid]
            for g in FOOD:
                c["stock"][g] = 0.0
            c["folk_d"] = econ.folk_reserve(est, cid) + 4_000_000
            est.setdefault("barns", {})[fort] = {"grain_sack": round(0.75 * r12 / 25.0, 2)}
            est.pop("barn_sold", None)
            econ.set_edict(est, cid, "remit", day.toordinal() + 400)
            st["policy"] = {top: {"barn_sales": order, "focus": focus}}
            st["policy_next"] = {}
            fe._run_month(conn, day, day.toordinal(), [], st, econ=est)
            mine = [x for x in calls if x[1] == fort]
            sold = sum(x[4]["value"] for x in mine)
            results[tag] = (sold, mine)
    finally:
        castellans.sell_surplus = orig
    check("C1 'keep' (the default) sells nothing: the steward is not even asked", results["keep"][1] == [] and
          results["keep"][0] == 0, str(results["keep"]))
    check("C2 'surplus_12' offers the barn above a year of its household's eating - and the barn holds less, so "
          "nothing sells", len(results["12"][1]) == 1 and results["12"][1][0][2] == r12 and results["12"][0] == 0,
          str(results["12"]))
    check("C3 'surplus_6' offers above half a year, so more is sold than under 'surplus_12'",
          len(results["6"][1]) == 1 and results["6"][1][0][2] == castellans.barn_reserve_pd(heads, 6)
          and results["6"][0] > results["12"][0], str(results["6"]))
    check("C4 a 'stores' steward keeps twice the reserve: 'surplus_6' under 'stores' reserves a full year and "
          "sells nothing", len(results["6stores"][1]) == 1 and results["6stores"][1][0][2] == r12
          and results["6stores"][0] == 0, str(results["6stores"]))
    # the book: the sale is a real line with the coin in it
    rows = ph.rows(conn, "MATCH (l:LedgerNode {kind: 'month'}) WHERE l.title_id = $t RETURN l.day, l.net, l.lines "
                         "ORDER BY l.day", {"t": top})
    import json
    sale_day = datetime.date(w_date.year + 2, 5, 1).toordinal()
    lines = {}
    for day_, net, lns in rows:
        if int(day_) == sale_day:
            lines = {"net": int(net), "lines": json.loads(lns or "[]")}
    sold_line = [l for l in lines.get("lines", []) if str(l.get("label", "")).startswith("Your steward sold ")]
    check("C5 the book's line is fixed narration and carries the real coin the folk paid",
          len(sold_line) == 1 and int(sold_line[0]["amount"]) > 0 and "sacks of grain from your barns at market for"
          in sold_line[0]["label"] and int(sold_line[0]["amount"]) <= results["6"][0], str(lines)[:400])


def _npc_month(conn, econ, castellans, fe):
    """An NPC lord's month: his steward offers his seat barn above a year of its household, unasked, and the
    folk's coin reaches his title."""
    from db import finance_model as fm
    titles, lieges, demesne = fe._bulk_world(conn)
    pid = _player(conn)
    by_h = {}
    for t_ in titles.values():
        if t_["holder"]:
            by_h.setdefault(t_["holder"], []).append(t_)
    single = [(h, v[0]) for h, v in sorted(by_h.items())
              if h != pid and len(v) == 1 and v[0]["tier"] == "Count" and v[0]["id"] in demesne]
    check("C6.0 setup: an NPC lord of one county", bool(single))
    if not single:
        return
    lord, lt = single[len(single) // 2]
    lc = demesne[lt["id"]]["county"]
    seat = fe._npc_seat(conn, lt, [lt], demesne, fe._county_forts(conn))
    w_ord, w_date = econ.world_date(conn)
    day = datetime.date(w_date.year + 4, 6, 1)
    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    c = est["counties"][lc]
    for g in FOOD:
        c["stock"][g] = 0.0
    c["folk_d"] = econ.folk_reserve(est, lc) + 4_000_000
    est.setdefault("barns", {})[seat] = {"grain_sack": 20000.0}
    est.pop("barn_sold", None)
    econ.set_edict(est, lc, "remit", day.toordinal() + 400)       # nothing else moves the barn before the sale
    st = fe._load_state(conn)
    st["policy"] = {}
    st["policy_next"] = {}
    calls = []
    orig = castellans.sell_surplus

    def spy(econ_, cid_, dest, reserve_pd, mk, **kw):
        got = orig(econ_, cid_, dest, reserve_pd, mk, **kw)
        calls.append((cid_, dest, int(reserve_pd), mk, got))
        return got
    castellans.sell_surplus = spy
    g0 = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": lt["id"]})[0][0]
    f0 = int(c["folk_d"])
    try:
        fe._run_month(conn, day, day.toordinal(), [], st, econ=est)
    finally:
        castellans.sell_surplus = orig
    mine = [x for x in calls if x[0] == lc and x[1] == seat]
    heads = int(fe._wage_quota(fm.HOUSEHOLD_TIER.get(lt["tier"], 2))[1])
    check("C6 an NPC lord's steward sells his seat barn unasked, above a year of his household's eating",
          len(mine) == 1 and mine[0][2] == castellans.barn_reserve_pd(heads, 12) and mine[0][4]["value"] > 0
          and mine[0][3] == day.strftime("%Y-%m"), str(calls[:3]))
    g1 = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": lt["id"]})[0][0]
    check("C6b the coin is the folk's: their purse fell by at least the sale (who gets it is B's check)",
          # The month also pays the folk their small inflows (the lord's wages and board, alms: ~0.1%
          # of this sale), so the purse falls by the sale less those; 1% slack covers them, nothing
          # near the sale itself could be minted.
          mine and f0 - int(c["folk_d"]) >= 0.99 * mine[0][4]["value"], f"folk {f0}->{c['folk_d']} gold {g0}->{g1} sale {mine[0][4] if mine else None}")


# --------------------------------------------------------------------------------------------------
# D  by hand
# --------------------------------------------------------------------------------------------------

def _by_hand(conn, econ, castellans, fe):
    from db import purse
    pid = _player(conn)
    st = fe._load_state(conn)
    barns, top = castellans.player_barns(conn, st, pid)
    if not barns:
        check("D0 setup: a seat barn", False)
        return
    fort, cid = barns[0]["fort"], barns[0]["county"]
    w_ord, w_date = econ.world_date(conn)
    day = datetime.date(w_date.year + 3, 1, 5)

    def stage(grain, folk_extra=4_000_000, stock=0.0):
        est = econ.load(conn)
        econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
        c = est["counties"][cid]
        for g in FOOD:
            c["stock"][g] = 0.0
        c["stock"]["grain_sack"] = stock
        c["folk_d"] = econ.folk_reserve(est, cid) + folk_extra
        est.setdefault("barns", {})[fort] = {"grain_sack": grain} if grain else {}
        econ.reprice_county(est, cid)
        econ.save(conn, est)
        return est

    def read():
        e = econ.load(conn)
        return (int(e["counties"][cid]["folk_d"]), float(e["counties"][cid]["stock"].get("grain_sack", 0.0)),
                float((e.get("barns") or {}).get(fort, {}).get("grain_sack", 0.0)),
                purse.balance(conn, (purse.TITLE, top), e))
    est = stage(500.0)
    room = _room(econ, est, cid, "grain_sack")
    f0, s0, b0, t0 = read()
    res = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 5, day)
    f1, s1, b1, t1 = read()
    check("D1 the lord sells 5 sacks by hand: the folk pay the price, his top title is credited the same (less the "
          "Count's dues when another lord holds the county), the goods move barn -> store",
          res["ok"] and abs(res["sold_units"] - 5.0) < 1e-6 and res["paid_d"] > 0 and f0 - f1 == res["paid_d"]
          and t1 - t0 == res["paid_d"] - res["dues_d"] == res["net_d"] and abs((b0 - b1) - 5.0) < 1e-6
          and abs((s1 - s0) - 5.0) < 1e-6, f"{res} folk {f0 - f1} title {t1 - t0} barn {b0 - b1} store {s1 - s0}")
    res2 = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 5, day)
    f2, s2, b2, t2 = read()
    check("D2 a double click the same day sells once (keyed by the day): nothing moves the second time",
          not res2["ok"] and "already" in res2["reason"] and (f2, s2, b2, t2) == (f1, s1, b1, t1), str(res2))
    day2 = day + datetime.timedelta(days=1)
    res3 = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 5, day2)
    check("D2b ... and the next day he may sell again", res3["ok"] and res3["sold_units"] > 0, str(res3))

    # bounded by the store's room: ask for the whole barn, the store takes only up to its target
    est = stage(100000.0)
    tgt = econ.raw_target_of(est, cid, "grain_sack")
    res = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 99999, day + datetime.timedelta(days=5))
    f1, s1, b1, t1 = read()
    check("D3 bounded by the store's room: asked for 99999 sacks, the county takes only up to its target",
          res["ok"] and 0 < res["sold_units"] <= tgt + 0.05 and s1 <= tgt + 0.05, f"{res} stock {s1} target {tgt}")
    # bounded by the folk's means
    est = stage(100000.0, folk_extra=200)
    res = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 99999, day + datetime.timedelta(days=9))
    f1, s1, b1, t1 = read()
    rich = res["sold_units"]
    check("D4 bounded by the folk's means: poor folk take a few sacks, and never go below their reserve",
          res["ok"] and 0 < rich < tgt / 4.0 and f1 >= econ.folk_reserve(est, cid) - 1, f"{res} folk {f1}")
    est = stage(100000.0, folk_extra=0)
    res = castellans.sell_from_barn(conn, pid, fort, "grain_sack", 10, day + datetime.timedelta(days=13))
    check("D4b folk at their reserve cannot pay: refused with a reason, nothing moves",
          not res["ok"] and res["reason"] and res["sold_units"] == 0, str(res))
    # refusals
    est = stage(50.0)
    other = ph.rows(conn, "MATCH (l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id")[0][0]
    day3 = day + datetime.timedelta(days=20)
    check("D5 not one of his barns, a bad quantity, an unknown good, an empty barn are all refused",
          not castellans.sell_from_barn(conn, pid, "no_such_fort", "grain_sack", 5, day3)["ok"]
          and not castellans.sell_from_barn(conn, pid, fort, "grain_sack", -3, day3)["ok"]
          and not castellans.sell_from_barn(conn, pid, fort, "grain_sack", 0, day3)["ok"]
          and not castellans.sell_from_barn(conn, pid, fort, "no_such_good", 5, day3)["ok"]
          and not castellans.sell_from_barn(conn, pid, fort, "wool_sack", 5, day3)["ok"], other)
    # route
    import finance_api
    finance_api.configure(conn)
    est = stage(500.0)
    out = finance_api.post_barn_sell(finance_api.BarnSellBody(title_id=top, fort_id=fort, good="grain_sack",
                                                              units=3))
    out_bad = finance_api.post_barn_sell(finance_api.BarnSellBody(title_id="not_his_title", fort_id=fort,
                                                                  good="grain_sack", units=3))
    check("D6 the route POST /api/finance/barn/sell sells for a held title and refuses a seal that is not his",
          out["ok"] and not out_bad["ok"], f"{out} {out_bad}")


# --------------------------------------------------------------------------------------------------
# E  the envelope and the view
# --------------------------------------------------------------------------------------------------

def _envelope(conn, econ, castellans, fe):
    from db import finance_policy as fp
    pid = _player(conn)
    st = fe._load_state(conn)
    barns, top = castellans.player_barns(conn, st, pid)
    st["policy"] = {}
    st["policy_next"] = {}
    check("E1 the player's default is 'keep'", fp.policy_of(st, top)["barn_sales"] == "keep"
          and fp.POLICY_DEFAULTS["barn_sales"] == "keep")
    fe._save_state(conn, st)
    bad = fp.set_policy(conn, pid, top, barn_sales="sell_everything")
    good = fp.set_policy(conn, pid, top, barn_sales="surplus_6")
    st = fe._load_state(conn)
    check("E2 an unknown order is refused; a good one binds from the next account (policy_next, not yet policy)",
          not bad["ok"] and good["ok"] and fp.policy_of(st, top)["barn_sales"] == "keep"
          and (st.get("policy_next") or {}).get(top, {}).get("barn_sales") == "surplus_6", str(good))
    fp.promote(st, top)
    check("E3 promotion (after the month's charge) puts it in force", fp.policy_of(st, top)["barn_sales"] == "surplus_6")
    fe._save_state(conn, st)
    fp.set_policy(conn, pid, top, barn_sales="surplus_12")
    view = fe.ledger_view(conn, pid).get("barns") or {}
    rows = view.get("barns") or []
    need = {"fort_id", "name", "county", "goods", "reserve_pd", "surplus_pd", "sell_price", "folk_can_pay_d"}
    check("E4 the Economy view's barns: per barn the goods, reserve, surplus, store price and the folk's means; plus "
          "the order in force and the pending one",
          bool(rows) and need <= set(rows[0]) and view.get("barn_sales") == "surplus_6"
          and view.get("barn_sales_next") == "surplus_12" and view.get("title_id") == top
          and set(view.get("choices") or []) == {"keep", "surplus_12", "surplus_6"}, str({k: v for k, v in view.items() if k != "barns"}))


if __name__ == "__main__":
    sys.exit(main())
