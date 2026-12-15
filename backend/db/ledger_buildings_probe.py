"""
Ledger Buildings & Trade Carts Duty 5 probe:
  (a) Duty 5 cross-county merchant arbitrage dispatches idle Cart #2/#3 profitably
      and diversifies routes instead of piling onto one (origin, dest, good).
  (b) Completed intact military/fortification works reduce county monthly unrest
      by -1 each, capped at -3/month.
  (c) finance_works.county_buildings_view, finance_works.view, and
      finance_engine.ledger_view return both prebuilt and newly built
      producing/military buildings with non-empty benefits.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe ledger_buildings_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import tick_engine     # noqa: E402
from db import (       # noqa: E402
    carts,
    econ,
    econ_catalog as ec,
    finance_engine as fe,
    finance_works as fw,
    merchant_travel as mt,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
d_date = tick_engine._game_clock()[0]
D = d_date.toordinal()
w = mt.hop_table(conn)

# Find a Count title held by the player whose county has a market and >= 2 reachable neighbors
held_titles = rows(
    "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
    "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
    "RETURN t.id, l.id ORDER BY t.id",
    {"p": pid},
)
tid, held_cid = None, None
reach_cids = []
for cand_tid, cand_cid in held_titles:
    if cand_cid in (w.get("market") or {}):
        rc = carts._reachable_counties(w, [cand_cid])
        if len(rc) >= 3:
            tid, held_cid, reach_cids = cand_tid, cand_cid, rc
            break
if not tid and held_titles:
    tid, held_cid = held_titles[0]
    reach_cids = carts._reachable_counties(w, [held_cid])

check("found player count title with >= 2 reachable neighbor markets",
      bool(tid and held_cid and len(reach_cids) >= 3),
      f"tid={tid} held_cid={held_cid} reach={reach_cids}")

# ---------------------------------------------------------------------------
# (a) Duty 5: Cross-county merchant arbitrage dispatches idle Cart #2/#3
# ---------------------------------------------------------------------------
if tid and held_cid and len(reach_cids) >= 3:
    nbrs = [c for c in reach_cids if c != held_cid]
    nbr1, nbr2 = nbrs[0], nbrs[1]

    # Clear existing merchant journeys & carts
    all_j = tick_engine._load_journeys()
    tick_engine._save_journeys([j for j in all_j if j.get("kind") not in mt.MERCHANT_KINDS])

    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=D, d=d_date)
    est["carts"] = {}
    est["edicts"] = {}

    # Give title plenty of coin & steward high enough for 3 carts
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 30000", {"t": tid})
    fin_state = fe._load_state(conn)
    fin_state.setdefault("steward", {})[tid] = {"cid": pid, "stw": 15}
    fin_state.setdefault("policy", {})[tid] = {"focus": "accounts"}
    fe._save_state(conn, fin_state)
    econ.save(conn, est)

    bought = []
    for _ in range(3):
        res = carts.buy(conn, pid, tid)
        if res.get("ok"):
            bought.append(res["cart_id"])
    check("bought 3 carts for player title", len(bought) == 3, f"bought={bought}")

    est = econ.load(conn)
    # Remove barn stock so Duty 4 cannot export from barn
    home_fort = str(est["carts"][bought[0]].get("home_fort") or "")
    if home_fort:
        est.get("barns", {}).pop(home_fort, None)

    # Clear extra_want and non-food stock across reachable counties; set Enough band
    for cid_k in reach_cids:
        cr = econ.county(est, cid_k)
        cr["extra_want"] = {}
        cr["band"] = ec.BAND_ENOUGH
        cr["folk_d"] = 50000
        st = cr.setdefault("stock", {})
        for g in list(st.keys()):
            if not ec.is_food(g):
                st[g] = 0.0
            else:
                st[g] = 10.0

    # Set up 3 distinct profitable cross-county arbitrage routes (none originating in held_cid!)
    # Route 1: nbr1 -> nbr2 (wool_sack)
    # Route 2: nbr2 -> nbr1 (cloth_bolt)
    # Route 3: nbr1 -> held_cid (iron_bar)
    c1 = econ.county(est, nbr1)
    c2 = econ.county(est, nbr2)
    ch = econ.county(est, held_cid)
    c1["stock"]["wool_sack"] = 250.0
    c2["stock"]["wool_sack"] = 0.0
    c2["stock"]["cloth_bolt"] = 250.0
    c1["stock"]["cloth_bolt"] = 0.0
    c1["stock"]["iron_bar"] = 250.0
    ch["stock"]["iron_bar"] = 0.0

    for cid_k in reach_cids:
        econ.reprice_county(est, cid_k)
    # Ensure explicit price spreads for arbitrage
    c1.setdefault("prices", {})["wool_sack"] = 8
    c2.setdefault("prices", {})["wool_sack"] = 28
    c2.setdefault("prices", {})["cloth_bolt"] = 12
    c1.setdefault("prices", {})["cloth_bolt"] = 40
    c1.setdefault("prices", {})["iron_bar"] = 10
    ch.setdefault("prices", {})["iron_bar"] = 36
    econ.save(conn, est)

    carts.weekly(conn, fe, fin_state, d_date, D, econ=est)
    econ.save(conn, est)

    journeys = mt._journeys(conn)
    cart_js = [j for j in journeys if not j.get("dissolved") and (j.get("cargo") or {}).get("cart_id") in bought]
    check("Duty 5 dispatches all 3 carts (including Cart #2 and Cart #3)",
          len(cart_js) == 3,
          f"dispatched={len(cart_js)} trips={[j.get('trip_id') for j in cart_js]}")

    routes = set()
    all_profitable = True
    for j in cart_js:
        cg = j.get("cargo") or {}
        oc, dc, g = cg.get("origin_county"), cg.get("dest_county"), cg.get("good")
        routes.add((oc, dc, g))
        p_o = econ.price_d(est, oc, g)
        p_d = econ.price_d(est, dc, g)
        if p_d <= p_o:
            all_profitable = False
    check("Duty 5 arbitrage runs are strictly profitable (dest_price > origin_price)",
          all_profitable and len(cart_js) == 3,
          f"routes={routes}")
    check("Duty 5 diversifies carts across distinct (origin, dest, good) routes",
          len(routes) >= 2,
          f"routes={routes}")

# ---------------------------------------------------------------------------
# (b) Military buildings reduce county monthly unrest (respecting -3 cap)
# ---------------------------------------------------------------------------
check("military_unrest_delta == 0 with no military works",
      fw.military_unrest_delta({"works": {"built": {}}}) == 0)
check("military_unrest_delta == -1 with 1 intact barracks",
      fw.military_unrest_delta({"works": {"built": {"barracks": {"condition": 100}}}}) == -1)
check("military_unrest_delta == 0 with damaged barracks (<40%)",
      fw.military_unrest_delta({"works": {"built": {"barracks": {"condition": 25}}}}) == 0)
check("military_unrest_delta == -2 with 2 intact military works",
      fw.military_unrest_delta({"works": {"built": {
          "barracks": {"condition": 100}, "walls": {"condition": 80},
      }}}) == -2)
check("military_unrest_delta caps at -3 with 5 intact military works",
      fw.military_unrest_delta({"works": {"built": {
          "barracks": {"condition": 100}, "walls": {"condition": 100},
          "town_walls": {"condition": 100}, "stables": {"condition": 100},
          "armoury": {"condition": 100},
      }}}) == -3)

if tid and held_cid:
    # End-to-end monthly unrest delta check on the real county
    raw_blob = one("MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": held_cid})[0]
    base_blob = json.loads(raw_blob) if raw_blob else {}
    est = econ.load(conn)
    econ.county(est, held_cid)["folk_d"] = 100000
    econ.save(conn, est)

    def _run_one_month_unrest(built_map, year, month):
        b = json.loads(json.dumps(base_blob))
        b.setdefault("works", {})["built"] = built_map
        conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                     {"c": held_cid, "b": json.dumps(b)})
        st = fe._load_state(conn)
        st.setdefault("unrest", {})[tid] = 40
        st.setdefault("tax", {})[tid] = "harsh"
        st["tax_next"] = {}
        st.setdefault("policy", {})[tid] = {"alms": "none", "repairs": "customary", "focus": "accounts"}
        fe._save_state(conn, st)
        d_m = datetime.date(year, month, 1)
        fe._run_month(conn, d_m, d_m.toordinal(), [], st, econ=est)
        return int((st.get("unrest") or {}).get(tid, 0))

    u_none = _run_one_month_unrest({}, 1068, 2)
    u_two = _run_one_month_unrest({"barracks": {"condition": 100}, "stables": {"condition": 100}}, 1068, 3)
    u_four = _run_one_month_unrest({
        "barracks": {"condition": 100}, "stables": {"condition": 100},
        "walls": {"condition": 100}, "armoury": {"condition": 100},
    }, 1068, 4)
    check("2 intact military works reduce monthly unrest by 2 vs none",
          u_two == u_none - 2,
          f"u_none={u_none} u_two={u_two}")
    check("4 intact military works cap monthly unrest reduction at -3 vs none",
          u_four == u_none - 3,
          f"u_none={u_none} u_four={u_four}")

# ---------------------------------------------------------------------------
# (c) Ledger building breakdown returns prebuilt + built with non-empty benefits
# ---------------------------------------------------------------------------
if tid and held_cid:
    # County currently has 4 built military works + prebuilt seeded industries
    lv = fe.ledger_view(conn, pid)
    t_entry = next((x for x in (lv.get("titles") or []) if x.get("id") == tid), None)
    bldgs = (t_entry or {}).get("county_buildings") or []
    check("ledger_view attaches county_buildings for held county title",
          len(bldgs) > 0, f"count={len(bldgs)}")
    has_prebuilt = any(b.get("source") == "prebuilt" and b.get("category") == "industry" for b in bldgs)
    has_built_mil = any(b.get("source") == "built" and b.get("category") == "military"
                        and "-1 unrest/mo" in str(b.get("benefit") or "") for b in bldgs)
    all_have_benefits = all(bool(str(b.get("name") or "").strip()) and bool(str(b.get("benefit") or "").strip())
                            for b in bldgs)
    check("county_buildings includes prebuilt industry buildings", has_prebuilt, f"bldgs={bldgs[:5]}")
    check("county_buildings includes built military works with unrest benefit", has_built_mil, f"bldgs={bldgs[:5]}")
    check("every building entry has non-empty name and benefit", all_have_benefits, f"bldgs={bldgs[:5]}")

    wv = fw.view(conn, fe._load_state(conn), {"id": tid, "holder": pid}, ctx={"econ": econ.load(conn)})
    wc = next((c for c in (wv.get("counties") or []) if c.get("county_id") == held_cid), None)
    check("finance_works.view includes buildings list on county entry",
          bool(wc and len(wc.get("buildings") or []) == len(bldgs)),
          f"wc_count={len((wc or {}).get('buildings') or [])} lv_count={len(bldgs)}")

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(0 if not FAILED else 1)
