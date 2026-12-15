"""Coin conservation probe (db/coin_conservation_probe.py) - scarcity epic, 2026-10-25.

The user's rule: "Capping doesn't seem like a natural solution ... it goes against the ethos of
the game." Balance comes from real coin changing hands - who pays whom - never from a cap, so
every movement outside the land render, the tallage/geld and the mines must come out of a real
purse, title or till. If the payer cannot pay, less moves; nothing is created.

A   A toll moves exactly its amount from the payer (less nothing: the road's and the chain's
    skim leaves the world, it is never added), a short purse pays what it holds, the penniless
    pass free, and payer=None moves no coin.
B   A production week mints nothing: econ_step accrues no production dues and no purse or
    title changes by a penny.
C   A fine is ONE transfer, culprit -> title, limited to what he holds; a penniless culprit
    pays nothing; a replayed doom (same case key) neither pays nor debits twice.
D   A Market lot is bought by the county's FOLK, whose store it is (v2.19 B), out of their own
    purse, the county's Count title taking the market dues out of the price: folk at their reserve
    buy nothing (however rich their lord) and the lot stays with the seller, folk who can afford
    one lot of three buy that one, rich folk the rest; a lot bought at the market pays the folk,
    the dues to the title; a lord selling in his OWN county sells to its folk too (his dues his
    own). Every penny the folk pay reaches the seller or the title.
E   A shop's float comes from the county title: a new shop's till is lent by the chest, and the
    weekly drift moves real coin between the chest and the till.
F   Estates (v2.15 D): a childless soul's coin reaches a living parent, then a sibling, then the
    house head's chest, then the employer, then the county's title; the corpse is left with 0; a
    replayed death strikes once; an outlaw's chattels always reach a lord, his liege or a title.
    (Lender capacity and the loans' real funding are checked in loans_probe.py, J section.)
G   The commoners' purse and the church purse (v2.15 B, C, I): folk_d / church_d are real purses
    (a transfer in and out moves exact coin, a short one pays what it holds, a missing county
    moves nothing); a feast's coin reaches folk_d and an endowment's church_d; a week of town
    food draws the goods ONCE and moves no coin; the month's settlement moves coin folk -> title
    (v2.19 B: no wage - the works' output is the folk's - board on the books, the market dues on the
    comforts above the folk's reserve) and the goods not at all; a broke folk eats
    anyway, records folk_short and that is unrest; world coin (titles + purses + folk + church)
    is unchanged by every step.

H   The wage split (v2.15 A, I; db/wages_pay.py): what leaves a chest for the household is
    exactly what is paid out (named earners' purses + remittances + the seat county's folk_d);
    the chancellor and spymaster are paid; a councillor on the roster is paid once, at his
    dearest station; a poor lord pays part and his men are owed the rest (arrears, a small
    opinion fall, back wages made good when money returns); a servant sends his share to the
    folk_d of the county where his kin live (more in dearth, nothing when kinless); the player's
    month balances line for line; world coin is unchanged by the whole step.

L   The commons pay the render, the household is paid out of the chest, the seat follows what a lord
    holds (review-fix B1, H2, M3; 10-25): the month's coin render is gathered from the county's folk_d
    (all they hold and no more; the shortfall is not collected and is poverty, which is unrest), only
    the mine's share is struck from the seam; the tallage comes out of folk_d the same way; an NPC
    household whose chest cannot pay is paid what it holds and its men are owed the rest (no coin
    lifted, no faceless debt); a WHOLE month - render, wages cranked past every chest, the AI, the
    portions, the castles - changes world coin by exactly the mine's output less the named exits;
    and a duke whose capital county is taken keeps house at a county he still holds, the lost fort
    in one lord's books only.

I   Portions (v2.15 F, G; db/portions.py): a head pays each dependent kinsman out of his chest and
    chest out == purses in (world coin unchanged); a miser pays below the expectation and the
    kin's opinion falls, a generous lord pays above and it rises; a monk, an outlaw and a married-out
    daughter draw nothing, her husband's house keeps her; an uncle, a nephew and a cousin behind
    dead parents are found (and a soul with no landed line has "a house without land"); a wage a
    kinsman draws counts against his portion; the player's setting binds at the NEXT account, not
    now; a gift moves coin at once and counts toward the month; the ledger line == what the kin
    received.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe coin_conservation_probe
"""
import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import time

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
    work = tempfile.mkdtemp(prefix="coin_conservation_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "coin_conservation_probe"))
            ph.assert_single_identity()
            from db import econ as _econ, world_doctors as _wd
            if not _econ.load(conn).get("counties"):   # a fresh world: the econ-seed doctor runs at the game's boot
                _wd._mig_econ_seed(conn)
            run(conn)
            run_l(conn)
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
    from db import econ, econ_step, justice_engine as je, purse, tolls
    from db import finance_engine as fe
    from db import finance_roads, graft
    from db import merchant_travel as mt
    from db import trade_engine as te

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    from db import soul_spend as ss
    ss.OFF = True        # sections A-J measure the purses they paid; K turns the souls' spending back on

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def boxes():
        """Coin in the souls' strongboxes (cases C2b-2): the savings are still coin, kept in a box."""
        from db import strongbox
        return sum(purse.balance(conn, (purse.BOX, c_)) for c_ in strongbox.box_owners(conn))

    def total_money():
        from db import marriage_end
        return (int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) + boxes()
                + int(one("MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0])
                + marriage_end.escrow_in_flight(conn))     # a divorce's money on a letter is still coin

    def cgold(cid):
        return purse.balance(conn, (purse.CHAR, cid))

    def tgold(tid):
        return purse.balance(conn, (purse.TITLE, tid))

    def set_cgold(cid, g):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})

    def set_tgold(tid, g):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": int(g)})

    pid = one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]

    # Counties with a Count title and a settlement; the player's own, and one that is not.
    cands = rows(
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}), "
        "(c)-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN t.id, c.id, s.id ORDER BY t.id, s.id")
    held = {r[0] for r in rows("MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id",
                               {"p": pid})}
    seen, other, own = set(), None, None
    for tid, cid, sid in cands:
        if cid in seen:
            continue
        seen.add(cid)
        if tolls.county_title(conn, cid) != tid:
            continue
        if tid in held:
            own = own or (tid, cid, sid)
        elif other is None:
            other = (tid, cid, sid)
    check("setup: a county whose Count title is not the player's", other is not None)
    if other is None:
        return
    o_tid, o_cid, o_sid = other

    # a few characters to play payers and culprits (existing souls; the world is a copy)
    souls = [r[0] for r in rows("MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                                "RETURN c.id ORDER BY c.id LIMIT 6", {"p": pid})]
    check("setup: souls to play payers", len(souls) >= 4)
    if len(souls) < 4:
        return

    # ---------------------------------------------------------------- A tolls
    print("\nA. tolls")
    blob_row = one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": o_cid})
    try:
        blob = json.loads(blob_row[0]) if blob_row and blob_row[0] else {}
    except Exception:
        blob = {}
    mult = finance_roads.toll_mult(finance_roads.banditry_of(blob)) * graft.graft_mult(blob)
    payer = souls[0]
    set_cgold(payer, 500)
    m0, t0, p0 = total_money(), tgold(o_tid), cgold(payer)
    got = tolls.credit_treasury(conn, o_cid, 200, payer=(purse.CHAR, payer))
    net = int(round(200 * mult))
    check("a toll of 200d leaves the payer's purse by exactly 200d",
          cgold(payer) == p0 - 200 and got == 200, f"{p0} -> {cgold(payer)} got {got}")
    check("the county's Count gains what the road and the chain leave of it (never more)",
          tgold(o_tid) - t0 == net and net <= 200, f"title +{tgold(o_tid) - t0} expected {net}")
    check("so no coin was created: the world's coin did not rise",
          total_money() <= m0, f"{m0} -> {total_money()}")
    m1, t1 = total_money(), tgold(o_tid)
    set_cgold(payer, 50)
    got2 = tolls.credit_treasury(conn, o_cid, 200, payer=(purse.CHAR, payer))
    check("a short purse pays what it holds, and goes no lower than nothing",
          cgold(payer) == 0 and got2 == 50 and tgold(o_tid) - t1 == int(round(50 * mult)),
          f"purse {cgold(payer)} paid {got2}")
    t2 = tgold(o_tid)
    got3 = tolls.credit_treasury(conn, o_cid, 200, payer=(purse.CHAR, payer))
    check("the penniless pass free", got3 == 0 and cgold(payer) == 0 and tgold(o_tid) == t2)
    m3 = total_money()
    got4 = tolls.credit_treasury(conn, o_cid, 200, payer=None)
    check("a payer of None moves no coin", got4 == 0 and total_money() == m3 and tgold(o_tid) == t2)

    # ---------------------------------------------------------------- B production
    print("\nB. a production week")
    st = econ.load(conn)
    w_ord, w_date = econ.world_date(conn)
    econ.ensure_seeded(conn, st, today_ord=w_ord, d=w_date)
    m_b = total_money()
    d = datetime.date(1066, 6, 14)
    st.pop("prod_dues", None)
    st["last_week"] = -1
    for k in range(3):
        for c in st["counties"].values():
            for ind in c.get("industries") or []:
                ind["worked"] = 6
        econ_step.week_step(conn, st, {}, d.toordinal() + 7 * k, d + datetime.timedelta(days=7 * k))
    check("three production weeks accrue no production dues",
          not any((st.get("prod_dues") or {}).values()), str(st.get("prod_dues")))
    check("and mint nothing: not one penny moved in any purse or title",
          total_money() == m_b, f"{m_b} -> {total_money()}")

    # ---------------------------------------------------------------- C fines
    print("\nC. fines")
    culprit, penniless, culprit2 = souls[1], souls[2], souls[3]
    set_cgold(culprit, 300)
    set_cgold(penniless, 0)
    m_c, t_c = total_money(), tgold(o_tid)
    moved = je._fine_to_title(conn, o_tid, 500, "coin_probe_case_1", 700, "wite - probe", payer=culprit)
    check("a fine of 500d on a man with 300d moves his 300d, culprit -> title, in one transfer",
          moved == 300 and cgold(culprit) == 0 and tgold(o_tid) - t_c == 300,
          f"moved {moved} culprit {cgold(culprit)} title +{tgold(o_tid) - t_c}")
    check("and the world's coin is unchanged", total_money() == m_c)
    set_cgold(culprit, 300)
    again = je._fine_to_title(conn, o_tid, 500, "coin_probe_case_1", 700, "wite - probe", payer=culprit)
    check("a replayed doom (the same case key) strikes one account: nothing paid, nothing debited",
          again == 0 and cgold(culprit) == 300, f"{again} {cgold(culprit)}")
    t_c2 = tgold(o_tid)
    none = je._fine_to_title(conn, o_tid, 500, "coin_probe_case_2", 700, "wite - probe", payer=penniless)
    check("a penniless culprit pays nothing", none == 0 and tgold(o_tid) == t_c2 and cgold(penniless) == 0)

    # ---------------------------------------------------------------- D market sales
    print("\nD. a lot sold at a market")

    def make_market(sid, settlement):
        conn.execute(
            "CREATE (n:LocationNode {id: $id, name: $nm, type: 'Structure', "
            "polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": sid, "nm": f"Probe Market {sid}",
             "b": json.dumps({"charter_subcategory": "Market", "parent_settlement_id": settlement})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": settlement, "n": sid})

    make_market("probe_cc_market", o_sid)
    ctxt = te.shop_of(conn, "probe_cc_market")
    check("the market opens", bool(ctxt) and ctxt["subcat"] == "Market")
    est = econ.load(conn)
    stock0 = float(est["counties"][o_cid]["stock"].get("wool_sack") or 0.0)
    set_cgold(pid, 1000)
    lot = mt.mint_lot(conn, pid, "wool_sack", 3, "probe_elsewhere")
    ctxt = te.shop_of(conn, "probe_cc_market")
    one_lot = te._lot_offer_d(ctxt, "wool_sack", 1)
    three_lots = te._lot_offer_d(ctxt, "wool_sack", 3)

    # v2.19 B: the market belongs to its folk - they buy the lot (out of TRADE_BUY_SHARE of what they hold
    # above their reserve), the county's Count title takes the market dues out of the price
    def d_folk(cid):
        return int(econ.load(conn)["counties"][cid].get("folk_d") or 0)

    def set_d_folk(cid, n):
        e_ = econ.load(conn)
        e_["counties"][cid]["folk_d"] = int(n)
        econ.save(conn, e_)

    def d_money():
        """titles + souls + every county's folk and church purse, as saved."""
        e_ = econ.load(conn)
        return total_money() + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                                   for c in e_["counties"].values())

    o_res = econ.folk_reserve(econ.load(conn), o_cid)
    d_mult = mt.dues_mult(conn, fe._load_state(conn), o_tid, o_cid)
    # folk at their reserve buy nothing, however rich their lord
    set_tgold(o_tid, 10 ** 6)
    set_d_folk(o_cid, o_res)
    m_d = d_money()
    r0 = te.sell_lot(conn, pid, "probe_cc_market", lot["item_id"])
    held_item = one("MATCH (:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
                    {"p": pid, "i": lot["item_id"]})
    check("D1 folk who hold no more than their reserve buy nothing (however rich their lord), and the lot "
          "stays with the seller",
          not r0["ok"] and held_item is not None and cgold(pid) == 1000 and d_money() == m_d,
          str(r0))
    # folk who can afford one lot of three
    set_tgold(o_tid, 0)
    set_d_folk(o_cid, o_res + int(-(-(one_lot + 1) // mt.TRADE_BUY_SHARE)))
    m_d, f_d = d_money(), d_folk(o_cid)
    dues1 = mt.market_dues(one_lot, d_mult)
    r1 = te.sell_lot(conn, pid, "probe_cc_market", lot["item_id"])
    check("D2 folk with the price of one lot buy one of three and pay it whole: the seller takes it less the "
          "market dues, the county's title the dues - to the penny, nothing made",
          r1["ok"] and r1["lots"] == 1 and r1["lots_left"] == 2 and r1["paid_d"] == one_lot - dues1
          and dues1 > 0 and tgold(o_tid) == dues1 and f_d - d_folk(o_cid) == one_lot
          and cgold(pid) == 1000 + one_lot - dues1 and d_money() == m_d,
          f"{r1} title {tgold(o_tid)} purse {cgold(pid)} folk {f_d}->{d_folk(o_cid)}")
    left = one("MATCH (:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name",
               {"p": pid, "i": lot["item_id"]})
    check("the two lots left with him are still his", left is not None and "2 lots" in str(left[0]), str(left))
    check("the goods he sold went into the county store",
          abs(float(econ.load(conn)["counties"][o_cid]["stock"].get("wool_sack") or 0.0)
              - (stock0 + te.tc.LOT_UNITS)) < 1e-6)
    # rich folk buy the rest
    set_d_folk(o_cid, o_res + 10 * three_lots * 4)
    m_d, f_d, t_d = d_money(), d_folk(o_cid), tgold(o_tid)
    p_d = cgold(pid)
    r2 = te.sell_lot(conn, pid, "probe_cc_market", lot["item_id"])
    dues2 = tgold(o_tid) - t_d
    check("D3 rich folk buy the rest, again out of their own purse, the dues to the title",
          r2["ok"] and r2["lots"] == 2 and r2["lots_left"] == 0
          and f_d - d_folk(o_cid) == r2["paid_d"] + dues2 and dues2 > 0
          and cgold(pid) == p_d + r2["paid_d"] and d_money() == m_d, str(r2))
    # buying at the market pays the folk, the dues to the title
    set_cgold(pid, 5000)
    m_d, t_d, f_d = d_money(), tgold(o_tid), d_folk(o_cid)
    est = econ.load(conn)
    est["counties"][o_cid]["stock"]["wool_sack"] = 50.0
    econ.save(conn, est)
    b1 = te.buy_lot(conn, pid, "probe_cc_market", "wool_sack", 1)
    dues_b = mt.market_dues(int(b1.get("paid_d") or 0), d_mult)
    check("D4 a lot bought at the market is paid to the county's folk, whose store it is, the Count's title "
          "taking the market dues - not into thin air",
          b1["ok"] and 5000 - cgold(pid) == b1["paid_d"] and tgold(o_tid) - t_d == dues_b and dues_b > 0
          and d_folk(o_cid) - f_d == b1["paid_d"] - dues_b and d_money() == m_d, str(b1))
    # selling in your OWN county
    if own is None:
        print("SKIP D-own: the player holds no Count title in this world")
    else:
        w_tid, w_cid, w_sid = own
        make_market("probe_cc_market_own", w_sid)
        te.shop_of(conn, "probe_cc_market_own")
        est = econ.load(conn)
        own_stock0 = float(est["counties"][w_cid]["stock"].get("wool_sack") or 0.0)
        set_d_folk(w_cid, econ.folk_reserve(econ.load(conn), w_cid) + 10 ** 6)
        lot2 = mt.mint_lot(conn, pid, "wool_sack", 2, "probe_elsewhere")
        m_d, p_d, t_d, f_d = d_money(), cgold(pid), tgold(w_tid), d_folk(w_cid)
        r3 = te.sell_lot(conn, pid, "probe_cc_market_own", lot2["item_id"])
        own_dues = tgold(w_tid) - t_d
        check("D5 a lord selling in his OWN county sells to its folk (the store is theirs): his purse takes the "
              "price less the dues, his own title the dues, his folk paid the whole",
              r3["ok"] and r3["paid_d"] > 0 and not r3["to_stores"] and cgold(pid) == p_d + r3["paid_d"]
              and own_dues > 0 and f_d - d_folk(w_cid) == r3["paid_d"] + own_dues and d_money() == m_d, str(r3))
        check("D5 ... and the goods are in the county store",
              abs(float(econ.load(conn)["counties"][w_cid]["stock"].get("wool_sack") or 0.0)
                  - (own_stock0 + 2 * te.tc.LOT_UNITS)) < 1e-6)

    # ---------------------------------------------------------------- E shop floats
    print("\nE. a shop's float is the county's")
    other_sid = [r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s}) RETURN s.id", {"s": o_sid})][0]
    conn.execute(
        "CREATE (n:LocationNode {id: 'probe_cc_smithy', name: 'Probe Smithy', type: 'Structure', "
        "polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
        {"b": json.dumps({"charter_subcategory": "Smithy", "parent_settlement_id": other_sid})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: 'probe_cc_smithy'}) "
                 "CREATE (s)-[:CONTAINS]->(n)", {"s": other_sid})
    set_tgold(o_tid, 100000)
    t_e = tgold(o_tid)
    sh = te.shop_of(conn, "probe_cc_smithy")
    till = int(sh["shop"]["till"])
    check("a new shop's till is lent by the county's chest, penny for penny",
          till > 0 and t_e - tgold(o_tid) == till, f"till {till} chest {t_e} -> {tgold(o_tid)}")
    seed = te.tc.till_seed(sh["subcat"], sh["settlement_type"], sh["wealth_mult"])
    # the till is short: the week turns and the chest tops it up halfway home
    blob2 = te._load_blob(conn, "probe_cc_smithy")
    blob2["shop"]["till"] = 0
    blob2["shop"]["week"] = int(blob2["shop"]["week"]) - 1
    te._save_blob(conn, "probe_cc_smithy", blob2)
    t_e = tgold(o_tid)
    sh = te.shop_of(conn, "probe_cc_smithy")
    check("a short till is topped up halfway to its seed from the chest, not from nothing",
          int(sh["shop"]["till"]) == seed // 2 and t_e - tgold(o_tid) == seed // 2,
          f"seed {seed} till {sh['shop']['till']} chest {t_e} -> {tgold(o_tid)}")
    # the till is flush: the surplus goes back to the chest
    blob2 = te._load_blob(conn, "probe_cc_smithy")
    blob2["shop"]["till"] = seed + 400
    blob2["shop"]["week"] = int(blob2["shop"]["week"]) - 1
    te._save_blob(conn, "probe_cc_smithy", blob2)
    t_e = tgold(o_tid)
    sh = te.shop_of(conn, "probe_cc_smithy")
    check("a till above its seed pays half the surplus back to the chest",
          int(sh["shop"]["till"]) == seed + 400 - 200 and tgold(o_tid) - t_e == 200,
          f"till {sh['shop']['till']} chest {t_e} -> {tgold(o_tid)}")
    # a poor chest lends what it has
    set_tgold(o_tid, 5)
    blob2 = te._load_blob(conn, "probe_cc_smithy")
    blob2["shop"]["till"] = 0
    blob2["shop"]["week"] = int(blob2["shop"]["week"]) - 1
    te._save_blob(conn, "probe_cc_smithy", blob2)
    sh = te.shop_of(conn, "probe_cc_smithy")
    check("a poor chest lends only what it holds", int(sh["shop"]["till"]) == 5 and tgold(o_tid) == 0,
          f"till {sh['shop']['till']} chest {tgold(o_tid)}")

    # ---------------------------------------------------------------- F estates
    print("\nF. estates (scarcity v2.15 D)")
    from db import death_engine as dth
    from db.placeholder_generator import insert_placeholder_char

    def soul(sid, age=40, gender="Male"):
        full = "probe_est_" + sid
        if not one("MATCH (c:Character {id: $id}) RETURN c.id", {"id": full}):
            insert_placeholder_char(conn, full, "Est " + sid, datetime.date(1066 - age, 6, 15),
                                    gender, is_noble=False, roles=["Resident"])
        return full

    def kin_of(parent_id, child_id):
        conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)", {"p": parent_id, "k": child_id})

    def dead(cid):
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": cid})

    def new_title(tid, tier="Count"):
        conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: $tier, gold: 0, "
                     "military_strength: 0, succession_law: 'Primogeniture', polygon: ''})",
                     {"id": tid, "tier": tier})

    def hold_title(cid, tid):
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})

    def died_ord(cid):
        return one("MATCH (c:Character {id: $id}) RETURN c.died_on", {"id": cid})[0].toordinal()

    # 1. a parent takes it before a sibling
    x1, par1, sib1 = soul("x1"), soul("par1", 65), soul("sib1", 38)
    kin_of(par1, x1)
    kin_of(par1, sib1)
    set_cgold(x1, 300)
    set_cgold(par1, 10)
    set_cgold(sib1, 0)
    m_f = total_money()
    dth.kill(conn, x1, "illness")
    check("F1 a childless soul's coin reaches a living parent before a sibling",
          cgold(par1) == 310 and cgold(sib1) == 0, f"parent {cgold(par1)} sibling {cgold(sib1)}")
    check("F1 the corpse holds nothing and no coin was made or lost",
          cgold(x1) == 0 and total_money() == m_f, f"corpse {cgold(x1)} {m_f} -> {total_money()}")

    # 2. no parent living: a sibling
    dp2 = soul("dp2", 70)
    dead(dp2)
    x2, sib2 = soul("x2"), soul("sib2", 35)
    kin_of(dp2, x2)
    kin_of(dp2, sib2)
    set_cgold(x2, 200)
    set_cgold(sib2, 5)
    m_f = total_money()
    dth.kill(conn, x2, "illness")
    check("F2 with no parent living the coin reaches a sibling",
          cgold(sib2) == 205 and cgold(x2) == 0 and total_money() == m_f,
          f"sibling {cgold(sib2)} corpse {cgold(x2)}")

    # 3. no kin that live: the house head's top title chest
    gp3, dp3, x3 = soul("gp3", 80), soul("dp3", 55), soul("x3", 30)
    dead(dp3)
    kin_of(gp3, dp3)
    kin_of(dp3, x3)
    new_title("probe_est_t_house")
    hold_title(gp3, "probe_est_t_house")
    set_cgold(x3, 150)
    m_f = total_money()
    dth.kill(conn, x3, "illness")
    check("F3 with no parent or sibling living the coin reaches the house head's chest",
          tgold("probe_est_t_house") == 150 and cgold(x3) == 0 and total_money() == m_f,
          f"chest {tgold('probe_est_t_house')} corpse {cgold(x3)}")
    led = rows("MATCH (l:LedgerNode {id: $id}) RETURN l.lines",
               {"id": "led|probe_est_t_house|%d|purse|estate_%s" % (died_ord(x3), x3)})
    check("F3 the chest's ledger names the estate and its relation",
          bool(led) and "an estate (house head)" in led[0][0], str(led))
    # a replay: the same estate struck again moves nothing
    set_cgold(x3, 150)
    again = purse.transfer(conn, (purse.CHAR, x3), (purse.TITLE, "probe_est_t_house"), 150,
                           "an estate (house head)", partial=True, key=f"estate_{x3}",
                           day_ord=died_ord(x3))
    check("F3 a replayed death pays once: the keyed estate strikes no second time",
          again == 0 and tgold("probe_est_t_house") == 150, f"moved {again}")
    check("F3 and a soul already dead cannot be killed twice", dth.kill(conn, x3, "illness") is None)
    set_cgold(x3, 0)

    # 4. an employer: his lord's chest, else a lord without a title, his purse
    x4, boss4 = soul("x4"), soul("boss4", 50)
    new_title("probe_est_t_boss")
    hold_title(boss4, "probe_est_t_boss")
    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $b", {"id": x4, "b": boss4})
    set_cgold(x4, 120)
    m_f = total_money()
    dth.kill(conn, x4, "illness")
    check("F4 with no kin the coin reaches the employer's top title chest",
          tgold("probe_est_t_boss") == 120 and cgold(x4) == 0 and total_money() == m_f,
          f"chest {tgold('probe_est_t_boss')}")
    x4b, boss4b = soul("x4b"), soul("boss4b", 50)
    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $b", {"id": x4b, "b": boss4b})
    set_cgold(x4b, 80)
    set_cgold(boss4b, 0)
    dth.kill(conn, x4b, "illness")
    check("F4 an employer who holds no title takes it in his own purse",
          cgold(boss4b) == 80 and cgold(x4b) == 0, f"boss {cgold(boss4b)}")

    # 5. nobody: the county where he died takes it
    x5 = soul("x5")
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": x5, "l": o_cid})
    set_cgold(x5, 90)
    t5, m_f = tgold(o_tid), total_money()
    dth.kill(conn, x5, "illness")
    check("F5 with no kin and no employer the coin escheats to the county's title",
          tgold(o_tid) - t5 == 90 and cgold(x5) == 0 and total_money() == m_f,
          f"county chest +{tgold(o_tid) - t5} corpse {cgold(x5)}")

    # 6. the heir path is untouched: a child takes it, no title chest moves
    x6, kid6 = soul("x6", 50), soul("kid6", 20)
    kin_of(x6, kid6)
    set_cgold(x6, 70)
    set_cgold(kid6, 0)
    t6 = tgold(o_tid)
    dth.kill(conn, x6, "illness")
    check("F6 a child still inherits exactly as before, and no chest takes a share",
          cgold(kid6) == 70 and cgold(x6) == 0 and tgold(o_tid) == t6, f"child {cgold(kid6)}")

    # 7. an outlaw's coin: a county with no living lord escheats, a lord's county splits
    x7 = soul("x7")
    conn.execute("CREATE (n:LocationNode {id: 'probe_est_county', name: 'Probe Estate County', "
                 "type: 'County', polygon: '', footprint: '', blob: '{}', "
                 "visual_buildings: '', visual_roads: ''})")
    set_cgold(x7, 240)
    first_t = one("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")[0]
    ft0, m_f = tgold(first_t), total_money()
    je.declare_outlaw(conn, x7, 700, [], county_id="probe_est_county")
    check("F7 an outlaw of a county with no lord has his chattels escheat, not vanish",
          cgold(x7) == 0 and total_money() == m_f and tgold(first_t) - ft0 == 240,
          f"first title +{tgold(first_t) - ft0} corpse {cgold(x7)} world {m_f} -> {total_money()}")
    x7b = soul("x7b")
    set_cgold(x7b, 300)
    m_f = total_money()
    je.declare_outlaw(conn, x7b, 701, [], county_id=o_cid)
    check("F7 an outlaw of a lord's county pays the lord and his liege, every penny",
          cgold(x7b) == 0 and total_money() == m_f, f"world {m_f} -> {total_money()}")


    # ---------------------------------------------------------------- G the folk and the church
    print("\nG. the commoners' purse and the church purse")
    from db import econ_catalog as ec
    from db import feasts, manpower
    import copy
    est = econ.load(conn)
    w_ord, w_date = econ.world_date(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    check("G0 every county keeps a folk and a church purse",
          bool(est["counties"]) and all("folk_d" in c and "church_d" in c
                                        for c in est["counties"].values()))

    old_st = {"counties": {"zz_old": {"stock": {}}, "zz_has": {"folk_d": 55, "church_d": 7}}}
    seeded = econ.ensure_purses(old_st)
    check("G0 an older world gets its purses lazily (a modest sum a head); a purse already there is "
          "never touched",
          seeded and old_st["counties"]["zz_old"]["folk_d"] == int(760 * econ.FOLK_D_PER_HEAD)
          and old_st["counties"]["zz_old"]["church_d"] == int(760 * econ.CHURCH_D_PER_HEAD)
          and old_st["counties"]["zz_has"] == {"folk_d": 55, "church_d": 7}
          and not econ.ensure_purses(old_st))

    def folk(cid):
        return int(est["counties"][cid].get("folk_d") or 0)

    def church(cid):
        return int(est["counties"][cid].get("church_d") or 0)

    def world():
        """Every coin there is: titles + souls + the folk and church purses."""
        return total_money() + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                                   for c in est["counties"].values())

    # G1 the endpoint
    payer = souls[0]
    set_cgold(payer, 500)
    f0, w0 = folk(o_cid), world()
    mv = purse.transfer(conn, (purse.CHAR, payer), (purse.FOLK, o_cid), 200, "probe", econ_st=est)
    check("G1 a soul pays the county's folk exactly 200d; nothing is made",
          mv == 200 and cgold(payer) == 300 and folk(o_cid) == f0 + 200 and world() == w0,
          f"moved {mv} soul {cgold(payer)} folk {f0}->{folk(o_cid)}")
    mv = purse.transfer(conn, (purse.FOLK, o_cid), (purse.CHAR, payer), folk(o_cid) + 10 ** 6, "probe",
                        econ_st=est)
    check("G1 a folk purse asked for more than it holds pays nothing (all or nothing)",
          mv == 0 and cgold(payer) == 300)
    held = folk(o_cid)
    mv = purse.transfer(conn, (purse.FOLK, o_cid), (purse.CHAR, payer), held + 10 ** 6, "probe",
                        partial=True, econ_st=est)
    check("G1 ... partial pays what it holds and goes no lower than nothing",
          mv == held and folk(o_cid) == 0 and cgold(payer) == 300 + held and world() == w0)
    mv = purse.transfer(conn, (purse.CHAR, payer), (purse.FOLK, "no_such_county"), 10, "probe",
                        econ_st=est)
    check("G1 a county the economy does not keep has no purse: nothing moves",
          mv == 0 and cgold(payer) == 300 + held)
    c_before = church(o_cid)
    mv = purse.transfer(conn, (purse.CHAR, payer), (purse.CHURCH, o_cid), 40, "probe", econ_st=est)
    check("G1 the church purse is its own: 40d reach church_d",
          mv == 40 and church(o_cid) == c_before + 40)
    est["counties"][o_cid]["folk_d"] = f0

    # G2 a feast's coin reaches folk_d; an endowment's church_d
    h_t = {"pool": [("title", o_tid)], "chest_d": 0}
    set_tgold(o_tid, 5000)
    f0, w0 = folk(o_cid), world()
    paid = feasts.pay_out(conn, h_t, 360, "a customary feast", "probe_g2_feast", w_ord,
                          to=(purse.FOLK, o_cid), econ_st=est)
    check("G2 a feast's 360d leaves the chest and lands, every penny, in the seat county's folk_d",
          paid == 360 and tgold(o_tid) == 4640 and folk(o_cid) == f0 + 360 and world() == w0,
          f"paid {paid} chest {tgold(o_tid)} folk {f0}->{folk(o_cid)}")
    c0 = church(o_cid)
    paid = feasts.pay_out(conn, h_t, 1200, "a bell for the church", "probe_g2_bell", w_ord,
                          to=(purse.CHURCH, o_cid), econ_st=est)
    check("G2 an endowment's 1,200d lands in the county's church_d",
          paid == 1200 and church(o_cid) == c0 + 1200 and world() == w0)
    m_l = total_money()
    paid = feasts.pay_out(conn, h_t, 100, "a landless host's feast", "probe_g2_land", w_ord,
                          to=(purse.FOLK, "no_such_county"), econ_st=est)
    check("G2 a host with no county the economy keeps still pays, and the coin leaves as before",
          paid == 100 and total_money() == m_l - 100)

    # G3 a week of town food: the goods once, no coin
    mst = manpower.load_state(conn)
    manpower.ensure_all(conn, mst)
    pm = mst["counties"][o_cid]
    c = est["counties"][o_cid]
    for ind in c.get("industries") or []:
        ind["level"] = 0                       # no works: the stock moves by eating and rot only
    c["stock"] = {"grain_sack": 400.0}
    c["folk_acc"] = {"va": 0.0, "food": 0.0, "nf": 0.0, "mk": "1066-06"}
    grain_price = econ_step._store_price(c, "grain_sack")
    est["last_week"] = -1
    # F5/S2 (b93f20bb): the week eats by MOUTHS (adults + 0.6 per child), not heads
    people = manpower.effective_mouths(pm)
    # Economy round 2 (G, R8): June's gardens and forage meet GARDEN_SHARE[6] x the county's land
    # factor of the week's need before the barn is drawn, so the draw (and the town's tab) is that much smaller.
    need_pd = (people * ec.WEEKLY_NEED_PER_PERSON
               * (1.0 - ec.garden_share(6, econ_step.garden_land(conn, o_cid))))
    pd0, w0, t0, f0 = ec.food_pd(c["stock"]), world(), tgold(o_tid), folk(o_cid)
    d_g = datetime.date(1066, 6, 14)
    econ_step.week_step(conn, est, mst["counties"], d_g.toordinal(), d_g)
    drew = pd0 - ec.food_pd(c["stock"])
    check("G3 the week draws the county's food ONCE (people x 3.5 person-days, not twice)",
          need_pd * 0.99 <= drew <= need_pd * 1.06, f"drew {drew} need {need_pd}")
    check("G3 the town's share of that draw is on the folk's tab (food > 0) ...",
          c["folk_acc"]["food"] > 0.0, str(c["folk_acc"]))
    check("G3 ... and the week moved no coin at all: the tab is settled at the month's turn",
          world() == w0 and tgold(o_tid) == t0 and folk(o_cid) == f0)
    share = econ_step._town_share(pm)
    exp = need_pd * share * grain_price / float(ec.good_food_pd("grain_sack"))
    check("G3 the tab is the TOWN's share (crafts + trade) at the store's price, not the whole county's",
          0 < share < 1 and 0.9 * exp <= c["folk_acc"]["food"] <= 1.1 * exp,
          f"tab {c['folk_acc']['food']} town share {share} ~{exp}")

    # G4 the month's settlement: no wage (v2.19 B), the dues on the comforts, board on the books, goods untouched
    set_tgold(o_tid, 100000)
    reserve = econ.folk_reserve(est, o_cid)
    c["folk_d"] = reserve + 5000
    c["church_d"] = 1000
    c["folk_acc"]["va"] = 2000.0
    c["folk_acc"]["nf"] = 3000.0
    bill = int(round(c["folk_acc"]["food"]))
    stock_before = copy.deepcopy(c["stock"])
    w0 = world()
    last = econ_step.settle_folk_month(conn, est, o_cid, o_tid, "1066-06", w_ord)
    check("G4 the lord's chest pays no wage on the works' output: it is the folk's, and pays them when it sells "
          "(v2.19 B); the value added stays on the book",
          last["wage_d"] == 0 and last.get("va_d") == 2000, str(last))
    # 10-26: the town's bread is bought of the county's own peasants - coin within folk_d, nothing to the title
    check("G4 the town's board is paid among the county's folk: on the books, no coin to the title, never short",
          last["board_d"] == bill and last["short_d"] == 0, str(last))
    dues_c = mt.market_dues(3000)          # the plain rate on the whole draw (catch-up law: no timing-bound read)
    check("G4 on the household goods drawn from their own stock the folk owe only the lord's market dues, out "
          "of what they hold above their reserve (people x FOLK_D_PER_HEAD)",
          last["comforts_d"] == dues_c and dues_c > 0, str(last))
    check("G4 the church spends its share on the poor: into folk_d",
          last["church_d"] == int(1000 * econ.CHURCH_SPEND_SHARE)
          and church(o_cid) == 1000 - last["church_d"])
    check("G4 the settlement moved coin between purses only: the world's coin is unchanged",
          world() == w0, f"{w0} -> {world()}")
    check("G4 ... and the goods not at all (the draw was the week's, once)",
          c["stock"] == stock_before)
    check("G4 title and folk each moved by exactly their legs",
          tgold(o_tid) == 100000 + last["comforts_d"]
          and folk(o_cid) == reserve + 5000 - last["comforts_d"] + last["church_d"],
          f"title {tgold(o_tid)} folk {folk(o_cid)}")
    again = econ_step.settle_folk_month(conn, est, o_cid, o_tid, "1066-06", w_ord)
    check("G4 a replayed month settles nothing twice", again == last and world() == w0)
    # folk under their reserve owe no dues this month (nothing above it to pay from)
    c["folk_d"] = reserve
    c["folk_acc"] = {"va": 0.0, "food": 0.0, "nf": 3000.0, "mk": "1066-06b"}
    t_r = tgold(o_tid)
    last_r = econ_step.settle_folk_month(conn, est, o_cid, o_tid, "1066-06b", w_ord)
    check("G4 folk at their reserve pay no dues on what they drew (no cap: there is nothing above it)",
          last_r["comforts_d"] == 0 and tgold(o_tid) == t_r, str(last_r))

    # G5 a broke folk eats anyway, and the shortfall is poverty
    c["folk_d"] = 0
    c["folk_acc"] = {"va": 0.0, "food": 600.0, "nf": 100.0, "mk": "1066-07"}
    set_tgold(o_tid, 100000)
    stock_before = copy.deepcopy(c["stock"])
    w0 = world()
    last = econ_step.settle_folk_month(conn, est, o_cid, o_tid, "1066-07", w_ord + 31)
    check("G5 a folk with nothing still eats what the store had, and its bread is paid among the county's "
          "own folk - no shortfall, no coin to the title", last["board_d"] == 600 and last["short_d"] == 0
          and c["stock"] == stock_before and world() == w0, str(last))
    # the poverty ladder now reads the RENDER the commons could not meet (finance_engine._folk_take): test the
    # ladder on such a shortfall
    last = dict(last, bill_d=600, short_d=600)
    check("G5 a render the folk could not pay is poverty on the county; it moves no coin",
          econ_step.poverty_unrest(last) == econ.FOLK_POVERTY_UNREST[0][1] and world() >= w0,
          str(last))
    mp_a = copy.deepcopy(mst)
    mp_b = copy.deepcopy(mst)
    st_a, st_b = copy.deepcopy(est), copy.deepcopy(est)
    st_a["counties"][o_cid]["folk_last"] = dict(last, month="1066-07")
    st_b["counties"][o_cid]["folk_last"] = {"month": "1066-07", "bill_d": 600, "short_d": 0}
    for sx in (st_a, st_b):
        sx["last_month"] = ""
        sx["counties"][o_cid]["folk_pov_done"] = ""
    d_m = datetime.date(1066, 8, 1)
    fin_a, fin_b = {"unrest": {o_tid: 50}}, {"unrest": {o_tid: 50}}      # clear of the floor
    econ_step.month_people(conn, st_a, mp_a, fin_a, d_m)
    econ_step.month_people(conn, st_b, mp_b, fin_b, d_m)
    ua, ub = int(fin_a["unrest"].get(o_tid, 0)), int(fin_b["unrest"].get(o_tid, 0))
    check("G5 the unpaid render is unrest (poverty politics): the same county and month carry "
          f"{econ.FOLK_POVERTY_UNREST[0][1]} more unrest when the folk could not pay",
          ua - ub == econ.FOLK_POVERTY_UNREST[0][1], f"unrest {ua} vs {ub}")

    # G6 (v2.19 B) no wage: a poor title pays nothing for its county's works, and no ruler's top title tops it up
    set_tgold(o_tid, 300)
    c["folk_d"] = 100
    c["folk_acc"] = {"va": 2000.0, "food": 0.0, "nf": 0.0, "mk": "1066-08"}
    w0 = world()
    last = econ_step.settle_folk_month(conn, est, o_cid, o_tid, "1066-08", w_ord + 62)
    check("G6 the works' value added moves no coin out of the lord's chest (the wares pay the folk when sold)",
          last["wage_d"] == 0 and tgold(o_tid) == 300 and world() == w0, str(last))
    # give this county's holder a duchy as well (the probe world has no lord who holds two titles)
    b_row = one("MATCH (b:TitleNode {tier: 'Duke'}) WHERE NOT (b)<-[:HOLDS_TITLE]-(:Character) "
                "RETURN b.id ORDER BY b.id") or one("MATCH (b:TitleNode {tier: 'Duke'}) RETURN b.id ORDER BY b.id")
    duo = []
    if b_row:
        conn.execute("MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                     "CREATE (h)-[:HOLDS_TITLE]->(b)", {"a": o_tid, "b": b_row[0]})
        duo = [(o_tid, o_cid, b_row[0])]
    check("G6 setup: a vassal count whose lord holds a higher title", bool(duo))
    if duo:
        a_t, a_c, b_t = duo[0]
        set_tgold(a_t, 300)
        set_tgold(b_t, 5000)
        ca = est["counties"][a_c]
        ca["folk_acc"] = {"va": 2000.0, "food": 0.0, "nf": 0.0, "mk": "1066-09"}
        w0 = world()
        top_a = econ_step._wage_top(conn, a_t)
        t_top0 = tgold(top_a)
        last = econ_step.settle_folk_month(conn, est, a_c, a_t, "1066-09", w_ord + 93)
        check("G6 ... nor does the ruler's top title: no lord's chest pays a wage on the works (v2.19 B)",
              last["wage_d"] == 0 and tgold(a_t) == 300 and t_top0 == tgold(top_a)
              and world() == w0, f"{last} top {t_top0}->{tgold(top_a)}")

    # G7 the waterfall's credit split (finance_engine)
    sp = {"split": {"a": 30, "b": 70}}
    check("G7 a charge naming its county credits that county; a split divides what was paid, to the "
          "penny, by its shares; a charge naming nothing falls back (or credits no one)",
          fe._folk_split({"county": "a"}, 50) == {"a": 50}
          and sum(fe._folk_split(sp, 51).values()) == 51
          and fe._folk_split(sp, 51)["b"] > fe._folk_split(sp, 51)["a"]
          and fe._folk_split(None, 20, "z") == {"z": 20} and fe._folk_split(None, 20) == {})


    # G8 the month engine credits what it bought of local folk (lights, upkeep, alms, grain, the table)
    fstate8 = fe._load_state(conn)
    est8 = econ.load(conn)
    econ.ensure_seeded(conn, est8, today_ord=w_ord, d=w_date)
    sum0 = sum(int(c.get("folk_d") or 0) for c in est8["counties"].values())
    nm = datetime.date(w_date.year + (1 if w_date.month == 12 else 0),
                       1 if w_date.month == 12 else w_date.month + 1, 1)
    fe._run_month(conn, nm, nm.toordinal(), [], fstate8, econ=est8)
    sum1 = sum(int(c.get("folk_d") or 0) for c in est8["counties"].values())
    saved8 = econ.load(conn)
    sum2 = sum(int(c.get("folk_d") or 0) for c in saved8["counties"].values())
    # the commons paid the month's coin render out of the same purses (review-fix B1): the credits are
    # what came in on top of that
    mk8 = f"{nm.year:04d}-{nm.month:02d}"
    paid8 = sum(int(c.get("render_paid_d") or 0) for c in est8["counties"].values() if c.get("render_mk") == mk8)
    check("G8 a month's account puts the household's candles, the works' upkeep, the alms and the "
          "court's wine into the counties' folk_d (and saves it), over and above the render they paid",
          sum1 + paid8 > sum0 and paid8 > 0 and sum2 == sum1,
          f"folk_d {sum0} -> {sum1} (saved {sum2}), render paid {paid8}")


    # ---------------------------------------------------------------- H the wage split
    print("\nH. the wage split")
    from db import wages_pay as wp
    from db import temperament as _temp
    forts = fe._county_forts(conn)
    # a lord who holds ONE count title and is not the player: the house under test
    h_row = None
    for tid_h, cid_h, hh in rows(
            "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
            "(c:LocationNode {type: 'County'}) WHERE NOT 'Player' IN h.roles AND t.id <> $o "
            "RETURN t.id, c.id, h.id ORDER BY t.id", {"o": o_tid}):
        n_held = one("MATCH (:Character {id: $h})-[:HOLDS_TITLE]->(x:TitleNode) RETURN count(x)", {"h": hh})[0]
        if int(n_held) == 1 and forts.get(cid_h):
            h_row = (tid_h, cid_h, hh)
            break
    check("H setup: a lord of one county with a seat fort", h_row is not None)
    if h_row is None:
        return
    h_tid, h_cid, h_lord = h_row
    fst = fe._load_state(conn)
    est_h = econ.load(conn)
    econ.ensure_seeded(conn, est_h, today_ord=w_ord, d=w_date)
    spec = {"holder": h_lord, "title": h_tid, "is_player": False, "tier_n": 2, "seat": forts[h_cid],
            "county": h_cid, "line": {}, "knights_billed": False, "guard_delta": 0, "guard_quota": 0}
    plan = wp.read_book(conn, fst, est_h, [spec]).get(h_lord)
    check("H1 the lord's household is read: named earners with a bill", plan is not None and plan["named"]
          and plan["d_named"] > 0, str(plan and plan["d_named"]))
    named = plan["named"]
    chan = [c for c, e in named.items() if e["key"] == "chancellor"]
    check("H2 the chancellor is a named earner paid the council fee (the old quota counted him 0)",
          bool(chan) and named[chan[0]]["due"] == wp.COUNCIL_FEE and named[chan[0]]["adj"] == wp.COUNCIL_FEE,
          str(named.get(chan[0]) if chan else "no chancellor"))
    spy = [c for c, e in named.items() if e["key"] == "spymaster"]
    check("H2 ... and so is the spymaster", bool(spy) and named[spy[0]]["due"] == wp.COUNCIL_FEE)
    # conservation of the split, to the penny, whatever the lord paid
    d_n = plan["d_named"]
    allok, detail = True, ""
    for paid in (d_n + 150, d_n, max(1, d_n // 2), 7, 0):
        out = wp.new_out()
        rem = wp.settle_household(plan, paid, {}, "1066-10", out)
        tot = sum(out["credits"].values()) + sum(out["folk"].values()) + rem
        if tot != paid or rem < 0:
            allok, detail = False, f"paid {paid} -> credits+folk+rest {tot}"
    check("H3 what the household paid is exactly what reached the named, the villages and the "
          "seat county's folk (five amounts, from plenty to nothing)", allok, detail)
    out = wp.new_out()
    rem = wp.settle_household(plan, d_n + 150, {}, "1066-10", out)
    check("H3 a lord who pays in full gives every named earner his due and the 150d over goes to the "
          "folk, with no opinion lost",
          rem == 150 and not out["opinion"]
          and sum(out["credits"].values()) + sum(out["folk"].values()) == d_n, f"rest {rem}")
    # a poor lord: part of the bill, arrears, opinion; back wages when money returns
    st_p = {}
    out = wp.new_out()
    wp.settle_household(plan, d_n // 2, st_p, "1066-10", out)
    arr = st_p.get("wage_arrears") or {}
    due_all = {c: e["due"] for c, e in named.items() if e["due"] > 0}
    owed_sum = sum(a["owed"] for a in arr.values())
    check("H4 a lord who pays half owes his earners the rest, to the penny: every man is owed "
          "something and what he got plus what he is owed is his due",
          set(arr) == set(due_all) and owed_sum == d_n - sum(out["credits"].values()) - sum(out["folk"].values())
          and all(arr[c]["by"] == h_lord for c in arr), f"{len(arr)} owed of {len(due_all)}")
    check("H4 ... and each thinks the less of his lord (a small, keyed fall)",
          len(out["opinion"]) == len(due_all) and all(o[1] == h_lord and o[2] == -wp.ARREARS_OPINION
                                                      for o in out["opinion"]))
    out2 = wp.new_out()
    rem2 = wp.settle_household(plan, d_n + owed_sum + 11, st_p, "1066-11", out2)
    check("H4 when money returns the back wages are made good first (arrears cleared), then the folk",
          not (st_p.get("wage_arrears") or {}) and rem2 == 11
          and sum(out2["credits"].values()) + sum(out2["folk"].values()) == d_n + owed_sum,
          f"left {st_p.get('wage_arrears')} rest {rem2}")
    # a councillor on the roster is paid once, at his dearest station
    steward = [c for c, e in named.items() if e["kind"] == "council"]
    c0 = steward[0]
    spec2 = dict(spec, line={c0: 30}, knights_billed=True)
    plan2 = wp.read_book(conn, fst, est_h, [spec2])[h_lord]
    e0 = plan2["named"][c0]
    check("H5 a councillor the roster already pays 30d is paid ONCE: 30d by the roster and the 10d "
          "difference by the household (his 40d fee), never 70d", e0["line"] == 30 and e0["due"] == 10,
          str(e0))
    out3, st3 = wp.new_out(), {}
    wp.settle_household(plan2, plan2["d_named"], st3, "1066-10", out3)
    left = wp.settle_line(plan2, {c0: 30}, 30, st3, "1066-10", out3)
    check("H5 ... and the two payments together reach him as one 40d: nothing doubled, nothing left",
          out3["credits"].get(c0) == 40 and left == 0, str(out3["credits"].get(c0)))
    out3b, st3b = wp.new_out(), {}
    left_b = wp.settle_line(plan2, {c0: 30}, 12, st3b, "1066-10", out3b)
    check("H5 a retinue line paid short (12 of 30) pays the man what it holds and records the rest as owed",
          out3b["credits"].get(c0) == 12 and left_b == 0 and st3b["wage_arrears"][c0]["owed"] == 18)
    check("H5 a roster knight never fills a household_knight slot (the quota already gave those up)",
          all(e["adj"] >= 0 for e in plan2["named"].values() if e["key"] == "household_knight"))
    # remittances: a groom sent from a village, a kinless one, dearth
    seat_fort = forts[h_cid]
    r_row = one("MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'})"
                "<-[:LOCATED_IN]-(r:Character) WHERE co.id <> $own AND coalesce(r.is_dead, false) = false "
                "AND NOT 'Player' IN r.roles RETURN r.id, co.id ORDER BY co.id, r.id", {"own": h_cid})
    check("H6 setup: a soul living in another county to be a servant's kin", r_row is not None)
    if r_row:
        kin_id, kin_cid = r_row
        servants = [r[0] for r in rows("MATCH (c:Character) WHERE c.id <> $p AND c.id <> $k AND c.id <> $l "
                                       "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                                       "AND coalesce(c.council_of, '') = '' AND coalesce(c.serves_cid, '') = '' "
                                       "RETURN c.id ORDER BY c.id LIMIT 14",
                                       {"p": pid, "k": kin_id, "l": h_lord})]
        for sv in servants:
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h, c.roles = $r",
                         {"c": sv, "h": seat_fort, "r": ["Resident", "Household", "Groom"]})
        # A fresh world gives every soul kin; a groom with NO living kin is the shape under test, so
        # the first two servants are made kinless on this copy (directed deletes, one per table).
        for sv in servants[:2]:
            for rel in ("IS_PARENT_OF", "IS_CHILD_OF", "MARRIED_TO"):
                conn.execute(f"MATCH (a:Character)-[r:{rel}]->(b:Character) "
                             "WHERE a.id = $c OR b.id = $c DELETE r", {"c": sv})
        plan_k = wp.read_book(conn, fst, est_h, [spec])[h_lord]
        kinless = [c for c in servants if c in plan_k["named"] and not plan_k["named"][c]["origin"]]
        check("H6 setup: two grooms with no living kin", len(kinless) >= 2, str(len(kinless)))
        s_kin, s_lone = kinless[0], kinless[1]
        # A fresh world gives the parent other children too, and they count as the groom's kin (siblings), so
        # the county his kin live in is the MAJORITY of them, not the parent's. Make the groom the parent's
        # only child on this copy (directed deletes, one per table) so "kin in another county" is what is tested.
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_PARENT_OF]->(b:Character) DELETE r", {"a": kin_id})
        conn.execute("MATCH (a:Character)-[r:IS_CHILD_OF]->(b:Character {id: $b}) DELETE r", {"b": kin_id})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": kin_id, "b": s_kin})
        est_h["counties"][kin_cid]["band"] = "enough"
        plan3 = wp.read_book(conn, fst, est_h, [spec])[h_lord]
        e_k, e_l = plan3["named"].get(s_kin), plan3["named"].get(s_lone)
        vals = _temp.values_for(conn, [s_kin])[s_kin]
        want = round(max(wp.REMIT_MIN, min(wp.REMIT_MAX, wp.REMIT_SHARE + (int(vals["compassion"])
                                                                             - int(vals["greed"])) / 100.0
                                            * wp.REMIT_TEMPER)), 4)
        check("H6 a groom whose parent lives in another county sends home to THAT county, a share "
              "moved by compassion and greed", bool(e_k) and e_k["origin"] == kin_cid and e_k["share"] == want,
              str(e_k))
        check("H6 ... and a groom with no living kin sends nothing",
              bool(e_l) and not e_l["origin"] and e_l["share"] == 0.0, str(e_l))
        outr = wp.new_out()
        wp.settle_household(dict(plan3, named={s_kin: e_k, s_lone: e_l}), e_k["due"] + e_l["due"], {},
                            "1066-10", outr)
        pay_k = e_k["due"]
        rm = min(pay_k, int(pay_k * want))
        check("H6 the wage he is paid is split: his purse gets the rest and the village's folk_d gets "
              f"{rm}d of {pay_k}d", outr["credits"].get(s_kin) == pay_k - rm and outr["folk"].get(kin_cid) == rm
              and outr["credits"].get(s_lone) == e_l["due"], f"{outr['credits'].get(s_kin)} / {outr['folk']}")
        est_h["counties"][kin_cid]["band"] = "dearth"
        plan4 = wp.read_book(conn, fst, est_h, [spec])[h_lord]
        e_d = plan4["named"][s_kin]
        check("H6 in dearth at home the share rises to about a half (kin are hungry)",
              e_d["share"] >= 0.5 - wp.REMIT_TEMPER and e_d["share"] > e_k["share"],
              f"{e_k['share']} -> {e_d['share']}")
        est_h["counties"][kin_cid]["band"] = "enough"
        # world coin is unchanged by the wage step: the chest pays, the purses and folk receive
        set_tgold(h_tid, 5000)
        w_before = (total_money() + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                                        for c in est_h["counties"].values()))
        paid_h = plan3["d_named"] + 90
        out_w = wp.new_out()
        rest = wp.settle_household(plan3, paid_h, {}, "1066-10", out_w)
        set_tgold(h_tid, 5000 - paid_h)
        for stmt, par in wp.credit_stmts(out_w):
            conn.execute(stmt, par)
        for fc, fn in out_w["folk"].items():
            est_h["counties"][fc]["folk_d"] = int(est_h["counties"][fc].get("folk_d") or 0) + fn
        est_h["counties"][h_cid]["folk_d"] = int(est_h["counties"][h_cid].get("folk_d") or 0) + rest
        w_after = (total_money() + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                                       for c in est_h["counties"].values()))
        check("H7 the chest pays out exactly what the purses and the folk receive: world coin unchanged",
              w_before == w_after, f"{w_before} -> {w_after}")
    # the player's month balances line for line, and the view says who was paid what
    fst2 = fe._load_state(conn)
    est_m = econ.load(conn)
    econ.ensure_seeded(conn, est_m, today_ord=w_ord, d=w_date)
    nm2 = datetime.date(nm.year + (1 if nm.month == 12 else 0), 1 if nm.month == 12 else nm.month + 1, 1)
    gold_pre = int(one("MATCH (c:Character) WHERE NOT 'Player' IN c.roles RETURN sum(coalesce(c.gold, 0))")[0])
    fe._run_month(conn, nm2, nm2.toordinal(), [], fst2, econ=est_m)
    gold_post = int(one("MATCH (c:Character) WHERE NOT 'Player' IN c.roles RETURN sum(coalesce(c.gold, 0))")[0])
    check("H8 a month's account pays the households' people: souls hold more coin after it",
          gold_post > gold_pre, f"{gold_pre} -> {gold_post}")
    wb = fst2.get("wage_book") or {}
    check("H8 the player's household record is kept: who was paid what, and what went to the folk",
          wb.get("holder") == pid and bool(wb.get("paid")) and wb.get("mkey") == f"{nm2.year:04d}-{nm2.month:02d}")
    led = one("MATCH (l:LedgerNode {kind: 'month'}) WHERE l.day = $d RETURN l.lines ORDER BY l.id",
              {"d": nm2.toordinal()})
    if led and wb.get("paid"):
        lns = json.loads(led[0])
        out_d = sum(-int(l["amount"]) for l in lns
                    if str(l["label"]).startswith(("Wages: the household", "The retinue", "The knights' wages", "Envoys")))
        in_d = sum(int(p["paid_d"]) for p in wb["paid"]) + int(wb.get("folk_d") or 0)
        check("H8 the household's, the retinue's and the envoys' lines in the player's account equal "
              "what reached the named and the folk, to the penny", out_d == in_d, f"lines {out_d} vs paid {in_d}")
    view = fe.ledger_view(conn, pid)
    check("H8 the household view says who was paid, who is owed and what was sent home",
          isinstance(view.get("wages"), dict) and "paid" in view["wages"] and "arrears" in view["wages"]
          and "sent_home" in view["wages"])


    # ---------------------------------------------------------------- I portions
    print("\nI. portions")
    from db import kin as kin_mod
    from db import portions as pt
    from db import feasts as feasts_mod
    g0 = kin_mod.graph.__wrapped__(conn)
    used = set(g0.pc) | set(g0.pp) | set(g0.cc) | set(g0.cp) | set(g0.mar)
    holders = {r[0] for r in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    spare = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND "
                                "NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' AND "
                                "coalesce(c.serves_cid, '') = '' RETURN c.id ORDER BY c.id")
             if r[0] not in used and r[0] not in holders]
    spare = spare[::-1][:30]                  # from the end: the H6 servants were taken from the front
    check("I setup: souls with no kin to play a family", len(spare) >= 24, str(len(spare)))
    if len(spare) < 24:
        return
    it = iter(spare)
    d_i = w_date

    def mk(gender="Male", age=26, roles=("Resident",), gold=0, bstat="legitimate", outlawed=False,
           dead=False, noble=True):
        cid = next(it)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = $n, c.gender = $g, c.dob = $dob, "
                     "c.roles = $r, c.gold = $gold, c.birth_status = $b, c.outlawed = $o, c.is_dead = $dead",
                     {"c": cid, "n": noble, "g": gender, "dob": d_i.replace(year=d_i.year - age),
                      "r": list(roles), "gold": gold, "b": bstat, "o": outlawed, "dead": dead})
        return cid

    def parent(a, b):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                     {"a": a, "b": b})

    def wed(a, b):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                     {"a": a, "b": b})

    head = h_lord
    h_ten = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) WHERE c.id <> $h AND "
                 "NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id", {"h": head})
    other_head = h_ten[0][0]
    # the line: G (dead) -> P (dead) -> H, D (dead); G -> U; D -> N; U -> C
    G, P = mk(age=90, dead=True), mk(age=60, dead=True)
    U, D = mk(age=44), mk(age=40, dead=True)
    N, Cz = mk(age=18), mk(age=20)
    parent(G, P); parent(G, U); parent(P, head); parent(P, D); parent(D, N); parent(U, Cz)
    # the head's own house: a younger son, a monk, an outlaw, a bastard, a child, two daughters
    S1 = mk(age=22)
    S_monk = mk(age=24, roles=("Monk",))
    S_out = mk(age=25, outlawed=True)
    S_bast = mk(age=21, bstat="concubine_born")
    S_kid = mk(age=5)
    Dg_out = mk("Female", 19)                          # married to a landless man of another house
    Dg_lord = mk("Female", 20)                         # married to another count (his wife, not ours)
    Hus = mk(age=24)                                   # the landless husband, a son of another count
    for kid in (S1, S_monk, S_out, S_bast, S_kid, Dg_out, Dg_lord):
        parent(head, kid)
    wed(Dg_out, Hus)
    wed(Dg_lord, other_head)
    parent(other_head, Hus)
    iso = mk(age=30)                                   # a noble of no house at all
    # the chancellor of the head, made his son (a councillor-son draws a wage)
    # the COUNCIL chancellor (a staff chancellor of the same key is a servant, not a councillor-son)
    chan_id = next(c for c, e in named.items() if e["key"] == "chancellor" and e.get("kind") == "council")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true, c.gender = 'Male', c.dob = $dob, c.gold = 0, "
                 "c.roles = ['Resident']",
                 {"c": chan_id, "dob": d_i.replace(year=d_i.year - 30)})
    parent(head, chan_id)

    t0 = time.perf_counter()
    book = pt.read_book(conn, {}, d_i, wages={})
    t_read = (time.perf_counter() - t0) * 1000
    plan_i = book["plans"][head]
    kin_i = plan_i["kin"]
    check("I1 the head's kin are found: a younger son, and the cousin, the nephew and the uncle behind "
          "dead parents (grandfather and father long dead)",
          all(c in kin_i for c in (S1, Cz, N, U)) and kin_i[Cz]["relation"] == "cousin"
          and kin_i[N]["relation"] == "nephew" and kin_i[U]["relation"] == "uncle",
          str({c: (kin_i[c]["relation"] if c in kin_i else None) for c in (S1, Cz, N, U)}))
    check("I1 ... the house_head_of door agrees (and feasts.ruling_house_of finds the collaterals it never "
          "found before)",
          all(pt.house_head_of(conn, c)[0] == head for c in (S1, Cz, N, U))
          and all(feasts_mod.ruling_house_of(conn, c) == head for c in (Cz, N, U)))
    check("I2 a monk draws nothing (the church keeps him), an outlaw draws nothing (cut off by law), a "
          "child under seven has no purse",
          kin_i[S_monk]["expected"] == 0 and kin_i[S_monk]["reason"] == pt.REASON_CLERGY
          and kin_i[S_out]["expected"] == 0 and kin_i[S_out]["reason"] == pt.REASON_OUTLAW
          and kin_i[S_kid]["expected"] == 0 and kin_i[S_kid]["reason"] == pt.REASON_CHILD,
          str({c: kin_i[c]["reason"] for c in (S_monk, S_out, S_kid)}))
    check("I3 a daughter married to a landless man of another house is that house's to keep (nothing from "
          "her birth house), and one married to a count is his wife, on HIS roll and not her father's",
          kin_i[Dg_out]["expected"] == 0 and kin_i[Dg_out]["reason"] == pt.REASON_OUT
          and Dg_lord not in kin_i
          and book["plans"][other_head]["kin"].get(Dg_lord, {}).get("kind") == "spouse")
    check("I3 a bastard (concubine-born) expects half of a trueborn younger son's share",
          abs(kin_i[S_bast]["expected"] * 2 - kin_i[S1]["expected"]) <= 1,
          f"{kin_i[S_bast]['expected']} vs {kin_i[S1]['expected']}")
    check("I3 a noble with no landed line has no head: a house without land",
          pt.house_head_of(conn, iso) == ("", pt.REASON_LANDLESS) and book["no_head"].get(iso) == pt.REASON_LANDLESS)
    seam = pt.landless_kinsmen(conn, head, d_i)
    seam_ids = [r["cid"] for r in seam]
    check("I3 the castellan seam lists the head's eligible landless kinsmen with their expectation (a son "
          "before a cousin; no monk, outlaw, child or married-out daughter)",
          S1 in seam_ids and Cz in seam_ids and seam_ids.index(S1) < seam_ids.index(Cz)
          and S_monk not in seam_ids and S_out not in seam_ids and S_kid not in seam_ids
          and Dg_out not in seam_ids and all(r["expected"] > 0 for r in seam), str(seam_ids))

    # I4 the head pays: chest out == purses in, world coin unchanged
    chest0 = 100000
    set_tgold(h_tid, chest0)
    m_i = total_money()
    out_i = pt.new_out()
    plan_i["temper"] = 0.0
    paid_i = pt.settle(plan_i, chest0, {}, "1066-10", out_i)
    exp_sum = sum(e["expected"] for e in kin_i.values())
    check("I4 a head of neutral temper pays each kinsman exactly what he expects (the monk, the outlaw and "
          "the child nothing)",
          paid_i == exp_sum and all(out_i["credits"].get(c) == kin_i[c]["expected"] for c in kin_i
                                    if kin_i[c]["expected"]) and all(c not in out_i["credits"]
                                                                      for c in (S_monk, S_out, S_kid, Dg_out)),
          f"paid {paid_i} expected {exp_sum}")
    set_tgold(h_tid, chest0 - paid_i)
    gold_before_i4 = {c: cgold(c) for c in out_i["credits"]}
    for stmt, par in pt.credit_stmts(out_i):
        conn.execute(stmt, par)
    check("I4 chest out == purses in: world coin is unchanged", total_money() == m_i,
          f"{m_i} -> {total_money()}")
    # the head is a real lord of the world copy, whose brothers and wife already hold purses of their
    # own: the credit is what each purse GAINED, not its whole balance
    check("I4 ... and each kinsman's purse holds it",
          all(cgold(c) - gold_before_i4[c] == out_i["credits"][c] for c in out_i["credits"]),
          str({c: (gold_before_i4[c], cgold(c), out_i["credits"][c]) for c in out_i["credits"]
               if cgold(c) - gold_before_i4[c] != out_i["credits"][c]}))
    # a short chest pays less to all, never more than it holds
    out_s = pt.new_out()
    paid_s = pt.settle(plan_i, exp_sum // 2, {}, "1066-10", out_s)
    check("I4 a chest of half pays half, to the penny, and every kinsman is short",
          paid_s == exp_sum // 2 and sum(out_s["credits"].values()) == paid_s
          and all(out_s["credits"].get(c, 0) < kin_i[c]["expected"] for c in kin_i if kin_i[c]["expected"] > 1))

    # the player as a landless kinsman RECEIVES a portion into his purse (the son S1 stands in for him)
    out_r = pt.new_out(player_cid=S1)
    pt.settle(plan_i, chest0, {}, "1066-10", out_r)
    st_r = {}
    pt.finish(st_r, out_r, "1066-10", None)
    v_r = pt.view(conn, st_r, S1, d_i)
    rr = (v_r["received"] or [{}])[0]
    check("I4 a player who is someone's landless kinsman receives a portion: it lands in his purse and the "
          "roll says from whom, as what, and how much",
          out_r["credits"].get(S1) == kin_i[S1]["expected"] and len(v_r["received"]) == 1
          and rr.get("from_cid") == head and rr.get("paid_d") == kin_i[S1]["expected"]
          and rr.get("relation") in ("father", "mother") and not v_r["is_head"], str(v_r["received"]))
    # I5 a miser pays below, a generous lord above; opinion follows
    plan_i["temper"] = -1.0
    out_m = pt.new_out()
    paid_m = pt.settle(plan_i, chest0, {}, "1066-10", out_m)
    check("I5 a miser (compassion less greed at -1) pays below the expectation",
          paid_m < exp_sum and all(out_m["credits"].get(c, 0) <= kin_i[c]["expected"] for c in kin_i),
          f"{paid_m} < {exp_sum}")
    check("I5 ... and the kin think the less of him (a small keyed fall, -1 a month)",
          out_m["opinion"] and all(o[1] == head and -2 <= o[2] < 0 for o in out_m["opinion"])
          # every kinsman left short (below CONTENT_AT) and only he: a small due rounds the miser's
          # 0.7 up to the content band (5d expected, 4d paid = 0.80 on holloway-b56ab6)
          and {o[0] for o in out_m["opinion"]} == {c for c, e in kin_i.items() if e["expected"] and pt.mood_of(
              e["expected"], out_m["credits"].get(c, 0) + int(e["wage"])) != "content"}
          and {S1, Cz, N, U} <= {o[0] for o in out_m["opinion"]}, str(out_m["opinion"]))
    plan_i["temper"] = 1.0
    out_g = pt.new_out()
    paid_g = pt.settle(plan_i, chest0, {}, "1066-10", out_g)
    check("I5 a generous lord pays above it and they think the better of him",
          paid_g > exp_sum and out_g["opinion"] and all(o[2] > 0 for o in out_g["opinion"]),
          f"{paid_g} > {exp_sum}")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: 10}]->(b)",
                 {"a": S1, "b": head})
    pt.apply_after_commit(conn, out_m, d_i)
    sc = one("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
             {"a": S1, "b": head})
    check("I5 the miser's month moved the kinsman's opinion of him in the world (one batched write)",
          sc is not None and sc[0] < 10, str(sc))
    plan_i["temper"] = 0.0
    real_t = pt.read_book(conn, {}, d_i, wages={})["plans"][head]["temper"]
    vals_h = _temp.values_for(conn, [head])[head]
    check("I5 the head's temper in the book IS compassion less greed from the temperament sheet",
          abs(real_t - max(-2.0, min(2.0, (int(vals_h["compassion"]) - int(vals_h["greed"])) / 100.0))) < 1e-9)
    check("I5 a lord of poor means pays less than one of rich means (the household-by-means scale)",
          pt.pay_mult(dict(plan_i, temper=0.0), 0.35) < pt.pay_mult(dict(plan_i, temper=0.0), 1.0)
          < pt.pay_mult(dict(plan_i, temper=0.0), 3.0))

    # I6 a wage counts against the portion
    wages_real = wp.read_book(conn, fst, est_h, [spec]).get(h_lord)
    w_chan = int(wages_real["named"][chan_id]["due"]) + int(wages_real["named"][chan_id]["line"])
    book_w = pt.read_book(conn, {}, d_i, wages={chan_id: w_chan, S1: 10})
    pw = book_w["plans"][head]
    pw["temper"] = 0.0                                  # a lord of an even heart: intended == expected
    e_chan, e_s1 = pw["kin"][chan_id], pw["kin"][S1]
    q = {r[0]["cid"]: r for r in pt.quote(pw, {})}
    check("I6 the councillor-son's wage counts against his portion: the house pays only the difference",
          e_chan["wage"] == w_chan and q[chan_id][2] == max(0, e_chan["expected"] - w_chan)
          and q[S1][2] == e_s1["expected"] - 10 and w_chan > 0,
          f"wage {w_chan} due {q[chan_id][2]} of {e_chan['expected']}")
    out_w2 = pt.new_out()
    pt.settle(pw, chest0, {}, "1066-10", out_w2)
    check("I6 ... and a wage that covers the expectation leaves him content, not pinched",
          not any(o[0] == chan_id and o[2] < 0 for o in out_w2["opinion"]))

    # I7 the player as head: the setting binds at the NEXT account; a gift moves at once
    p_titles = [r[0] for r in rows("MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id "
                                    "ORDER BY t.id", {"p": pid})]
    check("I7 setup: the player holds a title", bool(p_titles))
    if not p_titles:
        return
    kP1, kP2, kP3 = mk(age=20), mk("Female", 18), mk(age=22)
    for kid in (kP1, kP2, kP3):
        parent(pid, kid)
    st7 = fe._load_state(conn)
    book7 = pt.read_book(conn, st7, d_i)
    pp7 = book7["plans"][pid]
    ex1, ex2 = pp7["kin"][kP1]["expected"], pp7["kin"][kP2]["expected"]
    due0 = pt.total_due(pp7, st7)
    r1 = pt.set_setting(conn, st7, pid, kP1, "cut", d_i)
    r2 = pt.set_setting(conn, st7, pid, kP2, "generous", d_i)
    r3 = pt.set_setting(conn, st7, pid, kP3, 55, d_i)
    r_bad = pt.set_setting(conn, st7, pid, kP3, "lavish", d_i)
    r_not = pt.set_setting(conn, st7, pid, iso, "pin", d_i)
    check("I7 a setting is queued, not applied: the standing setting and what is due now do not move",
          r1["ok"] and r2["ok"] and r3["ok"] and pt.setting_of(st7, kP1) == "customary"
          and pt.total_due(pp7, st7) == due0 and st7["portions_next"][kP1] == "cut"
          and pt.total_due(pp7, st7, nxt=True) != due0, str(st7.get("portions_next")))
    check("I7 an unknown level and a stranger to the house are refused", not r_bad["ok"] and not r_not["ok"])
    v7 = pt.view(conn, st7, pid, d_i)
    row1 = next((k for k in v7["kin"] if k["cid"] == kP1), None)
    check("I7 the roll shows the kinsman, his expectation, the standing setting and the queued one",
          row1 is not None and row1["expected_d"] == ex1 and row1["setting"] == "customary"
          and row1["next_setting"] == "cut" and row1["relation"].startswith("your ")
          and v7["next_total_d"] != v7["total_d"] and v7["is_head"], str(row1))
    # a gift
    set_cgold(pid, 5000)
    m7 = total_money()
    k0, p0 = cgold(kP1), cgold(pid)
    gres = pt.gift(conn, st7, pid, kP1, ex1, "purse", d_i)
    check("I7 a gift moves coin at once, purse to kinsman, and the world's coin is unchanged",
          gres["ok"] and cgold(kP1) == k0 + ex1 and cgold(pid) == p0 - ex1 and total_money() == m7, str(gres))
    g_bad = pt.gift(conn, st7, pid, kP1, 10 ** 9, "purse", d_i)
    g_not = pt.gift(conn, st7, pid, iso, 5, "purse", d_i)
    check("I7 a gift beyond the purse, or to a stranger, moves nothing",
          not g_bad["ok"] and not g_not["ok"] and cgold(kP1) == k0 + ex1)
    set_tgold(p_titles[-1], 90000)
    t_before = tgold(p_titles[-1])
    gres2 = pt.gift(conn, st7, pid, kP3, 20, "chest", d_i)
    check("I7 ... or from his chest, his choice", gres2["ok"] and tgold(p_titles[-1]) == t_before - 20
          and cgold(kP3) >= 20)
    fe._save_state(conn, st7)
    # the account strikes
    nm3 = datetime.date(nm2.year + (1 if nm2.month == 12 else 0), 1 if nm2.month == 12 else nm2.month + 1, 1)
    est_p = econ.load(conn)
    econ.ensure_seeded(conn, est_p, today_ord=w_ord, d=w_date)
    c1, c2, c3 = cgold(kP1), cgold(kP2), cgold(kP3)
    fe._run_month(conn, nm3, nm3.toordinal(), [], st7, econ=est_p)
    st8 = fe._load_state(conn)
    pb = {r["cid"]: r for r in (st8.get("portion_book") or {}).get("rows") or []}
    check("I7 at the account the queued settings bind (portions_next -> portions) and are paid: "
          "cut pays 0, generous pays one and a half times, a figure pays the figure",
          st8.get("portions", {}).get(kP1) == "cut" and not st8.get("portions_next")
          and pb[kP1]["paid_d"] == 0 and cgold(kP1) == c1
          and pb[kP2]["paid_d"] == int(round(ex2 * 1.5)) - pb[kP2]["wage_d"] and cgold(kP2) == c2 + pb[kP2]["paid_d"]
          and pb[kP3]["paid_d"] == 55 - pb[kP3]["wage_d"] and cgold(kP3) == c3 + pb[kP3]["paid_d"],
          str({k: (v["paid_d"], v["wage_d"], v["mood"]) for k, v in pb.items() if k in (kP1, kP2, kP3)}))
    check("I7 the gift in person counts toward the month: the cut-off son who was given what he expects "
          "is not aggrieved, and the gift is spent",
          pb[kP1]["gift_d"] == ex1 and pb[kP1]["mood"] == "content" and not st8.get("portion_gifts"),
          str(pb[kP1]))
    led3 = one("MATCH (l:LedgerNode {kind: 'month'}) WHERE l.day = $d RETURN l.lines ORDER BY l.id",
               {"d": nm3.toordinal()})
    lines3 = json.loads(led3[0]) if led3 else []
    pl = [l for l in lines3 if l["label"] == "Portions to the kin of the house"]
    check("I7 the account has the one line 'Portions to the kin of the house', equal to what the kin received "
          "(to the penny)", len(pl) == 1 and -int(pl[0]["amount"]) == sum(r["paid_d"] for r in pb.values()),
          f"{[l['amount'] for l in pl]} vs {sum(r['paid_d'] for r in pb.values())}")
    view8 = fe.ledger_view(conn, pid)
    pv = view8.get("portions") or {}
    check("I7 the household view carries the kin roll: name, relation, where, expected, setting, paid, owed, mood",
          bool(pv.get("kin")) and all(k in pv["kin"][0] for k in
                                      ("cid", "name", "relation", "where", "expected_d", "setting", "next_setting",
                                       "paid_d", "owed_d", "mood", "reason"))
          and "total_d" in pv and "next_total_d" in pv and "received" in pv)
    mem = one("MATCH (:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.subjective_summary CONTAINS 'stopped my portion' RETURN count(m)", {"k": kP1})
    check("I7 the son cut off remembers it, once", mem is not None and int(mem[0]) == 1, str(mem))

    # I8 the month for the NPC houses: the kin of a lord are paid in the full account
    # purse + strongbox: the month opens each box and banks a purse above its carry allowance
    # again (strongbox.deposit_all), so a portion may land in the kinsman's own box
    def kheld(c):
        return cgold(c) + purse.balance(conn, (purse.BOX, c))
    k_before = {c: kheld(c) for c in kin_i}
    set_tgold(h_tid, 40000)
    nm4 = datetime.date(nm3.year + (1 if nm3.month == 12 else 0), 1 if nm3.month == 12 else nm3.month + 1, 1)
    est_q = econ.load(conn)
    econ.ensure_seeded(conn, est_q, today_ord=w_ord, d=w_date)
    st9 = fe._load_state(conn)
    fe._run_month(conn, nm4, nm4.toordinal(), [], st9, econ=est_q)
    got_q = {c: kheld(c) - k_before[c] for c in kin_i if kin_i[c]["expected"] and c != chan_id}
    check("I8 a month's account pays the lord's kin out of his chest: every kinsman who draws is richer, "
          "the monk, the outlaw and the married-out daughter are not",
          all(v > 0 for v in got_q.values()) and kheld(S_monk) == k_before[S_monk]
          and kheld(S_out) == k_before[S_out] and kheld(Dg_out) == k_before[Dg_out], str(got_q))
    lm = dict(pt.LAST_MONTH)
    check("I8 the step reports its own timing", lm.get("ms", -1) >= 0 and lm.get("houses", 0) > 50, str(lm))
    print(f"INFO portions: read_book {t_read:.1f} ms for the whole world; the account's step {lm.get('ms')} ms "
          f"({lm.get('houses')} houses, {lm.get('paid_d')}d paid)")

    # ---------------------------------------------------------------- J castellans, the reduced household, the barns
    print("\nJ. castellans, the reduced household and the lord's barns")
    import copy
    from db import castellans as cs
    from db import econ_catalog as ecat
    from db import econ_edicts
    from db import household_generator as hg
    from db import temperament as _tmp
    forts_j = fe._county_forts(conn)
    titles_j, _lj, dem_j = fe._bulk_world(conn)
    by_j = {}
    for t_ in titles_j.values():
        if t_["holder"]:
            by_j.setdefault(t_["holder"], []).append(t_)
    singles = [(hh, v[0]) for hh, v in sorted(by_j.items())
               if hh != pid and hh not in (h_lord, other_head) and len(v) == 1 and v[0]["tier"] == "Count"
               and forts_j.get((dem_j.get(v[0]["id"]) or {}).get("county"))]
    check("J setup: two single-county NPC lords, each with a county fort", len(singles) >= 2)
    if len(singles) < 2:
        return
    from db import merchant_travel as mt_j
    hop_j = mt_j.hop_table(conn).get("hops") or {}
    # the owner keeps the HIGHER title id (the month's top title is the greatest id of equals, so his own
    # county stays his seat); the other lord's county comes to him and needs a neighbour within three roads
    # (so a purchase of grain has someone to buy of)
    pair = None
    for o_ in singles:
        for m_ in singles:
            if o_[1]["id"] > m_[1]["id"] and any(
                    1 <= hh_ <= 3 and cc_ != dem_j[o_[1]["id"]]["county"]
                    for cc_, hh_ in (hop_j.get(dem_j[m_[1]["id"]]["county"]) or {}).items()):
                pair = (o_, m_)
                break
        if pair:
            break
    check("J setup: a lord and a second county with a neighbour within three roads", pair is not None)
    if pair is None:
        return
    (h_a, t_a), (h_b, t_b) = pair
    c_a, c_b = dem_j[t_a["id"]]["county"], dem_j[t_b["id"]]["county"]
    f_a, f_b = forts_j[c_a], forts_j[c_b]
    # the second county comes to the first lord (inheritance, a rising, a marriage: the graph does not mind)
    conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"a": h_b, "t": t_b["id"]})
    conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                 {"a": h_a, "t": t_b["id"]})
    g1 = kin_mod.graph.__wrapped__(conn)
    used1 = set(g1.pc) | set(g1.pp) | set(g1.cc) | set(g1.cp) | set(g1.mar)
    hold1 = {r[0] for r in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    sp = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND "
                             "NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' AND "
                             "coalesce(c.serves_cid, '') = '' RETURN c.id ORDER BY c.id")
          if r[0] not in used1 and r[0] not in hold1]
    check("J setup: spare souls to play a household", len(sp) >= 40, str(len(sp)))
    if len(sp) < 40:
        return
    it2 = iter(sp[len(sp) // 3: len(sp) // 3 + 40])
    w_ord2, w_date2 = econ.world_date(conn)

    def mk2(gender="Male", age=26, roles=("Resident",), gold=0, noble=True, home=""):
        cid = next(it2)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = $n, c.gender = $g, c.dob = $dob, "
                     "c.roles = $r, c.gold = $gold, c.home_id = $h, c.outlawed = false, c.is_dead = false",
                     {"c": cid, "n": noble, "g": gender, "dob": w_date2.replace(year=w_date2.year - age),
                      "r": list(roles), "gold": gold, "h": home})
        return cid

    son = mk2(age=24)                                   # a landless kinsman of the first lord
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": h_a, "b": son})
    staff_j = {}
    for title_j, n_j in (("Captain of the Guard", 1), ("Guard", 7), ("Cook", 3), ("Kitchen Boy", 2), ("Groom", 1)):
        for _i in range(n_j):
            staff_j.setdefault(title_j, []).append(
                mk2(age=25, roles=("Resident", "Household", title_j), gold=37, noble=False, home=f_b))
    all_staff = [c for v in staff_j.values() for c in v]
    for c in all_staff:                                  # they live in the castle (home and body)
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": c, "l": f_b})
    set_tgold(t_a["id"], 60000)
    set_tgold(t_b["id"], 0)
    est_j = econ.load(conn)
    econ.ensure_seeded(conn, est_j, today_ord=w_ord2, d=w_date2)
    st_j = fe._load_state(conn)
    nm_j = datetime.date(nm4.year + (1 if nm4.month == 12 else 0), 1 if nm4.month == 12 else nm4.month + 1, 1)
    nm_j = datetime.date(nm_j.year + (1 if nm_j.month == 12 else 0), 1 if nm_j.month == 12 else nm_j.month + 1, 1)
    # what the month will decide, read before it strikes (a copy of the state: nothing is kept)
    seat_a = f_a
    clords = [{"holder": h_a, "is_player": False, "seat": seat_a, "castles": [(f_b, c_b)],
               "counties": sorted([c_a, c_b]), "fort_of": {c_a: f_a, c_b: f_b}}]
    plan0 = cs.month_plan(conn, copy.deepcopy(st_j), nm_j, nm_j.toordinal(), "x", clords, lambda h: seat_a)
    castle0 = plan0["castles"][h_a][0]
    rel0 = {c for c, f in plan0["releases"]}
    spec_j = {"holder": h_a, "title": t_a["id"], "is_player": False, "tier_n": 2, "seat": seat_a,
              "county": c_a, "counties": sorted([c_a, c_b]), "line": {}, "knights_billed": False,
              "guard_delta": 0, "guard_quota": 0, "castles": plan0["castles"][h_a]}
    plan_j = wp.read_book(conn, st_j, est_j, [spec_j])[h_a]
    nmd = plan_j["named"]
    check("J1 the first lord's castle has a castellan on the book, and it is his landless son (kin before "
          "knights or officers)", castle0["castellan"] == son and plan0["moves"] == [(son, f_b)],
          str((castle0["castellan"], plan0["moves"])))
    check("J1 ... and the castellan is a named earner (kind 'castellan') at the officer rate",
          nmd.get(son, {}).get("kind") == "castellan" and nmd[son]["due"] == cs.CASTELLAN_WAGE,
          str(nmd.get(son)))
    check("J2 the castle's reduced household is read: the places its staff fill are not billed twice and the one "
          "it lacks (a chambermaid) is its unnamed share",
          plan_j["castles"] and plan_j["castles"][0]["unnamed"] == wp.rate_of("chambermaid")
          and plan_j["castles"][0]["county"] == c_b, str(plan_j["castles"]))
    check("J2 the staff let go this month draw no wage; the rest are named", all(c not in nmd for c in rel0)
          and all(c in nmd for c in all_staff if c not in rel0), f"{len(rel0)} let go")
    kb, cooks, guards_ = staff_j["Kitchen Boy"], staff_j["Cook"], staff_j["Guard"]
    check("J3 beyond the reduced quota at most six are let go a month, the lowest station first: both kitchen "
          "boys, the two cooks over the one, two of the three guards over four; never the sergeant or the groom",
          len(rel0) == cs.CASTLE_RELEASE_PER_MONTH and set(kb) <= rel0
          and len(rel0 & set(cooks)) == 2 and len(rel0 & set(guards_)) == 2
          and not (rel0 & set(staff_j["Captain of the Guard"]) or rel0 & set(staff_j["Groom"])),
          f"{len(rel0)} let go: kb {len(rel0 & set(kb))} cook {len(rel0 & set(cooks))} guard {len(rel0 & set(guards_))}")
    # the month itself. (v2.19 P3: the court's table now PAYS the folk for the ale and cloth it draws, so a
    # lord whose months have run at a loss goes to a lean table; the castle's unnamed share this check reads
    # is a customary table's, so the lord starts the month on one with a clean record.)
    for _tj in (t_a["id"], t_b["id"]):
        st_j.setdefault("policy", {}).setdefault(_tj, {})["table"] = "customary"
        ((st_j.get("ruler_ai") or {}).get("rulers") or {}).pop(_tj, None)
    folk_c_b0 = int(est_j["counties"][c_b].get("folk_d") or 0)
    gold0 = {c: cgold(c) for c in all_staff + [son]}
    # An NPC lord's hall is scaled to his smoothed income (fe._npc_household, M1.2: wscale = share x
    # intake EMA / the quota, held to SCALE_MIN..MAX), so a lord of a poor county pays 39d of a 40d
    # wage. These checks are about WHO is paid and where it lands at the full rate: the lord starts
    # the month with an intake that carries the hall to its ceiling, whatever county he holds.
    st_j.setdefault("npc_intake", {})[t_a["id"]] = 10 ** 9
    fe._run_month(conn, nm_j, nm_j.toordinal(), [], st_j, econ=est_j)
    st_j = fe._load_state(conn)
    est_j = econ.load(conn)
    cas =(st_j.get("castellans") or {}).get(f_b) or {}
    node_b = set(cs._tree(conn, [f_b]))
    home_son = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": son})[0]
    check("J1 the month names him and he LIVES at the castle (his home is moved, nothing is minted)",
          cas.get("cid") == son and cas.get("pick") == "kin" and home_son in node_b, str((cas, home_son)))
    check("J1 his wage reaches his purse, and it counts against his portion (a son's customary 30d is nothing "
          "on top of the 40d fee)", cgold(son) - gold0[son] == cs.CASTELLAN_WAGE, str(cgold(son) - gold0[son]))
    kept_j = [c for c in all_staff if c not in rel0]
    check("J2 the staff kept at the castle are PAID (the seat's staff alone were before)",
          all(cgold(c) - gold0[c] > 0 for c in kept_j), str([cgold(c) - gold0[c] for c in kept_j]))
    left_ok = True
    for c in rel0:
        r_ = one("MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, ''), coalesce(c.serves_cid, ''), "
                 "c.gold", {"c": c})
        left_ok = left_ok and "Household" not in (r_[0] or []) and r_[1] not in node_b and r_[2] == "" \
            and int(r_[3]) == gold0[c]
    check("J3 the staff let go leave service (the household role and attendance cleared), live on as commoners "
          "outside the castle, and lose not a penny of their purses", left_ok)
    # (the county's folk paid the month's render out of the same purse: review-fix B1)
    rp_b = (int(est_j["counties"][c_b].get("render_paid_d") or 0)
            if est_j["counties"][c_b].get("render_mk") == f"{nm_j.year:04d}-{nm_j.month:02d}" else 0)
    check("J2 the castle's unnamed share reached its county's folk (folk_d rose, over the render they paid, "
          "by at least the part of the quota no soul fills)",
          int(est_j["counties"][c_b].get("folk_d") or 0) - folk_c_b0 + rp_b
          >= plan_j["castles"][0]["unnamed"], f"{folk_c_b0} -> {est_j['counties'][c_b].get('folk_d')} "
                                              f"(render paid {rp_b})")
    check("J4 the castle's county keeps its own render in kind: the castle's barn holds food",
          econ.barn_food_pd(est_j, f_b) > 0, str(econ.barn_food_pd(est_j, f_b)))
    check("J3 the castle is on the book as a reduced household (so a top-up does not mint a servant back); "
          "the seat is not", cs.reduced_quota(conn, f_b) == cs.castle_quota() and cs.reduced_quota(conn, f_a) is None)
    # a second account lets go the last extra guard
    rel1 = cs.month_plan(conn, copy.deepcopy(st_j), nm_j, nm_j.toordinal() + 31, "y", clords,
                         lambda h: seat_a)["releases"]
    check("J3 the next account lets go the one guard still over the quota", len(rel1) == 1
          and rel1[0][0] in guards_, str(rel1))

    # the top-up on a fort load fills the quota, never the old tier composition
    kb_q = ("MATCH (c:Character) WHERE c.home_id IN $h AND coalesce(c.is_dead, false) = false "
            "AND $t IN c.roles RETURN c.id")
    before_kb = len(rows(kb_q, {"h": sorted(node_b), "t": "Kitchen Boy"}))
    try:
        hg.ensure_castle_household(conn, f_b)
    except Exception as exc:
        print(f"  (ensure_castle_household: {exc})")
    after_kb = len(rows(kb_q, {"h": sorted(node_b), "t": "Kitchen Boy"}))
    check("J3 a fort load does not mint back a kitchen boy the castle no longer keeps", after_kb == before_kb == 0,
          f"{before_kb} -> {after_kb}")
    # J5 the unnamed share spreads across his lands
    pop_j = {c_a: 760, c_b: 680}
    sp1 = wp.split_remainder(plan_j, 300, pop_j, 1.0)
    un_b = plan_j["castles"][0]["unnamed"]
    want_b = un_b + (300 - un_b) * pop_j[c_b] // sum(pop_j.values())
    check("J5 the household's unnamed 300d is spread across both counties: the castle's own unfilled places "
          "first, the rest by population; nothing lost", sum(sp1.values()) == 300 and set(sp1) == {c_a, c_b}
          and abs(sp1[c_b] - want_b) <= 1, str(sp1))
    cons_ok, cons_detail = True, ""
    for paid_j in (plan_j["d_named"] + 400, plan_j["d_named"], max(1, plan_j["d_named"] // 2), 5):
        out_j = wp.new_out()
        rem_j = wp.settle_household(plan_j, paid_j, {}, "1066-10", out_j)
        spl_j = wp.split_remainder(plan_j, rem_j, pop_j, 1.0)
        tot_j = (sum(out_j["credits"].values()) + sum(out_j["folk"].values()) + sum(spl_j.values()))
        if tot_j != paid_j:
            cons_ok, cons_detail = False, f"paid {paid_j} -> {tot_j}"
    check("J5 what the lord paid for his household is exactly what reached the named, the servants' villages and "
          "the folk of ALL his counties, from plenty to a few pence (the castle's staff included)",
          cons_ok, cons_detail)
    plan_nc = dict(plan_j, castles=[])
    sp2 = wp.split_remainder(plan_nc, 301, pop_j, 1.0)
    check("J5 with no castle the seat's 301d still spreads by population (760 : 680)", sum(sp2.values()) == 301
          and abs(sp2[c_a] - 301 * 760 / 1440) <= 1, str(sp2))
    plan_1c = dict(plan_j, castles=[], counties=[c_a])
    check("J5 a house of one county gives it all, as it always did",
          wp.split_remainder(plan_1c, 77, {c_a: 760}, 1.0) == {c_a: 77})
    check("J5 a hall that pays by half its means gives the castle half its unfilled places",
          wp.split_remainder(plan_j, 300, pop_j, 0.5).get(c_b, 0) <= sp1[c_b], "")

    # J6 a lord's barns are one larder: the hungry county is sent grain, with the temperament of its lord
    base_state, base_econ = fe._load_state(conn), econ.load(conn)
    titles_k, _lk, dem_k = fe._bulk_world(conn)
    check("J6 setup: the first lord holds both counties", all(titles_k[t["id"]]["holder"] == h_a for t in (t_a, t_b)))

    # The seat barn must hold enough to lift the hungry county to "enough" whatever its size (a fixed
    # 3000 sacks is a year's grain for a small county only): ~40 weeks of its board, floor 3000.
    J6_BARN_SACKS = max(3000, int(math.ceil(
        ecat.weekly_food_need(manpower.effective_mouths(
            (manpower.load_state(conn).get("counties") or {}).get(c_b) or {})) * 40.0
        / max(1.0, float(ecat.good_food_pd("grain_sack"))))))

    def folk_sum(e):
        return sum(int(c.get("folk_d") or 0) for c in e["counties"].values())

    def seller_sacks(e_, cid_, d_):
        """Grain for a seller county: 9000 sacks, or - in a populous county, where that is under its own
        need to the next harvest - enough that it has a real surplus to sell (the edict and the weekly
        buying both sell only what is above the seller's own Enough)."""
        ppl_, _a, _s = econ._county_meta(e_, cid_)
        need_pd = ecat.weekly_food_need(ppl_) * (max(1.0, ecat.weeks_to_harvest(d_)) + 30.0)
        return max(9000.0, float(math.ceil(need_pd / max(1.0, float(ecat.good_food_pd("grain_sack"))))))

    def relief(vals, k, buy=False, need_ago=0):
        stx, ex = copy.deepcopy(base_state), copy.deepcopy(base_econ)
        d0 = datetime.date(1100 + 3 * k, 4, 5)
        o0 = d0.toordinal()
        stock = ex["counties"][c_b]["stock"]
        for g_ in list(stock):
            if ecat.is_food(g_):
                stock[g_] = 0.0
        ex["barns"] = dict(ex.get("barns") or {})
        ex["barns"][f_a] = {} if buy else {"grain_sack": float(J6_BARN_SACKS)}
        ex["barns"][f_b] = {}
        econ_edicts._recompute_band(ex, c_b, d0, o0)
        ex["counties"][c_b]["band_since"] = o0
        stx["castle_hauls"] = []
        if need_ago:                                    # dearth ran this many weeks before famine began
            stx.setdefault("castle_need", {})[c_b] = o0 - 7 * need_ago
        if buy:
            from db import merchant_travel as mt
            hops = (mt.hop_table(conn).get("hops") or {}).get(c_b) or {}
            nb = sorted(c for c, h_ in hops.items() if 1 <= h_ <= 3 and c not in (c_a, c_b))
            if nb:
                ex["counties"][nb[0]]["stock"]["grain_sack"] = seller_sacks(ex, nb[0], d0)
                # nb[0] is to be the ONE seller in reach: a fresh world's other counties are fed and
                # would be bought of first (the best-stocked, nearest wins), so their food is emptied
                # on this in-memory copy and the probe's seller is the one it later reads dues from
                for oc_ in list(ex["counties"]):
                    if oc_ != nb[0]:
                        for g_ in list(ex["counties"][oc_]["stock"]):
                            if ecat.is_food(g_):
                                ex["counties"][oc_]["stock"][g_] = 0.0
                        econ_edicts._recompute_band(ex, oc_, d0, o0)
                econ_edicts._recompute_band(ex, nb[0], d0, o0)
        set_tgold(t_a["id"], 50000)
        set_tgold(t_b["id"], 0)
        chest0 = tgold(t_a["id"]) + tgold(t_b["id"])
        titles0 = int(rows("MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0])
        folk0 = folk_sum(ex)
        seller_t0 = None
        if buy:
            from db import tolls as _tolls
            seller_t0 = _tolls.county_title(conn, nb[0]) if nb else None
        seller_g0 = tgold(seller_t0) if seller_t0 else 0
        orig = _tmp.values_for
        _tmp.values_for = lambda c_, ids: {i: dict(vals) for i in ids}
        res = {"first": None, "pd": 0, "bought": 0, "band": None, "arrived": None}
        try:
            for wk in range(0, 9):
                d_ = d0 + datetime.timedelta(days=7 * wk)
                out_ = cs.weekly(conn, fe, stx, d_, d_.toordinal(), ex, titles_k, dem_k)
                if (out_["sent"] or out_["bought"]) and res["first"] is None:
                    res["first"] = wk
                res["pd"] += sum(x["pd"] for x in out_["sent"]) + sum(x["pd"] for x in out_["bought"])
                res["bought"] += sum(x["pd"] for x in out_["bought"])
                if res["first"] is not None and res["arrived"] is None and not stx.get("castle_hauls"):
                    res["arrived"] = wk
        finally:
            _tmp.values_for = orig
        res["band"] = econ.band_of(ex, c_b)
        res["food_pd"] = int(econ.food_pd(ex["counties"][c_b]["stock"]))
        res["chest_d"] = chest0 - (tgold(t_a["id"]) + tgold(t_b["id"]))
        res["folk_d"] = folk_sum(ex) - folk0
        res["dues_d"] = res["chest_d"] + (int(rows("MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]) - titles0)
        res["seller_d"] = (tgold(seller_t0) - seller_g0) if seller_t0 else 0
        res["in_barn"] = econ.barn_food_pd(ex, f_a)
        res["deeds"] = [x for x in (stx.get("econ_deed_queue") or []) if x.get("deed_kind") == "hoard_in_dearth"
                        and x.get("actor_id") == h_a]
        res["opened"] = bool((ex.get("deed_marks") or {}).get(f"open_barn|{h_a}"))
        res["hoard_marked"] = bool((ex.get("deed_marks") or {}).get(f"hoard_in_dearth|{h_a}"))
        if buy and seller_t0:
            # the econ_buy_grain EDICT on the same footing (AI path, in-memory gold_delta): the lord's
            # title is charged and the SELLING county's Count title credited the same pence
            ex2 = copy.deepcopy(ex)
            econ.county(ex2, c_b)["edicts"] = {}
            econ.county(ex2, c_b)["stock"] = {g_: 0.0 for g_ in econ.county(ex2, c_b)["stock"]}
            ex2["counties"][nb[0]]["stock"]["grain_sack"] = seller_sacks(ex2, nb[0], d0)
            # the band is a stored reading: a seller the weekly buying drained to dearth must be read again
            # on the refilled store, or the edict (rightly) finds no county with grain to spare
            econ_edicts._recompute_band(ex2, nb[0], d0, o0)
            gd = {tid_: 0 for tid_ in titles_k}
            ed = econ_edicts.apply(conn, fe, pid, t_a["id"], {"kind": "econ_buy_grain", "args": {"county_id": c_b}},
                                   by="decree", econ_st=ex2, fin_state=copy.deepcopy(stx), gold_delta=gd)
            res["edict"] = (bool(ed.get("ok")), int(ed.get("cost_d") or 0), min(gd.values()),
                            gd.get(seller_t0, 0), sum(gd.values()))
            res["edict_folk"] = sum((ed.get("folk_credit") or {}).values())
            # review comb b5: the same purchase by a lord who holds the selling title himself pays nothing for his
            # own grain (only the carriage moves), and by a county with no title seated pays its folk, not nobody
            from db import tolls as _tl5
            orig_h = one("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id",
                         {"t": seller_t0})
            for variant in ("own", "unseated"):
                ex3 = copy.deepcopy(ex2)
                econ.county(ex3, c_b)["edicts"] = {}
                econ.county(ex3, c_b)["stock"] = {g_: 0.0 for g_ in econ.county(ex3, c_b)["stock"]}
                ex3["counties"][nb[0]]["stock"]["grain_sack"] = seller_sacks(ex3, nb[0], d0)
                econ_edicts._recompute_band(ex3, nb[0], d0, o0)
                gd3 = {tid_: 0 for tid_ in titles_k}
                orig_ct = _tl5.county_title
                try:
                    if variant == "own":
                        if orig_h:
                            conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                                         {"a": orig_h[0], "t": seller_t0})
                        conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                                     {"a": h_a, "t": seller_t0})
                    else:
                        _tl5.county_title = lambda c_, cid_: None
                    ed3 = econ_edicts.apply(conn, fe, h_a, t_a["id"],
                                            {"kind": "econ_buy_grain", "args": {"county_id": c_b}},
                                            by="decree", econ_st=ex3, fin_state=copy.deepcopy(stx), gold_delta=gd3)
                finally:
                    _tl5.county_title = orig_ct
                    if variant == "own":
                        conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                                     {"a": h_a, "t": seller_t0})
                        if orig_h:
                            conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                                         {"a": orig_h[0], "t": seller_t0})
                res["edict_" + variant] = (bool(ed3.get("ok")), int(ed3.get("cost_d") or 0), min(gd3.values()),
                                           gd3.get(seller_t0, 0), sum(gd3.values()),
                                           sum((ed3.get("folk_credit") or {}).values()))
        return res

    kind_v = {"compassion": 80, "greed": -60, "rationality": 10}
    grasp_v = {"compassion": -40, "greed": 70, "rationality": 10}
    mid_v = {"compassion": 5, "greed": 5, "rationality": 10}
    r_k = relief(kind_v, 1)
    r_m = relief(mid_v, 2)
    r_g = relief(grasp_v, 3)
    check("J6 a compassionate lord sends at the FIRST week of dearth, a measured one after two weeks, a grasping "
          "one waits until famine has run three", (r_k["first"], r_m["first"], r_g["first"]) == (0, 2, 3),
          str((r_k["first"], r_m["first"], r_g["first"])))
    check("J6 the compassionate lord sends enough to lift the county to 'enough'; the grasping lord only the "
          "least that gets it out of famine (dearth), and so far less", r_k["band"] in ("enough", "plenty")
          and r_g["band"] == "dearth" and r_k["pd"] > 2 * r_g["pd"],
          str((r_k["band"], r_g["band"], r_k["pd"], r_g["pd"])))
    hops_ab = cs._hops(conn, c_a, c_b)
    days_ab = int(-(-max(0.5, float(hops_ab)) * cs.HAUL_DAYS_PER_HOP // 1))
    check("J6 the grain lands after the road (days by hops: the load is on the road until the weekly beat after "
          "its days are out) and the county's store holds what was sent",
          r_k["arrived"] is not None and r_k["arrived"] == r_k["first"] + -(-days_ab // 7)
          and r_k["food_pd"] >= r_k["pd"] - 30,
          str((hops_ab, days_ab, r_k["first"], r_k["arrived"], r_k["food_pd"], r_k["pd"])))
    # F2 (6c09e13f): a barn keeps its counties' seed shortfall back from a relief haul, so in April a part
    # of the grain is bought of a neighbour: the chest pays the carters AND that county's folk, and the
    # seller's Count title takes his market dues. Nothing is burned: chest out == folk in + dues to titles.
    check("J6 coin moves only for the haulage and the grain bought: what the chest paid reached the folk's "
          "folk_d plus the sellers' dues (nothing burned), a small fraction of the grain's worth",
          r_k["chest_d"] > 0 and r_k["chest_d"] == r_k["folk_d"] + r_k["dues_d"] and r_k["dues_d"] >= 0
          and r_k["chest_d"] < r_k["pd"] // 4,
          str((r_k["chest_d"], r_k["folk_d"], r_k["dues_d"], r_k["pd"])))
    check("J6 and the seat's barn paid for it in grain, not coin (it holds less than it did)",
          r_k["in_barn"] < J6_BARN_SACKS * 25, str(r_k["in_barn"]))
    r_late = relief(grasp_v, 5, need_ago=3)
    check("J6 a lord who let his county starve past four weeks before he sent (dearth, then famine) is remembered "
          "for it: the fixed 'hoard in dearth' deed is queued, once; one who sent in time is not, and has opened "
          "his barn on the record", len(r_late["deeds"]) == 1 and not r_late["opened"]
          and not r_k["deeds"] and r_k["opened"], str((r_late["deeds"], r_late["opened"], r_k["deeds"], r_k["opened"])))
    # the pooled chest buys relief when no barn of his has any
    r_b = relief(kind_v, 4, buy=True)
    check("J6 with no grain in any barn of his the chest buys of a neighbouring county's store, which is its "
          "folk's (v2.19 B): the grain's price less the market dues and the carriage to its folk_d, the dues to "
          "THAT county's Count title (nothing burned): chest out == title in + folk in",
          r_b["bought"] > 0 and r_b["chest_d"] > 0 and r_b["seller_d"] > 0 and r_b["folk_d"] > r_b["seller_d"]
          and r_b["chest_d"] == r_b["folk_d"] + r_b["seller_d"], str(r_b))

    check("J6 the econ_buy_grain edict pays the SELLING county's folk the grain's price less the market dues, and "
          "the carriage; its Count title the dues (nothing burned: what the lord's title lays out is what the "
          "title and the folk's res['folk_credit'] receive)",
          bool(r_b.get("edict")) and r_b["edict"][0] and r_b["edict"][1] > 0 and r_b["edict"][2] == -r_b["edict"][1]
          and r_b.get("edict_folk", 0) > 0 and r_b["edict"][3] > 0
          and r_b["edict"][3] + r_b["edict_folk"] == r_b["edict"][1]
          and r_b["edict"][4] == -r_b["edict_folk"], str((r_b.get("edict"), r_b.get("edict_folk"))))
    eo, eu = r_b.get("edict_own"), r_b.get("edict_unseated")
    check("J6 b5 a lord who holds the selling county's title himself pays his own county's FOLK for the grain and "
          "the carriage, keeping his own dues: no coin to his own title", bool(eo) and eo[0] and eo[3] == 0
          and eo[5] > 0 and eo[1] == eo[5] and eo[2] == -eo[5] and eo[4] == -eo[5]
          and eo[1] < r_b["edict"][1], str(eo))
    check("J6 b5 a source county with no title seated is paid wholly to its folk, never to nobody: the whole "
          "price is the folk's credit and the lord's debit", bool(eu) and eu[0] and eu[3] == 0 and eu[5] == eu[1] > 0
          and eu[2] == -eu[1] and eu[4] == -eu[1], str(eu))
    r_bl = relief(grasp_v, 6, buy=True, need_ago=3)
    check("J6 b4 a grasping lord with NO grain in his barns who BOUGHT relief late is not branded a hoarder",
          r_bl["bought"] > 0 and not r_bl["deeds"] and not r_bl["hoard_marked"], str((r_bl["bought"], r_bl["deeds"])))
    # fix2 E4: a partial payment to the seller (the transfer cannot be unpaid) buys only the grain it paid for
    orig_pay_cs = cs._pay

    def half_pay(conn_, econ_, titles_, dst, pence, why, key, d_ord):
        if dst[0] == purse.FOLK and str(why).startswith("Grain bought"):    # v2.19 B: the grain pays the folk
            pence = max(1, int(pence) // 2)
        return orig_pay_cs(conn_, econ_, titles_, dst, pence, why, key, d_ord)

    cs._pay = half_pay
    try:
        r_half = relief(kind_v, 4, buy=True)
    finally:
        cs._pay = orig_pay_cs
    check("J6 e4 a relief purchase whose seller was paid only part is for that part of the grain (no coin moves "
          "without grain): about half the grain, half the price, the books still balance",
          0 < r_half["bought"] < r_b["bought"] and r_half["seller_d"] > 0
          and r_half["seller_d"] < r_b["seller_d"] and r_half["chest_d"] == r_half["folk_d"] + r_half["seller_d"],
          str((r_half["bought"], r_b["bought"], r_half["seller_d"], r_b["seller_d"], r_half["chest_d"], r_half["folk_d"])))
    check("J6 b4 a late send out of a full barn is the deed once, and stamps the hoard marks the monthly check "
          "reads (so it cannot record the same hoarding twice while the haul is on the road)",
          len(r_late["deeds"]) == 1 and r_late["hoard_marked"], str((r_late["deeds"], r_late["hoard_marked"])))

    # J7 the player's own counties follow the same rule, through his steward; he is told, and he appoints
    rest_ = [x for x in singles if x[0] not in (h_a, h_b)]
    check("J7 setup: a third lord's county to come to the player", bool(rest_))
    if not rest_:
        return
    h_c, t_c = rest_[0]
    c_c = dem_j[t_c["id"]]["county"]
    f_c = forts_j[c_c]
    conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"a": h_c, "t": t_c["id"]})
    conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                 {"a": pid, "t": t_c["id"]})
    p_title = one("MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.id <> $o "
                  "RETURN t.id ORDER BY t.id", {"p": pid, "o": t_c["id"]})[0]
    set_tgold(p_title, 50000)
    # whether the player has landless kin to name depends on the world he starts in: give him two grown
    # sons (so the steward's pick leaves another soul he could name) rather than assume them
    for _ in range(2):
        _ps = mk2(age=24)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                     {"a": pid, "b": _ps})
    nm_p =datetime.date(nm_j.year + (1 if nm_j.month == 12 else 0), 1 if nm_j.month == 12 else nm_j.month + 1, 1)
    est_p = econ.load(conn)
    st_p = fe._load_state(conn)
    fe._run_month(conn, nm_p, nm_p.toordinal(), [], st_p, econ=est_p)
    st_p = fe._load_state(conn)
    rec_p = (st_p.get("castellans") or {}).get(f_c) or {}
    check("J7 the player's second castle has a castellan after the account: his steward's pick stands in until he "
          "chooses, and he is told once in a tiding", bool(rec_p) and rec_p.get("by") == pid
          and rec_p.get("pick") in ("kin", "knight", "officer")
          and any("Your steward has named" in t_ for t_ in (st_p.get("tidings") or [])), str(rec_p))
    lv_p = fe.ledger_view(conn, pid)
    cv = ((lv_p.get("castles") or {}).get("castles")) or []
    need_keys = ("fort_id", "fort", "county_id", "county", "castellan", "candidates", "garrison", "servants",
                 "staff", "guests", "wage_d", "heads", "holder_since")
    check("J7 the ledger carries each non-seat castle: its castellan, the souls he could name, the garrison",
          len(cv) == 1 and cv[0]["fort_id"] == f_c and all(k in cv[0] for k in need_keys)
          and cv[0]["castellan"]["cid"] == rec_p.get("cid") and cv[0]["garrison"]["quota"]["guard"] == 4,
          str(cv and {k: cv[0].get(k) for k in ("fort_id", "castellan")}))
    cand_p = [c for c in (cv[0]["candidates"] if cv else []) if c["cid"] != rec_p.get("cid")]
    check("J7 setup: another soul he could name", bool(cand_p))
    if cand_p:
        bad = cs.appoint(conn, st_p, pid, f_c, "no-such-soul", nm_p)
        check("J7 he cannot name someone who is not on the list", not bad["ok"], str(bad))
        res_p = cs.appoint(conn, st_p, pid, f_c, cand_p[0]["cid"], nm_p)
        kind_p = ((cs.view(conn, st_p, pid, nm_p).get("castles") or [{}])[0].get("castellan") or {}).get("kind")
        check("J7 e8 a castellan the player names keeps his kind (kin / knight / officer) for the castle card, "
              "and the card still says the lord chose him",
              kind_p == cand_p[0]["kind"] and kind_p in ("kin", "knight", "officer")
              and st_p["castellans"][f_c]["pick"] == "player", str((kind_p, cand_p[0]["kind"])))
        home_p = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cand_p[0]["cid"]})[0]
        check("J7 he names his own castellan: the book says so, and the man lives at the castle at once",
              res_p["ok"] and st_p["castellans"][f_c]["cid"] == cand_p[0]["cid"]
              and st_p["castellans"][f_c]["pick"] == "player" and home_p in set(cs._tree(conn, [f_c])), str(res_p))
        seat_p = (cs.view(conn, st_p, pid, nm_p) or {}).get("seat") or ""
        home_old = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": rec_p.get("cid")})[0]
        check("J7 b1 the keeper he replaced goes home to the lord's seat (left at the castle he would be let go as its "
              "staff, or shown as a guest of the previous lord)",
              bool(seat_p) and home_old in set(cs._tree(conn, [seat_p])) and home_old not in set(cs._tree(conn, [f_c])),
              str((seat_p, home_old)))
        clords_p = [{"holder": pid, "is_player": True, "seat": f_a, "castles": [(f_c, c_c)],
                     "counties": [c_c], "fort_of": {c_c: f_c}}]
        keep_p = cs.month_plan(conn, copy.deepcopy(st_p), nm_p, nm_p.toordinal() + 31, "z", clords_p,
                               lambda h: f_a)
        check("J7 and the next account leaves his choice standing", keep_p["moves"] == []
              and keep_p["castles"][pid][0]["castellan"] == cand_p[0]["cid"])
        st_x = copy.deepcopy(st_p)
        st_x["castellans"][f_c]["by"] = "an_old_lord"
        px = cs.month_plan(conn, st_x, nm_p, nm_p.toordinal() + 31, "z2", clords_p,
                           lambda h: f_a if h == "an_old_lord" else "")
        check("J7 e8 the keeper a castle's PREVIOUS lord named is sent home to that lord's seat when the new lord's "
              "steward names another (not left to be counted as the castle's staff and let go)",
              (cand_p[0]["cid"], f_a) in px["guests"], str((px["guests"], px["moves"])))
        res_u = cs.appoint(conn, st_p, pid, f_c, "", nm_p)
        check("J7 he can hand the choice back to his steward", res_u["ok"] and f_c not in st_p["castellans"])
        home_new = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cand_p[0]["cid"]})[0]
        check("J7 b1 ... and the man he unnamed goes home to the seat as well",
              bool(seat_p) and home_new in set(cs._tree(conn, [seat_p])), str((seat_p, home_new)))
        v_g = cs.view(conn, st_p, pid, nm_p)
        check("J7 b1 the castle card's guests are the previous lord's family only: the lord's own kin are not listed",
              all(g["cid"] != cand_p[0]["cid"] for c_ in v_g["castles"] for g in c_["guests"]), str(v_g["castles"][0]["guests"]))
    # the steward moves grain between the player's counties unless he has set his first care elsewhere
    titles_p, _lp, dem_p = fe._bulk_world(conn)
    f_p = forts_j.get(dem_p[p_title]["county"]) if p_title in dem_p else ""
    base_p, base_ep = fe._load_state(conn), econ.load(conn)

    def player_relief(focus, k):
        stx, ex = copy.deepcopy(base_p), copy.deepcopy(base_ep)
        # the steward reads the policy of the player's TOP title (castellans.weekly), not of any title he holds
        stx.setdefault("policy", {})[cs.player_barns(conn, stx, pid)[1] or p_title] = {"focus": focus}
        d0 = datetime.date(1200 + 3 * k, 4, 5)
        o0 = d0.toordinal()
        stock = ex["counties"][c_c]["stock"]
        for g_ in list(stock):
            if ecat.is_food(g_):
                stock[g_] = 0.0
        ex.setdefault("barns", {})[f_p] = {"grain_sack": 3000.0}
        econ_edicts._recompute_band(ex, c_c, d0, o0)
        ex["counties"][c_c]["band_since"] = o0
        stx["castle_hauls"] = []
        stx["tidings"] = []
        set_tgold(p_title, 50000)
        first, sent = None, 0
        for wk in range(0, 8):
            d_ = d0 + datetime.timedelta(days=7 * wk)
            out_ = cs.weekly(conn, fe, stx, d_, d_.toordinal(), ex, titles_p, dem_p)
            if out_["sent"] and first is None:
                first = wk
            sent += sum(x["pd"] for x in out_["sent"])
        return first, sent, [t_ for t_ in stx["tidings"] if "steward sent" in t_]

    f1_, s1_, t1_ = player_relief("accounts", 7)
    f2_, s2_, t2_ = player_relief("stores", 8)
    check("J7 the player's steward sends grain to his hungry county by the measured rule (two weeks in) and tells "
          "him: 'The steward sent N sacks from X to Y'", f1_ == 2 and s1_ > 0 and len(t1_) >= 1 and "sacks" in t1_[0],
          str((f1_, s1_, t1_)))
    check("J7 but a player who has set his steward's first care to 'stores' is not overridden: nothing is sent",
          f2_ is None and s2_ == 0 and not t2_, str((f2_, s2_, t2_)))

    # J8 the previous lord's family: kin of the new lord's house are his dependants, kin of another house are
    # the castellan's guests for a season and then go to their own house's seat, a soul with no landed house stays
    others_ = [x for x in singles if x[0] not in (h_a, h_b, h_c)]
    check("J8 setup: another landed house to send a guest to", bool(others_))
    if not others_:
        return
    h_x, t_x = others_[0]
    f_x = forts_j[dem_j[t_x["id"]]["county"]]
    g_guest = mk2(age=30)                       # a son of the other house, left in the castle
    g_own = mk2(age=28)                         # a son of the new lord's own house
    g_lone = mk2(age=33)                        # a noble with no landed house at all
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": h_x, "b": g_guest})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": h_a, "b": g_own})
    for c in (g_guest, g_own, g_lone):
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": c, "h": f_b})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": c, "l": f_b})
    seat_map = {h_x: f_x, h_a: f_a}
    st_g = copy.deepcopy(fe._load_state(conn))
    o_g = nm_p.toordinal()
    clords_g = [{"holder": h_a, "is_player": False, "seat": f_a, "castles": [(f_b, c_b)],
                 "counties": sorted([c_a, c_b]), "fort_of": {c_a: f_a, c_b: f_b}}]
    st_g["castle_book"][f_b] = {"holder": h_x, "since": o_g - 500, "done": True, "reduced": True, "county": c_b}
    pg0 = cs.month_plan(conn, st_g, nm_p, o_g, "1070-01", clords_g, lambda h: seat_map.get(h, ""))
    check("J8 a castle that changes hands starts a new season for whoever stayed: since = today, not yet done",
          st_g["castle_book"][f_b]["holder"] == h_a and st_g["castle_book"][f_b]["since"] == o_g
          and not st_g["castle_book"][f_b]["done"] and pg0["guests"] == [])
    pg1 = cs.month_plan(conn, st_g, nm_p, o_g + 60, "1070-03", clords_g, lambda h: seat_map.get(h, ""))
    check("J8 for the season (under 90 days) nobody is sent away", pg1["guests"] == []
          and not st_g["castle_book"][f_b]["done"])
    pg2 = cs.month_plan(conn, st_g, nm_p, o_g + cs.GUEST_DAYS + 1, "1070-05", clords_g, lambda h: seat_map.get(h, ""))
    check("J8 when the season is out the other house's son is sent to HIS house's seat; the new lord's own son and "
          "the noble with no landed house stay (the seam for v2.16's exiled houses)",
          pg2["guests"] == [(g_guest, f_x)] and st_g["castle_book"][f_b]["done"], str(pg2["guests"]))
    cs.apply_after_commit(conn, pg2)
    home_g = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": g_guest})[0]
    check("J8 and he is at his own house's seat (home moved, not minted)", home_g in set(cs._tree(conn, [f_x])),
          home_g)
    st_g2 = copy.deepcopy(st_g)
    pg3 = cs.month_plan(conn, st_g2, nm_p, o_g + 400, "1071-01", clords_g, lambda h: seat_map.get(h, ""))
    check("J8 the season is kept once: a later account sends no one", pg3["guests"] == [])

    # J9 an attendant's serves_cid is the person he attends (review comb b2): billed to the lord of the keep his
    # charge lives in as an ATTENDANT; at a castle only a charge who lives THERE makes him her man, otherwise he is
    # the castle's staff, counted and let go to the quota
    lady_s = mk2(gender="Female", age=30, home=f_a)
    lady_c = mk2(gender="Female", age=30, home=f_b)
    pg_seat = mk2(age=14, roles=("Resident", "Household", "Page"), noble=False, home=f_a)
    pg_here = mk2(age=14, roles=("Resident", "Household", "Page"), noble=False, home=f_b)
    pg_away = mk2(age=14, roles=("Resident", "Household", "Page"), noble=False, home=f_b)
    for pg_, ch_ in ((pg_seat, lady_s), (pg_here, lady_c), (pg_away, lady_s)):
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $s", {"c": pg_, "s": ch_})
    st9 = copy.deepcopy(fe._load_state(conn))
    p9 = cs.month_plan(conn, st9, nm_p, o_g + 900, "1073-01", clords_g, lambda h: seat_map.get(h, ""))
    rel9 = {c for c, _f in p9["releases"]}
    check("J9 at a reduced castle a page whose lady is away (at the seat) is staff beyond the quota and is let go; "
          "the page of a lady who lives THERE is her man and stays", pg_away in rel9 and pg_here not in rel9
          and pg_seat not in rel9, str((pg_away in rel9, pg_here in rel9, pg_seat in rel9)))
    spec9 = dict(spec_j, castles=p9["castles"][h_a])
    nm9 = wp.read_book(conn, st9, econ.load(conn), [spec9])[h_a]["named"]
    check("J9 the page of the lady of the seat is billed to the lord as his ATTENDANT (it was 'staff'), and so is the "
          "page of the lady at the castle, whole (a castle place he fills is not in the seat's bill)",
          nm9.get(pg_seat, {}).get("kind") == "attendant" and nm9.get(pg_here, {}).get("kind") == "attendant"
          and nm9[pg_here]["adj"] == nm9[pg_here]["due"] > 0, str((nm9.get(pg_seat), nm9.get(pg_here))))
    check("J9 the page let go is not on the wage book", pg_away not in nm9)

    # ---------------------------------------------------------------- K people spend and save
    print("\nK. the souls' wants and goals (scarcity v2.14 #4, v2.15 I; db/soul_spend.py)")
    import copy
    from db import feasts as feasts_k
    from db import petitions as petitions_k
    from db import soul_spend as ssk
    ssk.OFF = False
    ym_k = lambda dd: dd.year * 12 + dd.month  # noqa: E731

    def next_month(dd):
        return datetime.date(dd.year + (1 if dd.month == 12 else 0), 1 if dd.month == 12 else dd.month + 1, 1)

    holder_k = one("MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode {id: $t}) RETURN h.id", {"t": o_tid})
    holder_k = holder_k[0] if holder_k else ""
    # the static sizing: each station's wants against its usual income (the brief's 40-70%)
    ratios = {st: sum(v.values()) / float(ssk.INCOME_D[st]) for st, v in ssk.WANTS.items() if ssk.INCOME_D.get(st)}
    check("K1 every waged station's wants are 40-70% of its usual monthly income",
          all(0.40 <= r <= 0.70 for r in ratios.values()), str({k: round(v, 2) for k, v in ratios.items()}))
    check("K1 the incomes are the code's own: servant 10d, skilled 20, garrison 15, officer 40, knight 30, a noble "
          "kinsman's portion 24",
          [ssk.INCOME_D[x] for x in ("servant", "skilled", "garrison", "officer", "knight", "noble")]
          == [10, 20, 15, 40, 30, 24])
    g_k = kin_mod.graph.__wrapped__(conn)
    used_k = set(g_k.pc) | set(g_k.pp) | set(g_k.cc) | set(g_k.cp) | set(g_k.mar)
    hold_k = {r[0] for r in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    free_k = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles AND "
        "coalesce(c.council_of, '') = '' AND coalesce(c.serves_cid, '') = '' RETURN c.id ORDER BY c.id")
        if r[0] not in used_k and r[0] not in hold_k]
    check("K setup: souls to play a county's people", len(free_k) >= 60, str(len(free_k)))
    if len(free_k) < 60:
        return
    it_k = iter(free_k[len(free_k) // 2: len(free_k) // 2 + 40])
    w_ord_k, w_date_k = econ.world_date(conn)

    def mk_k(roles, gold, age=28, gender="Male", noble=False, traits=("Generous",), hidden=(), home=None):
        cid = next(it_k)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = $n, c.gender = $g, c.dob = $dob, c.roles = $r, "
                     "c.gold = $gold, c.home_id = $h, c.outlawed = false, c.is_dead = false, "
                     "c.visible_traits = $vt, c.hidden_traits = $ht, c.birth_status = 'legitimate'",
                     {"c": cid, "n": noble, "g": gender, "dob": w_date_k.replace(year=w_date_k.year - age),
                      "r": list(roles), "gold": gold, "h": home or o_sid, "vt": list(traits), "ht": list(hidden)})
        return cid

    s_serv = mk_k(("Resident", "Household", "Chambermaid"), 200, 30, "Female")
    s_skill = mk_k(("Resident", "Household", "Cook"), 200, 40)
    s_guard = mk_k(("Resident", "Household", "Guard"), 200, 25)
    s_knight = mk_k(("Resident", "Knight"), 600, 24, noble=True)
    s_noble = mk_k(("Resident",), 600, 30, "Female", noble=True)
    s_merch = mk_k(("Resident", "Merchant"), 6000, 45)
    s_miser = mk_k(("Resident",), 900, 50, noble=True, traits=("Greedy",), hidden=("Embezzler",))
    s_pilg = mk_k(("Resident", "Household", "Porter"), 400, 35)
    s_horse = mk_k(("Resident",), 900, 22, noble=True)
    s_mom = mk_k(("Resident",), 900, 38, "Female", noble=True)
    s_dau = mk_k(("Resident",), 0, 16, "Female", noble=True)
    s_groom = mk_k(("Resident",), 0, 19, noble=True)
    s_dau2 = mk_k(("Resident",), 0, 14, "Female", noble=True)
    s_lover = mk_k(("Resident",), 50, 29, noble=True)
    s_gam1 = mk_k(("Resident", "Household", "Groom"), 300, 22, traits=("Brave", "Impatient"))
    s_gam2 = mk_k(("Resident", "Household", "Groom"), 300, 23, traits=("Brave", "Impatient"))
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": s_mom, "b": s_dau})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)",
                 {"a": s_noble, "b": s_lover})
    souls_k = [s_serv, s_skill, s_guard, s_knight, s_noble, s_merch, s_miser, s_pilg, s_horse, s_mom, s_gam1, s_gam2]
    st_k = copy.deepcopy(fe._load_state(conn))
    est_k = econ.load(conn)
    econ.ensure_seeded(conn, est_k, today_ord=w_ord_k, d=w_date_k)
    kc = est_k["counties"][o_cid]
    kc["stock"].update({"cloth_bolt": 40.0, "ale_cask": 60.0, "arms_crate": 6.0, "wine_cask": 0.0})
    kc["folk_d"], kc["church_d"] = 500, 100
    set_tgold(o_tid, 1000)
    ym0 = ym_k(w_date_k)
    sk = st_k.setdefault("soul_goals", {})
    sk[s_horse] = ["horse", 240, 235, "", "", ym0 - 10, ym0 - 10]
    sk[s_pilg] = ["pilgrimage", 120, 120, "", "", ym0 - 10, ym0 - 10]
    sk[s_mom] = ["dowry", 300, 100, s_dau, "", ym0 - 10, ym0 - 10]
    sk[s_knight] = ["armour", 192, 0, "", "", ym0 - 1, ym0 - 1]
    cty_title, cty_lord = {o_cid: o_tid}, {o_cid: holder_k}
    pid_gold0 = cgold(pid)

    def world_k(est):
        return (total_money() + sum(int(c.get("folk_d") or 0) for c in est["counties"].values())
                + sum(int(c.get("church_d") or 0) for c in est["counties"].values()))

    def strike(st, est, day, income=None):
        """One month as finance_engine strikes it: plan, build the batched write, commit the plan, write,
        the econ, then what follows the commit."""
        mk_ = f"{day.year:04d}-{day.month:02d}"
        o_ = ssk.settle(conn, st, est, day, mk_, day.toordinal(), income or {}, cty_title, cty_lord,
                        set(hold_k), player_titles=set(), castellans=set())
        stm = ssk.credit_stmts(o_, day.toordinal())
        ssk.commit_plan(st, est, o_)
        fe._atomic(conn, stm)
        for c_, n_ in o_["folk"].items():
            est["counties"][c_]["folk_d"] = int(est["counties"][c_].get("folk_d") or 0) + int(n_)
        ssk.apply_econ(est, o_)
        ssk.apply_after_commit(conn, o_, day)
        return o_

    day1 = next_month(w_date_k.replace(day=1))
    before = {c: cgold(c) for c in souls_k + [s_lover, s_dau, s_miser]}
    cloth0, ale0 = float(kc["stock"]["cloth_bolt"]), float(kc["stock"]["ale_cask"])
    title0, folk0, church0 = tgold(o_tid), int(kc["folk_d"]), int(kc["church_d"])
    w0_k = world_k(est_k)
    t0_k = time.perf_counter()
    o1 = strike(st_k, est_k, day1)
    ms_k = (time.perf_counter() - t0_k) * 1000
    stt = o1["stats"]
    # plan v2.18 B: the pilgrim goes to his faith's holy site, so his chest stays in the world (the site county's
    # church and folk); only a faith with no site sends the coin off the map
    _pl_site, _pl_off = int(stt.get("pilgrim_site_d", 0)), int(stt["pilgrim_d"])
    check("K2 a month's wants move coin between purses, titles, folk and church - and a pilgrimage pays a holy "
          "site (or, with none, leaves): world coin is down by the coin that left and by nothing else",
          _pl_site + _pl_off == 120 and w0_k - world_k(est_k) == _pl_off,
          f"{w0_k} -> {world_k(est_k)}; to a site {_pl_site}, off the map {_pl_off}")
    check("K2 the market is richer by what the souls paid for goods: the county's folk, whose store it is, took "
          "their coin and the Count's title its market dues on it (v2.19 B: a share, not the whole), and the "
          "servant and the knight are poorer",
          tgold(o_tid) - title0 == o1["title"].get(o_tid, 0) and tgold(o_tid) > title0
          and tgold(o_tid) - title0 <= stt["goods_d"] // 5
          and cgold(s_serv) < before[s_serv] and cgold(s_knight) < before[s_knight],
          f"{title0} -> {tgold(o_tid)} goods {stt['goods_d']}")
    taken_cloth = cloth0 - float(est_k["counties"][o_cid]["stock"]["cloth_bolt"])
    check("K3 the goods LEAVE the store once: the cloth and ale the souls bought are off the shelf, to the unit",
          abs(taken_cloth - o1["takes"].get((o_cid, "cloth_bolt"), 0.0)) < 0.011 and taken_cloth > 0
          and abs((ale0 - float(est_k["counties"][o_cid]["stock"]["ale_cask"]))
                  - o1["takes"].get((o_cid, "ale_cask"), 0.0)) < 0.011,
          f"cloth {cloth0}->{est_k['counties'][o_cid]['stock']['cloth_bolt']} takes {o1['takes']}")
    check("K3 ... and the services reached the county's folk and the alms its parish",
          int(est_k["counties"][o_cid]["folk_d"]) > folk0 and int(est_k["counties"][o_cid]["church_d"]) > church0
          and stt["services_d"] > 0 and stt["alms_d"] > 0)
    # (v2.19 P3: a miser no longer spends nothing - he runs the wants at a greed-reduced share)
    check("K4 a miser spends a greed-reduced share, not nothing and not a noble's whole wants: his purse is a little "
          "lighter, his goal is still the hoard, no grievance",
          0 < before[s_miser] - cgold(s_miser) < 600 and st_k["soul_goals"][s_miser][0] == "hoard"
          and not [u_ for u_ in o1["unmet"].get(s_miser, []) if u_ != "wine"] and s_miser not in o1["stress"],
          str((before[s_miser] - cgold(s_miser), st_k["soul_goals"].get(s_miser), o1["unmet"].get(s_miser))))
    check("K4 the player is untouched: his purse is the same and he has no goal",
          cgold(pid) == pid_gold0 and pid not in st_k["soul_goals"])
    # the goals
    ghorse = st_k["soul_goals"][s_horse]
    check("K5 a goal fills and completes: the younger son's 240d for a horse and harness reached the county's "
          "folk, and he took a new goal",
          ghorse[0] != "horse" and ghorse[2] == 0 and stt["goals_done"].get("horse") == 1
          and int(est_k["counties"][o_cid]["folk_d"]) - folk0 >= 240, str((ghorse, stt["goals_done"])))
    mem_h = one("MATCH (:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.subjective_summary CONTAINS 'horse and harness' RETURN count(m)", {"k": s_horse})
    check("K5 ... and he remembers it, in a fixed line (no model call)", mem_h is not None and int(mem_h[0]) == 1, str(mem_h))
    check("K5 a pilgrim's chest went to a holy site (or, with none, off the map) and he took another goal",
          int(stt.get("pilgrim_site_d", 0)) + int(stt["pilgrim_d"]) == 120 and stt["goals_done"].get("pilgrimage") == 1
          and st_k["soul_goals"][s_pilg][2] < 120, str(st_k["soul_goals"][s_pilg]))
    check("K5 a merchant keeps his working stake; his household line is merchant_purse's, so he has no "
          "'services' want here (no double charge)", cgold(s_merch) >= 2400 and "services" not in ssk.WANTS["merchant"])
    # the dowry chest: betrothed
    gm = st_k["soul_goals"][s_mom]
    check("K6 a mother saves a dowry chest for her unwed daughter", gm[0] == "dowry" and gm[3] == s_dau, str(gm))
    payee = [h for (h,) in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode {tier: 'Count'}) WHERE c.id <> $h "
                                 "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id LIMIT 2", {"h": holder_k})]
    payee = payee[0] if payee else ""
    pool_k = feasts_k.house_of(conn, payee)["pool"][-1]
    st_k.setdefault("sinks", {}).setdefault("bet", {})[feasts_k.pair_key(s_dau, s_groom)] = {
        "dowry_d": 90, "payer": holder_k, "payee": payee, "payer_titles": [], "payee_titles": [], "tier": "",
        "wed_day": day1.toordinal() + 60, "frozen": day1.toordinal(), "noticed": 0}
    mom0, pool0 = cgold(s_mom), purse.balance(conn, pool_k)
    saved_k = st_k["soul_goals"][s_mom][2]
    day2 = next_month(day1)
    o2 = strike(st_k, est_k, day2)
    paid_k = purse.balance(conn, pool_k) - pool0
    check("K6 b3 the daughter betrothed, the mother KEEPS SAVING (the old rule paid the first month's pittance into "
          "the receiving house at once and never saved for her again): nothing is paid yet, the chest is still hers "
          "and has grown",
          paid_k == 0 and st_k["soul_goals"][s_mom][3] == s_dau and st_k["soul_goals"][s_mom][2] >= saved_k > 0
          and o2["stats"]["goals_done"].get("dowry") is None, f"saved {saved_k} paid {paid_k} goal {st_k['soul_goals'][s_mom]}")
    # ... and when she WEDS (the bet is gone: feasts._on_wedding pops it) the chest goes to her new house
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                 {"a": s_dau, "b": s_groom})
    st_w, est_w = copy.deepcopy(st_k), copy.deepcopy(est_k)
    st_w["sinks"]["bet"] = {}
    saved_w = st_w["soul_goals"][s_mom][2]
    day2w = next_month(day2)
    o2w = ssk.settle(conn, st_w, est_w, day2w, f"{day2w.year:04d}-{day2w.month:02d}", day2w.toordinal(), {}, cty_title,
                     cty_lord, set(hold_k))
    check("K6 b3 when she WEDS the whole chest put by is paid into her new house (the groom's purse: he holds no "
          "title), the mother is that much poorer, and she begins a new goal",
          o2w["credit"].get(s_groom, 0) >= saved_w > 0 and o2w["debit"].get(s_mom, 0) >= saved_w
          and o2w["stats"]["goals_done"].get("dowry") == 1 and o2w["goals"][s_mom][3] != s_dau,
          f"saved {saved_w} groom +{o2w['credit'].get(s_groom, 0)} goal {o2w['goals'].get(s_mom)}")
    conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                 {"a": s_dau, "b": s_groom})
    # she DIED: the goal ends and the coin never left the mother's purse; she passed the age unwed: the chest is hers
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": s_dau})
    st_d = copy.deepcopy(st_k)
    st_d["sinks"]["bet"] = {}
    o_dead = ssk.settle(conn, st_d, copy.deepcopy(est_k), day2w, f"{day2w.year:04d}-{day2w.month:02d}", day2w.toordinal(),
                        {}, cty_title, cty_lord, set(hold_k))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": s_dau})
    check("K6 b3 a daughter who has DIED takes nothing: no dowry paid, the goal ends, the coin stays with her mother",
          o_dead["credit"].get(s_dau, 0) == 0 and o_dead["stats"]["goals_done"].get("dowry") is None
          and o_dead["goals"][s_mom][3] != s_dau, str(o_dead["goals"].get(s_mom)))
    old_dob = one("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": s_dau})[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": s_dau, "d": w_date_k.replace(year=w_date_k.year - 33)})
    o_aged = ssk.settle(conn, copy.deepcopy(st_d), copy.deepcopy(est_k), day2w, f"{day2w.year:04d}-{day2w.month:02d}",
                        day2w.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": s_dau, "d": old_dob})
    check("K6 b3 a daughter who passes the age limit unwed keeps her mother's chest: it is settled on her",
          o_aged["credit"].get(s_dau, 0) >= saved_w > 0 and o_aged["stats"]["goals_done"].get("dowry") == 1,
          f"{o_aged['credit'].get(s_dau, 0)} of {saved_w}")
    # fix2 E5: a mother past MOTHER_MAX_AGE who still holds a dowry chest keeps the goal while the daughter is
    # unwed and in range; a daughter widowed before the account is still a wife (her chest is settled)
    old_mdob = one("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": s_mom})[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": s_mom, "d": w_date_k.replace(year=w_date_k.year - 70)})
    o_old = ssk.settle(conn, copy.deepcopy(st_k), copy.deepcopy(est_k), day2w, f"{day2w.year:04d}-{day2w.month:02d}",
                       day2w.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": s_mom, "d": old_mdob})
    g_old = (o_old["goals"] or {}).get(s_mom) if o_old.get("goals") else None
    check("K6 e5 a mother past the child-bearing years keeps her dowry chest for a daughter still unwed (the goal "
          "is not wiped with the coin put by)", bool(g_old) and g_old[0] == "dowry" and g_old[3] == s_dau, str(g_old))
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:WIDOW_OF]->(b)",
                 {"a": s_dau, "b": holder_k})
    o_wid = ssk.settle(conn, copy.deepcopy(st_k), copy.deepcopy(est_k), day2w, f"{day2w.year:04d}-{day2w.month:02d}",
                       day2w.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    conn.execute("MATCH (a:Character {id: $a})-[r:WIDOW_OF]->(b:Character {id: $b}) DELETE r", {"a": s_dau, "b": holder_k})
    check("K6 e5 a daughter widowed before the account counts as wed: her mother's chest is settled on her",
          o_wid["credit"].get(s_dau, 0) >= saved_w > 0 and o_wid["stats"]["goals_done"].get("dowry") == 1,
          f"{o_wid['credit'].get(s_dau, 0)} of {saved_w}")
    fm_txt = ssk._fail_memory("dowry", "stalled")
    check("K6 e6 the mother's given-up memory speaks in her own voice: 'my daughter', never 'her daughter'",
          "my daughter" in fm_txt and "her daughter" not in fm_txt, fm_txt)
    # a full chest, no betrothal: settled on the daughter herself
    st_n = copy.deepcopy(st_k)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": s_mom, "b": s_dau2})
    st_n["soul_goals"][s_mom] = ["dowry", 300, 300, s_dau2, "", ym0 - 10, ym0 - 10]
    st_n["sinks"]["bet"] = {}
    dau0 = cgold(s_dau2)
    day3 = next_month(day2)
    strike(st_n, copy.deepcopy(est_k), day3)
    check("K6 a chest that fills before any betrothal is settled on the daughter (a real recipient, her purse)",
          cgold(s_dau2) - dau0 >= 300, f"{dau0} -> {cgold(s_dau2)}")
    # an empty store: the want goes unmet, a grievance follows, no coin leaves for goods
    st_e, est_e = copy.deepcopy(st_k), copy.deepcopy(est_k)
    est_e["counties"][o_cid]["stock"].update({"cloth_bolt": 0.0, "ale_cask": 0.0, "wine_cask": 0.0, "arms_crate": 0.0})
    str0 = int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": s_serv})[0])
    day4 = next_month(day3)
    title_e0 = tgold(o_tid)
    o4 = strike(st_e, est_e, day4)
    str1 = int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": s_serv})[0])
    check("K7 an empty store means the want is unmet for want of goods: the servant goes without cloth and "
          "drink, his stress rises, and the market took no coin for goods",
          "cloth" in (st_e["soul_unmet"].get(s_serv) or []) and "drink" in (st_e["soul_unmet"].get(s_serv) or [])
          and str1 == str0 + ssk.GRIEVANCE_STRESS and not any(k_[0] == o_cid for k_ in o4["takes"]) and tgold(o_tid) == title_e0
          and o4["stats"]["unmet"] >= 2, f"{st_e['soul_unmet'].get(s_serv)} stress {str0}->{str1} "
          f"goods {o4['stats']['goods_d']} title {title_e0}->{tgold(o_tid)} unmet {o4['stats']['unmet']}")
    op_s = one("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
               {"a": s_serv, "b": holder_k})
    check("K7 ... and (keyed) his opinion of the lord of the county is no higher for it",
          all(not (a == s_serv and b == holder_k and dl > 0) for a, b, dl in o4["opinion"]))
    # a want unmet for want of COIN is thrift, not a grievance
    set_cgold(s_serv, 1)
    st_t, est_t = copy.deepcopy(st_k), copy.deepcopy(est_k)
    o_t = ssk.settle(conn, st_t, est_t, next_month(day4), "thrift", day4.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    check("K7 a want unmet for want of COIN is his own thrift: a servant with 1d in his purse is not aggrieved",
          s_serv not in o_t["stress"] or o_t["stress"][s_serv] <= 0, str(o_t["stress"].get(s_serv)))
    set_cgold(s_serv, 200)
    conc = ssk.concerns_of(st_e, s_serv)
    check("K8 the dossier's concerns: the servant's goal with its share put by, and what he could not get, in "
          "fixed words", conc is not None and "goal" in conc and conc["goal"]["line"].startswith("Saving for ")
          and "unmet" in conc and any("no cloth to be had" in u for u in conc["unmet"]), str(conc))
    conc_h = ssk.concerns_of(st_k, s_miser)
    check("K8 ... a miser's reads 'Laying by a hoard'; a soul with nothing to say has none",
          conc_h and conc_h["goal"]["kind"] == "hoard" and ssk.concerns_of(st_k, "nobody") is None, str(conc_h))
    lost_k = ssk.hoard_lost(st_k, s_miser, 900)
    check("K8 a dead miser's hoard may be lost (keyed; an exit), nobody else's ever", lost_k >= 0
          and ssk.hoard_lost(st_k, s_serv, 900) == 0 and ssk.hoard_lost(st_k, s_miser, 0) == 0
          and sum(1 for i in range(200) if ssk.hoard_lost({"soul_goals": {f"m{i}": ["hoard", 0, 500, "", "", 0, 0]}},
                                                          f"m{i}", 900) > 0) > 20)
    # replay and determinism
    st_r, est_r = copy.deepcopy(st_k), copy.deepcopy(est_k)
    o_again = ssk.settle(conn, st_r, est_r, day2, f"{day2.year:04d}-{day2.month:02d}", day2.toordinal(), {}, cty_title,
                         cty_lord, set(hold_k))
    check("K9 a month already struck plans nothing (a replay is a no-op)", o_again["goals"] is None
          and not o_again["debit"] and not o_again["title"])
    day5 = next_month(day4)
    stm_a, est_a = copy.deepcopy(st_k), copy.deepcopy(est_k)
    stm_b, est_b = copy.deepcopy(st_k), copy.deepcopy(est_k)
    pa = ssk.settle(conn, stm_a, est_a, day5, "p", day5.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    pb_ = ssk.settle(conn, stm_b, est_b, day5, "p", day5.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    check("K9 the same graph, state and month plan the same month twice (no random)",
          pa["debit"] == pb_["debit"] and pa["credit"] == pb_["credit"] and pa["title"] == pb_["title"]
          and pa["goals"] == pb_["goals"] and pa["unmet"] == pb_["unmet"])
    check("K9 planning changes nothing: state and econ are as they were until the plan is committed",
          stm_a == st_k and est_a == est_k)
    # dice and gifts (the two gamblers share a roof of their own, so the keyed pairing of a crowded roof cannot
    # leave either of them out: K10 and K13 b7 read the same pair)
    conn.execute("MATCH (c:Character) WHERE c.id IN $i SET c.home_id = 'k10_dice_roof'", {"i": [s_gam1, s_gam2]})
    dice_key = "d1"
    for i_d in range(1, 31):                         # (a stake is a keyed round of a fraction of a penny: find a month both play)
        dice_key = f"d{i_d}"
        mid = ssk.settle(conn, copy.deepcopy(st_k), copy.deepcopy(est_k), day5, dice_key, day5.toordinal(), {},
                         cty_title, cty_lord, set(hold_k))
        if s_gam1 in mid["credit"] or s_gam2 in mid["credit"]:
            break
    check("K10 two gamblers under one roof play: coin moves from one to the other, the world is unchanged",
          mid["stats"]["dice_d"] > 0 and (s_gam1 in mid["credit"] or s_gam2 in mid["credit"]),
          str({k: v for k, v in mid["stats"].items() if k in ("dice_d", "gifts_d")}))
    gifts, ok_op = 0, False
    for i in range(1, 9):                                    # a gift to a lover is keyed: some month it falls
        mo = ssk.settle(conn, copy.deepcopy(st_k), copy.deepcopy(est_k), day5, f"g{i}", day5.toordinal(), {},
                        cty_title, cty_lord, set(hold_k))
        if mo["credit"].get(s_lover):
            gifts += 1
            ok_op = ok_op or (s_lover, s_noble, ssk.GIFT_OPINION) in mo["opinion"]
    check("K10 a soul gives to his lover: purse to purse, and the lover thinks the better of him",
          gifts > 0 and ok_op, f"{gifts} gift months of 8")
    # b7 a gambler stakes only coin that is his to lose: what he has put by for a goal is not in play
    ym5 = ym_k(day5)
    st_dc = copy.deepcopy(st_k)
    for g_ in (s_gam1, s_gam2):
        st_dc["soul_goals"][g_] = ["house", 99999, cgold(g_), "", "", ym5 - 10, ym5 - 10, ym5, 0]
    od = ssk.settle(conn, st_dc, copy.deepcopy(est_k), day5, dice_key, day5.toordinal(), {}, cty_title, cty_lord,
                    set(hold_k))
    check("K13 b7 two gamblers whose whole purse is earmarked for a goal do not play (the old test counted the "
          "earmark as theirs to lose and left the goal larger than the purse); the same pair played in K10",
          s_gam1 not in od["credit"] and s_gam2 not in od["credit"]
          and (s_gam1 in mid["credit"] or s_gam2 in mid["credit"]),
          str((od["stats"]["dice_d"], od["credit"].get(s_gam1), od["credit"].get(s_gam2))))
    conn.execute("MATCH (c:Character) WHERE c.id IN $i SET c.home_id = $h", {"i": [s_gam1, s_gam2], "h": o_sid})
    # f8 a goal can fail: stalled 12+ months, a full purse that waited 6 months for goods the market lacks, or made
    # obsolete by a change of station; each leaves a fixed first-person memory and a new goal
    set_cgold(s_knight, 3000)                       # (a full purse, so the armour goal is ready to be bought)
    st_f = copy.deepcopy(st_k)
    st_f["soul_goals"][s_guard] = ["house", 480, 20, "", "", ym5 - 30, ym5 - 30, ym5 - 13, 0]
    of = ssk.settle(conn, st_f, copy.deepcopy(est_k), day5, "stall", day5.toordinal(), {}, cty_title, cty_lord,
                    set(hold_k))
    mem_f = [t for c_, t, _a in of["memories"] if c_ == s_guard]
    check("K13 f8 a goal with no progress for 12 months is given up with a memory, and he takes another (not the "
          "same kind again)", any("given up putting by" in t for t in mem_f) and of["goals"][s_guard][0] != "house",
          str((mem_f, of["goals"].get(s_guard))))
    st_f2 = copy.deepcopy(st_k)
    st_f2["soul_goals"][s_guard] = ["house", 480, 20, "", "", ym5 - 30, ym5 - 30, ym5 - 5, 0]
    of2 = ssk.settle(conn, st_f2, copy.deepcopy(est_k), day5, "stall2", day5.toordinal(), {}, cty_title, cty_lord,
                     set(hold_k))
    check("K13 f8 ... but one that moved within the year stands", of2["goals"][s_guard][0] == "house"
          and not [t for c_, t, _a in of2["memories"] if c_ == s_guard and "given up" in t])
    est_nb = copy.deepcopy(est_k)
    est_nb["counties"][o_cid]["stock"]["arms_crate"] = 0.0
    st_f3 = copy.deepcopy(st_k)
    st_f3["soul_goals"][s_knight] = ["armour", 192, 5000, "", "", ym5 - 10, ym5 - 10, ym5 - 1, ym5 - 6]
    of3 = ssk.settle(conn, st_f3, copy.deepcopy(est_nb), day5, "block", day5.toordinal(), {}, cty_title, cty_lord,
                     set(hold_k))
    check("K13 f8 a knight whose purse has waited six months for armour the market never had gives the thought up "
          "with a memory and takes another goal", any("waited month on month" in t for c_, t, _a in of3["memories"]
                                                      if c_ == s_knight) and of3["goals"][s_knight][0] != "armour",
          str(of3["goals"].get(s_knight)))
    st_f4 = copy.deepcopy(st_k)
    st_f4["soul_goals"][s_knight] = ["armour", 192, 5000, "", "", ym5 - 10, ym5 - 10, ym5 - 1, ym5 - 2]
    of4 = ssk.settle(conn, st_f4, copy.deepcopy(est_nb), day5, "block2", day5.toordinal(), {}, cty_title, cty_lord,
                     set(hold_k))
    check("K13 f8 ... but he is still waiting at two months", of4["goals"][s_knight][0] == "armour"
          and of4["goals"][s_knight][8] == ym5 - 2)
    st_f5 = copy.deepcopy(st_k)
    st_f5["soul_goals"][s_horse] = ["horse", 240, 100, "", "", ym5 - 10, ym5 - 10, ym5 - 1, 0]
    of5 = ssk.settle(conn, st_f5, copy.deepcopy(est_k), day5, "heir", day5.toordinal(), {}, cty_title, cty_lord,
                     set(hold_k) | {s_horse})
    check("K13 f8 a younger son's horse goal is given up when he comes into land (he holds a title now), with a "
          "memory", s_horse not in of5["goals"] and any("seek service" in t for c_, t, _a in of5["memories"]
                                                         if c_ == s_horse), str(of5["goals"].get(s_horse)))
    # steady state: a noble on his portion, a servant on his wage, a knight on his pay, a trader on his margins
    sim = {}
    for nm_, roles_, noble_, inc_, start_ in (
            ("noble", ("Resident",), True, 24, 100), ("servant", ("Resident", "Household", "Hall Servant"), False, 8, 30),
            ("knight", ("Resident", "Knight"), True, 30, 100), ("merchant", ("Resident", "Merchant"), False, 600, 9000)):
        sim[nm_] = (mk_k(roles_, start_, 30, "Male", noble=noble_), inc_)
    # ... and a small county of them, five game years, to see which goals fall due and how often
    pop_traits = [("Generous",), ("Zealous",), ("Brave", "Impatient"), ("Gregarious",), ("Generous", "Just")]
    pop = []
    for i_, (roles_, noble_, inc_) in enumerate(
            [(("Resident", "Household", "Hall Servant"), False, 8)] * 4 + [(("Resident", "Household", "Cook"), False, 15)] * 3
            + [(("Resident", "Household", "Guard"), False, 11)] * 2 + [(("Resident", "Knight"), True, 30)] * 3
            + [(("Resident",), True, 24)] * 3 + [(("Resident", "Merchant"), False, 600)] * 2):
        pop.append((mk_k(roles_, 20, 20 + (i_ * 3) % 20, "Male" if i_ % 3 else "Female", noble=noble_,
                         traits=pop_traits[i_ % len(pop_traits)]), inc_))
    st_s, est_s = copy.deepcopy(st_k), copy.deepcopy(est_k)
    refill = {"cloth_bolt": 400.0, "ale_cask": 600.0, "arms_crate": 60.0}
    est_s["counties"][o_cid]["stock"].update(refill)
    day_s = day5
    hist = {n: [] for n in sim}
    kinds_done, exit_d, w_pre = {}, 0, world_k(est_s)
    for m in range(60):
        for n_, (c_, inc_) in list(sim.items()) + [(f"p{i}", x) for i, x in enumerate(pop)]:
            set_cgold(c_, cgold(c_) + inc_)
        o_s = strike(st_s, est_s, day_s)
        for kd_, nn_ in o_s["stats"]["goals_done"].items():
            kinds_done[kd_] = kinds_done.get(kd_, 0) + nn_
        exit_d += o_s["stats"]["pilgrim_d"]
        for n_, (c_, inc_) in sim.items():
            hist[n_].append(cgold(c_) - (int((st_s["soul_goals"].get(c_) or [0, 0, 0])[2]) if n_ != "merchant" else 0))
        est_s["counties"][o_cid]["stock"].update(refill)    # the county's production refills the shelves
        day_s = next_month(day_s)
    last = {n: hist[n][35] for n in hist}
    check("K11 three game years on, a noble on his portion, a servant on his wage and a knight on his pay neither "
          "pool nor drain (each ends, besides what he has set aside for his goal, over a month's income and under a year's)",
          12 * 24 > last["noble"] > 24 and 12 * 8 > last["servant"] > 8 and 12 * 30 > last["knight"] > 20, str(last))
    check("K11 ... and a trader's 600d a month does not pool without end: in the third year his purse grows by "
          "under a third of a year's margins", hist["merchant"][35] - hist["merchant"][23] < 12 * 600 // 3 and hist["merchant"][59] < 2400 + 24 * 600,
          str(hist["merchant"][::6]))
    pop_end = {f"p{i}": cgold(c_) for i, (c_, x) in enumerate(pop)}
    free_end = {f"p{i}": cgold(c_) - int((st_s["soul_goals"].get(c_) or [0, 0, 0])[2]) for i, (c_, x) in enumerate(pop)}
    check("K11 five years on, the goals have fallen due, kind by kind (a horse, a house, a pilgrimage ...), and no "
          "soul of the little county is drained or holds, besides what he has set aside for his goal, more than "
          "fourteen months of his income (traders excepted)",
          len(kinds_done) >= 3 and all(cgold(c_) >= 0 and (x >= 600 or free_end[f"p{i}"] < 14 * x)
                                       for i, (c_, x) in enumerate(pop)), f"{kinds_done} free {free_end}")
    print(f"INFO goals completed in five years across the world's spenders: {kinds_done}; pilgrims' coin out {exit_d}d; "
          f"world coin {w_pre} -> {world_k(est_s)}")
    print(f"INFO souls' wants: {stt['souls']} souls in {ms_k:.1f} ms (plan {o1['ms']:.1f} ms, "
          f"{o1['reads']} set reads); spent {stt['wants_d']}d, saved {stt['saved_d']}d; steady purses {last}")
    # the ledger carries the month for the household view
    lvk = fe.ledger_view(conn, pid)
    check("K12 the ledger view carries the souls' last month", "soul_spend" in lvk)
    kin_v = ((lvk.get("portions") or {}).get("kin")) or []
    check("K12 f8/b8 each kinsman on the portions roll carries his concerns, the gift sent since the last account and "
          "the mood it will make", all(k_ in e_ for e_ in kin_v for k_ in ("concerns", "gift_d", "mood_next")),
          str(kin_v[:1]))
    # f2 a pilgrimage vowed for PENANCE absolves the sin it answers (every grave deed up to the one he vowed on),
    # in one batched write; a later sin stays unabsolved
    from db import deeds as deeds_k
    set_cgold(s_pilg, 500)
    m_sin = day_s.toordinal() * 1440 + 100
    d_sin1 = deeds_k.record(conn, "murder", s_pilg, minute=m_sin, crime_key="murder", deed_id="deed_k13_sin1")
    d_sin2 = deeds_k.record(conn, "murder", s_pilg, minute=m_sin + 5000, crime_key="murder", deed_id="deed_k13_sin2")
    ym_s = ym_k(day_s)
    st_pp = {"soul_goals": {s_pilg: ["pilgrimage", 120, 120, f"pp:{m_sin}", "", ym_s - 10, ym_s - 10, ym_s, 0]}}
    est_pp = copy.deepcopy(est_k)
    o_pp = ssk.settle(conn, st_pp, est_pp, day_s, "pp", day_s.toordinal(), {}, cty_title, cty_lord, set(hold_k))
    ssk.commit_plan(st_pp, est_pp, o_pp)
    ssk.apply_after_commit(conn, o_pp, day_s)
    ab = {r[0]: (bool(r[1]), r[2]) for r in rows("MATCH (x:Deed) WHERE x.id IN $i RETURN x.id, x.absolved, x.absolved_by",
                                                 {"i": [d_sin1, d_sin2]})}
    check("K13 f2 the penance pilgrim's grave deed is absolved (by 'pilgrimage') and a sin committed after the one "
          "he vowed on is not", o_pp["stats"]["goals_done"].get("pilgrimage") == 1 and bool(o_pp["absolve"])
          and ab.get(d_sin1) == (True, "pilgrimage") and ab.get(d_sin2, (None,))[0] is False, str((ab, o_pp["absolve"])))

    # ---------------------------------------------------------------- K14-K18 misers spend (v2.19 P3)
    from db import temperament as tmp_k
    check("K14 a miser's share of his station's wants falls with his greed: MISER_WANT_AT at the threshold, "
          "MISER_WANT_FLOOR at greed 100, all of it under the threshold",
          abs(ssk._miser_share({"greed": ssk.MISER_GREED}) - ssk.MISER_WANT_AT) < 1e-9
          and abs(ssk._miser_share({"greed": 100}) - ssk.MISER_WANT_FLOOR) < 1e-9
          and ssk._miser_share({"greed": 10}) == 1.0)
    check("K14 vanity comes from the existing axes: ambition, company and swagger raise it, zeal lowers it, a "
          "trait only nudges; a soul with no sheet has none",
          tmp_k.vanity_of({"ambition": 80, "sociability": 40, "boldness": 10}) > 40
          > tmp_k.vanity_of({"ambition": -40, "zeal": 60}) and tmp_k.vanity_of({}) == 0
          and tmp_k.vanity_of({"ambition": 10}, ("Arrogant",)) > tmp_k.vanity_of({"ambition": 10})
          > tmp_k.vanity_of({"ambition": 10}, ("Humble",)))

    def persona(traits, gold):
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $vt, c.hidden_traits = ['Embezzler'], "
                     "c.gold = $g, c.is_noble = true", {"c": s_miser, "vt": list(traits), "g": int(gold)})

    def plan_bal(o_):
        """debits less every credit the plan makes: a plan moves coin and creates none"""
        return (sum(o_["debit"].values()) - sum(o_["credit"].values()) - sum(o_["title"].values())
                - sum(o_["folk"].values()) - sum(o_["church"].values()))

    def settle_p(st_, est_, mk_):
        return ssk.settle(conn, st_, est_, day_s, mk_, day_s.toordinal(), {}, cty_title, cty_lord, set(hold_k))

    kc["stock"].update({"wine_cask": 20.0, "furs_bale": 20.0, "spice_box": 20.0, "cloth_bolt": 60.0, "ale_cask": 80.0})
    persona(("Greedy", "Ambitious", "Gregarious"), 9000)
    st_p, est_p = copy.deepcopy(st_k), copy.deepcopy(est_k)
    est_p["counties"][o_cid]["stock"].update(kc["stock"])
    outlet_p0 = ssk.OUTLET_P
    ssk.OUTLET_P = 0.0                # (display alone: no lump sums in these two months)
    o_d = settle_p(st_p, est_p, "p3disp")
    lux_taken = {g: u for (c_, g), u in o_d["takes"].items() if c_ == o_cid and g in ssk.DISPLAY_GOODS}
    check("K15 a vain soul with coin to spare buys display at market - wine, furs, spices, cloth - the units "
          "LEAVE the store and the coin goes to the folk and the lord's dues; the plan creates no coin",
          o_d["stats"]["display_d"] > 0 and len(lux_taken) >= 2 and plan_bal(o_d) == 0
          and 0 < o_d["debit"].get(s_miser, 0) < 1800, f"{o_d['stats']['display_d']} {lux_taken} bal {plan_bal(o_d)}")
    persona(("Greedy", "Humble", "Content", "Shy", "Zealous"), 9000)
    o_hum = settle_p(copy.deepcopy(st_k), copy.deepcopy(est_p), "p3hum")
    ssk.OUTLET_P = outlet_p0
    check("K15 ... and a humble, devout one buys far less (his vanity is low): the vain man's month cost him over "
          "a hundred pence more",
          o_d["debit"].get(s_miser, 0) - o_hum["debit"].get(s_miser, 0) >= 100,
          f"{o_hum['debit'].get(s_miser, 0)} vs {o_d['debit'].get(s_miser, 0)}")

    def mine(o_, kind):
        """did THIS miser (the world has others, who lay out lump sums too) lay out a `kind`?"""
        if kind == "piety":
            return any(m_[0] == s_miser and m_[1] in ssk.PIETY_MEMORY.values() for m_ in o_["memories"])
        if kind == "hunt":
            return any(m_[0] == s_miser and m_[1] == ssk.HUNT_MEMORY for m_ in o_["memories"])
        return any(x.get("host", x.get("cid")) == s_miser for x in o_["outlets"]
                   if x.get("kind") in ("manor", "soul_feast"))

    def find_outlet(traits, kind, tries=40):
        """The first month (keyed) a miser of `traits` lays out a `kind` lump sum, with OUTLET_P forced to 1 so
        the keyed roll that follows it is the inclination alone. Returns (plan, state, econ, his debit less
        what the same month costs him with no outlet at all)."""
        persona(traits, 9000)
        for i_ in range(tries):
            st_o, est_o = copy.deepcopy(st_k), copy.deepcopy(est_p)
            o_ = settle_p(st_o, est_o, f"p3{kind}{i_}")
            if mine(o_, kind):
                ssk.OUTLET_P = 0.0
                base_ = settle_p(copy.deepcopy(st_k), copy.deepcopy(est_p), f"p3{kind}{i_}")
                ssk.OUTLET_P = 1.0
                return o_, st_o, est_o, o_["debit"].get(s_miser, 0) - base_["debit"].get(s_miser, 0)
        return None, None, None, 0

    ssk.OUTLET_P = 1.0
    try:
        o_z, st_z, est_z, cost_z = find_outlet(("Greedy", "Zealous", "Humble"), "piety")
        check("K16 a zealous miser endows the church out of his hoard: a chantry, window or tomb (a fixed "
              "first-person memory kept), his purse the lighter by a quarter of the hoard, paid to the parish; the "
              "plan makes no coin",
              o_z is not None and cost_z >= ssk.PIETY_MIN_D and abs(cost_z - int((9000 - 5) * ssk.PIETY_SHARE)) < 300
              and plan_bal(o_z) == 0 and o_z["stats"]["outlets"].get("piety", 0) >= 1,
              str((cost_z, o_z and o_z["stats"]["outlets"])))
        o_h, st_h, est_h, cost_h = find_outlet(("Greedy", "Brave", "Wrathful", "Arrogant", "Shy"), "hunt")
        check("K16 a bold miser buys a season's hunting: HUNT_D out of his purse, a third to the lord's title as a "
              "fee, the rest the keepers' and huntsmen's wage to the county's folk; no coin made",
              o_h is not None and cost_h == ssk.HUNT_D and plan_bal(o_h) == 0
              and o_h["title"].get(o_tid, 0) >= int(ssk.HUNT_D * ssk.HUNT_FEE_SHARE),
              str((cost_h, o_h and o_h["title"].get(o_tid))))
        # a feast is queued (the graph writes wait for the commit) and then HELD; a manor is queued and ASKED
        o_f, st_f, est_f, cost_f = find_outlet(("Greedy", "Gregarious", "Humble"), "feast")
        fq = [x for x in (o_f or {}).get("outlets", []) if x.get("kind") == "soul_feast" and x.get("host") == s_miser]
        check("K17 a sociable miser queues a feast for after the commit (a descriptor, nothing written in the plan): "
              "the highest tier his hoard's bite and his inclination allow",
              o_f is not None and len(fq) == 1 and fq[0]["tier"] in feasts_k.TIERS and cost_f == 0, str((fq, cost_f)))
        if o_f is not None:
            o_f["outlets"] = fq               # (the world's other misers queued theirs too; only this one is held)
            ssk.commit_plan(st_f, est_f, o_f)
            gold_f = cgold(s_miser)
            done_f = ssk.apply_outlets(conn, o_f, day_s, est_f, st_f)
            check("K17 ... and after the commit the feast is HELD in the pass's own econ and finance state: his purse "
                  "paid it, the feast is on his book",
                  ("feast", s_miser) in done_f and cgold(s_miser) < gold_f
                  and bool(feasts_k.sinks_state(st_f)["hist"].get(s_miser)), str((done_f, gold_f, cgold(s_miser))))
        holder_traits = one("MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": holder_k})
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Greedy', 'Greedy']", {"c": holder_k})
        o_m, st_m, est_m, cost_m = find_outlet(("Greedy", "Ambitious", "Arrogant", "Shy"), "manor")
        mq = [x for x in (o_m or {}).get("outlets", []) if x.get("kind") == "manor" and x.get("cid") == s_miser]
        check("K18 a vain, ambitious miser with a hoard past the price asks his lord for a manor (queued, after the "
              "commit)", o_m is not None and len(mq) == 1 and mq[0]["lord"] == holder_k and mq[0]["cid"] == s_miser,
              str(mq))
        if o_m is not None:
            o_m["outlets"] = mq
            ssk.commit_plan(st_m, est_m, o_m)
            persona(("Greedy", "Ambitious", "Arrogant", "Shy"), 9000)
            got_m = []
            for k_ in range(60):
                got_m = ssk.apply_outlets(conn, o_m, day_s + datetime.timedelta(days=30 * k_), est_m, st_m)
                if got_m:
                    break
            mem_m = one("MATCH (:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode) "
                        "WHERE m.subjective_summary CONTAINS 'bought a manor' RETURN count(m)", {"k": s_miser})
            check("K18 ... a greedy lord sells (his keyed roll): the miser paid the price, owns a manor on the pass's "
                  "own finance state (read back from the grant), and remembers it",
                  ("manor", s_miser) in got_m and cgold(s_miser) == 9000 - petitions_k.MANOR_PRICE_D
                  and s_miser in (st_m.get("manors") or {}) and mem_m is not None and int(mem_m[0]) == 1,
                  str((got_m, cgold(s_miser), (st_m.get("manors") or {}).get(s_miser), mem_m)))
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v",
                     {"c": holder_k, "v": list(holder_traits[0] or [])})
    finally:
        ssk.OUTLET_P = outlet_p0
    persona(("Greedy",), 900)


def run_l(conn):
    """L. The commons pay the render; the household is paid out of the chest; the seat follows what a
    lord holds (review-fix B1, H2, M3)."""
    import copy
    from db import econ, econ_step, purse
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import finance_policy as fp
    from db import finance_sweep as fsw
    from db import npc_debt as nd
    from db import soul_spend as ss
    print("\nL. the commons pay the render, the household is paid out of the chest, the seat follows "
          "the land")
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def tills():
        n = 0
        for (b,) in rows("MATCH (l:LocationNode) WHERE l.blob CONTAINS '\"till\"' RETURN l.blob"):
            try:
                n += int(((json.loads(b) or {}).get("shop") or {}).get("till") or 0)
            except Exception:
                pass
        return n

    def boxes():
        """Coin in the souls' strongboxes (cases C2b-2): the savings are still coin, kept in a box."""
        from db import strongbox
        return sum(purse.balance(conn, (purse.BOX, c_)) for c_ in strongbox.box_owners(conn))

    def world(est):
        """Every coin there is: souls + boxes + titles + tills + the folk and church purses."""
        return (int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
                + int(one("MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0]) + tills() + boxes()
                + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                      for c in est["counties"].values()))

    def next_month(dd):
        return datetime.date(dd.year + (1 if dd.month == 12 else 0), 1 if dd.month == 12 else dd.month + 1, 1)

    # L1 the folk's purse, pure: what they hold less what the month already asked, and no more
    est0 = {"counties": {"cA": {"folk_d": 500}}}
    taken = {}
    a1, a2, a3 = (fe._folk_take(est0, taken, "cA", 300), fe._folk_take(est0, taken, "cA", 300),
                  fe._folk_take(est0, taken, "cA", 300))
    check("L1 the reeves gather what the folk hold and no more: 300, then the 200 left, then nothing; a "
          "county with no purse pays nothing",
          (a1, a2, a3) == (300, 200, 0) and taken == {"cA": 500}
          and fe._folk_take(est0, taken, "nowhere", 50) == 0 and est0["counties"]["cA"]["folk_d"] == 500,
          str((a1, a2, a3, taken)))
    check("L1 poverty is the folk's own ladder: gathering under a quarter of the render due is the "
          "ladder's top rung", econ_step.poverty_unrest({"bill_d": 1000, "short_d": 800}) == 3
          and econ_step.poverty_unrest({"bill_d": 1000, "short_d": 0}) == 0)

    # one real month, captured: the engine's per-county render record and every purse transfer that
    # has the world on one side (a source or an exit)
    cap = {"render_of": None, "src": 0, "exit": 0, "exits": {}}
    orig_mm, orig_tr = fsw.month_modules, purse.transfer

    def mm(conn_, fe_, state_, title_list, render_of, *a, **k):
        cap["render_of"] = render_of
        return orig_mm(conn_, fe_, state_, title_list, render_of, *a, **k)

    def tr(conn_, src, dst, pence, why, **k):
        moved = orig_tr(conn_, src, dst, pence, why, **k)
        if moved and src is None and dst is not None:
            cap["src"] += int(moved)
        if moved and dst is None and src is not None:
            cap["exit"] += int(moved)
            cap["exits"][str(why)] = cap["exits"].get(str(why), 0) + int(moved)
        return moved

    def strike(day, est, st):
        cap.update({"render_of": None, "src": 0, "exit": 0, "exits": {}})
        fsw.month_modules, purse.transfer = mm, tr
        try:
            fe._run_month(conn, day, day.toordinal(), [], st, econ=est)
        finally:
            fsw.month_modules, purse.transfer = orig_mm, orig_tr
        return cap["render_of"] or {}

    titles, lieges, demesne = fe._bulk_world(conn)
    pid = one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    by_h = {}
    for t_ in titles.values():
        if t_["holder"]:
            by_h.setdefault(t_["holder"], []).append(t_)
    single = [(h, v[0]) for h, v in sorted(by_h.items())
              if h != pid and len(v) == 1 and v[0]["tier"] == "Count" and v[0]["id"] in demesne]
    check("L setup: an NPC lord of one county", bool(single))
    if not single:
        return
    lord, lt = single[len(single) // 2]
    lc = demesne[lt["id"]]["county"]
    w_ord, w_date = econ.world_date(conn)
    day = datetime.date(w_date.year + 2, 1, 1)
    ss.OFF = True        # the souls' own spending is K's; a pilgrim's exit would only blur the sum here

    # L2 a county whose folk hold less than the render due: the title gets what was gathered
    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    st = fe._load_state(conn)
    est["counties"][lc]["folk_d"] = 50
    unrest0 = int((st.get("unrest") or {}).get(lt["id"], 0))
    rate = (st.get("tax") or {}).get(lt["id"], "customary")
    if rate == "harsh":
        # a harsh lord's drift (+3) is outweighed by the staples/comforts easing on a fed county, so the
        # rung cannot be read through it; the check is about the ladder on the customary rate
        st.setdefault("tax", {})[lt["id"]] = rate = "customary"
    ro = strike(day, est, st)
    r = ro.get(lt["id"]) or {}
    check("L2 the folk held 50d of a larger render: the reeves gathered the 50 (and the mine's share, "
          "struck from the seam), the rest fell short and was NOT collected",
          r and r["due_d"] > 50 and r["paid_d"] == 50 and r["short_d"] == r["due_d"] - 50
          and r["coin"] == r["mine_d"] + 50, str({k: r.get(k) for k in ("due_d", "paid_d", "short_d", "mine_d", "coin")}))
    check("L2 ...the debit landed in the folk's purse with the month's credits, stamped for the month "
          "(a second application debits nothing)",
          est["counties"][lc].get("render_mk") == f"{day.year:04d}-{day.month:02d}"
          and int(est["counties"][lc].get("render_paid_d") or 0) == 50)
    pov = econ_step.poverty_unrest({"bill_d": r.get("due_d", 0), "short_d": r.get("short_d", 0)})
    check("L2 ...and what the folk could not pay is poverty: the county's unrest rose by the ladder's "
          "rung on top of the rate's drift",
          pov > 0 and int((st.get("unrest") or {}).get(lt["id"], 0))
          >= max(0, min(100, unrest0 + fm.UNREST_DRIFT.get(rate, -1) + pov)),
          f"{unrest0} -> {(st.get('unrest') or {}).get(lt['id'])} rung {pov}")
    rich = [tid_ for tid_, r_ in sorted(ro.items()) if r_.get("due_d") and not r_.get("short_d")]
    check("L2 a county whose folk could pay paid in full: gathered == due (+ the mine's share)",
          # (a county whose render RIDES to the keep, db/render_ride.py, gathers that much less
          #  what the outlaws took on the road and what its reeves kept back: both named purses)
          bool(rich) and all(ro[x]["coin"] == ro[x]["due_d"] + ro[x]["mine_d"]
                             - int((ro[x].get("ride") or {}).get("robbed_d", 0))
                             - int((ro[x].get("ride") or {}).get("skim_d", 0)) for x in rich), str(len(rich)))
    mined = [x for x, r_ in ro.items() if r_.get("mine_d")]
    print(f"INFO L2: {len(ro)} counties rendered; {len(mined)} with a mine's share "
          f"({sum(ro[x]['mine_d'] for x in mined)}d); {sum(1 for r_ in ro.values() if r_.get('short_d'))} "
          f"short ({sum(int(r_.get('short_d') or 0) for r_ in ro.values())}d)")

    # L3 a WHOLE month with every officer's wage cranked past every chest: the households are paid what
    # the chests hold, the men are owed the rest, and world coin moves only by the named sources and exits
    day2 = next_month(day)
    est = econ.load(conn)
    st = fe._load_state(conn)
    w0 = world(est)
    saved = dict(fm.WAGE_BY_RANK)
    fm.WAGE_BY_RANK.update({"officer": 10_000_000, "skilled": 10_000_000})
    try:
        ro2 = strike(day2, est, st)
    finally:
        fm.WAGE_BY_RANK.clear()
        fm.WAGE_BY_RANK.update(saved)
    w1 = world(est)
    mine_d = sum(int(r_.get("mine_d") or 0) for r_ in ro2.values())
    resid = (w1 - w0) - mine_d - cap["src"] + cap["exit"]
    check("L3 a whole month (render paid by the commons, wages cranked past every chest, the AI, the "
          "portions, the castles) changes world coin by exactly the mine's output plus the named sources "
          "less the named exits", resid == 0,
          f"world {w0} -> {w1} (d {w1 - w0}); mine {mine_d}; sources {cap['src']}; exits {cap['exit']} "
          f"{cap['exits']}; residual {resid}")
    print(f"INFO L3: world {w0} -> {w1}; mine {mine_d}d, sources {cap['src']}d, exits {cap['exit']}d {cap['exits']}")
    neg = rows("MATCH (t:TitleNode) WHERE t.gold < 0 RETURN t.id, t.gold")
    check("L3 no treasury is below nothing", not neg, str(neg[:4]))
    owed = {}
    for c_, r_ in (st.get("wage_arrears") or {}).items():
        if isinstance(r_, dict) and int(r_.get("owed") or 0) > 0:
            owed[r_.get("by")] = owed.get(r_.get("by"), 0) + int(r_["owed"])
    store = st.get("npc_debt") or {}
    odd = {k: (x.get("holder"), x["d"], nd.arrears_owed(st, x.get("holder")), nd._late_d(x), x.get("status"))
           for k, x in sorted(store.items())
           if int(x["d"]) != nd.arrears_owed(st, x.get("holder")) + nd._late_d(x)}
    check("L3 the NPC lords short of wages owe their named men (arrears), and the ladder reads exactly "
          "that - no faceless debt", len([h for h in owed if h != pid]) >= 3 and bool(store) and not odd,
          f"{len(owed)} lords owe; {len(store)} records; odd {list(odd.items())[:4]}")

    # L4 the tallage: the hearths pay what they hold
    top_p = max((t_ for t_ in titles.values() if t_["holder"] == pid),
                key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]), default=None)
    realm = fp._realm_counties(conn, top_p["id"]) if top_p else {}
    if realm:
        county = sorted(realm)[0]
        ctitle = realm[county]
        st = fe._load_state(conn)
        st.setdefault("unrest", {})[ctitle] = 10
        (st.get("tallaged") or {}).pop(county, None)
        fe._save_state(conn, st)
        est = econ.load(conn)
        est["counties"][county]["folk_d"] = 100
        econ.save(conn, est)
        g0 = int(one("MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": ctitle})[0])
        asked = fp._coin_month(conn, st, county, ctitle, purse._today_ord(conn))
        res = fp.tallage(conn, pid, top_p["id"], county)
        est = econ.load(conn)
        g1 = int(one("MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": ctitle})[0])
        st = fe._load_state(conn)
        check("L4 the tallage comes out of the hearths: the 100d they held, no more, into the county title "
              "(nothing made), the rest reported short",
              res.get("ok") and res["taken_d"] == 100 and g1 - g0 == 100
              and int(est["counties"][county]["folk_d"]) == 0 and res.get("short_d") == max(0, asked - 100),
              f"{res} title {g0}->{g1} folk {est['counties'][county].get('folk_d')}")
        check("L4 ...and the hearths it could not have are poverty on top of the levy's own grumbling",
              int(st["unrest"][ctitle]) == min(100, 10 + fp.TALLAGE_UNREST + econ_step.poverty_unrest(
                  {"bill_d": asked, "short_d": max(0, asked - 100)})), str(st["unrest"].get(ctitle)))
    else:
        check("L4 setup: the player holds a county to levy (skipped)", True)

    # L5 the seat follows the land: a duke's capital county is taken
    titles, lieges, demesne = fe._bulk_world(conn)
    forts = fe._county_forts(conn)
    by_h = {}
    for t_ in titles.values():
        if t_["holder"]:
            by_h.setdefault(t_["holder"], []).append(t_)
    def fort_counts(v):
        return [x for x in v if x["tier"] == "Count" and x["id"] in demesne
                and forts.get(demesne[x["id"]]["county"])]

    duke = None
    for h, v in sorted(by_h.items()):
        if h == pid:
            continue
        top = max(v, key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))
        if top["tier"] != "Count" and fort_counts(v):
            duke = h
            if len(fort_counts(v)) >= 2:
                break
    singles = [h for h, v_ in sorted(by_h.items())
               if len(v_) == 1 and h not in (pid, duke) and fort_counts(v_)]
    check("L5 setup: an NPC duke or king who holds a county with a fort, and two single-county lords",
          duke is not None and len(singles) >= 2)
    if duke is None or len(singles) < 2:
        return
    dh = duke
    if len(fort_counts(by_h[dh])) < 2:
        # a second county comes to him (inheritance, a marriage: the graph does not mind)
        gift = by_h[singles[0]][0]
        conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                     {"a": singles[0], "t": gift["id"]})
        conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                     {"a": dh, "t": gift["id"]})
        titles, lieges, demesne = fe._bulk_world(conn)
    dheld = [t_ for t_ in titles.values() if t_["holder"] == dh]
    dtop = max(dheld, key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))
    lost_fort = fe._npc_seat(conn, dtop, dheld, demesne, forts)
    dcap = next((x for x in fort_counts(dheld) if forts[demesne[x["id"]]["county"]] == lost_fort), None)
    check("L5 setup: his seat is the fort of a county he holds (two held)",
          dcap is not None and len(fort_counts(dheld)) >= 2, f"{lost_fort} {len(fort_counts(dheld))}")
    if dcap is None:
        return
    other = singles[1]
    conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"a": dh, "t": dcap["id"]})
    conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                 {"a": other, "t": dcap["id"]})
    titles, lieges, demesne = fe._bulk_world(conn)
    dheld2 = [t_ for t_ in titles.values() if t_["holder"] == dh]
    dtop2 = max(dheld2, key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))
    still = {demesne[x["id"]]["county"] for x in dheld2 if x["tier"] == "Count" and x["id"] in demesne}
    seat1 = fe._npc_seat(conn, dtop2, dheld2, demesne, forts)
    check("L5 the duke's seat moves to the fort of a county he still holds",
          seat1 and seat1 != lost_fort and seat1 in {forts.get(c) for c in still},
          f"{lost_fort} -> {seat1}")
    from db import castellans as cs
    check("L5 ...and the castle book's door reads the same fresh seat (no connection cache)",
          cs.seat_for(fe, conn, dtop2, dheld2, demesne, forts) == seat1)
    day3 = next_month(day2)
    est = econ.load(conn)
    st = fe._load_state(conn)
    strike(day3, est, st)
    seats = dict(getattr(conn, "__dict__", {}).get("_sov_title_seats") or {})
    check("L5 the month keeps his household and barn at the new seat",
          seats.get(dtop2["id"]) == seat1 and seat1 in (est.get("barns") or {}),
          f"{seats.get(dtop2['id'])} vs {seat1}")
    book = st.get("castle_book") or {}
    holders_of_lost = [tid_ for tid_, s_ in seats.items() if s_ == lost_fort]
    otop = max([t_ for t_ in titles.values() if t_["holder"] == other],
               key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))
    check("L5 the lost fort is in ONE lord's books: the new lord holds it in the castle book, and no other "
          "lord keeps house there",
          (book.get(lost_fort) or {}).get("holder") == other
          and all(tid_ == otop["id"] for tid_ in holders_of_lost) and dtop2["id"] not in holders_of_lost,
          f"book {book.get(lost_fort)} seats at it {holders_of_lost}")

    # L6 (fix2 E2) a duke who holds NO county at all (his lands lost in war, his duchy kept) still keeps house
    # at his capital fort: the candles are bought in the county of that fort, not burnt (the credit to a ''
    # county was dropped while the lights were still debited, and coin vanished every month)
    titles, lieges, demesne = fe._bulk_world(conn)
    for x_ in [t_ for t_ in titles.values() if t_["holder"] == dh and t_["tier"] == "Count"]:
        conn.execute("MATCH (a:Character {id: $a})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                     {"a": dh, "t": x_["id"]})
        conn.execute("MATCH (a:Character {id: $a}), (t:TitleNode {id: $t}) CREATE (a)-[:HOLDS_TITLE]->(t)",
                     {"a": other, "t": x_["id"]})
    titles, lieges, demesne = fe._bulk_world(conn)
    dheld3 = [t_ for t_ in titles.values() if t_["holder"] == dh]
    check("L6 setup: the duke holds a duchy and no Count title",
          bool(dheld3) and all(t_["tier"] != "Count" for t_ in dheld3), str([t_["tier"] for t_ in dheld3]))
    day4 = next_month(day3)
    est = econ.load(conn)
    st = fe._load_state(conn)
    w0 = world(est)
    strike(day4, est, st)
    w1 = world(est)
    mine_d = sum(int(r_.get("mine_d") or 0) for r_ in (cap["render_of"] or {}).values())
    resid = (w1 - w0) - mine_d - cap["src"] + cap["exit"]
    seats = dict(getattr(conn, "__dict__", {}).get("_sov_title_seats") or {})
    dtop3 = max(dheld3, key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))
    check("L6 a month with a countyless duke keeps house at his capital fort and changes world coin by "
          "exactly the mine plus the named sources less the named exits (his candles are not burnt)",
          resid == 0 and bool(seats.get(dtop3["id"])),
          f"world {w0} -> {w1}; mine {mine_d}; sources {cap['src']}; exits {cap['exit']} {cap['exits']}; "
          f"residual {resid}; seat {seats.get(dtop3['id'])}")

    # L7 (v2.19 P3) THE SURVEY, THE FOLK'S RING AND AN NPC LORD'S TALLAGE
    run_l7(conn, cap, strike, world, next_month, day4, one, rows)


def run_l7(conn, cap, strike, world, next_month, day_prev, one, rows):
    import copy
    from db import econ
    from db import finance_engine as fe
    from db import finance_policy as fp
    from db import finance_sweep as fsw
    print("\nL7. the survey, the folk's inflow ring and an NPC lord's tallage (scarcity v2.19 P3)")
    # --- pure: the survey never touches the mine, and a county's base scales on the rest only
    drow = {"Village": 3, "Settlement": 2, "blob": "{}"}
    base = fe._render_base(drow, 1000)
    check("L7 the survey scales the NON-MINE base only: with a mine's 400 in the base, survey 2.0 leaves the 400 "
          "and doubles the rest; survey 1.0 changes nothing",
          fe._render_base_surveyed(drow, 1000, 400, 2.0) == 400 + (base - 400) * 2.0
          and fe._render_base_surveyed(drow, 1000, 400, 1.0) == base
          and fe._render_base_surveyed(drow, 0, 0, 0.5) == fe._render_base(drow, 0) * 0.5)
    t1 = fe._render_month("t", drow, 1066, 6, "customary", 10, base_add=1000, mine_add=400, survey_mult=1.0)[0]
    t2 = fe._render_month("t", drow, 1066, 6, "customary", 10, base_add=1000, mine_add=400, survey_mult=2.0)[0]
    check("L7 ... so a survey of 2.0 raises the month's render by less than double (the mine's part stays)",
          t1 < t2 < 2 * t1, f"{t1} -> {t2}")
    # --- pure: a rich county's multiplier steps up, a poor one's down, each by at most SURVEY_STEP_MAX; a young ring waits
    ec_ = {}
    for i, (fd, ring) in enumerate([(4000, 900), (400, 90), (1800, 400), (1700, 380), (1900, 420)]):
        ec_[f"c{i}"] = {"folk_d": fd, "folk_people": 100, "folk_in_12m": [ring] * 12}
    ec_["young"] = {"folk_d": 9999, "folk_people": 100, "folk_in_12m": [9999] * 3}
    bases = {c: 1000.0 for c in ec_}
    refs = fp.survey_refs(ec_, bases)
    up = fp.survey_step(1.0, "c0", ec_, 1000.0, refs)
    down = fp.survey_step(1.0, "c1", ec_, 1000.0, refs)
    check("L7 a county grown rich owes more and a ruined one gets relief, each by at most SURVEY_STEP_MAX; "
          "the realm's median county is left about as it was",
          up and down and 1.0 < up[0] <= fp.SURVEY_STEP_MAX + 1e-9 and 1.0 / fp.SURVEY_STEP_MAX - 1e-9 <= down[0] < 1.0
          and abs(fp.survey_step(1.0, "c2", ec_, 1000.0, refs)[0] - 1.0) < 0.05, str((up, down)))
    check("L7 a steward with too short a record (under SURVEY_MIN_RING months) does not assess",
          fp.survey_step(1.0, "young", ec_, 1000.0, refs) is None)
    greedy = fp.survey_step(1.0, "c2", ec_, 1000.0, refs, {"greed": 80, "honour": -40})
    just = fp.survey_step(1.0, "c2", ec_, 1000.0, refs, {"greed": -20, "honour": 70})
    check("L7 a greedy lord reads the same county higher than a just one, and surveys a year sooner (the just a year later)",
          greedy[0] > just[0] and fp.survey_months({"greed": 80}) < fp.survey_months({}) < fp.survey_months({"honour": 70, "greed": 0}),
          str((greedy[0], just[0])))
    # --- one real month: the survey runs, the ring rolls, an NPC lord short of coin lays his tallage
    titles, lieges, demesne = fe._bulk_world(conn)
    pid = one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    by_h = {}
    for t_ in titles.values():
        if t_["holder"]:
            by_h.setdefault(t_["holder"], []).append(t_)
    singles = [(h, v[0]) for h, v in sorted(by_h.items())
               if h != pid and len(v) == 1 and v[0]["tier"] == "Count" and v[0]["id"] in demesne]
    check("L7 setup: two NPC lords of one county", len(singles) >= 4)
    if len(singles) < 4:
        return
    (lord_r, t_rich), (lord_p, t_poor) = singles[1], singles[2]
    c_rich, c_poor = demesne[t_rich["id"]]["county"], demesne[t_poor["id"]]["county"]
    day = next_month(day_prev)
    est = econ.load(conn)
    st = fe._load_state(conn)
    for cid_, c in est["counties"].items():
        ppl = max(1, int(econ.folk_people(est, cid_)))
        c["folk_people"] = ppl
        c["folk_d"] = ppl * 8
        c["folk_in_12m"] = [ppl * 4] * 12
        c.pop("folk_in_mk", None)
    est["counties"][c_rich]["folk_d"] = int(est["counties"][c_rich]["folk_people"]) * 60
    est["counties"][c_rich]["folk_in_12m"] = [int(est["counties"][c_rich]["folk_people"]) * 30] * 12
    est["counties"][c_poor]["folk_d"] = int(est["counties"][c_poor]["folk_people"]) * 1
    est["counties"][c_poor]["folk_in_12m"] = [int(est["counties"][c_poor]["folk_people"]) * 1] * 12
    st["survey_order"] = {c_rich: True, c_poor: True}
    for t_ in (t_rich, t_poor):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": t_["id"]})
    (st.setdefault("tallaged", {})).pop(c_rich, None)
    st.setdefault("unrest", {})[t_rich["id"]] = 0
    mk = f"{day.year:04d}-{day.month:02d}"
    w0 = world(est)
    folk_r0 = int(est["counties"][c_rich]["folk_d"])
    # (the multiplier each county stood at before: a scheduled survey in an earlier month of this run may have
    # moved it already, and the step is measured against what it was)
    sm0_r = float(json.loads(one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": c_rich})[0] or "{}")
                  .get("survey_mult") or 1.0)
    sm0_p = float(json.loads(one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": c_poor})[0] or "{}")
                  .get("survey_mult") or 1.0)
    p0 = fp.npc_tallage_p
    fp.npc_tallage_p = lambda v: 1.0              # (the keyed chance is the temper's; here the lord is certain)
    try:
        ro = strike(day, est, st)
    finally:
        fp.npc_tallage_p = p0
    w1 = world(est)
    r_r, r_p = ro.get(t_rich["id"]) or {}, ro.get(t_poor["id"]) or {}
    blob_r = json.loads(one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": c_rich})[0] or "{}")
    blob_p = json.loads(one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": c_poor})[0] or "{}")
    sm_r, sm_p = float(blob_r.get("survey_mult") or 1.0), float(blob_p.get("survey_mult") or 1.0)
    check("L7 the ordered survey RAISED the rich county's render and RELIEVED the poor one's, each by at most "
          "SURVEY_STEP_MAX, and the new multiplier is in the county blob (saved with the month)",
          sm0_r < sm_r <= sm0_r * fp.SURVEY_STEP_MAX + 1e-3
          and sm0_p / fp.SURVEY_STEP_MAX - 1e-3 <= sm_p < sm0_p
          and blob_r.get("survey_last") == mk and blob_p.get("survey_last") == mk
          and abs(float(r_r.get("survey_mult") or 0) - sm_r) < 1e-6 and r_r.get("survey") and r_p.get("survey"),
          f"rich {sm0_r} -> {sm_r} poor {sm0_p} -> {sm_p}")
    check("L7 ... the orders are carried out and gone; the player's book line is fixed narration",
          not (st.get("survey_order") or {}) and fp.survey_line(r_r["survey"]) in fp.SURVEY_LINE.values())
    check("L7 the folk's inflow ring rolled at the month's end: the month's inflow is the newest of at most 12, "
          "stamped for the month (the running tally starts again; a post-commit credit may already be in it)",
          all(c.get("folk_in_mk") == mk and len(c.get("folk_in_12m") or []) == 12
              for c in est["counties"].values())
          and est["counties"][c_rich]["folk_in_12m"][-1] >= 0,
          str(est["counties"][c_rich].get("folk_in_12m")))
    tal = [e for e in (st.get("npc_ai_log") or []) if e.get("kind") == "tallage" and e.get("ruler") == lord_r]
    paid_r = int(est["counties"][c_rich].get("render_paid_d") or 0)
    check("L7 a lord whose chest is under his reserve laid a tallage on his county's folk, in memory: one entry in "
          "his log, the day noted on the county, the title credited, the folk's purse the lighter by the render AND "
          "the tallage (and `render_paid_d` is the render's alone)",
          len(tal) == 1 and int((st.get("tallaged") or {}).get(c_rich, 0)) == day.toordinal()
          and tal[0]["taken"] > 0 and r_r.get("paid_d") == paid_r,
          str((tal, paid_r, folk_r0, est["counties"][c_rich]["folk_d"])))
    mine_d = sum(int(r_.get("mine_d") or 0) for r_ in ro.values())
    resid = (w1 - w0) - mine_d - cap["src"] + cap["exit"]
    check("L7 the whole month - the survey, the tallage, the court's table paid to the folk, the ring - changes world "
          "coin by exactly the mine plus the named sources less the named exits",
          resid == 0, f"world {w0} -> {w1}; mine {mine_d}; sources {cap['src']}; exits {cap['exit']}; residual {resid}")
    # a second tallage on the same county within the cooldown is refused (the county's day is noted)
    got, short = fp.npc_tallage(est, {}, st, c_rich, t_rich["id"], 100, day.toordinal() + 30)
    check("L7 ... and a county levied within TALLAGE_COOLDOWN_D is not levied again", (got, short) == (0, 0))


if __name__ == "__main__":
    sys.exit(main())
