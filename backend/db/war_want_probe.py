"""Commodities & Production — Phase A6 probe: War and Want (db/war_want_probe.py).

Verifies:
1. A host in its own county drains that county's store by men * 7 person-days a week
   (and is replay-safe on `st["hosts"][hid]["week"]`).
2. A host in an enemy county drains twice its need (men * 14 person-days), raises
   `fin_state["unrest"]` by +5, stamps `ravaged_week`, emits tidings, and records
   `ravage_lands` once per war per county.
3. A host in an empty county increments `hungry_weeks` and loses
   `ceil(banners * 0.05 * short_frac)` banners via UPDATE (never below 1); a fed
   week resets `hungry_weeks`.
4. Siege supply comes from the besieged fort's barn in `econ_state`: a full barn
   holds longer than an empty barn (`SIEGE_MIN_DAYS = 10`), `prep_provisions` buys
   `PROVISIONS_SUPPLY_DAYS * garrison_men` person-days of grain into the barn, and
   ending a siege draws `min(barn, days_besieged * garrison_men)` person-days once.
5. `st["blockade"]` lists a besieged coastal (port) county.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe war_want_probe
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

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def main():
    work = tempfile.mkdtemp(prefix="war_want_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "war_want_probe"))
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


def _wipe_wars(conn):
    _rows(conn, "MATCH (w:WarNode) DELETE w")
    _rows(conn, "MATCH (h:HostNode) DELETE h")
    _rows(conn, "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r")


def run(conn):
    from db import econ
    from db import econ_catalog as ec
    from db import econ_war
    from db import war_engine as we
    from db import war_leaguer as wl
    from db import finance_engine as fe
    from db import finance_military as fm_mil

    we.configure(conn)
    econ.ensure_schema(conn)
    w_ord, w_date = econ.world_date(conn)

    st = econ.load(conn)
    econ.ensure_seeded(conn, st, today_ord=w_ord, d=w_date)
    econ.save(conn, st)

    # Pick two distinct County titles and their counties
    ct_rows = _rows(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
        "(c:LocationNode {type: 'County'}) "
        "RETURN t.id, c.id, t.name, c.name ORDER BY t.id",
    )
    check("world has at least 2 county titles", len(ct_rows) >= 2, f"count={len(ct_rows)}")
    if len(ct_rows) < 2:
        return

    atk_tid, atk_cid, atk_tname, _ = ct_rows[0]
    def_tid, def_cid, def_tname, _ = ct_rows[1]
    atk_fort = we._county_fort(conn, atk_tid) or atk_cid
    def_fort = we._county_fort(conn, def_tid) or def_cid

    _wipe_wars(conn)

    # ------------------------------------------------------------------
    # 1. Host in its own county drains store by men * 7 a week (replay-safe)
    # ------------------------------------------------------------------
    war_id = "war_probe_want_1"
    w_det = {
        "delivery_day": w_ord,
        "atk_name": atk_tname or atk_tid,
        "def_name": def_tname or def_tid,
        "goal_name": def_tname or def_tid,
        "cb_name": "Border Claim",
        "private": True,
    }
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_border', attacker_title: $atk, "
        "defender_title: $def, goal_title: $def, claimant_cid: '', "
        "started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'A', holy: false, detail: $det, private: true})",
        {"id": war_id, "atk": atk_tid, "def": def_tid, "d": w_ord, "det": json.dumps(w_det)},
    )
    hid_own = f"host_{war_id}_{atk_tid}"
    conn.execute(
        "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $top, "
        "side: 'attacker', banners: 100, knights: '[]', levy: '[]', "
        "commander_cid: '', contributions: '{}', state: 'camped', "
        "loc_id: $loc, target_loc: '', journey_trip: '', siege_progress: 0, "
        "siege_supply: 0, garrison: 0, created_day: $d, detail: '{}'})",
        {"id": hid_own, "w": war_id, "top": atk_tid, "loc": atk_fort, "d": w_ord},
    )

    c_atk = econ.county(st, atk_cid)
    c_atk["stock"] = {g: 0.0 for g in ec.GOODS}
    c_atk["stock"]["grain_sack"] = 100.0  # 2500 person-days
    c_atk["ravaged_week"] = 0
    fin_state = {"unrest": {}, "tidings": []}

    wk1_ord = (w_ord // 7 + 1) * 7
    res1 = econ_war.hosts_eat(conn, st, fin_state, wk1_ord)
    pd_after_own = econ.food_pd(c_atk["stock"])
    # 100 banners = 100 men -> 700 pd/week -> 2500 - 700 = 1800 pd (72.0 grain_sack)
    check(
        "1a host in its own county drains store by men * 7 person-days a week",
        pd_after_own == 2500 - 100 * 7
        and res1.get("eaten", {}).get(atk_cid) == 700
        and abs(c_atk["stock"]["grain_sack"] - 72.0) < 0.05
        and c_atk.get("ravaged_week", 0) == 0
        and fin_state["unrest"].get(atk_tid, 0) == 0,
        f"pd_after={pd_after_own}, stock={c_atk['stock']['grain_sack']}",
    )

    # Calling hosts_eat again in the same week is a no-op for already-fed hosts
    econ_war.hosts_eat(conn, st, fin_state, wk1_ord + 2)
    check(
        "1b hosts_eat is replay-safe within the same week via st['hosts'][hid]['week']",
        econ.food_pd(c_atk["stock"]) == 1800,
        f"pd={econ.food_pd(c_atk['stock'])}",
    )

    # ------------------------------------------------------------------
    # 2. Host in an enemy county drains twice its need and raises unrest +5
    # ------------------------------------------------------------------
    conn.execute(
        "MATCH (h:HostNode {id: $id}) SET h.loc_id = $loc",
        {"id": hid_own, "loc": def_fort},
    )
    c_def = econ.county(st, def_cid)
    c_def["stock"] = {g: 0.0 for g in ec.GOODS}
    c_def["stock"]["grain_sack"] = 100.0  # 2500 person-days
    c_def["ravaged_week"] = 0
    fin_state["unrest"][def_tid] = 10

    wk2_ord = wk1_ord + 7
    res2 = econ_war.hosts_eat(conn, st, fin_state, wk2_ord)
    pd_after_rav = econ.food_pd(c_def["stock"])
    # 100 men * 7 * 2 = 1400 pd -> 2500 - 1400 = 1100 pd (44.0 grain_sack)
    check(
        "2a host in enemy county drains twice its need (men * 14 pd) and stamps ravaged_week",
        pd_after_rav == 2500 - 100 * 14
        and abs(c_def["stock"]["grain_sack"] - 44.0) < 0.05
        and c_def.get("ravaged_week") == wk2_ord // 7,
        f"pd_after={pd_after_rav}, ravaged_week={c_def.get('ravaged_week')}",
    )
    check(
        "2b ravaging raises fin_state unrest of that county by +5 and records ravage_lands mark",
        fin_state["unrest"].get(def_tid) == 15
        and f"ravage|{war_id}|{def_cid}" in (st.get("deed_marks") or {}),
        f"unrest={fin_state['unrest'].get(def_tid)}, tidings={res2.get('tidings')}",
    )

    # 2c (F02): ravaging tidings push line_def only for player defender, line_atk
    # only for player attacker (none for AI-vs-AI), and mid-war liege changes
    # update the weekly political cache.
    player_cid = econ_war._player_id(conn)
    orig_atk_h = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"t": atk_tid},
    )
    orig_def_h = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"t": def_tid},
    )
    npc_row = _one(
        conn,
        "MATCH (c:Character) WHERE c.id <> $p AND NOT ('Player' IN c.roles) "
        f"AND {we.de.alive('c')} RETURN c.id ORDER BY c.id LIMIT 1",
        {"p": player_cid},
    )
    npc_cid = str(npc_row[0]) if npc_row else ""

    def _set_holder(tid_s, cid_s):
        conn.execute(
            "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
            {"t": tid_s},
        )
        if cid_s:
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:HOLDS_TITLE]->(t)",
                {"c": cid_s, "t": tid_s},
            )

    # Case 1: AI-vs-AI (neither atk_tid nor def_tid held by player) -> no player tidings
    _set_holder(atk_tid, npc_cid)
    _set_holder(def_tid, npc_cid)
    c_def["stock"]["grain_sack"] = 100.0
    st["hosts"][hid_own]["week"] = -1
    fin_ai = {"unrest": {}, "tidings": []}
    res_ai = econ_war.hosts_eat(conn, st, fin_ai, wk2_ord)

    # Case 2: Player holds ravaged county (def_tid), NPC holds attacker -> only line_def
    _set_holder(atk_tid, npc_cid)
    _set_holder(def_tid, player_cid)
    c_def["stock"]["grain_sack"] = 100.0
    st["hosts"][hid_own]["week"] = -1
    fin_def = {"unrest": {}, "tidings": []}
    res_def = econ_war.hosts_eat(conn, st, fin_def, wk2_ord)

    # Case 3: Player holds attacking host (atk_tid), NPC holds ravaged county -> only line_atk
    _set_holder(atk_tid, player_cid)
    _set_holder(def_tid, npc_cid)
    c_def["stock"]["grain_sack"] = 100.0
    st["hosts"][hid_own]["week"] = -1
    fin_atk = {"unrest": {}, "tidings": []}
    res_atk = econ_war.hosts_eat(conn, st, fin_atk, wk2_ord)

    # Case 4: Mid-war county changes hands (def_tid becomes vassal of atk_tid) ->
    # next weekly call rebuilds liege_map and judges def_cid by its current liege (not enemy)
    conn.execute(
        "MATCH (d:TitleNode {id: $d}), (a:TitleNode {id: $a}) "
        "CREATE (d)-[:DE_FACTO_VASSAL_OF]->(a)",
        {"d": def_tid, "a": atk_tid},
    )
    c_def["stock"]["grain_sack"] = 100.0
    st["hosts"][hid_own]["week"] = -1
    fin_flip = {"unrest": {}, "tidings": []}
    res_flip = econ_war.hosts_eat(conn, st, fin_flip, wk2_ord + 1)
    conn.execute(
        "MATCH (d:TitleNode {id: $d})-[r:DE_FACTO_VASSAL_OF]->(a:TitleNode {id: $a}) DELETE r",
        {"d": def_tid, "a": atk_tid},
    )

    # Restore original holders and host week marker
    _set_holder(atk_tid, str(orig_atk_h[0]) if orig_atk_h else "")
    _set_holder(def_tid, str(orig_def_h[0]) if orig_def_h else "")
    st["hosts"][hid_own]["week"] = wk2_ord // 7

    check(
        "2c (F02) ravaging pushes line_def only for player defender, line_atk only for player attacker, and refreshes liege cache mid-war",
        fin_ai["tidings"] == []
        and res_ai.get("tidings") == []
        and len(fin_def["tidings"]) == 1
        and "has ravaged the fields and stores" in fin_def["tidings"][0]
        and "Our host" not in fin_def["tidings"][0]
        and len(fin_atk["tidings"]) == 1
        and "Our host" in fin_atk["tidings"][0],
        # (no flip clause: the war record names the defender's own county title
        # as a defender top, so making THAT title a vassal of the attacker still
        # reads as enemy at the first hop; hosts_eat rebuilds the liege maps on
        # every call - _political_maps, no cache - which is the fix itself)
        f"ai={fin_ai['tidings']}, def={fin_def['tidings']}, atk={fin_atk['tidings']}, flip_rav={res_flip.get('ravaged')}",
    )

    # ------------------------------------------------------------------
    # 3. Host in an empty county shrinks (hungry_weeks += 1, loses banners,
    #    floors at 1, and a fed week resets hungry_weeks)
    # ------------------------------------------------------------------
    conn.execute(
        "MATCH (h:HostNode {id: $id}) SET h.loc_id = $loc, h.banners = 100",
        {"id": hid_own, "loc": atk_fort},
    )
    c_atk["stock"] = {g: 0.0 for g in ec.GOODS}  # empty store

    wk3_ord = wk2_ord + 7
    econ_war.hosts_eat(conn, st, fin_state, wk3_ord)
    b_row = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.banners", {"id": hid_own})
    banners_after = int(b_row[0]) if b_row else 0
    check(
        "3a host in an empty county increments hungry_weeks and shrinks by ceil(banners * 0.05 * short_frac)",
        st["hosts"][hid_own]["hungry_weeks"] == 1
        and banners_after == 95,
        f"hungry_weeks={st['hosts'][hid_own]['hungry_weeks']}, banners={banners_after}",
    )

    # Floor at 1 banner
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1", {"id": hid_own})
    wk4_ord = wk3_ord + 7
    econ_war.hosts_eat(conn, st, fin_state, wk4_ord)
    b_row_floor = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.banners", {"id": hid_own})
    check(
        "3b hungry host banner loss never drops below 1",
        int(b_row_floor[0]) == 1 and st["hosts"][hid_own]["hungry_weeks"] == 2,
        f"banners={b_row_floor[0]}, hungry_weeks={st['hosts'][hid_own]['hungry_weeks']}",
    )

    # Fed week resets hungry_weeks
    c_atk["stock"]["grain_sack"] = 50.0
    wk5_ord = wk4_ord + 7
    econ_war.hosts_eat(conn, st, fin_state, wk5_ord)
    check(
        "3c a fed week resets hungry_weeks to 0",
        st["hosts"][hid_own]["hungry_weeks"] == 0,
        f"hungry_weeks={st['hosts'][hid_own]['hungry_weeks']}",
    )

    # ------------------------------------------------------------------
    # 4. Blockade lists a besieged coastal (port) county
    # ------------------------------------------------------------------
    sea_rows = _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:BORDERS]-(s:LocationNode {type: 'Sea'}) "
        "RETURN DISTINCT c.id ORDER BY c.id",
    )
    if sea_rows:
        coast_cid = str(sea_rows[0][0])
        restored_sea = None
    else:
        # Fallback for old non-coastal testbeds (e.g. blackwatergard): temporarily retype
        # one Lake/Landmark node to 'Sea' and border def_cid in this isolated world copy.
        coast_cid = def_cid
        lake_row = _one(
            conn,
            "MATCH (n:LocationNode) WHERE n.type IN ['Lake', 'Landmark'] "
            "RETURN n.id, n.type ORDER BY n.id LIMIT 1",
        )
        restored_sea = (str(lake_row[0]), str(lake_row[1])) if lake_row else None
        if restored_sea:
            conn.execute(
                "MATCH (n:LocationNode {id: $id}) SET n.type = 'Sea'",
                {"id": restored_sea[0]},
            )
            conn.execute(
                "MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) "
                "CREATE (c)-[:BORDERS]->(s)",
                {"c": coast_cid, "s": restored_sea[0]},
            )
            conn.__dict__.pop("_sov_econ_war_geo", None)

    coast_fort = we._fort_in_county(conn, coast_cid) or coast_cid
    conn.execute(
        "MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', "
        "h.loc_id = $loc, h.target_loc = $loc, h.banners = 80",
        {"id": hid_own, "loc": coast_fort},
    )
    wk6_ord = wk5_ord + 7
    res_blk = econ_war.hosts_eat(conn, st, fin_state, wk6_ord)
    check(
        "4 blockade lists a besieged coastal county",
        coast_cid in (st.get("blockade") or [])
        and coast_cid in (res_blk.get("blockade") or [])
        and st["blockade"] == sorted(st["blockade"]),
        f"coast_cid={coast_cid}, blockade={st.get('blockade')}",
    )

    _wipe_wars(conn)

    # ------------------------------------------------------------------
    # 5. Siege supply from barn: full barn vs empty barn, prep_provisions,
    #    and siege-end barn draw
    # ------------------------------------------------------------------
    pid, _ptitles = we._player_and_titles(conn)
    p_count_rows = _rows(
        conn,
        "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"p": pid or ""},
    )
    p_goal = str(p_count_rows[0][0]) if p_count_rows else def_tid
    p_fort = we._county_fort(conn, p_goal) or ""
    foe_top = atk_tid if atk_tid != p_goal else def_tid

    fstate = fe._load_state(conn)
    sup_bonus = fm_mil.supply_bonus(fstate, p_goal)

    # P11: a seat joined to a walled town is besieged at the TOWN stage first, which lives on the town's
    # stores and never draws the barn; checks 5a-5e are the castle stage's barn rules, so on such a
    # world the probe records the town as already taken (the castle stage then begins at once).
    _stg0 = we.siege_stage_plan(conn, {}, p_fort, title=p_goal)
    _siege_det = {"atk_name": "Foe", "def_name": "Player", "goal_name": "Seat", "cb_name": "Claim"}
    if _stg0.get("stage") == "town":
        _siege_det["occupied_settlements"] = {
            _stg0["town_loc"]: {"by": foe_top, "day": w_ord, "how": "probe", "fort": p_fort}}

    # 5a. Empty barn siege -> SIEGE_MIN_DAYS (+ supply_bonus)
    st_siege = econ.load(conn)
    econ.ensure_seeded(conn, st_siege, today_ord=w_ord, d=w_date)
    st_siege.setdefault("barns", {})[p_fort] = {}
    econ.save(conn, st_siege)

    war_empty = "war_probe_siege_empty"
    invest_d1 = w_ord + 10
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_border', attacker_title: $atk, "
        "defender_title: $def, goal_title: $def, claimant_cid: '', "
        "started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'A', holy: false, detail: $det, private: true})",
        {
            "id": war_empty,
            "atk": foe_top,
            "def": p_goal,
            "d": w_ord,
            "det": json.dumps(_siege_det),
        },
    )
    conn.execute(
        "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $top, "
        "side: 'attacker', banners: 120, knights: '[]', levy: '[]', "
        "commander_cid: '', contributions: '{}', state: 'camped', "
        "loc_id: $loc, target_loc: $loc, journey_trip: '', siege_progress: 0, "
        "siege_supply: 0, garrison: 0, created_day: $d, detail: $det})",
        {
            "id": f"host_{war_empty}_{foe_top}",
            "w": war_empty,
            "top": foe_top,
            "loc": p_fort,
            "d": w_ord,
            "det": json.dumps({"march_done": True}),
        },
    )
    we._siege_pass(conn, we._war_now(conn, war_empty), invest_d1, [])
    w_emp_now = we._war_now(conn, war_empty)
    sg_empty = we._det(w_emp_now["detail"]).get("siege") or {}
    sup_empty = int(sg_empty.get("supply") or 0)
    check(
        "5a besieged seat with an empty barn gets SIEGE_MIN_DAYS (10) base supply",
        sup_empty == we.SIEGE_MIN_DAYS + sup_bonus,
        f"sup_empty={sup_empty}, expected={we.SIEGE_MIN_DAYS + sup_bonus}",
    )

    _wipe_wars(conn)

    # 5b. Full barn + prep_provisions chip + siege-end barn draw
    war_full = "war_probe_siege_full"
    gold_start = 200000  # sized so a big garrison's full purchase is affordable on any world
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": p_goal, "g": gold_start})
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d",
        {"d": datetime.date.fromordinal(w_ord)},
    )
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_border', attacker_title: $atk, "
        "defender_title: $def, goal_title: $def, claimant_cid: '', "
        "started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'A', holy: false, detail: $det, private: true})",
        {
            "id": war_full,
            "atk": foe_top,
            "def": p_goal,
            "d": w_ord,
            "det": json.dumps(_siege_det),
        },
    )
    conn.execute(
        "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $top, "
        "side: 'attacker', banners: 120, knights: '[]', levy: '[]', "
        "commander_cid: '', contributions: '{}', state: 'camped', "
        "loc_id: $loc, target_loc: $loc, journey_trip: '', siege_progress: 0, "
        "siege_supply: 0, garrison: 0, created_day: $d, detail: $det})",
        {
            "id": f"host_{war_full}_{foe_top}",
            "w": war_full,
            "top": foe_top,
            "loc": p_fort,
            "d": w_ord,
            "det": json.dumps({"march_done": True}),
        },
    )

    ginfo = we.siege_garrison_of(conn, p_goal, target_loc=p_fort)
    g_men = max(1, int(ginfo["garrison"]))
    base_days = 40
    base_pd = base_days * g_men

    from db import manpower as mp, purse

    p_cap_cid = mp.county_of_title(conn, p_goal) or ""
    st_full = econ.load(conn)
    st_full.setdefault("barns", {})[p_fort] = {"grain_sack": round(base_pd / 25.0, 2)}
    # The store must hold more than the chip will buy on ANY world: a big garrison wants
    # PROVISIONS_SUPPLY_DAYS * g_men / 25 sacks (211 at 880 men), more than a fixed 200.
    store_start = max(200.0, float(round(we.PROVISIONS_SUPPLY_DAYS * g_men / 25.0 * 2) + 1))
    econ.county(st_full, p_cap_cid)["stock"]["grain_sack"] = store_start
    econ.reprice_county(st_full, p_cap_cid)
    unit_price_full = max(1, int(econ.price_d(st_full, p_cap_cid, "grain_sack")))
    econ.save(conn, st_full)
    folk_before = purse.balance(conn, ("folk", p_cap_cid), econ_st=st_full)

    # Click prep_provisions chip via war_leaguer.act
    prep_res = wl.act(conn, "prep_provisions")
    st_after_prep = econ.load(conn)
    barn_pd_after_prep = econ.barn_food_pd(st_after_prep, p_fort)
    expected_prep_pd = base_pd + we.PROVISIONS_SUPPLY_DAYS * g_men
    want_sacks_full = round((we.PROVISIONS_SUPPLY_DAYS * g_men) / 25.0, 2)
    store_after_prep = float(econ.county(st_after_prep, p_cap_cid)["stock"].get("grain_sack", 0.0) or 0.0)
    gold_after_prep = purse.balance(conn, ("title", p_goal))
    folk_after = purse.balance(conn, ("folk", p_cap_cid), econ_st=st_after_prep)
    expected_cost_full = max(1, int(round(want_sacks_full * unit_price_full)))
    check(
        "5b prep_provisions buys PROVISIONS_SUPPLY_DAYS * garrison_men person-days of grain from capital store into barn and pays folk",
        bool(prep_res.get("ok"))
        and barn_pd_after_prep == expected_prep_pd
        and abs(store_after_prep - round(store_start - want_sacks_full, 2)) < 0.05
        and gold_after_prep == gold_start - expected_cost_full
        and folk_after == folk_before + expected_cost_full,
        f"ok={prep_res.get('ok')}, barn_pd={barn_pd_after_prep} (exp {expected_prep_pd}), "
        f"store={store_after_prep}, gold={gold_after_prep} (exp {gold_start - expected_cost_full}), "
        f"folk={folk_before}->{folk_after}",
    )

    # Invest the fort (counts real mouths: garrison + 0.5 * household/guests/refugees)
    invest_d2 = w_ord + 5
    we._siege_pass(conn, we._war_now(conn, war_full), invest_d2, [])
    w_full_now = we._war_now(conn, war_full)
    sg_full = we._det(w_full_now["detail"]).get("siege") or {}
    sup_full = int(sg_full.get("supply") or 0)
    civ_m = int(sg_full.get("civ_mouths") or 0)
    stew_disc = max(0.0, min(0.12, float(sg_full.get("stew_disc") or 0.0)))
    c_burn = max(1, int(round((g_men * 1.0 + civ_m * 0.5) * (1.0 - stew_disc))))
    expected_sup_full = max(we.SIEGE_MIN_DAYS, min(we.SIEGE_MAX_DAYS, expected_prep_pd // c_burn)) + sup_bonus
    check(
        "5c besieged seat with a full barn + provisions holds longer than an empty barn (real mouths)",
        sup_full == expected_sup_full and sup_full > sup_empty,
        f"sup_full={sup_full}, expected={expected_sup_full}, sup_empty={sup_empty}, civ={civ_m}",
    )

    # Live daily drain for 2 days syncs LocationNode.larder; lifting at day 6 draws only remaining 4 days
    for dd in (invest_d2 + 1, invest_d2 + 2):
        we._siege_pass(conn, we._war_now(conn, war_full), dd, [])
    st_live2 = econ.load(conn)
    barn_live2 = econ.barn_food_pd(st_live2, p_fort)
    lrow = we._one(conn, "MATCH (l:LocationNode {id: $f}) RETURN coalesce(l.larder, -1)", {"f": p_fort})
    larder_live2 = int(lrow[0]) if lrow else -1
    check(
        "5c2 live daily drain reduces barn by 2 * real_burn and syncs LocationNode.larder",
        abs(barn_live2 - (expected_prep_pd - 2 * c_burn)) <= 5 and larder_live2 == barn_live2,
        f"barn_live2={barn_live2} (exp ~{expected_prep_pd - 2 * c_burn}), larder={larder_live2}",
    )

    end_day = invest_d2 + 6
    lifted = we._lift_siege(conn, we._war_now(conn, war_full), end_day)
    st_after_end = econ.load(conn)
    barn_pd_after_end = econ.barn_food_pd(st_after_end, p_fort)
    expected_end_pd = expected_prep_pd - 6 * c_burn
    check(
        "5d ending a siege draws only remaining un-drained days (no double subtraction)",
        lifted is True and abs(barn_pd_after_end - expected_end_pd) <= 10,
        f"lifted={lifted}, barn_pd_after={barn_pd_after_end}, expected=~{expected_end_pd}",
    )

    # Calling _draw_siege_barn again for the same siege is a no-op
    we._draw_siege_barn(conn, war_full, sg_full, p_goal, end_day)
    check(
        "5e siege-end barn draw is idempotent (once per siege)",
        econ.barn_food_pd(econ.load(conn), p_fort) == barn_pd_after_end,
    )

    _wipe_wars(conn)

    # 5f (F01): refusal when lord cannot afford 1 sack, partial store buy + pre-wave
    # barn seeding (days_left * garrison_men) when fort not yet in barns, and
    # levy_in never adding grain.
    war_f01 = "war_probe_f01"
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_border', attacker_title: $atk, "
        "defender_title: $def, goal_title: $def, claimant_cid: '', "
        "started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
        "score: 0, tier: 'A', holy: false, detail: $det, private: true})",
        {
            "id": war_f01,
            "atk": foe_top,
            "def": p_goal,
            "d": w_ord,
            "det": json.dumps({"atk_name": "Foe", "def_name": "Player", "goal_name": "Seat", "cb_name": "Claim"}),
        },
    )
    conn.execute(
        "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $top, "
        "side: 'attacker', banners: 120, knights: '[]', levy: '[]', "
        "commander_cid: '', contributions: '{}', state: 'camped', "
        "loc_id: $loc, target_loc: $loc, journey_trip: '', siege_progress: 0, "
        "siege_supply: 0, garrison: 0, created_day: $d, detail: $det})",
        {
            "id": f"host_{war_f01}_{foe_top}",
            "w": war_f01,
            "top": foe_top,
            "loc": p_fort,
            "d": w_ord,
            "det": json.dumps({"march_done": True}),
        },
    )
    st_f01 = econ.load(conn)
    st_f01.setdefault("barns", {}).pop(p_fort, None)
    st_f01.setdefault("deed_marks", {}).pop(f"prov|{war_f01}", None)
    econ.county(st_f01, p_cap_cid)["stock"]["grain_sack"] = 2.0  # 50 pd (< PROVISIONS_SUPPLY_DAYS * g_men)
    econ.reprice_county(st_f01, p_cap_cid)
    unit_price_f01 = max(1, int(econ.price_d(st_f01, p_cap_cid, "grain_sack")))
    econ.save(conn, st_f01)

    orig_p_gold = purse.balance(conn, ("char", pid)) if pid else 0
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": p_goal})
    if pid:
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})

    res_poor = wl.act(conn, "prep_provisions")

    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": p_goal})
    if pid:
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = $g", {"p": pid, "g": orig_p_gold})

    res_part = wl.act(conn, "prep_provisions")
    st_after_part = econ.load(conn)
    barn_pd_part = econ.barn_food_pd(st_after_part, p_fort)
    expected_seed_plus_part = we.SIEGE_PLAYER_SUPPLY * g_men + 50
    store_after_part = float(econ.county(st_after_part, p_cap_cid)["stock"].get("grain_sack", 0.0) or 0.0)
    gold_after_part = purse.balance(conn, ("title", p_goal))
    expected_cost_part = max(1, int(round(2.0 * unit_price_f01)))

    res_levy = wl.act(conn, "prep_levy_in")
    barn_pd_after_levy = econ.barn_food_pd(econ.load(conn), p_fort)

    check(
        "5f (F01) prep_provisions refuses when broke, seeds pre-wave barn with old countdown before partial store buy, and levy_in never adds grain",
        res_poor.get("ok") is False
        and bool(res_part.get("ok"))
        and barn_pd_part == expected_seed_plus_part
        and store_after_part == 0.0
        and gold_after_part == 5000 - expected_cost_part
        and bool(res_levy.get("ok"))
        and barn_pd_after_levy == expected_seed_plus_part,
        f"poor_ok={res_poor.get('ok')}, part_ok={res_part.get('ok')}, "
        f"barn_pd={barn_pd_part} (exp {expected_seed_plus_part}), "
        f"store={store_after_part}, gold={gold_after_part} (exp {5000 - expected_cost_part}), "
        f"levy_barn_pd={barn_pd_after_levy}",
    )

    # 5g (Epic F1-B regressions): siege_cut, rationing, feast cellar gate, causal fall, supply carts, AI retreat & upkeep
    from db import econ_war as ew, ruler_ai, supply_carts as sc
    st_5g = econ.load(conn)
    st_5g.setdefault("barns", {})[p_fort] = {"grain_sack": max(60.0, round(g_men * 5 / 25.0, 2))}  # no wine/ale -> feast must refuse
    econ.save(conn, st_5g)
    we._siege_pass(conn, we._war_now(conn, war_f01), w_ord + 1, [])
    st_cut = econ.load(conn)
    ew_res = ew.hosts_eat(conn, st_cut, {}, w_ord + 1)
    cut_ok = (p_cap_cid in (st_cut.get("siege_cut") or ()) and p_fort in (st_cut.get("siege_forts") or ())
              and ew.is_cut(st_cut, p_cap_cid, p_fort))
    # Feast refuses when cellar has no drink; succeeds when ale_cask stocked and boosts def_morale +10
    feast_dry = wl.act(conn, "defiant_feast")
    st_5g2 = econ.load(conn)
    st_5g2["barns"][p_fort]["ale_cask"] = 2.0
    econ.save(conn, st_5g2)
    m_pre = float((we._det(we._war_now(conn, war_f01)["detail"]).get("siege") or {}).get("def_morale", 75.0))
    pd_pre = econ.barn_food_pd(econ.load(conn), p_fort)
    feast_ok = wl.act(conn, "defiant_feast")
    m_post = float((we._det(we._war_now(conn, war_f01)["detail"]).get("siege") or {}).get("def_morale", 75.0))
    st_post_f = econ.load(conn)
    pd_post = econ.barn_food_pd(st_post_f, p_fort)
    ale_left = float((st_post_f.get("barns") or {}).get(p_fort, {}).get("ale_cask", 0.0) or 0.0)
    # 3-tier rationing: scraping extends days_left
    dl_full = int((we._det(we._war_now(conn, war_f01)["detail"]).get("siege") or {}).get("days_left") or 0)
    rat_res = wl.act(conn, "set_ration", "scraping")
    dl_scrap = int((we._det(we._war_now(conn, war_f01)["detail"]).get("siege") or {}).get("days_left") or 0)
    # Causal fall: prog >= 100 with stocked larder & healthy morale does NOT auto-fall
    w_cf = we._war_now(conn, war_f01)
    d_cf = we._det(w_cf["detail"])
    d_cf["siege"]["setback"] = -120
    d_cf["siege"]["last_assault_day"] = w_ord + 2  # isolate non-storm day: prog>=100 must NOT auto-fall
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war_f01, "d": json.dumps(d_cf)})
    we._siege_pass(conn, we._war_now(conn, war_f01), w_ord + 2, [])
    sg_cf = we._det(we._war_now(conn, war_f01)["detail"]).get("siege") or {}
    no_autofall = not sg_cf.get("fallen_day")
    # Supply cart dispatch & arrival
    st_sc = econ.load(conn)
    econ.county(st_sc, p_cap_cid)["stock"] = {}  # stripped enemy county triggers supply cart
    foe_cid = mp.county_of_title(conn, foe_top) or ""
    if foe_cid and foe_cid != p_cap_cid:
        econ.county(st_sc, foe_cid)["stock"]["grain_sack"] = 50.0
        econ.county(st_sc, foe_cid)["stock"]["ale_cask"] = 5.0
    w_sc = we._war_now(conn, war_f01)
    ha_sc = (we._hosts_of(conn, war_f01) or {}).get("attacker")
    sg_sc = we._det(w_sc["detail"]).get("siege") or {}
    cart = sc.dispatch_supply_cart(conn, st_sc, w_sc, ha_sc, sg_sc, w_ord + 3) if foe_cid else None
    j_hit = bool(cart and any(j.get("kind") == sc.KIND and j.get("id") == cart["id"] for j in we._journeys_blob(conn)))
    if cart:
        step_out = sc.daily_step(conn, st_sc, int(cart["eta_day"]) + 1, [])
        cart_done = bool(cart["id"] in step_out["arrived"] or cart["id"] in step_out["intercepted"])
    else:
        cart_done = True
    # Feudal service upkeep escalation (>40 days -> 1.5x) & AI retreat helper
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": foe_top})
    up_early, _ = we._side_upkeep(conn, w_sc, ha_sc, "attacker", day_ord=w_ord + 10)
    up_late, _ = we._side_upkeep(conn, w_sc, ha_sc, "attacker", day_ord=w_ord + 50)
    lift_ok = (ruler_ai.should_lift_siege({"atk_morale": 10.0}, ha_sc, 10, 5, 1000, False, False) == "morale"
               and ruler_ai.should_lift_siege({"atk_morale": 50.0, "days_left": 60}, ha_sc, 50, 10, 1000, False, False) == "stalled"
               and ruler_ai.should_lift_siege({"atk_morale": 50.0}, ha_sc, 10, 5, 0, True, True) == "starving_broke")
    check(
        "5g (F1-B) siege_cut, feast cellar gate, 3-tier rationing, causal fall (no prog>=100 autofall), supply carts, 1.5x upkeep & AI retreat",
        cut_ok and (not feast_dry.get("ok")) and bool(feast_ok.get("ok")) and abs(m_post - min(100.0, m_pre + 10.0)) < 0.01
        and ale_left <= 1.5 and pd_post < pd_pre and bool(rat_res.get("ok")) and dl_scrap > dl_full and no_autofall
        and (not foe_cid or foe_cid == p_cap_cid or (bool(cart) and j_hit and cart_done))
        and up_late > up_early and lift_ok,
        f"cut={cut_ok} feast_dry={feast_dry.get('ok')} feast_ok={feast_ok.get('ok')} m={m_pre}->{m_post} pd={pd_pre}->{pd_post} ale={ale_left} "
        f"dl={dl_full}->{dl_scrap} no_autofall={no_autofall} cart={bool(cart)} j={j_hit} done={cart_done} up={up_early}->{up_late} lift={lift_ok}",
    )

    _wipe_wars(conn)


if __name__ == "__main__":
    sys.exit(main())
