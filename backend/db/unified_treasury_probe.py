"""unified_treasury_probe.py — Unified Realm Treasury (Bug #14) & active work visit fields (Bug #15)."""
import datetime, json, os, shutil, sys, tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path: sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import death_engine as de, finance_engine as fe, finance_works as fw, probe_fixtures as pf  # noqa: E402
from db import probe_harness as ph, statecraft_books as sb, titles as T, treasury_chest as tc  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))
def _one(conn, q, p=None):
    r = ph.rows(conn, q, p); return r[0] if r else None
def _tgold(conn, tid):
    r = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0) ORDER BY t.id LIMIT 1", {"t": tid})
    return int(r[0]) if r else 0
def _world_title_gold(conn):
    r = _one(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)"); return int(r[0]) if r else 0

def run(conn):
    fe.ensure_schema(conn)
    pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
    npc = _one(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")[0]
    taker = _one(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.id <> $n AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"n": npc})[0]
    p_base = _one(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})[0]

    # 1. Existing-save consolidation preserves exact total pence (player + NPC) & silent shortfall
    for tid, nm, tier, g, holder in (
        ("ut_p_king", "Kingdom of Unity", "King", 500, pid), ("ut_p_duke", "Duchy of Unity", "Duke", 300, pid),
        ("ut_n_duke", "Duchy of Rival", "Duke", 400, npc), ("ut_n_cnt", "County of Rival", "Count", 900, npc),
    ):
        pf.create_cypher(conn, "CREATE (t:TitleNode {id: $id, name: $n, tier: $tr, gold: $g})", {"id": tid, "n": nm, "tr": tier, "g": g})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": tid})
    conn.execute("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) WHERE NOT t.id IN ['ut_p_king','ut_p_duke'] SET t.gold = 0", {"p": pid})
    conn.execute("MATCH (c:Character {id: $n})-[:HOLDS_TITLE]->(t:TitleNode) WHERE NOT t.id IN ['ut_n_duke','ut_n_cnt'] SET t.gold = 0", {"n": npc})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1200", {"t": p_base})
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    sb.book_balance_of(conn, "ut_p_king", now_day=732000, actual_d=700)  # 200d silent shortfall vs actual 500
    w0 = _world_title_gold(conn)
    c1, c2 = fe.consolidate_ruler_treasuries(conn), fe.consolidate_ruler_treasuries(conn)
    bb_king = sb.book_balance_of(conn, "ut_p_king", now_day=732000)
    check("1a consolidation folds all held titles into top title with exact pence conservation & idempotence",
          _tgold(conn, "ut_p_king") == 2000 and _tgold(conn, "ut_p_duke") == 0 and _tgold(conn, p_base) == 0
          and _tgold(conn, "ut_n_duke") >= 1300 and _tgold(conn, "ut_n_cnt") == 0
          and _world_title_gold(conn) == w0 and c1["moved_d"] >= 2400 and c2["moved_d"] == 0 and bb_king["bal_d"] == 2200,
          str((c1, c2, _tgold(conn, "ut_p_king"), _tgold(conn, p_base), bb_king)))

    # 2. Monthly sweep credits all held-title revenue (incl. soul_spend dues) into top title + per-title breakdown
    feb1 = datetime.date(1066, 2, 1).toordinal()
    conn.execute("MATCH (l:LedgerNode {kind: 'month'}) DELETE l")
    conn.execute("MATCH (t:TitleNode {id: 'ut_p_king'}) SET t.gold = 5000")
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-02-01')")
    st = fe._load_state(conn); st["day"] = feb1 - 1; fe._save_state(conn, st)
    fe.daily_pass(conn, feb1, [])
    led_cnt = _one(conn, "MATCH (l:LedgerNode {kind: 'month', day: $d, title_id: $t}) RETURN l.lines ORDER BY l.id LIMIT 1", {"d": feb1, "t": p_base})
    check("2a monthly sweep keeps subordinate titles at 0d & retains per-county ledger render lines",
          _tgold(conn, p_base) == 0 and _tgold(conn, "ut_p_duke") == 0 and led_cnt is not None and "Render of" in str(led_cnt[0] or ""),
          str((_tgold(conn, "ut_p_king"), _tgold(conn, p_base), led_cnt)))

    # 3. Title transfers: subordinate grant starts at 0d; demotion & promotion preserve Realm Treasury
    conn.execute("MATCH (t:TitleNode {id: 'ut_p_king'}) SET t.gold = 4200")
    T.transfer(conn, "ut_p_duke", taker, "grant", feb1)
    check("3a granting subordinate title leaves it at 0d & keeps grantor Realm Treasury intact",
          _tgold(conn, "ut_p_duke") == 0 and _tgold(conn, "ut_p_king") == 4200, str((_tgold(conn, "ut_p_duke"), _tgold(conn, "ut_p_king"))))
    T.transfer(conn, "ut_p_king", taker, "war", feb1)
    new_top = fe.top_title_id(conn, pid, is_player=True)
    check("3b losing top title moves Realm Treasury onto remaining top title (no coin stranded)",
          bool(new_top) and _tgold(conn, new_top) == 4200 and _tgold(conn, "ut_p_king") == 0, str((new_top, _tgold(conn, new_top), _tgold(conn, "ut_p_king"))))
    T.transfer(conn, "ut_p_king", pid, "war", feb1)
    check("3c gaining higher title moves Realm Treasury up onto the new top title",
          fe.top_title_id(conn, pid, is_player=True) == "ut_p_king" and _tgold(conn, "ut_p_king") == 4200 and _tgold(conn, new_top) == 0,
          str((_tgold(conn, "ut_p_king"), _tgold(conn, new_top))))

    # 4. Physical treasury chest: 1 chest per ruler, duplicate subordinate chest retired, move_coin unified
    fort_id = str(fe._seat_fort(conn, p_base) or "")
    if fort_id and not tc._fort_rooms(conn, fort_id):
        pf.create_cypher(conn, "CREATE (k:LocationNode {id: 'ut_keep', name: 'Unity Keep', type: 'Structure', blob: '{}'})")
        pf.create_cypher(conn, "CREATE (r:LocationNode {id: 'ut_treas', name: 'Treasury', type: 'Room', blob: '{\"room_role\":\"treasury\"}'})")
        conn.execute("MATCH (f:LocationNode {id: $f}), (k:LocationNode {id: 'ut_keep'}), (r:LocationNode {id: 'ut_treas'}) CREATE (f)-[:CONTAINS]->(k), (k)-[:CONTAINS]->(r)", {"f": fort_id})
    tr, dup_id = tc.treasury_room_for_title(conn, pid, p_base), tc.chest_id(p_base)
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": dup_id})
    conn.execute("CREATE (i:ItemNode {id: $id, name: 'Old County Chest', value: 0, bonus: 'chest', blob: $b})",
                 {"id": dup_id, "b": json.dumps({"kind": tc.CHEST_KIND, "title_id": p_base, "lock_epoch": 0, "unsellable": True,
                                                 "room_id": tr["room_id"], "fort_id": fort_id, "offices": list(tc.DEFAULT_OFFICES)})})
    tc.reconcile_all(conn)
    chests = [r[0] for r in ph.rows(conn, "MATCH (i:ItemNode) WHERE i.bonus = 'chest' RETURN i.id ORDER BY i.id")]
    conn.execute("MATCH (c:Character {id: $p})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)", {"p": pid, "r": tr["room_id"]})
    info, mv = tc.room_treasury_info(conn, pid, tr["room_id"]), fe.treasury_move(conn, pid, p_base, "draw", 100)
    check("4a treasury_chest keeps 1 chest on top title, retires duplicate subordinate chest & unifies move_coin",
          chests == [tc.chest_id("ut_p_king")] and info.get("has_treasury_chest") is True and info.get("title_id") == "ut_p_king"
          and info.get("treasury_d") == 4200 and mv.get("ok") is True and mv.get("title_id") == "ut_p_king" and _tgold(conn, "ut_p_king") == 4100,
          str((chests, info, mv)))

    # 5. Bug #15: finance_works.view active emits visit_id/slot_index/place_name/where_text/build_stage & omits xing: tokens
    pf.create_cypher(conn, "CREATE (c:LocationNode {id: 'ut_c', name: 'Site County', type: 'County', blob: '{}'})")
    pf.create_cypher(conn, "CREATE (s:LocationNode {id: 'ut_town', name: 'Millford', type: 'Settlement', blob: '{}'})")
    conn.execute("MATCH (c:LocationNode {id: 'ut_c'}), (s:LocationNode {id: 'ut_town'}) CREATE (c)-[:CONTAINS]->(s)")
    act_mill = {"key": "mill", "paid_half": 1400, "weeks_done": 1, "weeks": 6, "months": 2, "inst_d": 1400, "inst_n": 1,
                "stalled": 0, "place_id": "ut_town", "place_name": "Millford", "slot_index": 3, "where_text": "in Millford", "site_id": None}
    conn.execute("MATCH (c:LocationNode {id: 'ut_c'}) SET c.blob = $b", {"b": json.dumps({"works": {"active": act_mill, "built": {}}})})
    v_mill = fw.view(conn, fe._load_state(conn), {"id": "ut_p_king", "holder_cid": pid, "county_ids": ["ut_c"]})["counties"][0]["active"]
    act_toll = dict(act_mill, key="toll_house", place_id="xing:ut_town|ut_town|1.0|2.0", place_name="", slot_index=None,
                    where_text="at the crossing on the road from Millford to Northwatch")
    conn.execute("MATCH (c:LocationNode {id: 'ut_c'}) SET c.blob = $b", {"b": json.dumps({"works": {"active": act_toll, "built": {}}})})
    v_toll = fw.view(conn, fe._load_state(conn), {"id": "ut_p_king", "holder_cid": pid, "county_ids": ["ut_c"]})["counties"][0]["active"]
    check("5a active work view includes routable visit_id/slot_index/place_name/where_text/build_stage & omits xing: token",
          v_mill["visit_id"] == "ut_town" and v_mill["place_name"] == "Millford" and v_mill["slot_index"] == 3
          and v_mill["where_text"] == "in Millford" and isinstance(v_mill["build_stage"], int)
          and v_toll["visit_id"] is None and "crossing" in v_toll["where_text"], str((v_mill, v_toll)))

    # 6a (Blocker #3 regression): already-landed heir inherits funded title via death_engine.resolve_succession
    de.ensure_schema(conn)
    dob_p, dob_h = datetime.date(1020, 1, 1), datetime.date(1045, 1, 1)
    insert_placeholder_char(conn, "ut_dying", "Duke Aldred", dob_p, "Male", is_noble=True, roles=["Ruler", "Duke"])
    insert_placeholder_char(conn, "ut_heir", "Count Wulfric", dob_h, "Male", is_noble=True, roles=["Ruler", "Count"])
    conn.execute("MATCH (p:Character {id: 'ut_dying'}), (h:Character {id: 'ut_heir'}) CREATE (p)-[:IS_PARENT_OF]->(h)")
    pf.create_cypher(conn, "CREATE (t:TitleNode {id: 'ut_dying_duke', name: 'Duchy of Aldred', tier: 'Duke', gold: 950})")
    pf.create_cypher(conn, "CREATE (t:TitleNode {id: 'ut_heir_cnt', name: 'County of Wulfric', tier: 'Count', gold: 600})")
    conn.execute("MATCH (c:Character {id: 'ut_dying'}), (t:TitleNode {id: 'ut_dying_duke'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
    conn.execute("MATCH (c:Character {id: 'ut_heir'}), (t:TitleNode {id: 'ut_heir_cnt'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
    w_succ0 = _world_title_gold(conn)
    sres = de.resolve_succession(conn, "ut_dying", feb1 * 1440)
    check("6a resolve_succession consolidates landed heir treasury immediately with exact coin conservation",
          len(sres) == 1 and sres[0]["successor_id"] == "ut_heir"
          and _tgold(conn, "ut_dying_duke") == 1550 and _tgold(conn, "ut_heir_cnt") == 0
          and _world_title_gold(conn) == w_succ0 and bool(sres[0].get("book_moves")),
          str((sres, _tgold(conn, "ut_dying_duke"), _tgold(conn, "ut_heir_cnt"), w_succ0, _world_title_gold(conn))))

    # 6b (Blocker #4 regression): titles.transfer + on_transferred syncs statecraft_books.book_bal on acquire & top-title loss
    insert_placeholder_char(conn, "ut_sole_lord", "Count Osric", dob_p, "Male", is_noble=True, roles=["Ruler", "Count"])
    pf.create_cypher(conn, "CREATE (t:TitleNode {id: 'ut_acq_cnt', name: 'County of Gain', tier: 'Count', gold: 750})")
    conn.execute("MATCH (c:Character {id: 'ut_sole_lord'}), (t:TitleNode {id: 'ut_acq_cnt'}) CREATE (c)-[:HOLDS_TITLE]->(t)")
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    actual0 = _tgold(conn, "ut_p_king")
    sb.book_balance_of(conn, "ut_p_king", now_day=feb1, actual_d=actual0)
    d_acq = T.transfer(conn, "ut_acq_cnt", pid, "war", feb1)
    T.on_transferred(conn, d_acq)
    actual1 = _tgold(conn, "ut_p_king")
    bb_acq = sb.book_balance_of(conn, "ut_p_king", now_day=feb1)
    next_top = fe.ranked_held_titles(conn, pid)[1][0]
    sb.book_balance_of(conn, next_top, now_day=feb1, actual_d=0)
    d_lose = T.transfer(conn, "ut_p_king", taker, "war", feb1)
    T.on_transferred(conn, d_lose)
    rem_top = fe.top_title_id(conn, pid, is_player=True)
    bb_lose = sb.book_balance_of(conn, rem_top, now_day=feb1)
    d_back = T.transfer(conn, "ut_p_king", pid, "war", feb1)
    T.on_transferred(conn, d_back)
    bb_back = sb.book_balance_of(conn, "ut_p_king", now_day=feb1)
    check("6b titles.transfer + on_transferred keeps book_bal synced on acquire, top-title loss, and re-acquire",
          actual1 == actual0 + 750 and _tgold(conn, "ut_acq_cnt") == 0 and bb_acq["bal_d"] == actual1
          and rem_top == next_top and bb_lose["bal_d"] == actual1 and bb_back["bal_d"] == _tgold(conn, "ut_p_king"),
          str((actual0, actual1, bb_acq, next_top, rem_top, bb_lose, bb_back, _tgold(conn, "ut_p_king"))))

    # 6c (Blocker #5 regression): multi-title player arrears increments by exactly 1 per month (never +2 or wiped)
    mar1 = datetime.date(1066, 3, 1).toordinal()
    apr1 = datetime.date(1066, 4, 1).toordinal()
    conn.execute("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) SET t.gold = 0", {"p": pid})
    st_arr = fe._load_state(conn)
    st_arr["day"] = mar1 - 1
    st_arr.setdefault("arrears", {})["ut_p_king"] = 0
    big_co = [{"kind": "spears", "size": 0}] * 60
    st_arr.setdefault("military", {}).setdefault("ut_acq_cnt", {})["companies"] = list(big_co)
    st_arr.setdefault("military", {}).setdefault("ut_p_king", {})["companies"] = list(big_co)
    fe._save_state(conn, st_arr)
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-03-01')")
    fe.daily_pass(conn, mar1, [])
    arr_mar = int((fe._load_state(conn).get("arrears") or {}).get("ut_p_king") or 0)
    conn.execute("MATCH (t:TitleNode {id: 'ut_p_king'}) SET t.gold = 500000")
    st_arr2 = fe._load_state(conn)
    st_arr2["day"] = apr1 - 1
    fe._save_state(conn, st_arr2)
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-04-01')")
    fe.daily_pass(conn, apr1, [])
    arr_apr = int((fe._load_state(conn).get("arrears") or {}).get("ut_p_king") or 0)
    led_apr = _one(conn, "MATCH (l:LedgerNode {kind: 'month', day: $d, title_id: 'ut_p_king'}) RETURN l.lines ORDER BY l.id LIMIT 1", {"d": apr1})
    check("6c multi-title player arrears increments by 1 (not 2 or wiped) and clears when next month is paid",
          arr_mar == 1 and arr_apr == 0 and led_apr is not None and "Back wages made good" in str(led_apr[0] or ""),
          str((arr_mar, arr_apr, led_apr)))

def main():
    work = tempfile.mkdtemp(prefix="unified_treasury_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None); db = conn = None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "unified_treasury_probe")); run(conn)
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed"); return 1 if FAILED else 0

if __name__ == "__main__": sys.exit(main())
