"""
landless_feast_probe.py - scarcity v2.19 item 6: a feast for a landless host.

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe landless_feast_probe

  A  a rich soul who holds no title and lives in a fort: house_of gives him his HOME county as his
     seat county and his home fort as his seat fort (feasts.home_ground), flagged landless
  B  quote(): the feast draws food from the home county's store (a seat, not 'no_store'), seats the
     fort's household as guests, opens no board to the county (a lord's right)
  C  hold(): the coin goes from his purse to the home county's FOLK (nothing burned), the food
     leaves the county's store, the guests think the better of the host, the deed is minted and told
     to the guests; the same feast the same day is refused (a replayed month holds nothing twice)
  D  the queue: soul_feast_descriptor + hold_queued hold it after the commit in the state the caller
     holds, downgrading to the highest tier the purse allows; a descriptor replayed holds nothing
  E  a soul with no home at all still feasts coin-only (pay_county's old fallback), no error
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import econ  # noqa: E402
from db import feasts  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import purse  # noqa: E402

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


def gold(conn, cid):
    return int(one(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})[0])


def folk_total(st):
    return sum(int((c or {}).get("folk_d") or 0) for c in (st.get("counties") or {}).values())


def main():
    print("=== landless feast probe (scarcity v2.19 item 6) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    fe.ensure_schema(conn)
    deeds.configure(conn)
    est = econ.load(conn)
    counties = est.get("counties") or {}
    titled = {r[0] for r in rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT h.id")}
    pid = feasts._player_id(conn)

    host, county, fort = None, "", ""
    for cid, home in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                "AND NOT 'Player' IN c.roles AND coalesce(c.home_id, '') <> '' "
                                "RETURN c.id, c.home_id ORDER BY c.id LIMIT 600"):
        if cid in titled:
            continue
        cty, frt = feasts.home_ground(conn, cid)
        if cty in counties and frt and len(feasts.fort_souls(conn, frt, exclude=(cid, pid))) >= 4:
            host, county, fort = cid, cty, frt
            break
    check("setup: a soul with no title who lives in a fort in a county the economy keeps", bool(host), str(host))
    if not host:
        return
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 20000", {"c": host})

    # ---------------------------------------------------------------- A
    print("\nA. the house of a landless soul")
    h = feasts.house_of(conn, host)
    check("he is landless, rank Noble, paying out of his own purse",
          h.get("landless") and h["rank"] == "Noble" and h["pool"] == [("char", host)] and not h["top"], str(h))
    check("his seat county is his HOME county", feasts.seat_county(h, est) == county, f"{feasts.seat_county(h, est)} vs {county}")
    check("his seat fort is his home fort", feasts.seat_fort(conn, h) == fort)
    # a titled lord is unchanged
    lord = next(iter(sorted(titled - {pid})), None)
    if lord:
        hl = feasts.house_of(conn, lord)
        check("a titleholder's house is not landless and keeps his own cands", not hl.get("landless") and hl["top"])

    # ---------------------------------------------------------------- B
    print("\nB. quote")
    fin = fe._load_state(conn)
    day = purse._today_ord(conn)
    stock0 = dict(econ.county(est, county)["stock"])
    q = feasts.quote(conn, h, "customary", econ_st=est, fin_state=fin, day=day)
    check("the feast has a seat (a store to draw on), not coin only", q["seat"] == county and not q.get("no_store"), str(q))
    check("the fort's household are its guests", q["guests"] >= 4, str(q["guests"]))
    qg = feasts.quote(conn, h, "grand", econ_st=est, fin_state=fin, day=day)
    check("a grand feast opens no board to the county (a lord's right)", qg["heads_open"] == 0, str(qg["heads_open"]))
    check("it can be paid and fed", q["ok"], q["reason"])

    # ---------------------------------------------------------------- C
    print("\nC. hold")
    g0, folk0 = gold(conn, host), int(econ.county(est, county).get("folk_d") or 0)
    guests = feasts.fort_souls(conn, fort, exclude=(host, pid))
    op0 = {g: (one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                   {"a": g, "b": host}) or [0])[0] for g in guests[:6]}
    r = feasts.hold(conn, host, "customary", "feast", day=day, econ_st=est, fin_state=fin, ai=True, h=h)
    check("the feast is held", r["ok"], str(r))
    spent = g0 - gold(conn, host)
    check("the coin left his purse and reached the home county's folk (none burned)",
          spent > 0 and int(econ.county(est, county).get("folk_d") or 0) == folk0 + spent,
          f"spent {spent} folk {folk0}->{econ.county(est, county).get('folk_d')}")
    drawn = sum(float(stock0.get(g, 0) or 0) - float(econ.county(est, county)["stock"].get(g, 0) or 0)
                for g in stock0)
    check("food left the county's store", r["food_pd"] > 0 and drawn > 0, f"{r['food_pd']} {drawn}")
    op1 = {g: (one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                   {"a": g, "b": host}) or [0])[0] for g in guests[:6]}
    check("the guests think the better of him", any(op1[g] > op0[g] for g in op0), f"{op0} -> {op1}")
    check("the deed is minted and the guests know it",
          bool(r["deed_id"]) and one(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(x:Deed {id: $d}) RETURN c.id",
                                     {"d": r["deed_id"]}) is not None, str(r["deed_id"]))
    again = feasts.hold(conn, host, "customary", "feast", day=day, econ_st=est, fin_state=fin, ai=True, h=h)
    check("the same feast the same day is refused", not again["ok"] and again["reason"] == "already_today", str(again))

    # ---------------------------------------------------------------- D
    print("\nD. the queue")
    desc = feasts.soul_feast_descriptor(host, "lavish", day + 1)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 900", {"c": host})        # a purse for a modest supper only
    fin2 = fe._load_state(conn)
    cost = feasts.soul_feast_cost(conn, host, "lavish", econ_st=est, fin_state=fin2, day=day + 1)
    check("the cost of a lavish feast is known beforehand and does not fit his purse", not cost["ok"], str(cost))
    out = feasts.hold_queued(conn, [desc, {"kind": "other"}], econ_st=est, fin_state=fin2)
    check("the queued feast is held at the highest tier his purse allows",
          len(out) == 1 and out[0]["ok"] and out[0]["tier"] in ("modest", "customary"), str(out))
    out2 = feasts.hold_queued(conn, [desc], econ_st=est, fin_state=fin2)
    check("a replayed descriptor holds nothing twice", len(out2) == 1 and not out2[0]["ok"]
          and out2[0].get("reason") == "already_today", str(out2))

    # ---------------------------------------------------------------- E
    print("\nE. a soul with no home")
    nobody = feasts.house_of(conn, "ch_no_such_soul_probe")
    check("no home, no county: coin only, no error",
          feasts.seat_county(nobody, est) == "" and feasts.seat_fort(conn, nobody) == "")

    # ---------------------------------------------------------------- F
    print("\nF. review fixes: one read of his household for all his tiers; the plan's purse; the manor as the place")
    from db import soul_spend
    calls = {"n": 0}
    real_house = feasts.house_of

    def counting(*a, **kw):
        calls["n"] += 1
        return real_house(*a, **kw)

    feasts.house_of = counting
    try:
        ctx = {}
        seen = [feasts.soul_feast_cost(conn, host, t_, econ_st=est, fin_state=fin2, day=day + 5, purse_d=10 ** 6, ctx=ctx)
                for t_ in reversed(feasts.TIERS)]
    finally:
        feasts.house_of = real_house
    check("weighing every tier of a feast reads his household ONCE, not once a tier", calls["n"] == 1, str(calls))
    short = feasts.soul_feast_cost(conn, host, "modest", econ_st=est, fin_state=fin2, day=day + 5, purse_d=10, ctx={})
    check("the purse the month's plan holds is the one weighed (not the stored one): a plan purse of 10d cannot hold "
          "a feast his stored purse could, and one of a million can",
          not short["ok"] and short["reason"] == "chest" and any(s_["ok"] for s_ in seen), str(short))
    gs = {"soul_goals": {host: ["hoard", 0, 5000, "", 0, 0, 0, 0, 0], "other": ["horse", 900, 400, "", 0, 0, 0, 0, 0]}}
    soul_spend.earmark_spent(gs, host, 2000)
    soul_spend.earmark_spent(gs, "other", 300)
    soul_spend.earmark_spent(gs, host, 10 ** 6)
    check("the hoard's earmark falls by what is spent (never below nothing); a saved-for goal is not a hoard",
          gs["soul_goals"][host][2] == 0 and gs["soul_goals"]["other"][2] == 400, str(gs))
    gs["soul_goals"][host][2] = 5000
    soul_spend.earmark_spent(gs, host, 2000)
    check("a feast bought out of 5000 put by leaves 3000 for a later death to lose", gs["soul_goals"][host][2] == 3000)
    fin_m = {"manors": {host: {"structure": "manor_probe_x", "county": county}}}
    hm = feasts.house_of(conn, host, fin_state=fin_m)
    check("a manor-holder's house carries his manor; his guests stay the household's",
          hm.get("manor") == "manor_probe_x" and feasts.seat_fort(conn, hm) == fort and not h.get("manor"), str(hm.get("manor")))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 20000", {"c": host})
    rm = feasts.hold(conn, host, "modest", "feast", day=day + 9, econ_st=est, fin_state=fin2, ai=True, h=hm)
    dm = one(conn, "MATCH (x:Deed {id: $d}) RETURN x.place_id", {"d": rm.get("deed_id") or ""})
    check("his feast is held at his manor: the deed is placed there", rm["ok"] and dm and dm[0] == "manor_probe_x", f"{rm} {dm}")


if __name__ == "__main__":
    main()
