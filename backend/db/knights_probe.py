"""
knights_probe.py — offline probe for the Knights epic, phase P1a.

Covers:
  1. Roster by `home_id` (never by `LOCATED_IN`), including a captive knight,
     foreign knights visiting/captive at the fort excluded, `_plan_member`
     setting `home_id`, NPC knight refills minting `is_noble=True`, and all
     six duties (`hall`, `patrol`, `escort`, `with_lord`, `riding`, `captive`).
  2. Top-title binding (a Duke's keep knights count on the Duchy only, never
     also on his demesne County).
  3. `sync(conn, state, title_id)` writes the derived cache (`retinue`,
     `patrol`, `escort`, `patrol_cids`, `escort_cids`) and ignores NPC rulers.
  4. Reboot staffing (`ensure_castle_household`) mints no duplicate for a
     captive or travelling knight, and mints no knights after first staffing
     at the player's seat; `death_engine.kill`, `drama_engine.apply_dismissal`,
     and `crime_actions.banish` never queue a `household_knight` refill at the
     player's fort.
  5. Leaving clears the roster for real (dismissal, exile, banishment,
     desertion, dungeon recruit/concubine strip `Household`/`Household Knight`,
     update `home_id`, drop cid from `patrol_cids`/`escort_cids`, release his
     squire); `dungeon.release` walks a knight home (`LOCATED_IN` to his keep,
     `assign_bed_for`).
  6. Knights get no bound page (`_fort_nobles`, `ensure_noble_attendants`,
     `ensure_page`, `page_of`), while a page already bound in an existing
     world keeps his post.
  7. Migration in both directions (`retinue > roster` mints the difference
     with `home_id` and beds; `retinue < roster` lets the roster win and notes
     it in the account), player only, once on first load.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import crime_actions  # noqa: E402
from db import death_engine  # noqa: E402
from db import drama_engine  # noqa: E402
from db import dungeon  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import knights  # noqa: E402
from db import lieges  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _mint_test_knight(conn, cid, name, home_id, loc_id=None, set_martial=False):
    knights._ensure_home_col(conn)
    pg.insert_placeholder_char(
        conn, cid, name, datetime.date(1040, 5, 10), "Male",
        is_noble=True,
        roles=["Resident", "Household", "Household Knight"],
        dynasty="of Testkeep",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id or home_id},
    )
    if set_martial:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = 12",
            {"c": cid, "h": home_id},
        )
    else:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": home_id},
        )
    return cid


def _delete_char(conn, cid):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})


def _open_world_copy():
    import shutil
    import tempfile
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="knights_probe_"
    )
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    return db_path


def main():
    db_path = _open_world_copy()
    print(f"knights_probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    fe.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)

    pid = knights.player_id(conn)
    top_tid = knights.top_title_of(conn, pid)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id)
    knights.backfill_fort_knight_homes(conn, fort_id)

    foreign_row = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, t.id ORDER BY t.id LIMIT 1",
        {"p": pid},
    )
    npc_cid, npc_tid = foreign_row[0], foreign_row[1]
    npc_top = lieges.top_title(conn, npc_cid) or npc_tid
    npc_fort = knights.seat_fort_of(conn, npc_top, holder_cid=npc_cid)

    sett_row = _one(
        conn,
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1",
    )
    any_settlement = sett_row[0] if sett_row else fort_id

    # -----------------------------------------------------------------------
    # 1. Roster by home_id (never by LOCATED_IN) + duties + _plan_member
    # -----------------------------------------------------------------------
    print("\n1. Roster by home_id, duties, _plan_member, martial_of, and noble knight refills")
    base_ros = knights.roster(conn, top_tid)
    check("player top title has an initial knight roster", len(base_ros) >= 1, str(base_ros))

    # A knight whose home_id is the fort/keep stays in roster even when LOCATED_IN is elsewhere.
    # Leave c.martial unset on k_roam so roster() must resolve it via war_engine.martial_of (N1/Q6(4)).
    k_roam = _mint_test_knight(
        conn, "ch_probe_k_roam", "Sir Roaming of Testkeep",
        home_id=(keep_id or fort_id), loc_id=any_settlement,
        set_martial=False,
    )
    # A foreign knight standing inside our keep whose home_id is npc_fort is NOT in our roster.
    k_foreign = _mint_test_knight(
        conn, "ch_probe_k_foreign", "Sir Foreign of Elsewhere",
        home_id=npc_fort, loc_id=(keep_id or fort_id),
        set_martial=False,
    )
    ros1 = knights.roster(conn, top_tid)
    ros1_ids = {k["cid"] for k in ros1}
    by_id1 = {k["cid"]: k for k in ros1}
    check(
        "roster includes knight by home_id even when LOCATED_IN is a settlement",
        k_roam in ros1_ids,
        str(ros1_ids),
    )
    check(
        "roster resolves martial via war_engine.martial_of when c.martial was NULL (N1)",
        isinstance(by_id1[k_roam].get("martial"), int)
        and by_id1[k_roam]["martial"] == we.martial_of(conn, k_roam)
        and by_id1[k_roam]["martial"] > 0,
        str(by_id1.get(k_roam)),
    )
    check(
        "roster excludes foreign knight whose LOCATED_IN is our keep",
        k_foreign not in ros1_ids,
        str(ros1_ids),
    )
    _delete_char(conn, k_foreign)

    # Check duties: hall -> patrol -> escort -> with_lord -> riding -> captive
    st_test = {"military": {top_tid: {"retinue": len(ros1), "patrol_cids": [], "escort_cids": []}}}
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check("default duty is 'hall'", by_id[k_roam]["duty"] == "hall", str(by_id[k_roam]))

    st_test["military"][top_tid]["patrol_cids"] = [k_roam]
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check("patrol_cids sets duty to 'patrol'", by_id[k_roam]["duty"] == "patrol", str(by_id[k_roam]))

    st_test["military"][top_tid]["patrol_cids"] = []
    st_test["military"][top_tid]["escort_cids"] = [k_roam]
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check("escort_cids sets duty to 'escort'", by_id[k_roam]["duty"] == "escort", str(by_id[k_roam]))

    # with_lord via GameState.journeys
    old_journeys = (_one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')") or [""])[0]
    conn.execute(
        "MATCH (g:GameState) SET g.journeys = $j",
        {"j": json.dumps([{"v": 2, "char_id": pid, "party": {"leader": pid, "guards": [k_roam]}}])},
    )
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check("travelling in v2 journey sets duty to 'with_lord'", by_id[k_roam]["duty"] == "with_lord", str(by_id[k_roam]))
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": old_journeys})

    # riding via live HostNode
    conn.execute(
        "CREATE (h:HostNode {"
        "id: 'host_probe_knights', war_id: 'w_probe', owner_title: $t, "
        "side: 'attacker', banners: 50, knights: $ks, levy: '[]', "
        "commander_cid: $p, contributions: '{}', state: 'marching', "
        "loc_id: $f, target_loc: $f, journey_trip: '', siege_progress: 0, "
        "siege_supply: 100, garrison: 0, created_day: 1, detail: '{}'"
        "})",
        {"t": top_tid, "p": pid, "f": fort_id, "ks": json.dumps([k_roam])},
    )
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check("live HostNode knights sets duty to 'riding'", by_id[k_roam]["duty"] == "riding", str(by_id[k_roam]))
    conn.execute("MATCH (h:HostNode {id: 'host_probe_knights'}) DETACH DELETE h")

    # captive via dungeon.capture
    dungeon.capture(conn, k_roam, npc_top, 100, "battle")
    by_id = {k["cid"]: k for k in knights.roster(conn, top_tid, state=st_test)}
    check(
        "captured knight stays in roster by home_id with duty 'captive'",
        k_roam in by_id and by_id[k_roam]["duty"] == "captive",
        str(by_id.get(k_roam)),
    )

    # _plan_member sets home_id, and hire_replacement for a knight mints is_noble=True
    batch = hg._MintBatch(conn, npc_fort, hg._game_date(conn), hg._fort_religion(conn, npc_fort))
    mock_k = hg._seeded_roll("probe_plan_member_k", "Sir Plan of Test", 28, "Male", True, hg._game_date(conn))
    pm_cid = hg._plan_member(
        batch, "Sir Plan of Test", 28, "Male",
        ["Resident", "Household", "Household Knight"], True, mock_k,
        hg._game_date(conn), dynasty="of Test",
    )
    batch.flush()
    pm_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, ''), coalesce(c.is_noble, false)", {"c": pm_cid})
    check("_plan_member sets home_id to batch.fort_id", pm_row and pm_row[0] == npc_fort and pm_row[1] is True, str(pm_row))
    _delete_char(conn, pm_cid)

    hr_cid = hg.hire_replacement(conn, npc_fort, "household_knight", "probe_npc_knight_refill_seed")
    hr_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false), coalesce(c.home_id, '')", {"c": hr_cid})
    check("hire_replacement of household_knight (NPC) mints is_noble=True", hr_row and hr_row[0] is True and bool(hr_row[1]), str(hr_row))
    _delete_char(conn, hr_cid)

    # -----------------------------------------------------------------------
    # 2. Top-title binding & Multi-title sync (Q7)
    # -----------------------------------------------------------------------
    print("\n2. Top-title binding & Multi-title sync (Q7)")
    # The probe's new title must OUTRANK what the player already holds, or it is not his top title: on a
    # fresh world the player already holds a Duke realm title at the seat, so a second Duke ties and the
    # id decides. A King strictly outranks it; on a Count-topped world the plain Duchy is used.
    _top_tier = (_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top_tid}) or [""])[0]
    _probe_tier = "Duke" if _top_tier in ("Count", "Barony", "") else "King"
    conn.execute(
        "CREATE (t:TitleNode {id: 'title_duchy_probe_k', name: 'Duchy of Probia', "
        "tier: $tier, gold: 1000, military_strength: 100, succession_law: 'primogeniture', polygon: ''})",
        {"tier": _probe_tier},
    )
    conn.execute(
        "MATCH (p:Character {id: $p}), (t:TitleNode {id: 'title_duchy_probe_k'}) "
        "CREATE (p)-[:HOLDS_TITLE]->(t)",
        {"p": pid},
    )
    conn.execute(
        "MATCH (t:TitleNode {id: 'title_duchy_probe_k'}), (f:LocationNode {id: $f}) "
        "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
        {"f": fort_id},
    )
    ros_lower = knights.roster(conn, top_tid)
    ros_duchy = knights.roster(conn, "title_duchy_probe_k")
    check("lower demesne County returns empty roster when player holds a Duchy", ros_lower == [], str(ros_lower))
    check(
        "top Duchy title owns the seat fort's knight roster",
        len(ros_duchy) == len(ros1) and {k["cid"] for k in ros_duchy} == ros1_ids,
        f"{len(ros_duchy)} vs {len(ros1)}",
    )
    # Q7 check: syncing when player holds Duchy + seat County mirrors derived
    # retinue/patrol/escort/hall onto the seat County instead of writing 0,
    # and never creates a retinue=0 book on a non-seat lower title.
    conn.execute(
        "CREATE (t:TitleNode {id: 'title_county_other_probe_k', name: 'County of Faraway', "
        "tier: 'Count', gold: 100, military_strength: 50, succession_law: 'primogeniture', polygon: ''})"
    )
    conn.execute(
        "MATCH (p:Character {id: $p}), (t:TitleNode {id: 'title_county_other_probe_k'}) "
        "CREATE (p)-[:HOLDS_TITLE]->(t)",
        {"p": pid},
    )
    conn.execute(
        "MATCH (t:TitleNode {id: 'title_county_other_probe_k'}), (f:LocationNode {id: $f}) "
        "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
        {"f": npc_fort},
    )
    active_duchy = [k["cid"] for k in ros_duchy if k["duty"] != "captive"]
    st_q7 = {
        "military": {
            "title_duchy_probe_k": {
                "retinue": len(active_duchy),
                "patrol_cids": active_duchy[:1],
                "escort_cids": [],
            }
        }
    }
    knights.sync_player_titles(conn, state=st_q7)
    seat_cnt_book = st_q7["military"].get(top_tid) or {}
    check(
        "Q7: Duke + seat County mirrors retinue/patrol/hall onto seat County book (not 0) and creates no retinue=0 book on non-seat County",
        seat_cnt_book.get("retinue") == len(active_duchy)
        and seat_cnt_book.get("patrol") == len(active_duchy[:1])
        and "title_county_other_probe_k" not in st_q7["military"],
        f"mil={st_q7['military']}",
    )
    check(
        "Q2(3): is_player_fort checks only the top title's seat fort (not secondary non-seat titles)",
        knights.is_player_fort(conn, fort_id) is True
        and knights.is_player_fort(conn, npc_fort) is False,
        f"fort_id={fort_id} npc_fort={npc_fort}",
    )
    conn.execute("MATCH (t:TitleNode {id: 'title_county_other_probe_k'}) DETACH DELETE t")
    conn.execute("MATCH (t:TitleNode {id: 'title_duchy_probe_k'}) DETACH DELETE t")

    # -----------------------------------------------------------------------
    # 3. sync writes the cache + dungeon.release & assign_bed_for (Q1/Q6(1))
    # -----------------------------------------------------------------------
    print("\n3. sync writes the cache, dungeon.release walks knight home, and assign_bed_for (Q1)")
    active_non_captive = [k["cid"] for k in knights.roster(conn, top_tid) if k["duty"] != "captive"]
    st_sync = {
        "military": {
            top_tid: {
                "retinue": 99,
                "patrol": 9,
                "escort": 9,
                "patrol_cids": [k_roam] + active_non_captive[:1],
                "escort_cids": [k_roam, "ch_nonexistent"],
            }
        }
    }
    m_synced = knights.sync(conn, st_sync, top_tid)
    check(
        "sync sets retinue to active (roster minus captives)",
        m_synced["retinue"] == len(active_non_captive),
        str(m_synced),
    )
    check(
        "sync prunes captive and nonexistent cids from patrol_cids/escort_cids and updates int cache",
        m_synced["patrol_cids"] == active_non_captive[:1]
        and m_synced["patrol"] == len(active_non_captive[:1])
        and m_synced["escort_cids"] == []
        and m_synced["escort"] == 0,
        str(m_synced),
    )
    npc_book = knights.sync(conn, st_sync, npc_top)
    check(
        "sync ignores NPC rulers and creates no NPC military book",
        npc_book is None and npc_top not in st_sync["military"],
        str(st_sync["military"].keys()),
    )

    # Release k_roam from captivity: walks home to keep_id (or fort_id) and gets a SLEEPS_AT bed.
    conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": k_roam})
    dungeon.release(conn, k_roam, "released", day=105, send_home=True)
    loc_after = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": k_roam})
    bed_after = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id, r.name, r.blob",
        {"c": k_roam},
    )
    check(
        "dungeon.release walks knight home to his keep structure",
        loc_after and loc_after[0] == (keep_id or fort_id),
        str(loc_after),
    )
    check(
        "dungeon.release assigns a bed (SLEEPS_AT) in the keep",
        bool(bed_after and bed_after[0]) if keep_id else True,
        str(bed_after),
    )

    # Q1 / Q6(1): Verify assign_bed_for room role filtering and owner_cids persistence.
    if keep_id:
        keep_rooms_orig = _rows(
            conn,
            "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
            {"b": keep_id},
        )
        if len(keep_rooms_orig) >= 4:
            r0_id, r1_id, r2_id, r3_id = [r[0] for r in keep_rooms_orig[:4]]
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $nm, r.blob = $b",
                {"nm": "Lord's Solar", "r": r0_id, "b": json.dumps({"room_role": "solar", "plan_key": "solar", "owner_cids": [pid]})},
            )
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = 'Family Chamber', r.blob = $b",
                {"r": r1_id, "b": json.dumps({"room_role": "family_chamber", "owner_cids": []})},
            )
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $nm, r.blob = $b",
                {"nm": "Retainers' Lodging A", "r": r2_id, "b": json.dumps({"room_role": "lodging_chamber", "plan_key": "lodging_chamber", "owner_cids": ["ch_other_k"]})},
            )
            # r3 has room_role='lodging' and NO initial owner_cids key (0 owners -> fewest owners!)
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $nm, r.blob = $b",
                {"nm": "Retainers' Lodging B", "r": r3_id, "b": json.dumps({"room_role": "lodging", "plan_key": "lodging_chamber"})},
            )
            for rid_extra, _rn, _rb in keep_rooms_orig[4:]:
                conn.execute(
                    "MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                    {"r": rid_extra, "b": json.dumps({"room_role": "guest_chamber", "reserved": True})},
                )
            # Even if k_roam was erroneously sleeping in the Solar, assign_bed_for moves him to r3 (fewest-owner lodging)
            conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": k_roam})
            conn.execute(
                "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                {"c": k_roam, "r": r0_id},
            )
            assigned_rid = knights.assign_bed_for(conn, k_roam, keep_id)
            r3_blob_raw = (_one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": r3_id}) or ["{}"])[0]
            r3_blob = json.loads(r3_blob_raw or "{}")
            check(
                "Q1: assign_bed_for never leaves a knight in solar/family/guest chamber, picks fewest-owner lodging, and writes cid to owner_cids",
                assigned_rid == r3_id
                and r3_blob.get("room_role") in ("lodging", "lodging_chamber")
                and k_roam in (r3_blob.get("owner_cids") or []),
                f"assigned={assigned_rid} expected={r3_id} blob={r3_blob}",
            )
            # Now test fallback when keep has NO lodging rooms (only solar, family_chamber, guest_chamber, and guard_room)
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = 'Guard Room', r.blob = $b",
                {"r": r2_id, "b": json.dumps({"room_role": "guard_room", "owner_cids": []})},
            )
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $nm, r.blob = $b",
                {"nm": "Children's Nursery", "r": r3_id, "b": json.dumps({"room_role": "chamber", "owner_cids": []})},
            )
            # castle-beds (noble_lodging): an UNOWNED family chamber is a spare a
            # noble may take as the last private tier, so the fallback is tested
            # with the family chamber held by the lord's kin (a synthetic owner,
            # which noble_lodging respects): nothing private is free.
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                {"r": r1_id, "b": json.dumps({"room_role": "family_chamber", "owner_cids": ["ch_lords_kin"]})},
            )
            # THE GUEST RESERVE (user, 11-05): a keep keeps 4 spare rooms free
            # for guests and hands out only the rest, so this keep is given
            # exactly the reserve (4 guest chambers, the rest store rooms):
            # nothing spare is the knight's to take.
            for rid_extra, _rn, _rb in keep_rooms_orig[8:]:
                conn.execute(
                    "MATCH (r:LocationNode {id: $r}) SET r.name = 'Store Room', r.blob = $b",
                    {"r": rid_extra, "b": json.dumps({"room_role": "storeroom"})},
                )
            # The fixture's rooms are the keep's first four BY ID, whatever they were (a big keep
            # sorts stairs first), and the renamed "Store Rooms" keep their real beds; the common-bed
            # list (sleep_assign._bedrooms) counts only rooms with a bed in them, so the Guard Room
            # is given one: one bed moved in from a store room, moved back below.
            from db import sleep_assign as _sa
            _bed_moved = None
            if not _one(conn, "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                              "WHERE a.type = 'AssetPoint' AND a.name IN $beds RETURN a.id ORDER BY a.id LIMIT 1",
                        {"r": r2_id, "beds": _sa.BED_ASSETS}):
                for rid_extra, _rn, _rb in keep_rooms_orig[8:]:
                    _a = _one(conn, "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                                    "WHERE a.type = 'AssetPoint' AND a.name IN $beds RETURN a.id ORDER BY a.id LIMIT 1",
                              {"r": rid_extra, "beds": _sa.BED_ASSETS})
                    if _a:
                        _bed_moved = (_a[0], rid_extra)
                        break
                if _bed_moved:
                    conn.execute("MATCH (r:LocationNode {id: $r})-[e:CONTAINS]->(a:LocationNode {id: $a}) DELETE e",
                                 {"r": _bed_moved[1], "a": _bed_moved[0]})
                    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                                 {"r": r2_id, "a": _bed_moved[0]})
            conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": k_roam})
            fallback_rid = knights.assign_bed_for(conn, k_roam, keep_id)
            if _bed_moved:
                conn.execute("MATCH (r:LocationNode {id: $r})-[e:CONTAINS]->(a:LocationNode {id: $a}) DELETE e",
                             {"r": r2_id, "a": _bed_moved[0]})
                conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                             {"r": _bed_moved[1], "a": _bed_moved[0]})
            r2_blob = json.loads((_one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": r2_id}) or ["{}"])[0] or "{}")
            check(
                "Q1: when keep has no lodging, assign_bed_for falls back to guard/servant room (never solar/family/nursery) and writes no owner_cids",
                fallback_rid == r2_id and k_roam not in (r2_blob.get("owner_cids") or []),
                f"fallback_rid={fallback_rid} expected={r2_id} r2_blob={r2_blob} "
                f"got={_one(conn, 'MATCH (r:LocationNode {id: $r}) RETURN r.name, r.blob', {'r': fallback_rid or ''})}",
            )
            # Restore original room names and blobs
            for rid_orig, rname_orig, rblob_orig in keep_rooms_orig:
                conn.execute(
                    "MATCH (r:LocationNode {id: $r}) SET r.name = $n, r.blob = $b",
                    {"r": rid_orig, "n": rname_orig or "", "b": rblob_orig or ""},
                )
            knights.assign_bed_for(conn, k_roam, keep_id)

    m_after_rel = knights.sync(conn, st_sync, top_tid)
    check(
        "released knight returns to active retinue count",
        m_after_rel["retinue"] == len(active_non_captive) + 1,
        str(m_after_rel),
    )

    # -----------------------------------------------------------------------
    # 4. Reboot staffing mints no duplicate for a captive knight + refill guards (Q2/Q3/Q6(2))
    # -----------------------------------------------------------------------
    print("\n4. Staffing guards (pre-P1a captive backfill Q2, captive migration Q3, no duplicate on reboot)")
    # Q2 / Q6(2): Simulate a pre-P1a knight whose home_id is '' AND who was captured
    # BEFORE backfill_fort_knight_homes / ensure_castle_household / migrate_player ran.
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = ''", {"c": k_roam})
    dungeon.capture(conn, k_roam, npc_top, 110, "battle")
    knights.backfill_fort_knight_homes(conn, fort_id)
    healed_home = (_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": k_roam}) or [""])[0]
    check(
        "Q2/Q6(2): backfill_fort_knight_homes heals home_id on a pre-P1a knight who is currently captive elsewhere",
        healed_home in set(knights.seat_homes(conn, fort_id)),
        f"healed_home={healed_home}",
    )
    before_count = knights.count_at_fort(conn, fort_id)
    hg.ensure_castle_household(conn, fort_id)
    after_count = knights.count_at_fort(conn, fort_id)
    fblob_staffed = drama_engine._fort_blob(conn, fort_id)
    check(
        "reboot ensure_castle_household mints no duplicate when a knight is captive and stamps knights_staffed_v1",
        after_count == before_count and fblob_staffed.get("knights_staffed_v1") is True,
        f"before={before_count} after={after_count} blob={fblob_staffed.get('knights_staffed_v1')}",
    )
    # Q3: migrate_player when a knight is captive and cached_ret == total_roster must NOT mint a duplicate!
    total_with_captive = len(knights.roster(conn, top_tid))
    st_q3 = {
        "military": {
            top_tid: {"retinue": total_with_captive, "drill": "none", "walls": 0, "patrol": 0, "escort": 0}
        }
    }
    knights.migrate_player(conn, st_q3, title_id=top_tid, force=True)
    check(
        "Q3: migrate_player compares cached_ret against total roster (including captives) and mints no duplicate",
        len(knights.roster(conn, top_tid)) == total_with_captive
        and st_q3["military"][top_tid]["retinue"] == total_with_captive - 1,
        f"total={len(knights.roster(conn, top_tid))} expected={total_with_captive} mil={st_q3['military'][top_tid]}",
    )
    dungeon.release(conn, k_roam, "released", day=112, send_home=True)

    # Also check NPC fort with a pre-P1a captive knight (home_id='' before capture):
    hg.ensure_castle_household(conn, npc_fort)
    npc_knights = _rows(
        conn,
        "MATCH (c:Character) WHERE c.home_id IN $homes "
        "AND coalesce(c.is_dead, false) = false AND 'Household Knight' IN c.roles "
        "RETURN c.id ORDER BY c.id",
        {"homes": knights.seat_homes(conn, npc_fort)},
    )
    if npc_knights:
        nk0 = npc_knights[0][0]
        npc_before = knights.count_at_fort(conn, npc_fort)
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = ''", {"c": nk0})
        dungeon.capture(conn, nk0, top_tid, 115, "battle")
        hg.ensure_castle_household(conn, npc_fort)
        npc_after = knights.count_at_fort(conn, npc_fort)
        check(
            "NPC fort ensure_castle_household backfills and counts captive knight by home_id (no duplicate minted)",
            npc_after == npc_before,
            f"before={npc_before} after={npc_after}",
        )
        dungeon.release(conn, nk0, "released", day=116, send_home=True)

    # Death of a player knight never queues a household_knight refill at the player's fort,
    # and on_death scrubs him from room owner_cids and releases his squire (Q4(4)).
    k_die = _mint_test_knight(conn, "ch_probe_k_die", "Sir Mortal of Testkeep", home_id=(keep_id or fort_id))
    if keep_id:
        knights.assign_bed_for(conn, k_die, keep_id)
    sq_die = "ch_probe_squire_die"
    pg.insert_placeholder_char(
        conn, sq_die, "Tom the Squire", datetime.date(1049, 2, 1), "Male",
        is_noble=True, roles=["Resident", "Household", "Squire"],
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $k", {"c": sq_die, "k": k_die})
    check("squire_of returns the bound squire's cid", knights.squire_of(conn, k_die) == sq_die)
    # Move k_die away from home before death to test Q4(4) away-from-home owner_cids cleanup
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": k_die})
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": k_die, "l": any_settlement},
    )
    fblob_before = drama_engine._fort_blob(conn, fort_id)
    q_before = [q for q in (fblob_before.get("pending_hire_queue") or []) if q.get("role") == "household_knight"]
    death_engine.kill(conn, k_die, "struck down in probe", int(drama_engine.now_abs(conn) or (datetime.date(1066, 4, 1).toordinal() * 1440)))
    fblob_after = drama_engine._fort_blob(conn, fort_id)
    q_after = [q for q in (fblob_after.get("pending_hire_queue") or []) if q.get("role") == "household_knight"]
    still_in_owners = False
    for _rid, b_str in _rows(
        conn,
        "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id, r.blob",
        {"f": fort_id},
    ):
        if b_str and k_die in ((json.loads(b_str) or {}).get("owner_cids") or []):
            still_in_owners = True
    check(
        "death_engine.kill never queues a household_knight refill at the player's fort, scrubs owner_cids, and releases squire",
        len(q_after) == len(q_before)
        and not still_in_owners
        and knights.squire_of(conn, k_die) is None,
        f"q={q_before}->{q_after} owners={still_in_owners} sq={knights.squire_of(conn, k_die)}",
    )
    _delete_char(conn, sq_die)
    _delete_char(conn, k_die)

    # -----------------------------------------------------------------------
    # 5. Leaving clears the roster for real (dismissal, exile, banish, desert, recruit, concubine) + Q4/Q6(3)
    # -----------------------------------------------------------------------
    print("\n5. Leaving clears the roster, decrements retinue across all 6 lanes, and preserves non-knights (Q4/Q6(3))")
    sq_cid = "ch_probe_squire_1"
    pg.insert_placeholder_char(
        conn, sq_cid, "Wat the Squire", datetime.date(1048, 3, 1), "Male",
        is_noble=True, roles=["Resident", "Household", "Squire"],
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": sq_cid, "l": keep_id or fort_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.serves_cid = $k, c.home_id = $h",
        {"c": sq_cid, "k": k_roam, "h": keep_id or fort_id},
    )

    # First test dismissing a HALL knight (NOT in patrol_cids/escort_cids) — Q4(2)/Q6(3)
    k_hall_dis = _mint_test_knight(conn, "ch_probe_k_hall_dis", "Sir Hallman of Testkeep", home_id=(keep_id or fort_id))
    fs = fe._load_state(conn)
    knights.sync(conn, fs, top_tid)
    ret_before_hall_dis = fs["military"][top_tid]["retinue"]
    fe._save_state(conn, fs)
    drama_engine.apply_dismissal(conn, fort_id, k_hall_dis, 99 * 1440, "probe_dismiss_hall", move_home=True)
    ret_after_hall_dis = fe._load_state(conn)["military"][top_tid]["retinue"]
    check(
        "Q4(2)/Q6(3): dismissing a hall knight (not in patrol_cids) decrements persisted military.retinue",
        ret_after_hall_dis == ret_before_hall_dis - 1
        and k_hall_dis not in {k["cid"] for k in knights.roster(conn, top_tid)},
        f"{ret_before_hall_dis} -> {ret_after_hall_dis}",
    )
    _delete_char(conn, k_hall_dis)

    # Next test dismissing a PATROL knight with a bound squire
    fs = fe._load_state(conn)
    fs.setdefault("military", {})[top_tid] = {
        "retinue": len(knights.roster(conn, top_tid)),
        "drill": "none",
        "walls": 0,
        "patrol": 1,
        "escort": 0,
        "patrol_cids": [k_roam],
        "escort_cids": [],
    }
    ret_before_roam = fs["military"][top_tid]["retinue"]
    fe._save_state(conn, fs)

    drama_engine.apply_dismissal(conn, fort_id, k_roam, 100 * 1440, "probe_dismiss", move_home=True)
    ros_after_dismiss = {k["cid"] for k in knights.roster(conn, top_tid)}
    fs_after_dismiss = fe._load_state(conn)
    m_after_dismiss = fs_after_dismiss["military"][top_tid]
    k_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')",
        {"c": k_roam},
    )
    sq_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, '')",
        {"c": sq_cid},
    )
    fblob_dis = drama_engine._fort_blob(conn, fort_id)
    q_dis = [q for q in (fblob_dis.get("pending_hire_queue") or []) if q.get("role") == "household_knight"]
    check(
        "dismissed knight leaves roster and decrements persisted military.retinue",
        k_roam not in ros_after_dismiss and m_after_dismiss["retinue"] == ret_before_roam - 1,
        f"ros={ros_after_dismiss} mil={m_after_dismiss}",
    )
    check(
        "dismissed knight loses Household/Household Knight roles and fort home_id",
        k_row and "Household Knight" not in (k_row[0] or [])
        and "Household" not in (k_row[0] or [])
        and k_row[1] not in set(knights.seat_homes(conn, fort_id)),
        str(k_row),
    )
    check(
        "dismissed knight is dropped from patrol_cids and patrol cache",
        k_roam not in m_after_dismiss.get("patrol_cids", [])
        and m_after_dismiss.get("patrol") == 0,
        str(m_after_dismiss),
    )
    check("dismissed knight's squire is released (serves_cid == '')", sq_row and sq_row[0] == "", str(sq_row))
    check("apply_dismissal never queues a household_knight refill at player fort", len(q_dis) == len(q_before), str(q_dis))

    # Test banish: decrements retinue AND queues no household_knight refill at player fort
    k_ban = _mint_test_knight(conn, "ch_probe_k_ban", "Sir Banished of Testkeep", home_id=(keep_id or fort_id))
    knights.sync_player_titles(conn)
    ret_before_ban = fe._load_state(conn)["military"][top_tid]["retinue"]
    crime_actions.banish(conn, k_ban, 120)
    ret_after_ban = fe._load_state(conn)["military"][top_tid]["retinue"]
    ban_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')", {"c": k_ban})
    q_ban = [
        q for q in (drama_engine._fort_blob(conn, fort_id).get("pending_hire_queue") or [])
        if q.get("role") == "household_knight"
    ]
    check(
        "crime_actions.banish clears knight from roster, decrements retinue, strips roles, updates home_id, and queues no player refill",
        k_ban not in {k["cid"] for k in knights.roster(conn, top_tid)}
        and ret_after_ban == ret_before_ban - 1
        and "Household Knight" not in (ban_row[0] or [])
        and ban_row[1] not in set(knights.seat_homes(conn, fort_id))
        and len(q_ban) == len(q_before),
        f"ban_row={ban_row} ret={ret_before_ban}->{ret_after_ban} q_ban={q_ban}",
    )
    _delete_char(conn, k_ban)

    # Test apply_exile: decrements retinue
    k_ex = _mint_test_knight(conn, "ch_probe_k_ex", "Sir Exiled of Testkeep", home_id=(keep_id or fort_id))
    knights.sync_player_titles(conn)
    ret_before_ex = fe._load_state(conn)["military"][top_tid]["retinue"]
    drama_engine.apply_exile(conn, fort_id, k_ex, 120 * 1440)
    ret_after_ex = fe._load_state(conn)["military"][top_tid]["retinue"]
    ex_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')", {"c": k_ex})
    check(
        "drama_engine.apply_exile clears knight from roster, decrements retinue, strips roles, updates home_id",
        k_ex not in {k["cid"] for k in knights.roster(conn, top_tid)}
        and ret_after_ex == ret_before_ex - 1
        and "Household Knight" not in (ex_row[0] or [])
        and ex_row[1] not in set(knights.seat_homes(conn, fort_id)),
        f"ex_row={ex_row} ret={ret_before_ex}->{ret_after_ex}",
    )
    _delete_char(conn, k_ex)

    # Test desert_one: decrements retinue
    k_des = _mint_test_knight(conn, "ch_probe_k_des", "Sir Deserter of Testkeep", home_id=(keep_id or fort_id))
    knights.sync_player_titles(conn)
    ret_before_des = fe._load_state(conn)["military"][top_tid]["retinue"]
    knights.desert_one(conn, top_tid, cid=k_des)
    ret_after_des = fe._load_state(conn)["military"][top_tid]["retinue"]
    des_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')", {"c": k_des})
    check(
        "knights.desert_one clears knight from roster, decrements retinue, strips roles, updates home_id",
        k_des not in {k["cid"] for k in knights.roster(conn, top_tid)}
        and ret_after_des == ret_before_des - 1
        and "Household Knight" not in (des_row[0] or [])
        and des_row[1] not in set(knights.seat_homes(conn, fort_id)),
        f"des_row={des_row} ret={ret_before_des}->{ret_after_des}",
    )
    _delete_char(conn, k_des)

    # Test dungeon._fate_recruit: decrements retinue
    k_rec = _mint_test_knight(conn, "ch_probe_k_rec", "Sir Turncoat of Testkeep", home_id=(keep_id or fort_id))
    conn.execute("MATCH (c:Character {id: $s}) SET c.serves_cid = $k", {"s": sq_cid, "k": k_rec})
    knights.sync_player_titles(conn)
    dungeon.capture(conn, k_rec, npc_top, 125, "battle")
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:OPINION_OF {score: 100}]->(b)",
        {"a": k_rec, "b": npc_cid},
    )
    st_d = dungeon.load_state(conn)
    rec_d = st_d["p"].get(k_rec) or {"top": npc_top, "fort": npc_fort}
    rec_day = next(d for d in range(126, 200) if dungeon.h01(f"recruit|{k_rec}|{npc_cid}|{d}") < 0.5)
    dungeon._fate_recruit(conn, npc_cid, k_rec, rec_d, "", rec_day, "Sir Turncoat")
    ret_after_rec = fe._load_state(conn)["military"][top_tid]["retinue"]
    rec_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')", {"c": k_rec})
    sq_after_rec = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, '')", {"c": sq_cid})
    check(
        "dungeon._fate_recruit strips Household Knight, updates home_id to captor's keep/fort, releases squire, and syncs retinue",
        k_rec not in {k["cid"] for k in knights.roster(conn, top_tid)}
        and ret_after_rec == len([k for k in knights.roster(conn, top_tid) if k["duty"] != "captive"])
        and "Household Knight" not in (rec_row[0] or [])
        and rec_row[1] in set(knights.seat_homes(conn, npc_fort))
        and sq_after_rec[0] == "",
        f"rec_row={rec_row} sq={sq_after_rec} ret={ret_after_rec}",
    )
    _delete_char(conn, k_rec)

    # Test dungeon._fate_concubine: clears knight from roster and decrements retinue (Q6(3))
    k_conc = "ch_probe_k_conc"
    pg.insert_placeholder_char(
        conn, k_conc, "Dame Concubine of Testkeep", datetime.date(1044, 6, 1), "Female",
        is_noble=True,
        roles=["Resident", "Household", "Household Knight"],
        dynasty="of Testkeep",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": k_conc, "l": keep_id or fort_id},
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": k_conc, "h": keep_id or fort_id})
    knights.sync_player_titles(conn)
    ret_before_conc = fe._load_state(conn)["military"][top_tid]["retinue"]
    dungeon.capture(conn, k_conc, npc_top, 127, "battle")
    st_dc = dungeon.load_state(conn)
    rec_dc = st_dc["p"].get(k_conc) or {"top": npc_top, "fort": npc_fort}
    dungeon._fate_concubine(conn, npc_cid, k_conc, rec_dc, "", 128, "Dame Concubine")
    ret_after_conc = fe._load_state(conn)["military"][top_tid]["retinue"]
    conc_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')", {"c": k_conc})
    check(
        "dungeon._fate_concubine clears knight from roster, decrements retinue, strips Household Knight, updates home_id",
        k_conc not in {k["cid"] for k in knights.roster(conn, top_tid)}
        and ret_after_conc == ret_before_conc - 1
        and "Household Knight" not in (conc_row[0] or [])
        and conc_row[1] in set(knights.seat_homes(conn, npc_fort)),
        f"conc_row={conc_row} ret={ret_before_conc}->{ret_after_conc}",
    )
    _delete_char(conn, k_conc)

    # Q4(1)/(3): Non-knight servants keep 'Household' across on_leave, apply_exile, _fate_recruit, and bring_into_household
    srv_cid = "ch_probe_nonknight_srv"
    pg.insert_placeholder_char(
        conn, srv_cid, "Oswald the Chamberlain", datetime.date(1038, 4, 1), "Male",
        is_noble=False, roles=["Resident", "Household", "Chamberlain"],
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": srv_cid, "l": keep_id or fort_id},
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": srv_cid, "h": keep_id or fort_id})
    drama_engine.apply_exile(conn, fort_id, srv_cid, 130 * 1440)
    srv_roles_ex = (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": srv_cid}) or [[]])[0]
    dungeon.bring_into_household(conn, npc_cid, srv_cid, 130, fort=npc_fort)
    srv_roles_bh = (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": srv_cid}) or [[]])[0]
    check(
        "Q4: apply_exile and bring_into_household do not strip 'Household' from a non-knight servant",
        "Household" in (srv_roles_ex or []) and "Household" in (srv_roles_bh or []),
        f"ex={srv_roles_ex} bh={srv_roles_bh}",
    )
    _delete_char(conn, srv_cid)

    _delete_char(conn, sq_cid)
    _delete_char(conn, k_roam)

    # -----------------------------------------------------------------------
    # 6. Knights get no bound page (existing bound pages keep their post)
    # -----------------------------------------------------------------------
    print("\n6. Knights get no bound page")
    k_nopage = _mint_test_knight(conn, "ch_probe_k_nopage", "Sir Pageless of Testkeep", home_id=(keep_id or fort_id))
    nobles_att = hg._fort_nobles(conn, fort_id, include_ladies_in_waiting=False)
    nobles_sta = hg._fort_nobles(conn, fort_id, include_ladies_in_waiting=True)
    check(
        "_fort_nobles excludes Household Knight for attendant binding",
        k_nopage not in nobles_att and k_nopage in nobles_sta,
        f"att={k_nopage in nobles_att} sta={k_nopage in nobles_sta}",
    )
    hg.ensure_noble_attendants(conn, fort_id)
    check(
        "ensure_noble_attendants and ensure_page mint no page for a Household Knight",
        hg.page_of(conn, k_nopage) is None and hg.ensure_page(conn, fort_id, k_nopage) is None,
        str(hg.page_of(conn, k_nopage)),
    )
    # K6: A page bound to a Household Knight in an existing world is freed (serves_cid cleared)
    # while keeping his Page role, LOCATED_IN, and SLEEPS_AT bed intact.
    legacy_page = "ch_probe_legacy_page"
    pg.insert_placeholder_char(
        conn, legacy_page, "Pip the Legacy Page", datetime.date(1053, 6, 1), "Male",
        is_noble=False, roles=["Resident", "Household", "Page"],
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": legacy_page, "l": keep_id or fort_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.serves_cid = $k",
        {"c": legacy_page, "h": keep_id or fort_id, "k": k_nopage},
    )
    knights.assign_bed_for(conn, legacy_page, keep_id or fort_id)
    lp_bed_pre = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": legacy_page})
    lp_loc_pre = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": legacy_page})
    hg.ensure_noble_attendants(conn, fort_id)
    lp_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')", {"c": legacy_page})
    lp_bed_post = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": legacy_page})
    lp_loc_post = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": legacy_page})
    check(
        "page bound to a knight is freed (serves_cid cleared) while keeping his Page role, LOCATED_IN, and SLEEPS_AT",
        bool(
            hg.page_of(conn, k_nopage) is None
            and lp_row
            and "Page" in (lp_row[0] or [])
            and lp_row[1] == ""
            and lp_bed_pre and lp_bed_post == lp_bed_pre
            and lp_loc_pre and lp_loc_post == lp_loc_pre
        ),
        f"page_of={hg.page_of(conn, k_nopage)} row={lp_row} bed={lp_bed_pre}->{lp_bed_post} loc={lp_loc_pre}->{lp_loc_post}",
    )
    _delete_char(conn, legacy_page)
    _delete_char(conn, k_nopage)

    # -----------------------------------------------------------------------
    # 7. Migration in both directions (player only, first load)
    # -----------------------------------------------------------------------
    print("\n7. Migration in both directions (player only, first load)")
    ros_before_mig = knights.roster(conn, top_tid)
    n0 = len(ros_before_mig)

    # Direction A: cached retinue > roster -> mints the difference with home_id & beds
    want_up = n0 + 2
    st_mig_up = {
        "military": {
            top_tid: {"retinue": want_up, "drill": "none", "walls": 0, "patrol": 1, "escort": 1}
        }
    }
    knights.migrate_player(conn, st_mig_up, title_id=top_tid, force=True)
    ros_after_up = knights.roster(conn, top_tid, state=st_mig_up)
    minted_ids = sorted({k["cid"] for k in ros_after_up} - {k["cid"] for k in ros_before_mig})
    all_bedded = True
    for mcid in minted_ids:
        brow = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id, r.name, r.blob", {"c": mcid})
        if keep_id:
            if not (brow and brow[0]):
                all_bedded = False
            else:
                bdict = json.loads(brow[2] or "{}") if brow[2] else {}
                if knights._is_forbidden_knight_room(brow[1] or "", bdict):
                    all_bedded = False
    check(
        "migration (retinue > roster) mints the difference with home_id, is_noble=True, martial resolved, and permitted beds",
        len(ros_after_up) == want_up
        and len(minted_ids) == 2
        and all(k["is_noble"] and k["martial"] > 0 for k in ros_after_up if k["cid"] in minted_ids)
        and all_bedded
        and st_mig_up["military"][top_tid]["retinue"] == want_up
        and len(st_mig_up["military"][top_tid]["patrol_cids"]) == 1
        and len(st_mig_up["military"][top_tid]["escort_cids"]) == 1,
        f"ros={len(ros_after_up)} minted={minted_ids} bedded={all_bedded}",
    )

    # Idempotence when already migrated (force=False)
    st_mig_up["military"][top_tid]["retinue"] = want_up + 5
    knights.migrate_player(conn, st_mig_up, title_id=top_tid, force=False)
    check(
        "migration runs only once on first load (idempotent when knights_migrated is set)",
        len(knights.roster(conn, top_tid)) == want_up,
        str(len(knights.roster(conn, top_tid))),
    )

    # Direction B: cached retinue < roster -> roster wins and the account says so
    st_mig_down = {
        "military": {
            top_tid: {"retinue": 1, "drill": "none", "walls": 0, "patrol": 0, "escort": 0}
        },
        "tidings": [],
    }
    knights.migrate_player(conn, st_mig_down, title_id=top_tid, force=True)
    check(
        "migration (retinue < roster): roster wins and account tidings note it",
        st_mig_down["military"][top_tid]["retinue"] == want_up
        and len(knights.roster(conn, top_tid, state=st_mig_down)) == want_up
        and any("household knight" in t for t in (st_mig_down.get("tidings") or [])),
        f"mil={st_mig_down['military'][top_tid]} tidings={st_mig_down.get('tidings')}",
    )

    for mcid in minted_ids:
        _delete_char(conn, mcid)
    knights.sync_player_titles(conn)

    # -----------------------------------------------------------------------
    # 8. P1b — Finance side of the roster (caps, knight_cap, garrison_bonus,
    #    wages, sullen arrears + desertion, steward wage-cap trim, set_retinue)
    # -----------------------------------------------------------------------
    print("\n8. P1b — Finance side of the roster")
    from db import finance_military as fmil
    from db import finance_works as fw

    # 8a. Knights II K1 (user 10-26): the player's knights have NO CAP - the coin
    # is the limit. retinue_cap answers None for every tier, barracks or not.
    check(
        "K1 no cap: retinue_cap is None for every tier, with or without a barracks",
        all(fmil.retinue_cap({}, top_tid, t, b) is None
            for t in ("Count", "Duke", "King", "Emperor") for b in (False, True)),
    )
    check(
        "base_retinue_cap keeps NPC household quota (Count 1, Duke 3, King 5, Emperor 8)",
        (fmil.base_retinue_cap("Count"), fmil.base_retinue_cap("Duke"),
         fmil.base_retinue_cap("King"), fmil.base_retinue_cap("Emperor")) == (1, 3, 5, 8),
    )

    # 8b. knight_cap: NPC book with retinue 0 from walls = no book (default)
    st_npc_walls = {}
    fw.built_side_effects(st_npc_walls, npc_top, "Duke", "walls", npc=True)
    check(
        "knight_cap treats NPC walls-only book (retinue 0, walls > 0) as no book",
        fmil.knight_cap(st_npc_walls, npc_top, default=4) == 4
        and fmil.knight_cap(st_npc_walls, npc_top) is None,
        str(st_npc_walls),
    )

    # 8c. garrison_bonus counts only duty 'hall' knights for the player (scaled by lance_strength / 7.0 when conn is given)
    k_p1b_1 = _mint_test_knight(conn, "ch_probe_p1b_1", "Sir Hallman", home_id=(keep_id or fort_id))
    k_p1b_2 = _mint_test_knight(conn, "ch_probe_p1b_2", "Sir Roadman", home_id=(keep_id or fort_id))
    st_gb = fe._load_state(conn)
    knights.migrate_player(conn, st_gb, top_tid)
    knights.sync(conn, st_gb, top_tid)
    fe._save_state(conn, st_gb)
    ros_gb = knights.roster(conn, top_tid, state=st_gb)
    n_gb = len(ros_gb)
    exp_gb_conn = int(round(sum(
        fmil.GARRISON_PER_MAN * knights.lance_strength(conn, k["cid"]) / 7.0
        for k in ros_gb if k["duty"] == "hall"
    )))
    check(
        "all knights in hall -> garrison_bonus == 25 * roster (no conn) and lance-scaled sum (with conn)",
        fmil.garrison_bonus(st_gb, top_tid) == 25 * n_gb
        and fmil.garrison_bonus(st_gb, top_tid, conn=conn) == exp_gb_conn,
        f"gb={fmil.garrison_bonus(st_gb, top_tid)} gb_conn={fmil.garrison_bonus(st_gb, top_tid, conn=conn)} exp={exp_gb_conn} n={n_gb}",
    )

    assign_res = fmil.assign(conn, pid, top_tid, 1, 1)
    st_gb = fe._load_state(conn)
    ros_gb_after = knights.roster(conn, top_tid, state=st_gb)
    exp_gb_after_conn = int(round(sum(
        fmil.GARRISON_PER_MAN * knights.lance_strength(conn, k["cid"]) / 7.0
        for k in ros_gb_after if k["duty"] == "hall"
    )))
    check(
        "assign updates patrol_cids/escort_cids and garrison_bonus counts only 'hall' knights",
        assign_res.get("ok") is True
        and len(st_gb["military"][top_tid]["patrol_cids"]) == 1
        and len(st_gb["military"][top_tid]["escort_cids"]) == 1
        and fmil.garrison_bonus(st_gb, top_tid) == 25 * (n_gb - 2)
        and fmil.garrison_bonus(st_gb, top_tid, conn=conn) == exp_gb_after_conn,
        f"assign={assign_res} gb={fmil.garrison_bonus(st_gb, top_tid)} gb_conn={fmil.garrison_bonus(st_gb, top_tid, conn=conn)}",
    )
    fmil.assign(conn, pid, top_tid, 0, 0)

    # 8d. Wages & larder days in month_step (roster minus captives, per-knight lance_wage and lance larder)
    dungeon.capture(conn, k_p1b_2, npc_top, 140, "battle")
    st_w = fe._load_state(conn)
    knights.sync(conn, st_w, top_tid)
    active_w = [k for k in knights.roster(conn, top_tid, state=st_w) if k["duty"] != "captive"]
    exp_wages_w = sum(knights.lance_wage(conn, k["cid"]) for k in active_w)
    exp_larder_w = sum((1 + knights.lance_men(conn, k["cid"])) * fmil.LARDER_DAYS_PER_MAN for k in active_w)
    out_w = fmil.month_step(
        conn, st_w,
        {"id": top_tid, "tier": "Count", "gold": 5000, "holder": pid, "is_player": True},
        {},
    )
    check(
        "month_step charges per-knight lance_wage and (1 + lance_men) * 15 larder days per non-captive knight",
        out_w["gold_delta"] == -exp_wages_w
        and out_w["flags"].get("larder_days") == exp_larder_w,
        f"out_w={out_w} exp_wages={exp_wages_w} exp_larder={exp_larder_w}",
    )
    dungeon.release(conn, k_p1b_2, "released", day=141, send_home=True)

    # 8e. Arrears knight by knight: 1 month -> sullen + opinion fall; 2 months ->
    #     each unpaid knight rolls to leave by opinion & greed (multiple can leave;
    #     never riding/captive/with_lord), recording 'left_unpaid'
    def _set_op(a, b, sc):
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": a, "b": b, "s": int(sc)})

    def _get_op(a, b):
        r = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
        return int(r[0]) if r and r[0] is not None else 0

    k_p1b_greed = _mint_test_knight(conn, "ch_probe_p1b_greed", "Dame Greed", home_id=(keep_id or fort_id))
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.gender = 'Female'", {"c": k_p1b_greed, "t": ["Greedy"]})
    knights.set_lance_men(conn, k_p1b_1, 4, why="probe_arr_lance")
    knights.set_lance_men(conn, k_p1b_greed, 3, why="probe_arr_lance")

    for k in knights.roster(conn, top_tid):
        _set_op(k["cid"], pid, 35)
        if k["cid"] not in (k_p1b_1, k_p1b_2, k_p1b_greed):
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": k["cid"], "t": ["Loyal"]})
    _set_op(k_p1b_1, pid, -30)      # sullen hall knight
    _set_op(k_p1b_greed, pid, -20)  # greedy unhappy hall knight
    _set_op(k_p1b_2, pid, -90)      # even lower opinion, but we will put him 'riding'

    check(
        "leave_chance rises with bad opinion and with Greed vs Loyal traits",
        knights.leave_chance(conn, pid, k_p1b_1, arrears_months=2, op_score=-30, traits=())
        > knights.leave_chance(conn, pid, k_p1b_1, arrears_months=2, op_score=10, traits=())
        and knights.leave_chance(conn, pid, k_p1b_greed, arrears_months=2, op_score=-15, traits=("Greedy",))
        > knights.leave_chance(conn, pid, k_p1b_greed, arrears_months=2, op_score=-15, traits=("Loyal",)),
    )

    st_arr = fe._load_state(conn)
    st_arr.setdefault("arrears", {})[top_tid] = 1
    out_arr1 = fmil.month_step(
        conn, st_arr,
        {"id": top_tid, "tier": "Count", "gold": 0, "holder": pid, "is_player": True},
        {"day_ord": 150},
    )
    check(
        "arrears 1: sullen line in facts, nobody deserts, and opinion toward lord falls by 5",
        fmil.SULLEN_LINE in (out_arr1["flags"].get("facts") or [])
        and out_arr1["tidings"] == []
        and _get_op(k_p1b_1, pid) == -35
        and _get_op(k_p1b_greed, pid) == -25,
        f"out={out_arr1} op1={_get_op(k_p1b_1, pid)} op_greed={_get_op(k_p1b_greed, pid)}",
    )

    # Put k_p1b_2 on a live HostNode ('riding') so he must NOT desert despite -95 opinion
    conn.execute(
        "CREATE (h:HostNode {"
        "id: 'host_probe_p1b', war_id: 'w_probe_p1b', owner_title: $t, "
        "side: 'attacker', banners: 50, knights: $ks, levy: '[]', "
        "commander_cid: $p, contributions: '{}', state: 'marching', "
        "loc_id: $f, target_loc: $f, journey_trip: '', siege_progress: 0, "
        "siege_supply: 100, garrison: 0, created_day: 1, detail: '{}'"
        "})",
        {"t": top_tid, "p": pid, "f": fort_id, "ks": json.dumps([k_p1b_2])},
    )
    knights.set_lance_men(conn, k_p1b_1, 4, why="probe_arr_lance")
    knights.set_lance_men(conn, k_p1b_greed, 3, why="probe_arr_lance")
    st_arr["arrears"][top_tid] = 2
    out_arr2 = fmil.month_step(
        conn, st_arr,
        {"id": top_tid, "tier": "Count", "gold": 0, "holder": pid, "is_player": True},
        {"day_ord": 180},
    )
    ros_after_arr2 = {k["cid"] for k in knights.roster(conn, top_tid, state=st_arr)}
    left_deeds_arr2 = _rows(
        conn,
        "MATCH (c:Character {id: $p})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed {kind: 'left_unpaid'}) "
        "RETURN d.id, d.victim_id ORDER BY d.id",
        {"p": pid},
    )
    left_victims = {r[1] for r in left_deeds_arr2}
    rem_arr2_wages = sum(knights.lance_wage(conn, c) for c in ros_after_arr2)
    arr2_payees = (out_arr2["lines"][0].get("payees") or {}) if out_arr2.get("lines") else {}
    check(
        "arrears 2: loses multiple unhappy/greedy knights (Sir Hallman & Sir Greedman), takes their lances, never 'riding' or loyal knights, and records left_unpaid deeds",
        k_p1b_1 not in ros_after_arr2
        and k_p1b_greed not in ros_after_arr2
        and k_p1b_2 in ros_after_arr2
        and knights.lance_men(conn, k_p1b_1) == 4
        and knights.lance_men(conn, k_p1b_greed) == 3
        and {k_p1b_1, k_p1b_greed} <= left_victims
        and any("Sir Hallman has left the hall for want of his wages" in t for t in (out_arr2.get("tidings") or []))
        and any("Dame Greed has left the hall for want of her wages" in t for t in (out_arr2.get("tidings") or []))
        and k_p1b_1 not in arr2_payees
        and k_p1b_greed not in arr2_payees
        and out_arr2["gold_delta"] == -rem_arr2_wages,
        f"ros={ros_after_arr2} tidings={out_arr2.get('tidings')} deeds={left_deeds_arr2}",
    )
    conn.execute("MATCH (h:HostNode {id: 'host_probe_p1b'}) DETACH DELETE h")
    _delete_char(conn, k_p1b_greed)

    # 8f. Steward's wage-cap trim in month_step (never promote): sum of lance wages fits cap, NO deed recorded
    k_p1b_3 = _mint_test_knight(conn, "ch_probe_p1b_3", "Sir Capcut", home_id=(keep_id or fort_id))
    for k in knights.roster(conn, top_tid):
        _set_op(k["cid"], pid, 25)
    _set_op(k_p1b_3, pid, -20)
    from db import purse as _purse_k1b
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})
    capcut_gold_before = _purse_k1b.balance(conn, (_purse_k1b.CHAR, k_p1b_3))
    st_cap = fe._load_state(conn)
    st_cap.setdefault("wage_arrears", {})[k_p1b_3] = {"by": pid, "owed": 60}
    st_cap["arrears"] = {}
    active_cap = [k for k in knights.roster(conn, top_tid, state=st_cap) if k["duty"] != "captive"]
    cur_n_cap = len(active_cap)
    keep_wage_cap = sum(
        knights.lance_wage(conn, k["cid"])
        for k in active_cap
        if k["cid"] != k_p1b_3
    )
    st_cap.setdefault("policy", {})[top_tid] = {"wage_cap": keep_wage_cap}
    out_cap = fmil.month_step(
        conn, st_cap,
        {"id": top_tid, "tier": "Count", "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": 210},
    )
    ros_after_cap = {k["cid"] for k in knights.roster(conn, top_tid, state=st_cap)}
    capcut_gold_after = _purse_k1b.balance(conn, (_purse_k1b.CHAR, k_p1b_3))
    cap_payees = (out_cap["lines"][0].get("payees") or {}) if out_cap.get("lines") else {}
    capcut_deeds = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) RETURN d.id, d.kind ORDER BY d.id",
        {"c": k_p1b_3},
    )
    check(
        "steward's wage_cap trims least-regarded knight until sum of lance_wages <= cap and leaves NO deed",
        k_p1b_3 not in ros_after_cap
        and st_cap["military"][top_tid]["retinue"] == cur_n_cap - 1
        and sum(knights.lance_wage(conn, k["cid"]) for k in knights.roster(conn, top_tid, state=st_cap) if k["duty"] != "captive") <= keep_wage_cap
        and capcut_deeds == []
        and any("Sir Capcut" in t and "paid off" in t for t in (out_cap.get("tidings") or []))
        and k_p1b_3 not in cap_payees
        and out_cap["gold_delta"] == -keep_wage_cap
        and capcut_gold_after == capcut_gold_before + 60
        and k_p1b_3 not in (st_cap.get("wage_arrears") or {}),
        f"ros={ros_after_cap} mil={st_cap['military'][top_tid]} tidings={out_cap.get('tidings')} deeds={capcut_deeds}",
    )
    fmil.promote(st_cap, top_tid)
    check(
        "promote never overwrites a live player roster's retinue",
        st_cap["military"][top_tid]["retinue"] == cur_n_cap - 1,
    )
    st_cap["policy"][top_tid]["wage_cap"] = 0
    k_k5c = _mint_test_knight(conn, "ch_probe_k5c_leave", "Sir Captleave", home_id=(keep_id or fort_id))
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $p",
        {"c": k_k5c, "r": ["Resident", "Household", "Household Knight", "Marshal", "Captain of the Guard"], "p": pid},
    )
    m_k4 = st_cap.setdefault("military", {}).setdefault(top_tid, {})
    m_k4.setdefault("recalled_cids", []).append(k_k5c)
    m_k4.setdefault("muster_ids", []).append(k_k5c)
    m_k4.setdefault("patrol_rest_until", {})[k_k5c] = 999
    m_k4.setdefault("patrol_rounds", {})[k_k5c] = 2
    m_k4.setdefault("patrol_counties", {})[k_k5c] = "county_x"
    knights.desert_one(conn, top_tid, cid=k_k5c, state=st_cap)
    k5c_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')",
        {"c": k_k5c},
    )
    k5c_roles = list(k5c_row[0] or []) if k5c_row else []
    k5c_council = (k5c_row[1] or "") if k5c_row else ""
    check(
        "K5c/K4: departing knight vacates council seats & Captain of the Guard and is scrubbed from military duty maps",
        "Captain of the Guard" not in k5c_roles
        and "Marshal" not in k5c_roles
        and "Household Knight" not in k5c_roles
        and k5c_council == ""
        and k_k5c not in (m_k4.get("recalled_cids") or [])
        and k_k5c not in (m_k4.get("muster_ids") or [])
        and k_k5c not in (m_k4.get("patrol_rest_until") or {})
        and k_k5c not in (m_k4.get("patrol_rounds") or {})
        and k_k5c not in (m_k4.get("patrol_counties") or {}),
        f"roles={k5c_roles} council_of={k5c_council!r} m_k4={m_k4}",
    )
    m_k4.setdefault("recalled_cids", []).append(k_k5c)
    m_k4.setdefault("muster_ids", []).append(k_k5c)
    m_k4.setdefault("patrol_rest_until", {})[k_k5c] = 888
    m_k4.setdefault("patrol_rounds", {})[k_k5c] = 1
    m_k4.setdefault("patrol_counties", {})[k_k5c] = "county_y"
    knights.on_death(conn, k_k5c, state=st_cap)
    check(
        "K4: on_death scrubs recalled_cids, muster_ids, patrol_rest_until, patrol_rounds, and patrol_counties",
        k_k5c not in (m_k4.get("recalled_cids") or [])
        and k_k5c not in (m_k4.get("muster_ids") or [])
        and k_k5c not in (m_k4.get("patrol_rest_until") or {})
        and k_k5c not in (m_k4.get("patrol_rounds") or {})
        and k_k5c not in (m_k4.get("patrol_counties") or {}),
        f"m_k4={m_k4}",
    )
    _delete_char(conn, k_k5c)
    fe._save_state(conn, st_cap)

    # 8g. set_retinue upward -> hedge_knight_offer; downward -> let_go of least-regarded hall knight
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})
    cur_before_set = len([k for k in knights.roster(conn, top_tid) if k["duty"] != "captive"])
    res_up = fmil.set_retinue(conn, pid, top_tid, cur_before_set + 1)
    check(
        "set_retinue upward triggers hedge_knight_offer and does not inflate retinue without a soul",
        res_up.get("ok") is True
        and "offer" in res_up
        and res_up.get("retinue") == cur_before_set,
        str(res_up),
    )

    k_p1b_letgo = _mint_test_knight(conn, "ch_probe_p1b_letgo", "Sir Dismissed", home_id=(keep_id or fort_id))
    for k in knights.roster(conn, top_tid):
        _set_op(k["cid"], pid, 50)
    _set_op(k_p1b_letgo, pid, -50)
    cur_with_letgo = len([k for k in knights.roster(conn, top_tid) if k["duty"] != "captive"])

    # Guard: if all knights are on patrol (none in 'hall'), downward set_retinue refuses
    fmil.assign(conn, pid, top_tid, cur_with_letgo, 0)
    res_down_refused = fmil.set_retinue(conn, pid, top_tid, cur_with_letgo - 1)
    check(
        "set_retinue downward refuses when no knight stands idle on duty 'hall'",
        res_down_refused.get("ok") is False,
        str(res_down_refused),
    )
    fmil.assign(conn, pid, top_tid, 0, 0)

    res_down = fmil.set_retinue(conn, pid, top_tid, cur_with_letgo - 1)
    ros_after_letgo = {k["cid"] for k in knights.roster(conn, top_tid)}
    check(
        "set_retinue downward lets go the least-regarded 'hall' knight (Sir Dismissed)",
        res_down.get("ok") is True
        and k_p1b_letgo not in ros_after_letgo
        and res_down.get("retinue") == cur_with_letgo - 1
        and "Sir Dismissed" in (res_down.get("note") or ""),
        str(res_down),
    )

    offer_cid = (res_up.get("offer") or {}).get("cid") if isinstance(res_up.get("offer"), dict) else None
    for cid_cleanup in (k_p1b_1, k_p1b_2, k_p1b_3, k_p1b_letgo, offer_cid):
        if cid_cleanup:
            _delete_char(conn, cid_cleanup)
    knights.sync_player_titles(conn)

    # =========================================================================
    # 9. K3-core — The lance: a knight never rides alone
    # =========================================================================
    print("\n[9] K3-core — The lance (lance_men, set_lance_men, has_squire, lance_strength, lance_wage)")
    from db import finance_model as fm
    from db import schema as _schema

    _schema.ensure_migrations(conn)
    hg._ensure_serves_column(conn)

    k_k3_1 = _mint_test_knight(conn, "ch_probe_k3_seasoned", "Sir Seasoned", home_id=(keep_id or fort_id))
    k_k3_2 = _mint_test_knight(conn, "ch_probe_k3_green", "Sir Green", home_id=(keep_id or fort_id))

    raw_before = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.lance_men, -1)", {"c": k_k3_1})
    check(
        "freshly minted knight starts with lance_men = -1 before first settle",
        raw_before is not None and int(raw_before[0]) == -1,
        f"raw_before={raw_before}",
    )

    settled_1 = knights.lance_men(conn, k_k3_1)
    settled_2 = knights.lance_men(conn, k_k3_1)
    stored_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.lance_men", {"c": k_k3_1})
    check(
        "fresh knight settles to 2..4 men on first read and keeps it on the second read",
        settled_1 in (2, 3, 4)
        and settled_2 == settled_1
        and stored_after is not None
        and int(stored_after[0]) == settled_1,
        f"settled_1={settled_1} settled_2={settled_2} stored={stored_after}",
    )

    clamped_high = knights.set_lance_men(conn, k_k3_1, 12, "probe_over")
    read_high = knights.lance_men(conn, k_k3_1)
    clamped_low = knights.set_lance_men(conn, k_k3_1, -4, "probe_under")
    read_low = knights.lance_men(conn, k_k3_1)
    check(
        "set_lance_men clamps to 0..6 and lance_men never re-rolls a 0 lance",
        clamped_high == 6 and read_high == 6 and clamped_low == 0 and read_low == 0,
        f"high=({clamped_high}, {read_high}) low=({clamped_low}, {read_low})",
    )

    # Seasoned knight (martial 10 -> factor 1.0) with 3 men and a squire = 7
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": k_k3_1})
    knights.set_lance_men(conn, k_k3_1, 3, "probe_seasoned")
    check(
        "has_squire is False before a squire is bound",
        knights.has_squire(conn, k_k3_1) is False,
    )
    sq_k3 = "ch_probe_k3_squire"
    pg.insert_placeholder_char(
        conn, sq_k3, "Wat the Squire", datetime.date(1051, 4, 1), "Male",
        is_noble=True,
        roles=["Resident", "Household", "Squire"],
        dynasty="of Testkeep",
    )
    conn.execute(
        "MATCH (s:Character {id: $s}) SET s.serves_cid = $k, s.home_id = $h",
        {"s": sq_k3, "k": k_k3_1, "h": (keep_id or fort_id)},
    )
    check(
        "has_squire is True when a living squire serves the knight",
        knights.has_squire(conn, k_k3_1) is True,
    )
    str_seasoned = knights.lance_strength(conn, k_k3_1)
    check(
        "lance_strength for a seasoned knight with 3 men and a squire is 7",
        str_seasoned == 7 and abs(str_seasoned - 7.0) < 1e-9,
        f"str_seasoned={str_seasoned}",
    )

    # Lone green knight (martial 6 -> factor 0.8) with 0 men and no squire = 2.4
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 6", {"c": k_k3_2})
    knights.set_lance_men(conn, k_k3_2, 0, "probe_lone_green")
    str_green = knights.lance_strength(conn, k_k3_2)
    check(
        "lance_strength for a lone green knight with 0 men is 2.4",
        str_green == 2.4 and abs(str_green - 2.4) < 1e-9,
        f"str_green={str_green}",
    )

    many_map = knights.lance_strength_many(conn, [k_k3_1, k_k3_2])
    check(
        "lance_strength_many matches per-knight lance_strength",
        many_map.get(k_k3_1) == 7 and many_map.get(k_k3_2) == 2.4,
        f"many_map={many_map}",
    )

    wage_3 = knights.lance_wage(conn, k_k3_1)
    wage_0 = knights.lance_wage(conn, k_k3_2)
    exp_wage_3 = fm.WAGE_BY_ROLE["household_knight"] + 3 * fm.WAGE_BY_ROLE["guard"]
    exp_wage_0 = fm.WAGE_BY_ROLE["household_knight"]
    check(
        "lance_wage = knight wage (household_knight) + lance_men * man-at-arms wage (guard)",
        wage_3 == exp_wage_3 and wage_0 == exp_wage_0,
        f"wage_3={wage_3} (exp {exp_wage_3}), wage_0={wage_0} (exp {exp_wage_0})",
    )

    for cid_cleanup in (sq_k3, k_k3_1, k_k3_2):
        _delete_char(conn, cid_cleanup)
    knights.sync_player_titles(conn)

    # =========================================================================
    # 10. K1b — let_go while owing arrears, paymaster_name, and garrison from lances
    # =========================================================================
    print("\n[10] K1b — let_go while owing arrears, paymaster_name, and garrison from lances")
    from db import knights_make as km
    from db import wages_pay as wp

    # Day ordinals anchored to the WORLD clock: paymaster_name ages a deed against
    # deeds._now, so a fixed day 305 read as years old and faded to nothing.
    from db import deeds as _deeds_k1b
    _d0 = int(_deeds_k1b._now(conn) or 0) // 1440
    # Clear any earlier left_unpaid deeds from 8e so paymaster_name starts at 0
    conn.execute("MATCH (d:Deed {kind: 'left_unpaid'}) DETACH DELETE d")
    knights.note_paymaster_unpaid(conn, pid)
    check(
        "paymaster_name starts at 0 (good name) with fee_mult 1.0 and refuses False",
        knights.paymaster_name(conn, pid) == 0
        and knights.paymaster_fee_mult(conn, pid) == 1.0
        and knights.paymaster_refuses(conn, pid, "seed_0") is False,
    )

    # 10a. let_go while owing arrears when coffers CAN pay arrears + month -> pays in full, no left_unpaid
    k_lg_paid = _mint_test_knight(conn, "ch_probe_k1b_lg_paid", "Sir Paid-Arrears", home_id=(keep_id or fort_id))
    st_lg1 = fe._load_state(conn)
    knights.sync(conn, st_lg1, top_tid)
    wp.add_arrears(st_lg1, k_lg_paid, pid, 60, "1066-09")
    fe._save_state(conn, st_lg1)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})
    lg_paid_wage = knights.lance_wage(conn, k_lg_paid)
    res_lg_paid = km.let_go(conn, pid, k_lg_paid, _d0)
    left_deed_paid = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'left_unpaid'}) RETURN d.id ORDER BY d.id LIMIT 1",
        {"c": k_lg_paid},
    )
    check(
        "let_go while owing arrears with sufficient coin pays arrears + month in full and records NO left_unpaid",
        res_lg_paid.get("ok") is True
        and res_lg_paid.get("paid_d") in (60 + lg_paid_wage, 60 + fmil.RETINUE_WAGE)
        and res_lg_paid.get("owed_d") == 0
        and not res_lg_paid.get("left_unpaid")
        and left_deed_paid is None
        and knights.paymaster_name(conn, pid) == 0,
        f"res={res_lg_paid} deed={left_deed_paid} name={knights.paymaster_name(conn, pid)}",
    )
    _delete_char(conn, k_lg_paid)

    # 10b. let_go while owing arrears when coffers CANNOT pay arrears + month -> records left_unpaid and raises paymaster_name
    k_lg_unpaid = _mint_test_knight(conn, "ch_probe_k1b_lg_unpaid", "Sir Unpaid-Arrears", home_id=(keep_id or fort_id))
    st_lg2 = fe._load_state(conn)
    knights.sync(conn, st_lg2, top_tid)
    wp.add_arrears(st_lg2, k_lg_unpaid, pid, 60, "1066-09")
    fe._save_state(conn, st_lg2)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10", {"t": top_tid})
    lg_unpaid_wage = knights.lance_wage(conn, k_lg_unpaid)
    res_lg_unpaid = km.let_go(conn, pid, k_lg_unpaid, _d0)
    left_deed_unpaid = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'left_unpaid'}) RETURN d.id ORDER BY d.id LIMIT 1",
        {"c": k_lg_unpaid},
    )
    name_after_unpaid = knights.paymaster_name(conn, pid)
    check(
        "let_go while owing arrears without enough coin records left_unpaid and raises paymaster_name",
        res_lg_unpaid.get("ok") is True
        and res_lg_unpaid.get("left_unpaid") is True
        and res_lg_unpaid.get("paid_d") == 10
        and res_lg_unpaid.get("owed_d") in ((60 + lg_unpaid_wage) - 10, (60 + fmil.RETINUE_WAGE) - 10)
        and left_deed_unpaid is not None
        and name_after_unpaid > 0
        and knights.paymaster_fee_mult(conn, pid) > 1.0,
        f"res={res_lg_unpaid} deed={left_deed_unpaid} name={name_after_unpaid}",
    )
    _delete_char(conn, k_lg_unpaid)

    # 10c. paymaster_name falls back with each month paid in full
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})
    st_clean = fe._load_state(conn)
    st_clean["arrears"] = {}
    fmil.month_step(
        conn, st_clean,
        {"id": top_tid, "tier": "Count", "gold": 5000, "holder": pid, "is_player": True},
        {"day_ord": _d0 + 30},
    )
    # The finance sweep saves the month's state after every month_step
    # (finance_sweep: fe._save_state) - the paid-month count lives there.
    fe._save_state(conn, st_clean)
    name_after_1paid = knights.paymaster_name(conn, pid)
    for m_idx in range(4):
        fmil.month_step(
            conn, st_clean,
            {"id": top_tid, "tier": "Count", "gold": 5000, "holder": pid, "is_player": True},
            {"day_ord": _d0 + 60 + m_idx * 30},
        )
        fe._save_state(conn, st_clean)
    name_after_clean = knights.paymaster_name(conn, pid)
    check(
        "paymaster_name falls after a month paid in full and returns to 0 after several paid months",
        name_after_1paid < name_after_unpaid
        and name_after_clean == 0
        and knights.paymaster_fee_mult(conn, pid) == 1.0,
        f"unpaid={name_after_unpaid} -> 1paid={name_after_1paid} -> clean={name_after_clean}",
    )
    conn.execute("MATCH (d:Deed {kind: 'left_unpaid'}) DETACH DELETE d")
    knights.sync_player_titles(conn)

    # =========================================================================
    # 11. #13 Household Knight acquaintance & player_circle('court'/'known')
    # =========================================================================
    print("\n[11] #13 Household Knight acquaintance + circle naming")
    from db import name_knowledge as _nk
    from db import world_doctors as _wd
    _nk.ensure_schema(conn)

    def _clear_acq(a, b):
        conn.execute("MATCH (x:Character {id: $a})-[r:HAS_MET]->(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $a})<-[r:HAS_MET]-(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $a})-[r:KNOWS_NAME]->(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $a})<-[r:KNOWS_NAME]-(y:Character {id: $b}) DELETE r", {"a": a, "b": b})

    def _has_met_both(a, b):
        return bool(
            _one(conn, "MATCH (x:Character {id: $a})-[r:HAS_MET]->(y:Character {id: $b}) RETURN y.id ORDER BY y.id LIMIT 1", {"a": a, "b": b})
            and _one(conn, "MATCH (x:Character {id: $a})-[r:HAS_MET]->(y:Character {id: $b}) RETURN y.id ORDER BY y.id LIMIT 1", {"a": b, "b": a})
        )

    def _knows_both(a, b):
        ab = _one(conn, "MATCH (x:Character {id: $a})-[r:KNOWS_NAME]->(y:Character {id: $b}) RETURN r.via ORDER BY r.via LIMIT 1", {"a": a, "b": b})
        ba = _one(conn, "MATCH (x:Character {id: $a})-[r:KNOWS_NAME]->(y:Character {id: $b}) RETURN r.via ORDER BY r.via LIMIT 1", {"a": b, "b": a})
        return (ab[0] if ab else None), (ba[0] if ba else None)

    # 11a. Sworn away knight vs foreign knight vs unhired hedge knight vs courtier
    k_sworn = _mint_test_knight(conn, "ch_probe_k13_sworn", "Sir Sworn of Testkeep",
                                home_id=(keep_id or fort_id), loc_id=any_settlement)
    k_foreign = _mint_test_knight(conn, "ch_probe_k13_foreign", "Sir Foreign of Elsewhere",
                                  home_id=npc_fort, loc_id=(keep_id or fort_id))
    k_hedge = "ch_probe_k13_hedge"
    pg.insert_placeholder_char(conn, k_hedge, "Sir Hedge the Unhired", datetime.date(1041, 4, 1), "Male",
                               is_noble=True, roles=["Knight"])
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": k_hedge, "l": keep_id or fort_id})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": k_hedge, "h": keep_id or fort_id})
    k_courtier = "ch_probe_k13_courtier"
    pg.insert_placeholder_char(conn, k_courtier, "Godric the Courtier", datetime.date(1038, 7, 1), "Male",
                               is_noble=True, roles=["Resident", "Household", "Courtier"])
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": k_courtier, "l": keep_id or fort_id})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": k_courtier, "h": keep_id or fort_id})
    for other in (k_sworn, k_foreign, k_hedge, k_courtier):
        _clear_acq(pid, other)

    hg.ensure_lord_knows_his_circle(conn)
    _nk.repair_placeholder_leak(conn)
    check(
        "ensure_lord_knows_his_circle seeds mutual HAS_MET + KNOWS_NAME (via='household') for away sworn knight and survives repair_placeholder_leak",
        _has_met_both(pid, k_sworn) and _knows_both(pid, k_sworn) == ("household", "household"),
        f"met={_has_met_both(pid, k_sworn)} knows={_knows_both(pid, k_sworn)}",
    )
    check(
        "ensure_lord_knows_his_circle does NOT acquaint foreign knight, unhired hedge knight, or courtier",
        not _has_met_both(pid, k_foreign) and _knows_both(pid, k_foreign) == (None, None)
        and not _has_met_both(pid, k_hedge) and _knows_both(pid, k_hedge) == (None, None)
        and not _has_met_both(pid, k_courtier) and _knows_both(pid, k_courtier) == (None, None),
        f"f={_knows_both(pid, k_foreign)} h={_knows_both(pid, k_hedge)} c={_knows_both(pid, k_courtier)}",
    )

    # 11b. _rt_knights heals pre-P1a empty home_id and acquaints on boot
    k_pre = _mint_test_knight(conn, "ch_probe_k13_pre", "Sir PreP1a of Testkeep", home_id="")
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": k_pre})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": k_pre, "l": keep_id or fort_id})
    _clear_acq(pid, k_pre)
    _wd._rt_knights(conn)
    check(
        "_rt_knights heals empty home_id and acquaints player with recovered knight",
        _has_met_both(pid, k_pre) and _knows_both(pid, k_pre) == ("household", "household"),
        f"met={_has_met_both(pid, k_pre)} knows={_knows_both(pid, k_pre)}",
    )

    # 11c. take_hedge_knight, dub, and _mint_knights_for_fort acquaint immediately
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})
    res_hire = km.take_hedge_knight(conn, pid, k_hedge, _d0)
    check(
        "take_hedge_knight seeds mutual HAS_MET + KNOWS_NAME immediately",
        res_hire.get("ok") is True and _has_met_both(pid, k_hedge)
        and _knows_both(pid, k_hedge) == ("household", "household"),
        f"res={res_hire} met={_has_met_both(pid, k_hedge)} knows={_knows_both(pid, k_hedge)}",
    )
    sq_dub = "ch_probe_k13_sq_dub"
    pg.insert_placeholder_char(conn, sq_dub, "Aldwin the Squire", datetime.date(1046, 5, 1), "Male",
                               is_noble=True, roles=["Resident", "Household", "Squire"])
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": sq_dub, "l": keep_id or fort_id})
    conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $p", {"c": sq_dub, "p": pid})
    _clear_acq(pid, sq_dub)
    res_dub = km.dub(conn, pid, sq_dub, _d0, how="field")
    check(
        "dub seeds mutual HAS_MET + KNOWS_NAME immediately",
        res_dub.get("ok") is True and _has_met_both(pid, sq_dub)
        and _knows_both(pid, sq_dub) == ("household", "household"),
        f"res={res_dub} met={_has_met_both(pid, sq_dub)} knows={_knows_both(pid, sq_dub)}",
    )
    minted = knights._mint_knights_for_fort(conn, fort_id, 1, start_slot=999)
    check(
        "_mint_knights_for_fort on player fort seeds mutual HAS_MET + KNOWS_NAME",
        len(minted) == 1 and _has_met_both(pid, minted[0])
        and _knows_both(pid, minted[0]) == ("household", "household"),
        f"minted={minted}",
    )

    # Keep k_sworn at keep initially (start_patrol after main boot so _rt_home_anchors
    # doesn't re-anchor an unlocated pre-boot knight), add a captive sworn knight,
    # keep newly minted placeholder knight (is_placeholder=True), and warm k_foreign
    # at player's keep to test player_circle("court") across both CTX=1 and CTX=0.
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": k_sworn})
    k_captive = _mint_test_knight(conn, "ch_probe_k13_captive", "Sir Captive of Testkeep",
                                  home_id=(keep_id or fort_id), loc_id=(keep_id or fort_id))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": k_captive})
    dungeon.capture(conn, k_captive, npc_top, _d0, "battle")
    hg.ensure_lord_knows_his_circle(conn)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": k_foreign})
    for tmp_c in [k_hedge, k_courtier, k_pre, sq_dub]:
        _delete_char(conn, tmp_c)
    knights.sync_player_titles(conn)

    conn.close()
    db.close()

    # 11d. End-to-end check on player_api.player_circle("court" / "known")
    os.environ["SOVEREIGN_WORLD_DIR"] = os.path.dirname(db_path)
    import main as _main_app  # noqa: E402
    import player_api as _player_api  # noqa: E402
    sp_ret = knights.start_patrol(_main_app.conn, k_sworn, title_id=top_tid, day_ord=_d0)
    minted_id = minted[0]
    for ctx_flag in ("1", "0"):
        os.environ["SOVEREIGN_CIRCLE_CTX"] = ctx_flag
        court_rows = (_player_api.player_circle("court") or {}).get("rows") or []
        known_rows = (_player_api.player_circle("known") or {}).get("rows") or []
        by_court = {r.get("id"): r for r in court_rows}
        by_known = {r.get("id"): r for r in known_rows}
        patrol_hit = by_court.get(k_sworn)
        captive_hit = by_court.get(k_captive)
        minted_hit = by_court.get(minted_id)
        known_hit = by_known.get(k_sworn)
        check(
            f"CTX={ctx_flag}: patrolling & captive sworn knights stay in court/known with named=True",
            bool(sp_ret) and patrol_hit is not None and patrol_hit.get("named") is True and patrol_hit.get("name") == "Sir Sworn of Testkeep"
            and captive_hit is not None and captive_hit.get("named") is True and captive_hit.get("name") == "Sir Captive of Testkeep"
            and known_hit is not None and known_hit.get("named") is True,
            f"sp={bool(sp_ret)} patrol={patrol_hit} captive={captive_hit} known={known_hit}",
        )
        check(
            f"CTX={ctx_flag}: newly minted placeholder sworn knight appears in court with named=True",
            minted_hit is not None and minted_hit.get("named") is True,
            f"minted_hit={minted_hit}",
        )
        check(
            f"CTX={ctx_flag}: warm foreign knight at player's keep is excluded from court",
            k_foreign not in by_court,
            f"foreign_hit={by_court.get(k_foreign)}",
        )
    os.environ.pop("SOVEREIGN_CIRCLE_CTX", None)
    _main_app.conn.close()
    _main_app.db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
