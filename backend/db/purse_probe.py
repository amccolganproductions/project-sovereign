"""The ONE coin primitive and the ONE price function (Living Inn epic, phase F).

db/purse.py, db/trade_catalog.SERVICES / price_of, and the four plain coin
sites migrated onto purse.

P1-P3   char -> char, char -> None (coin leaves), None -> char (coin enters)
P4      char -> till and till -> char: only blob['shop']['till'] moves, every
        other blob key is untouched; an unopened shop moves nothing
P5      char -> title and title -> char: gold + exactly ONE LedgerNode in the
        shape treasury_move and justice_engine._fine_to_title write; the
        replay key; sequence ids
P6      a short purse: partial False moves nothing, partial True moves what
        there is; never below 0; missing endpoints burn no coin; pay()
P7      SERVICES / price_of: determinism, the max(1, ...) floor, the grade and
        gentry multipliers, food vs lodging class, GOODS untouched
S1      travel_events._gold_of / _spend against the old CASE clamp
S2      travel_api.travel_continue's inn supper, through the real endpoint
S3      trade_engine buy / sell / stand_round against the old formulas
S4      dialogue_actions._give_gold: the old clamp, the old return, GOLD_MOVES

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe purse_probe
"""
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

from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="purse_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "purse_probe"))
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
    from db import finance_engine as fe
    from db import purse
    from db import trade_catalog as tc
    fe.ensure_schema(conn)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    # ----- fixtures -------------------------------------------------------
    def mkchar(cid, gold, roles=None):
        probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g, "
                     "roles: $r})", {"id": cid, "g": int(gold),
                                      "r": roles or ["Peasant"]})

    def gold(cid):
        r = one("MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)",
                {"i": cid})
        return None if r is None else int(r[0])

    def tgold(tid):
        r = one("MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold, 0)",
                {"i": tid})
        return None if r is None else int(r[0])

    def set_gold(cid, g):
        conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g",
                     {"i": cid, "g": int(g)})

    def ledgers(tid):
        return rows("MATCH (l:LedgerNode) WHERE l.title_id = $t RETURN l.id, "
                    "l.title_id, l.day, l.kind, l.net, l.lines ORDER BY l.id",
                    {"t": tid})

    def blob_of(sid):
        r = one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": sid})
        return json.loads(r[0]) if r and r[0] else None

    pid = ph.world_ids(conn)[0]
    for cid, g in (("purse_a", 100), ("purse_b", 10), ("purse_poor", 3),
                   ("purse_z", 0)):
        mkchar(cid, g)
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: 'purse_title', name: 'Purse "
                 "County', tier: 'County', gold: 500})")

    # ----- P1-P3: the three plain moves ----------------------------------
    moved = purse.transfer(conn, ("char", "purse_a"), ("char", "purse_b"),
                           30, "test")
    check("P1 char -> char moves the sum and returns it",
          moved == 30 and gold("purse_a") == 70 and gold("purse_b") == 40,
          f"moved={moved} a={gold('purse_a')} b={gold('purse_b')}")

    moved = purse.transfer(conn, ("char", "purse_a"), None, 20, "a supper")
    check("P2 char -> None: coin leaves the world, nobody else gains",
          moved == 20 and gold("purse_a") == 50 and gold("purse_b") == 40,
          f"moved={moved} a={gold('purse_a')} b={gold('purse_b')}")

    moved = purse.transfer(conn, None, ("char", "purse_b"), 15, "found")
    check("P3 None -> char: coin enters the world",
          moved == 15 and gold("purse_b") == 55 and gold("purse_a") == 50,
          f"moved={moved} b={gold('purse_b')}")
    check("P3b both endpoints None moves nothing",
          purse.transfer(conn, None, None, 5, "nothing") == 0)

    # ----- P4: the till ----------------------------------------------------
    shop_blob = {"charter_subcategory": "Inn",
                 "parent_settlement_id": "nowhere",
                 "shop": {"till": 50, "stock": {"ale_gallon": 3, "loaf": 0},
                          "week": 7, "haggle": {"day": 4, "buy": 0.85}},
                 "rounds": {"day": 3}, "unrelated": {"keep": [1, 2, 3]}}
    probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: 'purse_shop', name: 'Purse "
                 "Inn', type: 'Structure', blob: $b})",
                 {"b": json.dumps(shop_blob)})
    moved = purse.transfer(conn, ("char", "purse_a"), ("till", "purse_shop"),
                           25, "a round")
    after = blob_of("purse_shop")
    expect = json.loads(json.dumps(shop_blob))
    expect["shop"]["till"] = 75
    check("P4 char -> till: the till rises, EVERY other blob key is untouched",
          moved == 25 and after == expect and gold("purse_a") == 25,
          f"moved={moved} a={gold('purse_a')} blob={after}")

    moved = purse.transfer(conn, ("till", "purse_shop"), ("char", "purse_z"),
                           10, "change")
    expect["shop"]["till"] = 65
    check("P4b till -> char debits the till and pays the character",
          moved == 10 and blob_of("purse_shop") == expect
          and gold("purse_z") == 10, f"moved={moved} blob={blob_of('purse_shop')}")

    moved = purse.transfer(conn, ("till", "purse_shop"), ("char", "purse_z"),
                           500, "too much")
    check("P4c an over-asked till moves nothing (partial False)",
          moved == 0 and blob_of("purse_shop") == expect and gold("purse_z") == 10)
    moved = purse.transfer(conn, ("till", "purse_shop"), ("char", "purse_z"),
                           500, "all of it", partial=True)
    expect["shop"]["till"] = 0
    check("P4d partial drains the till to exactly 0, never below",
          moved == 65 and blob_of("purse_shop") == expect
          and gold("purse_z") == 75, f"moved={moved}")

    probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: 'purse_closed', name: 'Closed', "
                 "type: 'Structure', blob: $b})",
                 {"b": json.dumps({"charter_subcategory": "Inn"})})
    a0 = gold("purse_a")
    moved = purse.transfer(conn, ("char", "purse_a"), ("till", "purse_closed"),
                           5, "to a shop never opened")
    check("P4e an unopened shop has no till: nothing moves, no coin burnt",
          moved == 0 and gold("purse_a") == a0
          and blob_of("purse_closed") == {"charter_subcategory": "Inn"})
    moved = purse.transfer(conn, ("char", "purse_a"), ("till", "purse_no_such"),
                           5, "to no building")
    check("P4f a missing structure moves nothing", moved == 0
          and gold("purse_a") == a0)

    # ----- P5: the title and its ledger ----------------------------------
    day_ord = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    day_ord = (day_ord.date() if hasattr(day_ord, "date") else day_ord).toordinal()
    set_gold("purse_a", 200)
    moved = purse.transfer(conn, ("char", "purse_a"), ("title", "purse_title"),
                           40, "paid into the coffers")
    led = ledgers("purse_title")
    check("P5 char -> title: gold moves and exactly ONE LedgerNode is written",
          moved == 40 and tgold("purse_title") == 540 and gold("purse_a") == 160
          and len(led) == 1, f"moved={moved} led={led}")
    row = led[0] if led else None
    lines = json.loads(row[5]) if row else None
    check("P5b the ledger has the shape treasury_move / _fine_to_title write",
          row is not None
          and row[0] == f"led|purse_title|{day_ord}|purse|1"
          and row[1] == "purse_title" and row[2] == day_ord
          and row[3] == "purse" and row[4] == 40
          and lines == [{"label": "paid into the coffers", "amount": 40}],
          f"{row}")

    # Compare against the two existing writers, field by field.
    from db import justice_engine as je
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 100", {"p": pid})
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: 'purse_title2', name: 'Shape "
                 "Shire', tier: 'County', gold: 50})")
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode "
                 "{id: 'purse_title2'}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"p": pid})
    from db import treasury_chest as _tc_p
    _top_p = fe.top_title_id(conn, pid, is_player=True) or "purse_title2"
    _tr_p = _tc_p.treasury_room_for_title(conn, pid, _top_p)
    _tr_loc = _tr_p.get("room_id") or _tr_p.get("fort_id")
    _prev_loc = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    if _tr_loc and not _tr_p.get("player_here"):
        conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"p": pid, "l": _tr_loc})
    try:
        tm = fe.treasury_move(conn, pid, "purse_title2", "deposit", 5)
    finally:
        if _tr_loc and not _tr_p.get("player_here") and _prev_loc:
            conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
            conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"p": pid, "l": _prev_loc[0][0]})
    je._fine_to_title(conn, "purse_title2", 7, "purse_case", day_ord, "a wite")
    tm_tid = tm.get("title_id") or _top_p
    tm_row = next((r for r in reversed(ledgers(tm_tid)) if r[3] == "deposit" and r[2] == day_ord), None)
    # Finances II: _fine_to_title writes through purse.transfer itself, so
    # the fine is a `purse` row keyed by the case id, labelled by the caller.
    fine_row = next((r for r in ledgers("purse_title2")
                     if r[3] == "purse" and r[0].endswith("|purse_case")), None)

    def shape(r):
        parts = r[0].split("|")
        ls = json.loads(r[5])
        return (len(parts), parts[0], parts[1], parts[2],
                isinstance(r[2], int), isinstance(r[4], int),
                isinstance(ls, list) and all(isinstance(x, dict)
                                             and set(x) == {"label", "amount"}
                                             for x in ls))
    mine = shape(row) if row else None
    check("P5c same id arity, prefix, title, day, field types, line keys as "
          "treasury_move's ledger",
          tm.get("ok") and tm_row and mine
          and mine[:2] == shape(tm_row)[:2]
          and mine[4:] == shape(tm_row)[4:]
          and mine[2] == "purse_title" and mine[3] == str(day_ord),
          f"mine={mine} tm={tm_row and shape(tm_row)}")
    check("P5d a gain is signed + from the title's side, like a fine",
          fine_row and fine_row[4] == 7 and row and row[4] == 40
          and json.loads(fine_row[5])[0]["amount"] == 7
          and lines[0]["amount"] == 40)

    moved = purse.transfer(conn, ("char", "purse_a"), ("title", "purse_title"),
                           10, "again, same day")
    led = ledgers("purse_title")
    check("P5e a second transfer the same day takes the next sequence id",
          moved == 10 and len(led) == 2
          and sorted(r[0] for r in led) == [f"led|purse_title|{day_ord}|purse|1",
                                            f"led|purse_title|{day_ord}|purse|2"])

    moved = purse.transfer(conn, ("title", "purse_title"), ("char", "purse_b"),
                           100, "stipend")
    led = ledgers("purse_title")
    last = [r for r in led if r[0].endswith("|3")]
    check("P5f title -> char debits the title, ledger net is negative",
          moved == 100 and tgold("purse_title") == 450
          and gold("purse_b") == 155 and len(led) == 3
          and last and last[0][4] == -100
          and json.loads(last[0][5]) == [{"label": "stipend", "amount": -100}],
          f"moved={moved} t={tgold('purse_title')} led={led}")

    t0, a0, n0 = tgold("purse_title"), gold("purse_a"), len(ledgers("purse_title"))
    m1 = purse.transfer(conn, ("char", "purse_a"), ("title", "purse_title"),
                        5, "keyed", key="case-1")
    m2 = purse.transfer(conn, ("char", "purse_a"), ("title", "purse_title"),
                        5, "keyed", key="case-1")
    ids = [r[0] for r in ledgers("purse_title")]
    check("P5g a keyed transfer is replay-safe: the second moves nothing",
          m1 == 5 and m2 == 0 and tgold("purse_title") == t0 + 5
          and gold("purse_a") == a0 - 5 and len(ids) == n0 + 1
          and f"led|purse_title|{day_ord}|purse|case-1" in ids,
          f"m1={m1} m2={m2} ids={ids}")

    big = purse.transfer(conn, ("title", "purse_title"), ("char", "purse_b"),
                         10 ** 6, "more than the coffers hold")
    check("P5h a title cannot go below 0 either; a refused move writes no ledger",
          big == 0 and tgold("purse_title") == t0 + 5
          and len(ledgers("purse_title")) == n0 + 1)

    # ----- P6: short purses, missing endpoints, pay() ---------------------
    b0 = gold("purse_b")
    moved = purse.transfer(conn, ("char", "purse_poor"), ("char", "purse_b"),
                           5, "beyond his means")
    check("P6 an uncovered sum moves NOTHING with partial=False",
          moved == 0 and gold("purse_poor") == 3 and gold("purse_b") == b0)
    moved = purse.transfer(conn, ("char", "purse_poor"), ("char", "purse_b"),
                           5, "all he has", partial=True)
    check("P6b partial=True moves what there is",
          moved == 3 and gold("purse_poor") == 0 and gold("purse_b") == b0 + 3)
    moved = purse.transfer(conn, ("char", "purse_poor"), None, 1, "nothing left",
                           partial=True)
    check("P6c an empty purse stays at 0 and moves 0",
          moved == 0 and gold("purse_poor") == 0)
    conn.execute("MATCH (c:Character {id: 'purse_z'}) SET c.gold = NULL")
    moved = purse.transfer(conn, ("char", "purse_z"), None, 4, "null gold",
                           partial=True)
    check("P6d a NULL purse reads as 0 and moves 0",
          moved == 0 and purse.balance(conn, ("char", "purse_z")) == 0)
    a0 = gold("purse_a")
    moved = purse.transfer(conn, ("char", "purse_a"), ("char", "purse_ghost"),
                           5, "to nobody")
    check("P6e a missing DESTINATION burns no coin", moved == 0
          and gold("purse_a") == a0)
    b0 = gold("purse_b")
    moved = purse.transfer(conn, ("char", "purse_ghost"), ("char", "purse_b"),
                           5, "from nobody", partial=True)
    check("P6f a missing SOURCE mints no coin", moved == 0 and gold("purse_b") == b0)
    check("P6g zero and negative sums move nothing",
          purse.transfer(conn, ("char", "purse_a"), None, 0, "x") == 0
          and purse.transfer(conn, ("char", "purse_a"), None, -7, "x") == 0
          and gold("purse_a") == a0)
    try:
        purse.transfer(conn, ("wallet", "x"), None, 1, "bad kind")
        bad = False
    except ValueError:
        bad = True
    check("P6h an unknown endpoint kind is refused loudly", bad)

    a0, b0 = gold("purse_a"), gold("purse_b")
    paid = purse.pay(conn, "purse_a", 6, why="a drink")
    paid2 = purse.pay(conn, "purse_a", 4, to=("char", "purse_b"), why="a debt")
    paid3 = purse.pay(conn, "purse_poor", 9, why="a feast", partial=True)
    paid4 = purse.pay(conn, "purse_a", 10 ** 6, why="a kingdom")
    check("P6i pay(): to None, to an endpoint, partial, and an uncovered sum",
          paid == 6 and paid2 == 4 and paid3 == 0 and paid4 == 0
          and gold("purse_a") == a0 - 10 and gold("purse_b") == b0 + 4,
          f"{paid} {paid2} {paid3} {paid4}")
    check("P6j balance() reads each kind of holder",
          purse.balance(conn, ("char", "purse_b")) == gold("purse_b")
          and purse.balance(conn, ("title", "purse_title")) == tgold("purse_title")
          and purse.balance(conn, ("till", "purse_shop")) == 0
          and purse.balance(conn, ("till", "purse_closed")) == 0
          and purse.balance(conn, ("char", "purse_ghost")) == 0
          and purse.balance(conn, None) == 0)

    # ----- P7: SERVICES and price_of -------------------------------------
    spec = {"ale_cup": (1, tc.CLS_FOOD), "wine_cup": (2, tc.CLS_FOOD),
            "mead_cup": (2, tc.CLS_FOOD), "dram": (3, tc.CLS_FOOD),
            "pottage": (1, tc.CLS_FOOD), "roast": (4, tc.CLS_FOOD),
            "supper": (2, tc.CLS_FOOD), "bed_loft": (1, tc.CLS_LODGING),
            "room_private": (3, tc.CLS_LODGING),
            "room_best": (6, tc.CLS_LODGING)}
    check("P7 SERVICES holds exactly the ten inn services, base pence and class",
          set(tc.SERVICES) == set(spec)
          and all(tc.SERVICES[k][1] == v[0] and tc.SERVICES[k][2] == v[1]
                  and isinstance(tc.SERVICES[k][1], int)
                  and isinstance(tc.SERVICES[k][0], str)
                  for k, v in spec.items()))
    check("P7b SERVICES stays apart from GOODS (no shared key, GOODS intact)",
          not (set(tc.SERVICES) & set(tc.GOODS))
          and tc.GOODS["ale_gallon"] == ("Ale, a gallon", 1, tc.CLS_FOOD)
          and tc.good_price("sword") == 84
          and all(v[2] != tc.CLS_LODGING for v in tc.GOODS.values()))
    check("P7c CLS_LODGING is its own class and GENTRY_MULT is 1.5",
          tc.CLS_LODGING == "lodging" and tc.GENTRY_MULT == 1.5)

    def expected(key, county, qk, wm=1.0, gm=1.0, gentry=False):
        base, cls = spec[key]
        f = tc.local_factor(county, cls, qk, wm)
        raw = base * f * gm * (1.5 if gentry else 1.0)
        return max(1, int(round(raw)))

    combos = []
    for key in spec:
        for county in ("c_alpha", "c_beta", "c_gamma"):
            for qk in ("1066Q0", "1066Q3"):
                for wm in (0.7, 1.0, 1.6):
                    for gm in (0.5, 1.0, 2.5):
                        for gentry in (False, True):
                            combos.append((key, county, qk, wm, gm, gentry))
    bad = [c for c in combos
           if tc.price_of(c[0], c[1], c[2], c[3], c[4], c[5]) != expected(*c)]
    check(f"P7d price_of == base x local_factor x grade x gentry, "
          f"{len(combos)} combinations", not bad, f"{bad[:2]}")
    check("P7e price_of is deterministic and returns an int",
          all(tc.price_of("roast", "c_alpha", "1066Q1", 1.2, 1.5, True)
              == tc.price_of("roast", "c_alpha", "1066Q1", 1.2, 1.5, True)
              for _ in range(3))
          and isinstance(tc.price_of("roast", "c_alpha", "1066Q1"), int))
    check("P7f price_of never drops below 1d, however low the grade",
          all(tc.price_of(k, "c_alpha", "1066Q1", 1.0, 0.01) == 1
              for k in spec)
          and tc.price_of("ale_cup", "c_alpha", "1066Q1", 0.5, 0.0) == 1)
    check("P7g defaults: wealth 1.0, grade 1.0, no gentry",
          all(tc.price_of(k, "c_beta", "1066Q2")
              == tc.price_of(k, "c_beta", "1066Q2", 1.0, 1.0, False)
              for k in spec))
    best = tc.price_of("room_best", "c_beta", "1066Q2", 1.0, 4.0)
    plain = tc.price_of("room_best", "c_beta", "1066Q2", 1.0, 1.0)
    gent = tc.price_of("room_best", "c_beta", "1066Q2", 1.0, 4.0, True)
    check("P7h a grade of 4 asks about four times the price; gentry adds half",
          best >= 3 * plain and gent > best
          and abs(gent - round(best * 1.5)) <= 1, f"{plain} {best} {gent}")
    check("P7i lodging takes NO wealth bias; food does",
          tc.local_factor("c_beta", tc.CLS_LODGING, "1066Q2", 2.0)
          == tc.local_factor("c_beta", tc.CLS_LODGING, "1066Q2", 1.0)
          and tc.local_factor("c_beta", tc.CLS_FOOD, "1066Q2", 2.0)
          != tc.local_factor("c_beta", tc.CLS_FOOD, "1066Q2", 1.0))
    try:
        tc.price_of("no_such_service", "c", "q")
        raised = False
    except KeyError:
        raised = True
    check("P7j an unknown service key raises KeyError (like good_price)", raised)

    # ----- S1: travel_events ----------------------------------------------
    from db import travel_events as tev
    cases = [(100, 30), (100, 100), (100, 101), (50, 500), (0, 5), (7, 1)]
    mism = []
    for i, (g0, amt) in enumerate(cases):
        new_id, old_id = f"purse_s1n{i}", f"purse_s1o{i}"
        mkchar(new_id, g0)
        mkchar(old_id, g0)
        tev._spend(conn, new_id, amt)
        # The OLD statement, verbatim, on a twin.
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = "
                     "CASE WHEN c.gold - $g < 0 THEN 0 ELSE c.gold - $g END",
                     {"id": old_id, "g": int(amt)})
        if gold(new_id) != gold(old_id):
            mism.append((g0, amt, gold(new_id), gold(old_id)))
    check("S1 travel_events._spend == the old CASE clamp over a table of purses",
          not mism, str(mism))
    mkchar("purse_s1x", 41)
    conn.execute("MATCH (c:Character {id: 'purse_s1n0'}) SET c.gold = NULL")
    check("S1b _gold_of: the purse, 0 for NULL, 0 for a missing soul",
          tev._gold_of(conn, "purse_s1x") == 41
          and tev._gold_of(conn, "purse_s1n0") == 0
          and tev._gold_of(conn, "purse_nobody") == 0)
    tev._spend(conn, "purse_nobody", 5)        # the old MATCH-nothing no-op
    check("S1c _spend on a missing soul is a quiet no-op", True)

    # ----- S3: trade_engine -----------------------------------------------
    from db import trade_engine as te
    srow = one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
               "OR s.type = 'Village' RETURN s.id ORDER BY s.id")
    settlement = srow[0] if srow else None
    probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: 'purse_tavern', name: 'Purse "
                 "Tavern', type: 'Structure', blob: $b})",
                 {"b": json.dumps({"charter_subcategory": "Tavern",
                                   "parent_settlement_id": settlement})})
    mkchar("purse_keeper", 5, ["Tavern Keeper"])
    conn.execute("MATCH (c:Character {id: 'purse_keeper'}), (n:LocationNode "
                 "{id: 'purse_tavern'}) CREATE (c)-[:LOCATED_IN]->(n)")
    ctxt = te.shop_of(conn, "purse_tavern", lord_cid=pid)
    check("S3 the synthetic tavern opens a counter",
          bool(ctxt) and ctxt["shop"]["till"] > 0 and ctxt["subcat"] == "Tavern")
    set_gold(pid, 2400)
    till0 = te.shop_of(conn, "purse_tavern")["shop"]["till"]
    # Commodities P3 (167391cb) + gentry recognition (5e2de96f): te.buy prices
    # through shop_of(..., lord_cid=pid), applying the gentry markup to the
    # floored common retail price.
    price = max(1, int(round(te._retail_list_price(ctxt, "ale_gallon") * ctxt["haggle_buy"])))
    p0 = gold(pid)
    r = te.buy(conn, pid, "purse_tavern", "ale_gallon")
    after_ctxt = te.shop_of(conn, "purse_tavern")
    check("S3b buy: purse - price, till + price, stock - 1 (the old arithmetic)",
          r.get("ok") and gold(pid) == p0 - price
          and after_ctxt["shop"]["till"] == till0 + price
          and after_ctxt["shop"]["stock"]["ale_gallon"]
          == ctxt["shop"]["stock"]["ale_gallon"] - 1
          and r.get("paid_d") == price,
          f"{r} purse {p0}->{gold(pid)} till {till0}->{after_ctxt['shop']['till']}")
    ctxt = te.shop_of(conn, "purse_tavern")
    row_i = one("MATCH (i:ItemNode {id: $i}) RETURN i.name, "
                "coalesce(i.value, 0), i.blob", {"i": r["item_id"]})
    offer, why = te._offer_for(conn, ctxt, r["item_id"], row_i[0],
                               int(row_i[1]), row_i[2])
    till1 = ctxt["shop"]["till"]
    p1 = gold(pid)
    rs = te.sell(conn, pid, "purse_tavern", r["item_id"])
    want = min(offer, till1)
    check("S3c sell: purse + min(offer, till), till - that (the old arithmetic)",
          rs.get("ok") and gold(pid) == p1 + want
          and te.shop_of(conn, "purse_tavern")["shop"]["till"] == till1 - want
          and rs.get("paid_d") == want,
          f"{rs} offer={offer} purse {p1}->{gold(pid)}")
    # a short till pays what it has: the till's own clamp is untouched
    cx = te.shop_of(conn, "purse_tavern")
    cx["shop"]["till"] = 1
    cx["blob"]["shop"] = cx["shop"]
    te._save_blob(conn, "purse_tavern", cx["blob"])
    r2 = te.buy(conn, pid, "purse_tavern", "ale_gallon")       # till 1 + price
    cx = te.shop_of(conn, "purse_tavern")
    cx["shop"]["till"] = 1
    cx["blob"]["shop"] = cx["shop"]
    te._save_blob(conn, "purse_tavern", cx["blob"])
    p2 = gold(pid)
    rs2 = te.sell(conn, pid, "purse_tavern", r2["item_id"])
    check("S3d a till of 1d pays 1d, and the purse gets exactly that",
          rs2.get("ok") and rs2.get("paid_d") == 1 and gold(pid) == p2 + 1,
          f"{rs2} {p2}->{gold(pid)}")
    # a purse that cannot meet the price is refused BEFORE any coin moves
    set_gold(pid, 0)
    cx = te.shop_of(conn, "purse_tavern")
    t_before = cx["shop"]["till"]
    r3 = te.buy(conn, pid, "purse_tavern", "ale_gallon")
    check("S3e an empty purse buys nothing: refused, purse 0, till unchanged",
          not r3.get("ok") and gold(pid) == 0
          and te.shop_of(conn, "purse_tavern")["shop"]["till"] == t_before)

    # stand_round: patrons are commoners LOCATED_IN the building
    for i in range(5):
        cid = f"purse_patron{i}"
        mkchar(cid, 4)
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode "
                     "{id: 'purse_tavern'}) CREATE (c)-[:LOCATED_IN]->(n)",
                     {"c": cid})
    set_gold(pid, 500)
    cx = te.shop_of(conn, "purse_tavern")
    heads = len(set(r[0] for r in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: 'purse_tavern'}) "
        "RETURN c.id, coalesce(c.is_noble, false)") if r[0] != pid and not r[1]))
    cost = min(tc.ROUND_CAP_PENCE, tc.ROUND_PENCE_PER_HEAD * heads)
    t_b, p_b = cx["shop"]["till"], gold(pid)
    rr = te.stand_round(conn, pid, "purse_tavern")
    check("S3f stand_round: purse - cost, till + cost, cost = min(cap, heads x 1d)",
          rr.get("ok") and rr.get("cost_d") == cost and gold(pid) == p_b - cost
          and te.shop_of(conn, "purse_tavern")["shop"]["till"] == t_b + cost,
          f"{rr} heads={heads} cost={cost} purse {p_b}->{gold(pid)}")
    p_c = gold(pid)
    rr2 = te.stand_round(conn, pid, "purse_tavern")
    check("S3g the second round the same day is refused and costs nothing",
          not rr2.get("ok") and gold(pid) == p_c)

    # ----- S4: dialogue_actions._give_gold ---------------------------------
    import dialogue_actions as dax
    mkchar("purse_g1", 40)
    mkchar("purse_g2", 5)
    dax.GOLD_MOVES.clear()
    moved = dax._give_gold(conn, "purse_g1", "purse_g2", 15)
    check("S4 _give_gold: moves the sum, returns it, logs ONE GOLD_MOVES row",
          moved == 15 and gold("purse_g1") == 25 and gold("purse_g2") == 20
          and list(dax.GOLD_MOVES) == [("purse_g1", "purse_g2", 15)],
          f"{moved} {list(dax.GOLD_MOVES)}")
    dax.GOLD_MOVES.clear()
    have = gold("purse_g1")
    moved = dax._give_gold(conn, "purse_g1", "purse_g2", 999)
    want = max(0, min(999, have))          # the old clamp, verbatim
    check("S4b _give_gold clamps to what the giver has (old: min(amount, have))",
          moved == want == have and gold("purse_g1") == 0
          and gold("purse_g2") == 20 + have
          and list(dax.GOLD_MOVES) == [("purse_g1", "purse_g2", have)])
    dax.GOLD_MOVES.clear()
    g2 = gold("purse_g2")
    moved = dax._give_gold(conn, "purse_g1", "purse_g2", 10)
    check("S4c an empty giver gives 0 and logs nothing",
          moved == 0 and not dax.GOLD_MOVES and gold("purse_g2") == g2)
    moved = dax._give_gold(conn, "purse_g2", "purse_g1", -5)
    moved0 = dax._give_gold(conn, "purse_g2", "purse_g1", 0)
    check("S4d a negative or zero amount gives 0 and logs nothing",
          moved == 0 and moved0 == 0 and not dax.GOLD_MOVES
          and gold("purse_g2") == g2)
    moved = dax._give_gold(conn, "purse_ghost", "purse_g2", 5)
    check("S4e a missing giver gives 0 (the old `have` read as 0)",
          moved == 0 and not dax.GOLD_MOVES and gold("purse_g2") == g2)
    real = dax._give_gold
    seen = []
    dax._give_gold = lambda c, a, b, n: seen.append((a, b, n)) or 0
    try:
        patched = dax._give_gold(conn, "x", "y", 1)
    finally:
        dax._give_gold = real
    check("S4f the name stays a module attribute a probe can monkeypatch",
          seen == [("x", "y", 1)] and dax._give_gold is real and patched == 0)

    # ----- S2: the inn supper, through the real endpoint --------------------
    try:
        site_supper(conn, pid, set_gold, gold)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("S2 the inn supper site ran", False, str(e))


def site_supper(conn, pid, set_gold, gold):
    """travel_api.travel_continue(inn_supper=True): the supper's price comes
    off the lord's purse exactly as before (INN_SUPPER_GOLD a head), the coin
    goes to nobody, and a purse that cannot meet it is not charged."""
    import player_api
    import tick_engine
    import travel_api as ta
    from db import travel_model
    from db.journey_runtime import party_cids
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    engine = RouteEngine(conn)
    player_api.configure(conn, engine, get_room=locations.get,
                         set_room=locations.__setitem__)
    ta.configure(conn, engine, set_room=locations.__setitem__,
                 enrich=lambda cid: None)
    candidates = sorted(nid for nid, loc in engine.locations.items()
                        if loc.get("type") in ("Settlement", "Village")
                        and nid in engine.G)

    def status_of(fn, *a, **kw):
        from fastapi import HTTPException
        try:
            return 200, fn(*a, **kw)
        except HTTPException as e:
            return e.status_code, e.detail

    def halted_journey():
        """Ride a real plan out and hold the party at its first night."""
        for cid in candidates:
            tick_engine._save_journeys([])
            ta._save_pending(None)
            code, plan = status_of(ta._build_plan, ta.PlanBody(
                target_id=cid, mode="horse", guards=0, provision_days=3,
                stops=["camp"]))
            if code != 200 or plan.get("trivial") or plan.get("errors") \
                    or len(plan["legs"]) < 2:
                continue
            ph.set_clock(conn, 480)
            code, res = status_of(ta.plan_confirm, ta.PlanBody(
                target_id=cid, mode="horse", guards=0, provision_days=3,
                stops=["camp"], depart="asap"))
            if code != 200:
                continue
            row = ta._load_pending()["row"]
            tick_engine.register_journey(row)
            ta._save_pending(None)
            j = ta._player_journey()
            j["minutes_done"] = j["itinerary"][0]["m1"]
            j["leg_index"] = 0
            j["state"] = "at_stop"
            j["delay_min"] = 0
            tick_engine.register_journey(j)
            ph.set_clock(conn, 19 * 60)
            ta.travel_stop()               # the evening is seated
            j = ta._player_journey()
            # Make tonight's halt an inn without placing anybody in one: the
            # site only reads the stop's type / resolved_inn flag.
            j["itinerary"][0]["stop"]["resolved_inn"] = True
            tick_engine.register_journey(j)
            return ta._player_journey()
        return None

    j = halted_journey()
    check("S2 a journey halted at an inn exists to eat supper in", bool(j))
    if not j:
        return
    size = len(party_cids(j))
    cost = travel_model.INN_SUPPER_GOLD * size
    set_gold(pid, 1000)
    code, res = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=True))
    notes = " ".join((res or {}).get("notes") or []) if code == 200 else str(res)
    check("S2b supper and beds cost INN_SUPPER_GOLD a head off the lord's purse",
          code == 200 and gold(pid) == 1000 - cost
          and f"Supper and beds for {size}" in notes,
          f"{code} gold={gold(pid)} expected={1000 - cost} notes={notes}")

    j = halted_journey()
    if not j:
        check("S2c a second halted journey exists", False)
        return
    size = len(party_cids(j))
    cost = travel_model.INN_SUPPER_GOLD * size
    set_gold(pid, cost - 1)
    code, res = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=True))
    notes = " ".join((res or {}).get("notes") or []) if code == 200 else str(res)
    check("S2c a purse one penny short is NOT charged; the party eats its stores",
          code == 200 and gold(pid) == cost - 1
          and "too light for the innkeeper" in notes,
          f"{code} gold={gold(pid)} notes={notes}")

    j = halted_journey()
    if not j:
        check("S2d a third halted journey exists", False)
        return
    size = len(party_cids(j))
    cost = travel_model.INN_SUPPER_GOLD * size
    set_gold(pid, cost)
    code, res = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=True))
    check("S2d a purse of exactly the price pays it and is left at 0",
          code == 200 and gold(pid) == 0, f"{code} gold={gold(pid)}")


if __name__ == "__main__":
    sys.exit(main())
