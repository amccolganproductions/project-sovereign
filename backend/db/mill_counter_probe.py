"""P1 Mill — flour and the measure probe (db/mill_counter_probe.py).

Verifies:
A. Catalog & counter invariants:
   - `flour_peck` is a non-bulk `CLS_FOOD` retail good (`>= 1d`) mapped in
     `RETAIL_OF` -> `flour_sack` (`RETAIL_UNITS` = 30); no `CLS_BULK` good sits
     in `SHOP_STOCK` or `BUYS`.
   - `Watermill` and `Windmill` are in `SHOP_STOCK` (`flour_peck` first),
     `BUYS` (`CLS_FOOD`), `TRADE_WEALTH_CLASS`, and `OCCUPATIONS` (`Miller`).
   - Town/village mill counter seeds `flour_peck` capped by county `flour_sack`,
     `buy()` mints an `ItemNode` and draws `1/30` `flour_sack` from the county
     store, `sell()` buys it back, and `blob["shop"]` keeps exact keys
     `{"till", "stock", "week", "haggle"}`.
   - An open-country COUNTY mill (landmark without `parent_settlement_id`, a county
     above it) HAS a counter (village-size till, its county's wealth, no market
     invented); its outdoor `_wild` yard is not inside the shop; a mill under no county
     and a farmstead still have none (A6a-g). Keeper names show only when KNOWN (A7).
B. Presence gate, miller absence/shut checks, and once-per-day stamp:
   - `/api/mill/state` and `/api/mill/measure` reuse `trade_api._refused_outside`
     when the lord stands outside the mill, and accept him inside the mill or a
     room `CONTAINS`-under it.
   - Refused cleanly when the miller walked away in live `locations`, when no
     living miller keeps the mill, at household night, or on the miller's holy day.
   - Honest miller (`greed < 20`) returns `found=False, deed=None, case=None`,
     stamps `blob["mill_measure"]` (leaving `blob["shop"]`'s 4 keys untouched),
     refuses a second watch at the same mill that day, allows watching another
     mill the same day, and allows watching again the next day.
C. Own-county short measure, plain-clothes lord, and single-store weekly parity:
   - Greedy miller in the lord's own county on a hit week returns `found=True,
     own_county=True`, records the `w{day_ord // 7}` `false_measure` deed and
     hall `CaseNode`, teaches `pid` via `'saw'`, and marks `lord_told` even when
     `told_seeded` is armed and the lord is unrecognised in plain clothes (the
     miller does not learn who watched).
   - Running `market_crimes.weekly()` afterwards in the same week mints nothing
     twice; conversely, if `market_crimes.weekly()` already minted a miller's
     `false_measure` deed earlier in the week, `watch_measure` finds THAT exact
     deed and case and marks `lord_told`.
D. Strange-county short measure:
   - Greedy miller in an NPC lord's county returns `found=True, own_county=False,
     case=None` (no court case on the player's docket), records and teaches the
     deed via `'saw'`, and exposes it to `justice_api.tellable_deeds` / `tell`
     so the lord can report it to the town's reeve.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe mill_counter_probe
"""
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures as pf  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="mill_counter_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "mill_counter_probe"))
            ph.assert_single_identity()
            skip_reason = run(conn)
            if skip_reason:
                print(f"SKIP: {skip_reason}")
                return 0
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
    import justice_api
    import trade_api
    from db import (
        death_engine,
        deeds,
        econ,
        econ_catalog as ec,
        justice_engine as je,
        market_crimes as mc,
        matters,
        mill_counter,
        name_knowledge,
        recognition,
        religion,
        temperament,
        trade_catalog as tc,
        trade_engine as te,
    )
    from db.placeholder_generator import OCCUPATIONS, insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    # ---- A. Pure catalog checks ----------------------------------------------
    check(
        "A1 flour_peck is a non-bulk CLS_FOOD retail good backed by flour_sack (30/sack)",
        "flour_peck" in tc.GOODS
        and tc.good_price("flour_peck") >= 1
        and tc.good_class("flour_peck") == tc.CLS_FOOD
        and tc.RETAIL_OF.get("flour_peck") == "flour_sack"
        and tc.RETAIL_UNITS.get("flour_peck") == 30
        and tc.RETAIL_UNITS.get("flour_sack") == 30,
        str((tc.GOODS.get("flour_peck"), tc.RETAIL_OF.get("flour_peck"),
             tc.RETAIL_UNITS.get("flour_peck"))),
    )
    check(
        "A2 Watermill & Windmill in SHOP_STOCK (flour_peck first), BUYS, TRADE_WEALTH_CLASS, OCCUPATIONS",
        all(
            sub in tc.SHOP_STOCK
            and tc.SHOP_STOCK[sub]
            and tc.SHOP_STOCK[sub][0][0] == "flour_peck"
            and all(g in tc.GOODS and tc.good_class(g) != tc.CLS_BULK for g, _ in tc.SHOP_STOCK[sub])
            and tc.CLS_FOOD in (tc.BUYS.get(sub) or set())
            and tc.CLS_BULK not in (tc.BUYS.get(sub) or set())
            and sub in tc.TRADE_WEALTH_CLASS
            and OCCUPATIONS.get(sub) == ("Miller", 1)
            for sub in ("Watermill", "Windmill")
        ),
        str({s: tc.SHOP_STOCK.get(s) for s in ("Watermill", "Windmill")}),
    )

    # ---- Discover world counties & settlements -------------------------------
    prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if not prow:
        PASSED.clear()
        return "world has no Player character"
    pid = prow[0]

    own_rows = rows(
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
        "MATCH (h:Character {id: $p})-[:HOLDS_TITLE]->(t) "
        "MATCH (c)-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN c.id, s.id ORDER BY c.id, s.id LIMIT 1",
        {"p": pid},
    )
    other_rows = rows(
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t) WHERE h.id <> $p "
        "MATCH (c)-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN c.id, s.id, h.id ORDER BY c.id, s.id LIMIT 1",
        {"p": pid},
    )
    if not own_rows or not other_rows:
        PASSED.clear()
        return "world lacks both an own-county settlement and a strange-county settlement"

    own_county, own_sett = own_rows[0][0], own_rows[0][1]
    other_county, other_sett, other_lord = other_rows[0][0], other_rows[0][1], other_rows[0][2]

    locations = ph.wire(conn)
    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    name_knowledge.ensure_name_knowledge(conn)
    deeds.configure(conn)
    je.configure(conn)
    econ.ensure_schema(conn)
    trade_api.configure(conn)
    justice_api.configure(conn)

    # Pick a guaranteed Tuesday at 10:00 AM (never Friday/Saturday/Sunday holy rest, never night).
    base_day = datetime.date(1066, 3, 7)
    while base_day.weekday() != 1:
        base_day += datetime.timedelta(days=1)

    def set_day_time(d, minute=600):
        conn.execute(
            "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
            {"d": d, "t": int(minute)},
        )

    set_day_time(base_day, 600)
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, base_day.toordinal(), base_day)
    econ.save(conn, st0)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})

    def make_mill(sid, settlement_id, subcat, with_room=False):
        pf.create_full(
            conn,
            "LocationNode",
            {
                "id": sid,
                "name": f"Probe {subcat} {sid}",
                "type": "Structure",
                "blob": json.dumps({
                    "charter_subcategory": subcat,
                    "parent_settlement_id": settlement_id,
                }),
            },
        )
        conn.execute(
            "MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
            "CREATE (s)-[:CONTAINS]->(n)",
            {"s": settlement_id, "n": sid},
        )
        room_id = None
        if with_room:
            room_id = f"{sid}_floor"
            pf.create_full(
                conn,
                "LocationNode",
                {
                    "id": room_id,
                    "name": "Grinding Floor",
                    "type": "Room",
                    "blob": json.dumps({"parent_structure_id": sid}),
                },
            )
            conn.execute(
                "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
                "CREATE (s)-[:CONTAINS]->(r)",
                {"s": sid, "r": room_id},
            )
        return room_id

    def make_miller(cid, name, structure_id, traits):
        insert_placeholder_char(
            conn,
            cid,
            name,
            datetime.date(1030, 5, 1),
            "Male",
            is_noble=False,
            roles=["Resident", "Miller"],
            dynasty="",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.visible_traits = $v, c.outlook_rolled = 1",
            {"c": cid, "v": list(traits)},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
            "CREATE (c)-[:LOCATED_IN]->(n)",
            {"c": cid, "n": structure_id},
        )

    # ---- A3–A4. Town mill counter & open-country mill refusal ----------------
    est = econ.load(conn)
    crec = econ.county(est, own_county)
    crec["stock"]["flour_sack"] = 0.5  # 0.5 * 30 = 15 retail pecks (< base 24)
    econ.reprice_county(est, own_county)
    econ.save(conn, est)

    mill_a = "probe_mill_water_a"
    mill_a_room = make_mill(mill_a, own_sett, "Watermill", with_room=True)
    miller_honest = "probe_miller_honest"
    make_miller(miller_honest, "Aldwin Miller", mill_a, ["Honest", "Just", "Content"])

    ctxt_a = te.shop_of(conn, mill_a, lord_cid=pid)
    check(
        "A3 town Watermill seeds flour_peck capped by county flour_sack (0.5 -> 15)",
        ctxt_a is not None and ctxt_a["shop"]["stock"].get("flour_peck") == 15,
        str(ctxt_a and ctxt_a["shop"]["stock"]),
    )

    buy_res = te.buy(conn, pid, mill_a, "flour_peck")
    flour_after_buy = float(econ.load(conn)["counties"][own_county]["stock"]["flour_sack"])
    check(
        "A4 buying flour_peck mints an ItemNode and draws 1/30 flour_sack from the county store",
        buy_res.get("ok")
        and bool(buy_res.get("item_id"))
        and abs(flour_after_buy - (0.5 - 1.0 / 30.0)) < 0.006,  # the store keeps two decimals
        f"buy={buy_res}, flour={flour_after_buy}",
    )
    sell_res = te.sell(conn, pid, mill_a, buy_res["item_id"])
    check(
        "A5 mill counter buys food back (flour_peck)",
        bool(sell_res.get("ok")),
        str(sell_res),
    )

    # Open-country landmark mill (no parent_settlement_id)
    wild_mill = "probe_mill_wild_open"
    pf.create_full(
        conn,
        "LocationNode",
        {
            "id": wild_mill,
            "name": "Lone Watermill",
            "type": "Structure",
            "blob": json.dumps({"kind": "Watermill", "charter_subcategory": "Watermill"}),
        },
    )
    make_miller("probe_miller_wild", "Wulf Miller", wild_mill, ["Greedy", "Deceitful", "Ambitious"])
    # A6 (Q4, 11-14, replaces "an open-country mill has no counter"): a county mill HAS its counter,
    # resolved by the structure; a mill under no county, and every other landmark kind, still has none.
    check(
        "A6a a landmark mill with no parent settlement AND no county above it has no counter or measure",
        te.shop_of(conn, wild_mill, lord_cid=pid) is None
        and not mill_counter.state_for(conn, pid, wild_mill)["here"]
        and not mill_counter.watch_measure(conn, pid, wild_mill)["ok"],
        str(mill_counter.state_for(conn, pid, wild_mill)),
    )

    def make_county_landmark(sid, subcat, kind, with_yard=False):
        """(county)-[:CONTAINS]->(point)-[:CONTAINS]->(structure) [-[:CONTAINS]->(<sid>_wild)]:
        the open_country shape. No parent_settlement_id on the blob."""
        pt = f"{sid}_point"
        pf.create_full(conn, "LocationNode",
                       {"id": pt, "name": "Probe Point", "type": "Point", "blob": json.dumps({})})
        conn.execute("MATCH (c:LocationNode {id: $c}), (p:LocationNode {id: $p}) "
                     "CREATE (c)-[:CONTAINS]->(p)", {"c": own_county, "p": pt})
        pf.create_full(conn, "LocationNode",
                       {"id": sid, "name": f"Lone {subcat}", "type": "Structure",
                        "blob": json.dumps({"kind": kind, "charter_subcategory": subcat})})
        conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) "
                     "CREATE (p)-[:CONTAINS]->(s)", {"p": pt, "s": sid})
        rooms = {}
        for tag, nm in (("floor", "Grinding Floor"), ("wild", "Mill Yard")):
            if tag == "wild" and not with_yard:
                continue
            rid = f"{sid}_{tag}"
            pf.create_full(conn, "LocationNode",
                           {"id": rid, "name": nm, "type": "Room",
                            "blob": json.dumps({"room_role": "wild"} if tag == "wild" else {})})
            conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
                         "CREATE (s)-[:CONTAINS]->(r)", {"s": sid, "r": rid})
            rooms[tag] = rid
        return rooms

    county_mill = "probe_mill_county_open"
    cm_rooms = make_county_landmark(county_mill, "Watermill", "Watermill", with_yard=True)
    make_miller("probe_miller_county", "Osric Miller", county_mill, ["Honest", "Just", "Content"])
    cm_ctxt = te.shop_of(conn, county_mill, lord_cid=pid)
    cm_state = mill_counter.state_for(conn, pid, county_mill)
    check(
        "A6b a county Watermill (no parent settlement) HAS a counter: village-size till, flour first, "
        "its county's id, no settlement invented",
        cm_ctxt is not None and cm_ctxt["settlement"] is None
        and cm_ctxt["county"] == own_county
        and cm_ctxt["shop"]["till"] == tc.till_seed("Watermill", "Village", cm_ctxt["wealth_mult"])
        and cm_ctxt["shop"]["stock"].get("flour_peck", 0) >= 0
        and cm_state["here"] is True and cm_state["county_id"] == own_county,
        f"{cm_ctxt and {k: cm_ctxt[k] for k in ('settlement', 'county', 'settlement_type')}} {cm_state}",
    )
    purse0 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
    cm_buy = te.buy(conn, pid, county_mill, "flour_peck")
    check("A6c a flour peck can be bought at the county mill", bool(cm_buy.get("ok")), str(cm_buy))
    cm_view = te.counter_view(conn, pid, county_mill)
    check("A6d the county mill's counter view answers", bool(cm_view.get("ok")), str(cm_view)[:200])
    # a Farmstead in the same county, and a mill under no county, stay refused
    farm = "probe_farmstead_county"
    make_county_landmark(farm, "Farmstead", "Farmstead")
    check(
        "A6e a farmstead (a landmark that is not a mill) is still refused, county or no county",
        te.shop_of(conn, farm, lord_cid=pid) is None
        and not mill_counter.state_for(conn, pid, farm)["here"]
        and te._counter_blob(conn, farm) is None,
    )
    # the yard is not inside the shop
    check(
        "A6f the mill's outdoor yard (_wild) is not inside the shop: no structure, not at the counter",
        te._structure_of_room(conn, cm_rooms["wild"]) is None
        and not te.lord_at_counter(conn, county_mill, cm_rooms["wild"])
        and te._structure_of_room(conn, cm_rooms["floor"]) == county_mill
        and te.lord_at_counter(conn, county_mill, cm_rooms["floor"]),
    )
    locations[pid] = cm_rooms["wild"]
    yard_state = trade_api.get_mill_state(structure_id=county_mill)
    yard_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=county_mill))
    yard_shop = trade_api.get_shop(county_mill)
    locations[pid] = cm_rooms["floor"]
    in_state = trade_api.get_mill_state(structure_id=county_mill)
    check(
        "A6g the server gate holds at a county mill: refused from the yard, answered from the floor",
        yard_state.get("not_here") is True and yard_meas.get("not_here") is True
        and yard_shop.get("not_here") is True and in_state.get("ok") is True
        and in_state.get("can_watch") is True,
        f"{yard_state} {yard_meas} {yard_shop} {in_state}",
    )
    # ---- A7. KEEPER NAMES (Q6): the name shows only when the player KNOWS it ----------------
    cm_miller = "probe_miller_county"
    unknown_view = te.counter_view(conn, pid, county_mill)
    rs_unknown = te.room_shop(conn, cm_rooms["floor"])
    check(
        "A7a a miller whose name the player does not know is 'the miller' in the counter view and the "
        "room shop (never 'Osric Miller')",
        not name_knowledge.knows_name(conn, pid, cm_miller)
        and unknown_view["merchant"]["name"] == "the miller" and unknown_view["merchant"]["known"] is False
        and rs_unknown["keeper"]["name"] == "the miller"
        and "Osric" not in json.dumps(unknown_view["merchant"]) + json.dumps(rs_unknown["keeper"]),
        f"{unknown_view.get('merchant')} {rs_unknown and rs_unknown.get('keeper')}",
    )
    name_knowledge.ensure_knows_name(conn, pid, cm_miller, "probe", 1)
    known_view = te.counter_view(conn, pid, county_mill)
    rs_known = te.room_shop(conn, cm_rooms["floor"])
    check(
        "A7b once the name is known (KNOWS_NAME) both show it, unchanged",
        known_view["merchant"]["name"] == "Osric Miller" and known_view["merchant"]["known"] is True
        and rs_known["keeper"]["name"] == "Osric Miller",
        f"{known_view.get('merchant')} {rs_known and rs_known.get('keeper')}",
    )
    purse1 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
    check("A7c only the flour peck was paid for (the name mask moved no coin)",
          0 < purse0 - purse1 <= 200, f"{purse0} -> {purse1}")
    locations[pid] = None

    # ---- B. Presence gate, miller absence/shut, and once-per-day -------------
    locations[pid] = own_sett  # on the town street outside the mill
    out_state = trade_api.get_mill_state(structure_id=mill_a)
    out_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    check(
        "B1 /api/mill/state and /api/mill/measure refuse when the lord stands outside the mill",
        not out_state.get("ok")
        and out_state.get("not_here") is True
        and not out_meas.get("ok")
        and out_meas.get("not_here") is True,
        f"state={out_state}, meas={out_meas}",
    )

    # Inside the mill's room (`CONTAINS`-under the Structure)
    locations[pid] = mill_a_room
    in_state = trade_api.get_mill_state(structure_id=mill_a)
    check(
        "B2 inside a room of the mill: can_watch=True, own_county=True",
        in_state.get("ok") is True
        and in_state.get("here") is True
        and in_state.get("can_watch") is True
        and in_state.get("own_county") is True,
        str(in_state),
    )

    # Miller away on an errand in `locations`
    locations[miller_honest] = own_sett
    away_state = trade_api.get_mill_state(structure_id=mill_a)
    away_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    check(
        "B3 miller away from the mill in live locations: can_watch=False and watch refused",
        away_state.get("can_watch") is False and not away_meas.get("ok"),
        f"state={away_state}, meas={away_meas}",
    )
    locations.pop(miller_honest, None)

    # Nighttime refusal
    set_day_time(base_day, 23 * 60)
    night_state = trade_api.get_mill_state(structure_id=mill_a)
    night_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    check(
        "B4 household night shuts the mill measure",
        night_state.get("can_watch") is False and not night_meas.get("ok"),
        f"state={night_state}, meas={night_meas}",
    )

    # Catholic Sunday refusal
    religion.follow(conn, miller_honest, "rel_catholic")
    sunday = base_day + datetime.timedelta(days=(6 - base_day.weekday()) % 7)
    set_day_time(sunday, 600)
    holy_state = trade_api.get_mill_state(structure_id=mill_a)
    holy_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    check(
        "B5 the miller's holy day shuts the mill measure",
        holy_state.get("can_watch") is False and not holy_meas.get("ok"),
        f"state={holy_state}, meas={holy_meas}",
    )

    # Dead / absent miller refusal on a mill with no living miller
    mill_empty = "probe_mill_wind_empty"
    make_mill(mill_empty, own_sett, "Windmill")
    set_day_time(base_day, 600)
    locations[pid] = mill_empty
    emp_state = trade_api.get_mill_state(structure_id=mill_empty)
    emp_meas = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_empty))
    check(
        "B6 mill with no living miller: can_watch=False and watch refused",
        emp_state.get("can_watch") is False and not emp_meas.get("ok"),
        f"state={emp_state}, meas={emp_meas}",
    )

    # Honest miller watch + once-per-day + blob["shop"] key invariant
    locations[pid] = mill_a_room
    honest_res = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    raw_blob_a = te._load_blob(conn, mill_a)
    check(
        "B7 honest miller (greed < 20) returns found=False and keeps blob['shop'] to its 4 keys",
        honest_res.get("ok") is True
        and honest_res.get("found") is False
        and honest_res.get("deed") is None
        and honest_res.get("case") is None
        and set((raw_blob_a.get("shop") or {}).keys()) == {"till", "stock", "week", "haggle"}
        and (raw_blob_a.get("mill_measure") or {}).get("day") == base_day.toordinal(),
        f"res={honest_res}, shop_keys={list((raw_blob_a.get('shop') or {}).keys())}",
    )

    twice_state = trade_api.get_mill_state(structure_id=mill_a)
    twice_res = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_a))
    check(
        "B8 watching twice at the same mill on the same game day is refused",
        twice_state.get("can_watch") is False
        and twice_state.get("watched_today") is True
        and not twice_res.get("ok"),
        f"state={twice_state}, twice={twice_res}",
    )

    # Next game day re-opens the watch at the same mill
    set_day_time(base_day + datetime.timedelta(days=1), 600)
    next_day_state = trade_api.get_mill_state(structure_id=mill_a)
    check(
        "B9 next game day allows watching the measure at that mill again",
        next_day_state.get("can_watch") is True and next_day_state.get("watched_today") is False,
        str(next_day_state),
    )

    # ---- C. Own county short measure, plain clothes, and weekly() parity -----
    ms = matters.load_matters_state(conn)
    ms["told_seeded"] = 1
    matters.save_matters_state(conn, ms)
    je._told_armed.pop(id(conn), None)

    mill_greedy = "probe_mill_wind_greedy"
    make_mill(mill_greedy, own_sett, "Windmill")
    miller_greedy = "probe_miller_greedy"
    make_miller(miller_greedy, "Oswin Miller", mill_greedy, ["Greedy", "Deceitful", "Callous", "Arbitrary"])
    greed_val = int(temperament.values_of(conn, miller_greedy).get("greed") or 0)
    chance_val = mc.false_measure_chance(greed_val)

    hit_day = None
    for w_step in range(2, 120):
        cand_day = base_day + datetime.timedelta(days=7 * w_step)
        w_idx = cand_day.toordinal() // 7
        if mc.h01("false_measure", own_county, miller_greedy, w_idx) < chance_val:
            hit_day = cand_day
            break
    check("C0 deterministic hit week exists for greedy miller", hit_day is not None, f"greed={greed_val}")

    if hit_day is not None:
        set_day_time(hit_day, 600)
        locations[pid] = mill_greedy
        # Ensure plain-clothes / unrecognised lord: miller neither sees lord nor knows his name.
        conn.execute(
            "MATCH (a:Character {id: $m})-[r:KNOWS_NAME]->(b:Character {id: $p}) DELETE r",
            {"m": miller_greedy, "p": pid},
        )
        # Kuzu refuses an undirected DELETE: two directed ones.
        conn.execute(
            "MATCH (a:Character {id: $m})-[r:HAS_MET]->(b:Character {id: $p}) DELETE r",
            {"m": miller_greedy, "p": pid},
        )
        conn.execute(
            "MATCH (a:Character {id: $p})-[r:HAS_MET]->(b:Character {id: $m}) DELETE r",
            {"m": miller_greedy, "p": pid},
        )
        orig_sees = recognition.sees_lord
        recognition.sees_lord = lambda *a, **k: False
        try:
            caught = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_greedy))
        finally:
            recognition.sees_lord = orig_sees

        w_hit = hit_day.toordinal() // 7
        want_deed = f"deed_false_measure_{own_county}_{miller_greedy}_w{w_hit}"
        want_case = f"case_false_measure_{own_county}_{miller_greedy}_w{w_hit}"
        case_row = je.case_of(conn, want_case)
        check(
            "C1 own-county short measure in plain clothes opens the hall case, teaches pid via 'saw', and marks lord_told",
            caught.get("ok") is True
            and caught.get("found") is True
            and caught.get("own_county") is True
            and caught.get("deed") == want_deed
            and caught.get("case") == want_case
            and deeds.via_of(conn, pid, want_deed) == "saw"
            and case_row is not None
            and je.lord_told(conn, pid, case_row) is True
            and not name_knowledge.knows_name(conn, miller_greedy, pid),
            f"caught={caught}, case={case_row}",
        )

        # Bind miller_greedy to a mill industry and run market_crimes.weekly() on the same week: no second crime!
        est_c = econ.load(conn)
        est_c["cog_log"] = []
        for _cty_id, cty_rec in (est_c.get("counties") or {}).items():
            cty_rec["band"] = ec.BAND_ENOUGH
            cty_rec["industries"] = []
        econ.county(est_c, own_county)["industries"] = [{
            "kind": "mill", "level": 1, "settlement_id": own_sett,
            "structure_id": mill_greedy, "subcat": "Windmill",
            "master_cid": miller_greedy, "worked": 6, "vacant_since": 0,
        }]
        wk_after = mc.weekly(conn, est_c, {}, hit_day.toordinal())
        dup_for_miller = [c for c in wk_after["crimes"] if c["actor"] == miller_greedy]
        check(
            "C2 market_crimes.weekly() in the same week does not double-mint after watch_measure",
            len(dup_for_miller) == 0,
            str(wk_after),
        )

    # Reverse order: market_crimes.weekly() ran FIRST this week, then the lord watches in person.
    mill_bg = "probe_mill_water_bg"
    make_mill(mill_bg, own_sett, "Watermill")
    miller_bg = "probe_miller_bg"
    make_miller(miller_bg, "Godric Miller", mill_bg, ["Greedy", "Deceitful", "Callous", "Arbitrary"])
    greed_bg = int(temperament.values_of(conn, miller_bg).get("greed") or 0)
    chance_bg = mc.false_measure_chance(greed_bg)
    bg_day = None
    for w_step in range(130, 250):
        cand_day = base_day + datetime.timedelta(days=7 * w_step)
        w_idx = cand_day.toordinal() // 7
        if mc.h01("false_measure", own_county, miller_bg, w_idx) < chance_bg:
            bg_day = cand_day
            break
    check("C3 deterministic hit week exists for background-first miller", bg_day is not None)
    if bg_day is not None:
        set_day_time(bg_day, 600)
        est_bg = econ.load(conn)
        est_bg["cog_log"] = []
        for _cty_id, cty_rec in (est_bg.get("counties") or {}).items():
            cty_rec["band"] = ec.BAND_ENOUGH
            cty_rec["industries"] = []
        econ.county(est_bg, own_county)["industries"] = [{
            "kind": "mill", "level": 1, "settlement_id": own_sett,
            "structure_id": mill_bg, "subcat": "Watermill",
            "master_cid": miller_bg, "worked": 6, "vacant_since": 0,
        }]
        wk_first = mc.weekly(conn, est_bg, {}, bg_day.toordinal())
        econ.save(conn, est_bg)
        bg_crimes = [c for c in wk_first["crimes"] if c["actor"] == miller_bg]
        bg_case0 = je.case_of(conn, bg_crimes[0]["case"]) if bg_crimes else None
        untold_before = bool(bg_case0) and not je.lord_told(conn, pid, bg_case0)

        locations[pid] = mill_bg
        found_bg = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_bg))
        bg_case1 = je.case_of(conn, bg_crimes[0]["case"]) if bg_crimes else None
        case_count = rows(
            "MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id",
            {"m": miller_bg},
        )
        check(
            "C4 when weekly() already minted this week's false_measure, watch_measure finds THAT deed/case and marks lord_told",
            len(bg_crimes) == 1
            and untold_before
            and found_bg.get("ok") is True
            and found_bg.get("found") is True
            and found_bg.get("deed") == bg_crimes[0]["deed"]
            and found_bg.get("case") == bg_crimes[0]["case"]
            and len(case_count) == 1
            and je.lord_told(conn, pid, bg_case1) is True,
            f"bg={bg_crimes}, found={found_bg}, cases={case_count}",
        )

    # ---- C5/C6 (towns-m2m6 F2): the weekly deed outlives the daily latch ------
    if hit_day is not None:
        w_hit5 = hit_day.toordinal() // 7
        later = None
        for k in (1, 2, 3, 4, 5, 6, -1, -2, -3, -4, -5, -6):
            cand = hit_day + datetime.timedelta(days=k)
            if cand.toordinal() // 7 == w_hit5 and cand.weekday() not in (4, 5, 6):
                later = cand
                break
        check("C5a a later non-holy day in the same week exists", later is not None)
        if later is not None:
            marks_before = (econ.load(conn).get("deed_marks") or {}).get(
                mc._cooldown_mark_key(miller_greedy))
            set_day_time(later, 600)
            locations[pid] = mill_greedy
            again = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_greedy))
            marks_after = (econ.load(conn).get("deed_marks") or {}).get(
                mc._cooldown_mark_key(miller_greedy))
            check(
                "C5 watching again later the same week (deed already SEEN) finds nothing new, says why, and leaves the cooldown mark alone",
                again.get("ok") is True and again.get("found") is False
                and again.get("deed") is None and again.get("case") is None
                and again.get("already_caught") is True
                and "already" in str(again.get("reason", ""))
                and marks_before == marks_after,
                f"again={again} marks {marks_before}->{marks_after}",
            )

    # C6: a miller on cooldown whose roll would hit is not accused (the roll path honours it).
    mill_cd = "probe_mill_water_cd"
    make_mill(mill_cd, own_sett, "Watermill")
    miller_cd = "probe_miller_cd"
    make_miller(miller_cd, "Wulf Miller", mill_cd, ["Greedy", "Deceitful", "Callous", "Arbitrary"])
    chance_cd = mc.false_measure_chance(int(temperament.values_of(conn, miller_cd).get("greed") or 0))
    cd_day = None
    for w_step in range(260, 400):
        cand_day = base_day + datetime.timedelta(days=7 * w_step)
        if mc.h01("false_measure", own_county, miller_cd, cand_day.toordinal() // 7) < chance_cd:
            cd_day = cand_day
            break
    if cd_day is not None:
        set_day_time(cd_day, 600)
        est_cd = econ.load(conn)
        est_cd.setdefault("deed_marks", {})[mc._cooldown_mark_key(miller_cd)] = cd_day.toordinal() - 3
        econ.save(conn, est_cd)
        locations[pid] = mill_cd
        res_cd = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_cd))
        check("C6 a miller on cooldown is not accused even in a week his roll would hit",
              res_cd.get("ok") is True and res_cd.get("found") is False
              and deeds.get(conn, f"deed_false_measure_{own_county}_{miller_cd}_w{cd_day.toordinal() // 7}") is None,
              str(res_cd))

    # F22: the miller's name in the state is a STRING (the client prints it), with `known` beside it
    st_m = mill_counter.state_for(conn, pid, mill_greedy)
    check("F22 state_for gives the miller's name as a string (never perceived_npc's dict) and `known`",
          isinstance((st_m.get("miller") or {}).get("name"), str)
          and bool(st_m["miller"]["name"]) and isinstance(st_m["miller"].get("known"), bool),
          str(st_m.get("miller")))

    # ---- D. Strange county short measure & tell-a-deed to the reeve ----------
    mill_strange = "probe_mill_strange"
    make_mill(mill_strange, other_sett, "Watermill")
    miller_strange = "probe_miller_strange"
    make_miller(miller_strange, "Edric Miller", mill_strange, ["Greedy", "Deceitful", "Callous", "Arbitrary"])
    reeve_strange = "probe_reeve_strange"
    insert_placeholder_char(
        conn,
        reeve_strange,
        "Reeve Leofric",
        datetime.date(1028, 4, 10),
        "Male",
        is_noble=False,
        roles=["Resident", "Reeve"],
        dynasty="",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
        {"c": reeve_strange, "s": other_sett},
    )
    # Ensure pid knows the strange county's soke lord by heraldry even on --raw-world
    if other_lord:
        name_knowledge.ensure_knows_name(conn, pid, other_lord, "seeded", 0)

    greed_st = int(temperament.values_of(conn, miller_strange).get("greed") or 0)
    chance_st = mc.false_measure_chance(greed_st)
    strange_day = None
    for w_step in range(260, 380):
        cand_day = base_day + datetime.timedelta(days=7 * w_step)
        w_idx = cand_day.toordinal() // 7
        if mc.h01("false_measure", other_county, miller_strange, w_idx) < chance_st:
            strange_day = cand_day
            break
    check("D0 deterministic hit week exists for strange-county miller", strange_day is not None)
    if strange_day is not None:
        set_day_time(strange_day, 600)
        locations[pid] = mill_strange
        st_res = trade_api.post_mill_measure(trade_api.MillMeasureBody(structure_id=mill_strange))
        w_st = strange_day.toordinal() // 7
        want_st_deed = f"deed_false_measure_{other_county}_{miller_strange}_w{w_st}"
        st_cases = rows(
            "MATCH (k:CaseNode) WHERE k.accused_id = $m RETURN k.id ORDER BY k.id",
            {"m": miller_strange},
        )
        check(
            "D1 strange-county short measure records & learns the deed via 'saw' with case=None and opens no hall case",
            st_res.get("ok") is True
            and st_res.get("found") is True
            and st_res.get("own_county") is False
            and st_res.get("deed") == want_st_deed
            and st_res.get("case") is None
            and deeds.via_of(conn, pid, want_st_deed) == "saw"
            and len(st_cases) == 0,
            f"res={st_res}, cases={st_cases}",
        )

        tellable = justice_api.tellable_deeds(conn, pid, [reeve_strange])
        tell_ids = [r["deed_id"] for r in tellable]
        told = justice_api.tell(conn, pid, want_st_deed, [reeve_strange])
        check(
            "D2 strange-county deed is tellable to the town's reeve via the tell-a-deed path",
            want_st_deed in tell_ids
            and told.get("ok") is True
            and reeve_strange in (told.get("learners") or []),
            f"tell_ids={tell_ids}, told={told}",
        )

    # ---- E. F4-BOOKS regressions: mill keeper gate, shop signs, lodging & dockmaster ----
    from db import known_places, lodging, passage, sea_lanes

    set_day_time(base_day, 600)
    est_e = econ.load(conn)
    econ.county(est_e, own_county)["stock"]["flour_sack"] = 2.0
    econ.county(est_e, other_county)["stock"]["flour_sack"] = 2.0
    econ.reprice_county(est_e, own_county)
    econ.reprice_county(est_e, other_county)
    econ.save(conn, est_e)

    # E1 (Item 2): town & county mill counters require a living, free, present miller
    cm_gate = "probe_mill_county_gate"
    cm_gate_rooms = make_county_landmark(cm_gate, "Watermill", "Watermill")
    check(
        "E1a keeperless town & county mills have no counter, no room_shop, and refuse flour trade",
        te.shop_of(conn, mill_empty, lord_cid=pid) is None
        and te.room_shop(conn, mill_empty, pid=pid) is None
        and te.counter_view(conn, pid, mill_empty).get("ok") is False
        and te.buy(conn, pid, mill_empty, "flour_peck").get("ok") is False
        and te.shop_of(conn, cm_gate, lord_cid=pid) is None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is None
        and te.counter_view(conn, pid, cm_gate).get("ok") is False
        and te.buy(conn, pid, cm_gate, "flour_peck").get("ok") is False,
    )

    m_gate = "probe_miller_gate"
    make_miller(m_gate, "Godwin Miller", cm_gate, ["Honest"])
    b_gate = te.buy(conn, pid, cm_gate, "flour_peck")
    check(
        "E1b once a living, free miller stands in the mill, its counter opens and sells flour",
        te.shop_of(conn, cm_gate, lord_cid=pid) is not None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is not None
        and te.counter_view(conn, pid, cm_gate).get("ok") is True
        and bool(b_gate.get("ok")),
        str(b_gate),
    )

    day_ord_e = base_day.toordinal()
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d",
                 {"c": m_gate, "d": day_ord_e + 5})
    gaol_closed = (
        te.shop_of(conn, cm_gate, lord_cid=pid) is None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is None
        and not te.counter_view(conn, pid, cm_gate).get("ok")
        and not te.buy(conn, pid, cm_gate, "flour_peck").get("ok")
        and not te.sell(conn, pid, cm_gate, b_gate["item_id"]).get("ok")
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0, c.outlawed = true",
                 {"c": m_gate})
    outlaw_closed = (
        te.shop_of(conn, cm_gate, lord_cid=pid) is None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is None
        and not te.counter_view(conn, pid, cm_gate).get("ok")
        and not te.buy(conn, pid, cm_gate, "flour_peck").get("ok")
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = false, c.is_dead = true",
                 {"c": m_gate})
    dead_closed = (
        te.shop_of(conn, cm_gate, lord_cid=pid) is None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is None
        and not te.counter_view(conn, pid, cm_gate).get("ok")
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": m_gate})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": m_gate})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": m_gate, "s": own_sett})
    away_closed = (
        te.shop_of(conn, cm_gate, lord_cid=pid) is None
        and te.room_shop(conn, cm_gate_rooms["floor"], pid=pid) is None
        and not te.counter_view(conn, pid, cm_gate).get("ok")
    )
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": m_gate})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": m_gate, "s": cm_gate})
    reopen_sell = te.sell(conn, pid, cm_gate, b_gate["item_id"])
    check(
        "E1c gaoled, outlawed, dead or absent miller closes the mill counter; returning reopens it",
        gaol_closed and outlaw_closed and dead_closed and away_closed and bool(reopen_sell.get("ok")),
        f"gaol={gaol_closed} outlaw={outlaw_closed} dead={dead_closed} away={away_closed} sell={reopen_sell}",
    )

    # E2 (Item 3): keeper-named shop signs mask to plain trade title until KNOWS_NAME; pictorial signs stay
    bakery_sid = "probe_bakery_sign"
    pf.create_full(
        conn,
        "LocationNode",
        {
            "id": bakery_sid,
            "name": "Bakery [1]",
            "title": "Dewi's Bakery",
            "type": "Structure",
            "blob": json.dumps({
                "charter_subcategory": "Bakery",
                "parent_settlement_id": other_sett,
            }),
        },
    )
    conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) CREATE (s)-[:CONTAINS]->(n)",
                 {"s": other_sett, "n": bakery_sid})
    baker_cid = "probe_baker_dewi"
    insert_placeholder_char(conn, baker_cid, "Dewi Baker", datetime.date(1030, 5, 1), "Male",
                            is_noble=False, roles=["Resident", "Baker"], dynasty="")
    conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) CREATE (c)-[:LOCATED_IN]->(n)",
                 {"c": baker_cid, "n": bakery_sid})

    bv_unmet = te.counter_view(conn, pid, bakery_sid)
    brs_unmet = te.room_shop(conn, bakery_sid, pid=pid)
    conn.execute("MATCH (n:LocationNode {id: $n}) SET n.title = $t",
                 {"n": bakery_sid, "t": "Widow Fletcher's"})
    widow_sign = te.room_shop(conn, bakery_sid, pid=pid)["sign"]
    conn.execute("MATCH (n:LocationNode {id: $n}) SET n.title = $t",
                 {"n": bakery_sid, "t": "Marsh and Sons, Bakers"})
    family_sign = te.room_shop(conn, bakery_sid, pid=pid)["sign"]
    conn.execute("MATCH (n:LocationNode {id: $n}) SET n.title = $t",
                 {"n": bakery_sid, "t": "Dewi's Bakery"})
    check(
        "E2a keeper-built shop signs mask to 'the bakery' before KNOWS_NAME and leak no name",
        bv_unmet.get("ok") is True
        and bv_unmet["shop"]["sign"] == "the bakery"
        and brs_unmet["sign"] == "the bakery"
        and widow_sign == "the bakery"
        and family_sign == "the bakery"
        and "Dewi" not in json.dumps(bv_unmet) + json.dumps(brs_unmet),
        f"bv={bv_unmet.get('shop')} brs={brs_unmet} widow={widow_sign} fam={family_sign}",
    )

    name_knowledge.ensure_knows_name(conn, pid, baker_cid, "probe", 1)
    bv_met = te.counter_view(conn, pid, bakery_sid)
    brs_met = te.room_shop(conn, bakery_sid, pid=pid)

    tailor_sid = "probe_tailor_needle"
    pf.create_full(
        conn,
        "LocationNode",
        {
            "id": tailor_sid,
            "name": "Tailor",
            "title": "The Gilded Needle",
            "type": "Structure",
            "blob": json.dumps({
                "charter_subcategory": "Tailor",
                "parent_settlement_id": other_sett,
            }),
        },
    )
    conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) CREATE (s)-[:CONTAINS]->(n)",
                 {"s": other_sett, "n": tailor_sid})
    tailor_cid = "probe_tailor_unmet"
    insert_placeholder_char(conn, tailor_cid, "Maud Tailor", datetime.date(1031, 5, 1), "Female",
                            is_noble=False, roles=["Resident", "Tailor"], dynasty="")
    conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) CREATE (c)-[:LOCATED_IN]->(n)",
                 {"c": tailor_cid, "n": tailor_sid})
    tv_unmet = te.counter_view(conn, pid, tailor_sid)
    trs_unmet = te.room_shop(conn, tailor_sid, pid=pid)
    check(
        "E2b once KNOWS_NAME exists the keeper sign shows; a non-person pictorial sign stays unmasked",
        bv_met["shop"]["sign"] == "Dewi's Bakery"
        and brs_met["sign"] == "Dewi's Bakery"
        and not name_knowledge.knows_name(conn, pid, tailor_cid)
        and tv_unmet["shop"]["sign"] == "The Gilded Needle"
        and trs_unmet["sign"] == "The Gilded Needle",
        f"bv_met={bv_met.get('shop')} tv={tv_unmet.get('shop')} trs={trs_unmet}",
    )

    # E3 (Items 6a & 6c): lodging.halt_line and sign_known across planner & lodging views
    known_places.ensure_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")
    own_towns = sorted(
        rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
             "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id",
             {"c": own_county}),
        key=lambda r: (0 if r[1] == "Settlement" else 1, r[0]),
    )
    other_towns = sorted(
        rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
             "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id",
             {"c": other_county}),
        key=lambda r: (0 if r[1] == "Settlement" else 1, r[0]),
    )
    own_sv = None
    for ot_id, _ot_type in own_towns:
        own_sv = lodging.stop_view(conn, {"type": "settlement", "poi_id": ot_id}, 1, party=[pid])
        if own_sv is not None:
            break
    st_town, st_inn = None, None
    for st_id, _st_type in other_towns:
        cand_inn = lodging.materialise_halt(conn, {"type": "settlement", "poi_id": st_id})
        if cand_inn:
            st_town, st_inn = st_id, cand_inn
            break
    check("E3a own-realm town lodging view marks sign_known=True; strange town has an inn",
          (own_sv is None or own_sv.get("sign_known") is True) and st_inn is not None,
          f"own_sv={own_sv} st_inn={st_inn}")
    if st_inn:
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
        sv0 = lodging.stop_view(
            conn, {"type": "settlement", "poi_id": st_town, "lodging": "lord_private"}, 1, party=[pid]
        )
        stop_h = {"type": "settlement", "poi_id": st_town, "lodging": "lord_private"}
        j_h = {"char_id": pid, "party": {"leader": pid, "companions": [], "knights": [], "guards": []}}
        rec_h = lodging.lodge_party_at_halt(conn, j_h, stop_h, lodging.now_abs(conn))
        hl0 = lodging.halt_line(rec_h)
        vv0 = lodging.vignette_view(conn, j_h, stop_h, lodging.now_abs(conn))
        inn_rm = rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"s": st_inn},
        )[0][0]
        rc0 = lodging.room_context(conn, pid, inn_rm)
        locations[pid] = inn_rm
        vr0 = trade_api.get_venue_rooms(st_inn)
        kind_phrase = lodging._inn_kind_word(rec_h.get("kind"))
        check(
            "E3b unlearned strange-town inn masks halt_line to kind and sets sign_known=False on all views",
            bool(rec_h.get("sign_name"))
            and rec_h.get("sign_known") is False
            and rec_h["sign_name"] not in hl0
            and kind_phrase in hl0
            and sv0.get("sign_known") is False
            and vv0.get("sign_known") is False
            and (rc0.get("venue") or {}).get("sign_known") is False
            and vr0.get("sign_known") is False,
            f"hl0={hl0!r} sign={rec_h.get('sign_name')!r} sv0={sv0.get('sign_known')} "
            f"vv0={vv0.get('sign_known')} rc0={rc0.get('venue')} vr0={vr0.get('sign_known')}",
        )

        known_places.learn_structure(conn, pid, st_inn, "sign")
        sv1 = lodging.stop_view(
            conn, {"type": "settlement", "poi_id": st_town, "lodging": "lord_private"}, 1, party=[pid]
        )
        hl1 = lodging.halt_line(rec_h)
        vv1 = lodging.vignette_view(conn, j_h, stop_h, lodging.now_abs(conn))
        rc1 = lodging.room_context(conn, pid, inn_rm)
        vr1 = trade_api.get_venue_rooms(st_inn)
        check(
            "E3c once strange-town inn is learned in known_places, halt_line names its sign and sign_known=True",
            rec_h["sign_name"] in hl1
            and sv1.get("sign_known") is True
            and vv1.get("sign_known") is True
            and (rc1.get("venue") or {}).get("sign_known") is True
            and vr1.get("sign_known") is True,
            f"hl1={hl1!r} sv1={sv1.get('sign_known')} vv1={vv1.get('sign_known')}",
        )

    # E4 (Item 6b): passage.options masks unmet dockmaster to 'the dockmaster' with {id, name, known}
    real_ports = sea_lanes.ports(conn)
    orig_ports_fn = passage.sea_lanes.ports
    try:
        if real_ports:
            port_sid = sorted(real_ports)[0]
        else:
            port_sid = other_sett
            passage.sea_lanes.ports = lambda _c: {
                port_sid: {"rank": "City", "county": other_county, "component": 0}
            }
        docks_sid = "probe_docks_mask"
        pf.create_full(
            conn,
            "LocationNode",
            {
                "id": docks_sid,
                "name": "Wharf & Docks",
                "type": "Structure",
                "blob": json.dumps({
                    "charter_category": "Function",
                    "charter_subcategory": "Docks",
                    "parent_settlement_id": port_sid,
                }),
            },
        )
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) CREATE (s)-[:CONTAINS]->(n)",
                     {"s": port_sid, "n": docks_sid})
        dm_cid = "probe_dockmaster_mask"
        insert_placeholder_char(conn, dm_cid, "Wulfric Dockmaster", datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident", "Dockmaster"], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) CREATE (c)-[:LOCATED_IN]->(n)",
                     {"c": dm_cid, "n": docks_sid})
        locations[pid] = docks_sid
        po_unmet = passage.options(conn, pid, structure_id=docks_sid, spot=docks_sid)
        name_knowledge.ensure_knows_name(conn, pid, dm_cid, "probe", 1)
        po_met = passage.options(conn, pid, structure_id=docks_sid, spot=docks_sid)
        check(
            "E4 passage.options masks unmet dockmaster to {id, name: 'the dockmaster', known: False} "
            "and reveals his name once KNOWS_NAME exists",
            po_unmet.get("master") == {"id": dm_cid, "name": "the dockmaster", "known": False}
            and "Wulfric" not in json.dumps(po_unmet.get("master"))
            and po_met.get("master") == {"id": dm_cid, "name": "Wulfric Dockmaster", "known": True},
            f"unmet={po_unmet.get('master')} met={po_met.get('master')}",
        )
    finally:
        passage.sea_lanes.ports = orig_ports_fn
        locations[pid] = None

    return None


if __name__ == "__main__":
    sys.exit(main())
