"""
wite_chest_probe.py - an NPC lord's JUSTICE INCOME fills his CHEST, and a lord with a fat purse
draws it before he borrows or cuts (economy: the ruler AI pools title chests and never reads a purse).

Run through the runner (pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wite_chest_probe

  A. a guilty doom in an NPC lord's county: the lord's share lands in his TOP title's chest (not his
     purse), the king's share in the liege's TOP title's chest (not his purse); the culprit pays
     exactly the sum; coin is conserved
  B. a wite owed as a debt: the monthly instalment fills the lord's chest, not his purse
  C. the privy purse: a lord under reserve with a fat purse draws it (above PRIVY_KEEP_D) into his
     chest BEFORE the court loan: a met need drops the court_loan descriptor and is returned as
     'borrowed' (so that month's retrenchment step is skipped); a part-met need asks the court only
     the rest; an empty purse leaves the descriptor and the chest alone
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import lieges  # noqa: E402
from db import purse  # noqa: E402
from db import ruler_ai as ra  # noqa: E402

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


def gold(conn, cid):
    return je._gold_of(conn, cid) or 0


def chest(conn, tid):
    return int(purse.balance(conn, (purse.TITLE, tid)))


def total_coin(conn):
    t = rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]
    c = rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0][0]
    return int(t) + int(c)


def soul(conn, cid, g):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g, health: 100})",
                 {"id": cid, "g": int(g)})


def pick_lords(conn):
    """[(county, lord, lord_top, liege, liege_top)] for NPC county lords with a living liege who
    holds a different top title; and any NPC lord with a top title for the privy section."""
    out = []
    for (cty,) in rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id"):
        lord, _t, is_player, liege = je._county_lord(conn, cty)
        if not lord or is_player or not liege or liege == lord:
            continue
        lp = rows(conn, "MATCH (c:Character {id: $i}) RETURN 'Player' IN c.roles", {"i": liege})
        if lp and lp[0][0]:
            continue
        lt, gt = lieges.top_title(conn, lord), lieges.top_title(conn, liege)
        if lt and gt and lt != gt:
            out.append((cty, lord, lt, liege, gt))
    return out


def main():
    print("=== wite chest probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    cands = pick_lords(conn)
    check("the world has an NPC county lord with a living NPC liege", bool(cands))
    if not cands:
        return
    cty, lord, lt, liege, gt = cands[0]
    d_ord = 400000

    print("\nA. the wite")
    soul(conn, "probe_wc_thief", 100000)
    cid_ = je.mint_case(conn, "probe_wc_1", "theft", accused_id="probe_wc_thief", victim_id="",
                        accuser_id="", county_id=cty, court="hall", minted_minute=1440 * 400,
                        state="accused", detail={})
    case = je.case_of(conn, cid_)
    from db import punishments as pun
    pun.CORPORAL_DICE = False
    lp0, gp0, lc0, gc0 = gold(conn, lord), gold(conn, liege), chest(conn, lt), chest(conn, gt)
    th0, coin0 = gold(conn, "probe_wc_thief"), total_coin(conn)
    try:
        doom = je._doom_guilty(conn, case, cty, d_ord, [], "moot")
    except Exception as exc:
        doom = {"error": str(exc)}
    paid = th0 - gold(conn, "probe_wc_thief")
    dl, dg = chest(conn, lt) - lc0, chest(conn, gt) - gc0
    check("A1 a doom was spoken and the culprit paid a wite", paid > 0 and "error" not in doom,
          f"{doom} paid {paid}")
    check("A2 the lord's share is in his top title's chest, his purse untouched",
          dl > 0 and gold(conn, lord) == lp0, f"chest +{dl} purse {lp0}->{gold(conn, lord)}")
    check("A3 the king's share is in the liege's top title's chest, his purse untouched",
          dg > 0 and gold(conn, liege) == gp0, f"chest +{dg} purse {gp0}->{gold(conn, liege)}")
    check("A4 the culprit paid exactly the two shares; coin conserved",
          paid == dl + dg and total_coin(conn) == coin0, f"paid {paid} chests {dl}+{dg}; {coin0}->{total_coin(conn)}")

    print("\nB. the instalment of a wite owed")
    soul(conn, "probe_wc_debtor", 5000)
    je._owe(conn, "probe_wc_debtor", lord, 2000, "case_probe_wc_2|w", "wite", d_ord)
    lp0, lc0, coin0 = gold(conn, lord), chest(conn, lt), total_coin(conn)
    je._service_debts(conn, d_ord + 1, [])
    inst = chest(conn, lt) - lc0
    check("B1 the instalment fills the lord's chest, not his purse",
          inst > 0 and gold(conn, lord) == lp0, f"chest +{inst} purse {lp0}->{gold(conn, lord)}")
    check("B2 coin conserved", total_coin(conn) == coin0, f"{coin0}->{total_coin(conn)}")

    print("\nC. the privy purse")
    uniq = {}
    for (_c, l, t, g_, gt_) in cands:
        uniq.setdefault(l, t)
        uniq.setdefault(g_, gt_)
    ids = sorted(uniq.items())[:3]
    check("C0 three distinct NPC lords with a top title to try", len(ids) == 3, str(ids))
    if len(ids) < 3:
        return
    (fat, ft), (part, pt), (dry, dt) = ids[0], ids[1], ids[2]
    keep = ra.PRIVY_KEEP_D
    for who, top, g in ((fat, ft, 6165), (part, pt, 1000), (dry, dt, 100)):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": who, "g": g})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": top})
    descs = [{"kind": "court_loan", "ruler": fat, "top": ft, "need_d": 2000, "ceiling_d": 9999},
             {"kind": "court_loan", "ruler": part, "top": pt, "need_d": 5000, "ceiling_d": 9999},
             {"kind": "court_loan", "ruler": dry, "top": dt, "need_d": 700, "ceiling_d": 9999},
             {"kind": "retrench_step", "ruler": fat, "top": ft}]
    coin0 = total_coin(conn)
    left, met = ra.privy_draws(conn, descs, d_ord)
    check("C1 the fat purse paid the whole need into his chest and is 'borrowed'",
          chest(conn, ft) == 2000 and gold(conn, fat) == 6165 - 2000 and met == {ft},
          f"chest {chest(conn, ft)} purse {gold(conn, fat)} met {met}")
    check("C2 his court_loan descriptor is gone (no ask), the retrench step is left to after_commit's filter",
          not [x for x in left if x["kind"] == "court_loan" and x["top"] == ft]
          and any(x["kind"] == "retrench_step" for x in left))
    check("C3 a part-met need: the purse gave all above the keep, the court is asked only the rest",
          chest(conn, pt) == 1000 - keep and gold(conn, part) == keep and pt not in met
          and [x["need_d"] for x in left if x.get("top") == pt and x["kind"] == "court_loan"]
          == [5000 - (1000 - keep)],
          f"chest {chest(conn, pt)} purse {gold(conn, part)} left {left}")
    check("C4 an empty purse: nothing moved, the court_loan descriptor untouched (the old path)",
          chest(conn, dt) == 0 and gold(conn, dry) == 100 and dt not in met
          and [x["need_d"] for x in left if x.get("top") == dt and x["kind"] == "court_loan"] == [700])
    check("C5 coin conserved", total_coin(conn) == coin0, f"{coin0}->{total_coin(conn)}")

    # C6-C7: a lord merely UNDER HIS RESERVE (no arrears, no court loan queued) tops his chest up
    # from his own purse; at his reserve again he is spared that month's cut (privy_topup, month())
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": fat, "g": 5000})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": ft})
    coin1 = total_coin(conn)
    left2, met2 = ra.privy_draws(conn, [{"kind": "privy_topup", "ruler": fat, "top": ft, "need_d": 1500},
                                        {"kind": "retrench_step", "ruler": fat, "top": ft}], d_ord + 40)
    check("C6 a lord under his reserve with no loan queued tops his chest up from his purse and is spared",
          chest(conn, ft) == 1500 and gold(conn, fat) == 3500 and met2 == {ft}
          and not [x for x in left2 if x["kind"] == "privy_topup"],
          f"chest {chest(conn, ft)} purse {gold(conn, fat)} met {met2} left {left2}")
    check("C7 coin conserved", total_coin(conn) == coin1, f"{coin1}->{total_coin(conn)}")


if __name__ == "__main__":
    main()
