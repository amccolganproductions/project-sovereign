"""
noble_lodging_probe.py — offline probe for B2 (NOBLE LODGING: tower and spare
chambers for the nobles).

Covers:
  1. `is_noble_lodger(conn, cid)`: True for `is_noble`, courtier roles in
     `household_generator.ROLE_CATALOG` (`Household Knight`, `Lady-in-Waiting`,
     `Companion`, `Courtier`, `Physician`, ...), lodged guests, wards, and
     concubines; False for ruler, consort, servants, and guards.
  2. Own room while free rooms last: badly-lodged nobles (Castellan in Great
     Hall, Lady-in-Waiting in an officer's chamber, Household Knight sharing a
     chamber with the Physician) each get their own private room via
     `rehouse_keep` / `lodge`.
  3. Bed placement in bedless reserved tower spares (`ct*`/`gt*`,
     `room_role: 'lodging'`, `reserved: True`): places ONE `"Bed"` AssetPoint
     through `room_catalog.Fitter`, clears `reserved`, writes `owner_cids`, and
     writes `SLEEPS_AT`.
  4. Ruler and consort untouched in the lord's solar; no noble ever lodged in
     the solar, nursery, great_hall, guard_room, servant_dorm, or kitchen; at
     least one `guest_chamber` kept free for guests (and usable by a guest).
  5. Married noble couples share their private chamber; bedside attendants
     (Pages / Handmaids with `serves_cid` via `valet_engine.ensure_pallets`)
     stay at their master's or mistress's bedside.
  6. Pairing only after all free private rooms are exhausted: pairs with a
     same-sex noble lodger of like rank in a room with a second bed (placed via
     `Fitter`), never with a servant or opposite-sex non-spouse.
  7. `knights.assign_bed_for` delegates to `noble_lodging.lodge`, and
     `rehouse_keep` / `ensure_world_noble_lodging` are idempotent across two
     runs.
"""
import datetime
import json
import math
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import castle_household_assign  # noqa: E402
from db import knights  # noqa: E402
from db import noble_lodging  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import sleep_assign  # noqa: E402
from db import valet_engine  # noqa: E402
from db import world_doctors  # noqa: E402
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


def _open_world_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="noble_lodging_probe_"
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


def _mint_char(conn, cid, name, gender, is_noble, roles, loc_id, home_id=None, serves_cid=""):
    knights._ensure_home_col(conn)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        datetime.date(1040, 5, 10),
        gender,
        is_noble=is_noble,
        roles=list(roles),
        dynasty="of Testkeep" if is_noble else "",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.serves_cid = $s",
        {"c": cid, "h": home_id or loc_id, "s": serves_cid or ""},
    )
    return cid


def _set_sleeps_at(conn, cid, room_id):
    sleep_assign.ensure_schema(conn)
    conn.execute(
        "MATCH (:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
        "CREATE (c)-[:SLEEPS_AT]->(r)",
        {"c": cid, "r": room_id},
    )


def _sleeping_room(conn, cid):
    row = _one(
        conn,
        "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"c": cid},
    )
    return row[0] if row else None


def _room_blob(conn, room_id):
    row = _one(
        conn,
        "MATCH (r:LocationNode {id: $r}) RETURN r.blob ORDER BY r.id LIMIT 1",
        {"r": room_id},
    )
    if not row or not row[0]:
        return {}
    return json.loads(row[0])


def _room_beds(conn, room_id):
    rows = _rows(
        conn,
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' RETURN a.id, a.name, a.local_x, a.local_y "
        "ORDER BY a.id",
        {"r": room_id},
    )
    return [r for r in rows if r[1] in noble_lodging.NOBLE_BED_ASSETS]


def _clear_room_beds(conn, room_id):
    for aid, _aname, _lx, _ly in _room_beds(conn, room_id):
        conn.execute(
            "MATCH (a:LocationNode {id: $id}) DETACH DELETE a",
            {"id": aid},
        )


def _ensure_one_bed(conn, keep_id, fort_id, room_id):
    if not _room_beds(conn, room_id):
        noble_lodging._place_bed_in_room(conn, keep_id, fort_id, room_id, "Bed")


def main():
    db_path = _open_world_copy()
    print(f"noble_lodging_probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    sleep_assign.ensure_schema(conn)
    knights._ensure_home_col(conn)

    pid = knights.player_id(conn)
    top_tid = knights.top_title_of(conn, pid)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id)

    # Ensure the keep has materialised rooms
    keep_rooms = _rows(
        conn,
        "MATCH (:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
        {"k": keep_id},
    )
    if len(keep_rooms) < 10:
        from db import castle_grounds
        castle_grounds.upgrade_legacy_castles(conn)
        keep_rooms = _rows(
            conn,
            "MATCH (:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
            {"k": keep_id},
        )

    check("keep has materialised rooms", len(keep_rooms) >= 10, f"count={len(keep_rooms)}")

    # ------------------------------------------------------------------
    # 1. Test is_noble_lodger classification
    # ------------------------------------------------------------------
    print("\n1. is_noble_lodger classification")
    minted = []

    def _mk(cid, name, gender, is_noble, roles, serves_cid=""):
        _mint_char(conn, cid, name, gender, is_noble, roles, keep_id, fort_id, serves_cid=serves_cid)
        minted.append(cid)
        return cid

    c_consort = _mk("ch_nl_consort", "Lady Matilda of Testkeep", "Female", True, ["Resident", "Consort"])
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
        {"a": pid, "b": c_consort},
    )
    c_servant = _mk("ch_nl_cook", "Hob Cook", "Male", False, ["Resident", "Household", "Cook"])
    c_guard = _mk("ch_nl_guard", "Wat Guard", "Male", False, ["Resident", "Household", "Guard"])
    c_knight = _mk("ch_nl_knight1", "Sir Gervase of Testkeep", "Male", True, ["Resident", "Household", "Household Knight"])
    c_lady = _mk("ch_nl_lady1", "Avice of Testkeep", "Female", True, ["Resident", "Household", "Lady-in-Waiting"])
    c_comp = _mk("ch_nl_comp1", "Giles Companion", "Male", False, ["Resident", "Household", "Companion"])
    c_phys = _mk("ch_nl_phys1", "Master Aldhelm", "Male", False, ["Resident", "Household", "Physician"])
    c_castellan = _mk("ch_nl_cast1", "Sir Baldwin Castellan", "Male", True, ["Resident", "Household", "Castellan"])
    c_guest = _mk("ch_nl_guest1", "Lord Amaury of Farkeep", "Male", True, ["Guest"])
    c_ward = _mk("ch_nl_ward1", "Young Leofric", "Male", True, ["Resident", "Ward"])
    c_concubine = _mk("ch_nl_conc1", "Estrid", "Female", False, ["Resident", "Concubine"])
    c_spouse_m = _mk("ch_nl_husb", "Sir Odo of Testkeep", "Male", True, ["Resident", "Noble Kin"])
    c_spouse_f = _mk("ch_nl_wife", "Lady Sybil of Testkeep", "Female", True, ["Resident", "Noble Kin"])
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
        {"a": c_spouse_m, "b": c_spouse_f},
    )
    # Any world: the testbed may already bind a real Page to the player, and
    # page_of picks the bound attendant lowest by id - unbind them on this copy
    # so the probe's own page is the one valet_engine anchors.
    try:
        conn.execute("MATCH (p:Character) WHERE p.serves_cid = $pid SET p.serves_cid = ''", {"pid": pid})
    except Exception:
        pass    # no serves_cid column yet: no page is bound to anyone
    c_page = _mk("ch_nl_page1", "Tom Page", "Male", False, ["Resident", "Household", "Page"], serves_cid=pid)
    c_handmaid = _mk("ch_nl_hand1", "Mabel Handmaid", "Female", False, ["Resident", "Household", "Handmaid"], serves_cid=c_lady)

    check("ruler is NOT a noble lodger", not noble_lodging.is_noble_lodger(conn, pid))
    check("consort is NOT a noble lodger", not noble_lodging.is_noble_lodger(conn, c_consort))
    check("servant (Cook) is NOT a noble lodger", not noble_lodging.is_noble_lodger(conn, c_servant))
    check("guard is NOT a noble lodger", not noble_lodging.is_noble_lodger(conn, c_guard))
    check("Household Knight IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_knight))
    check("Lady-in-Waiting IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_lady))
    check("Companion (courtier rank) IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_comp))
    check("Physician (courtier rank) IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_phys))
    check("Castellan (is_noble) IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_castellan))
    check("lodged Guest IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_guest))
    check("Ward IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_ward))
    check("Concubine IS a noble lodger", noble_lodging.is_noble_lodger(conn, c_concubine))

    # ------------------------------------------------------------------
    # 2. Controlled keep layout: tower spares without beds, solar, hall,
    #    officer_chamber, guest_chamber, guard_room, servant_dorm, nursery
    # ------------------------------------------------------------------
    print("\n2. Tower spare bed placement, own room while free rooms last, ruler untouched")

    # Snapshot existing rooms and sleepers in keep_id so we can test cleanly
    orig_rooms = _rows(
        conn,
        "MATCH (:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob, r.polygon ORDER BY r.id",
        {"k": keep_id},
    )
    orig_sleepers = _rows(
        conn,
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $k}) "
        "RETURN c.id, r.id ORDER BY c.id",
        {"k": keep_id},
    )

    # Stash pre-existing non-player residents of fort_id/keep_id so the
    # controlled keep test only sees our test household.
    allowed_cids = set(minted) | {pid}
    fort_tree = {fort_id, keep_id} | {r[0] for r in orig_rooms}
    stashed_locs = []
    for cid, lid in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $ids RETURN c.id, l.id ORDER BY c.id",
        {"ids": sorted(fort_tree)},
    ):
        if cid not in allowed_cids:
            stashed_locs.append((cid, lid))
            conn.execute(
                "MATCH (:Character {id: $c})-[loc:LOCATED_IN]->(:LocationNode) DELETE loc",
                {"c": cid},
            )
    stashed_homes = []
    for cid, hid in _rows(
        conn,
        "MATCH (c:Character) WHERE c.home_id IN $ids RETURN c.id, c.home_id ORDER BY c.id",
        {"ids": sorted(fort_tree)},
    ):
        if cid not in allowed_cids:
            stashed_homes.append((cid, hid))
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.home_id = ''",
                {"c": cid},
            )

    # Clear all SLEEPS_AT in keep_id for our controlled test
    conn.execute(
        "MATCH (:Character)-[s:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $k}) "
        "DELETE s",
        {"k": keep_id},
    )

    rids = [r[0] for r in orig_rooms]
    r_solar = rids[0]
    r_hall = rids[1]
    r_guard = rids[2]
    r_dorm = rids[3]
    r_nursery = rids[4]
    r_guest = rids[5]
    r_officer = rids[6]
    r_lodging1 = rids[7]
    r_tower1 = rids[8]
    r_tower2 = rids[9]

    chamber_poly = json.dumps([[[-3.0, -3.0], [3.0, -3.0], [3.0, 3.0], [-3.0, 3.0], [-3.0, -3.0]]])
    hall_poly = json.dumps([[[-5.0, -3.0], [5.0, -3.0], [5.0, 3.0], [-5.0, 3.0], [-5.0, -3.0]]])

    def _set_room(rid, name, blob_dict, clean_chamber=False, poly=None):
        if clean_chamber:
            conn.execute(
                "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                "WHERE a.type = 'AssetPoint' DETACH DELETE a",
                {"r": rid},
            )
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $n, r.blob = $b, r.polygon = $p",
                {"r": rid, "n": name, "b": json.dumps(blob_dict), "p": poly or chamber_poly},
            )
        else:
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.name = $n, r.blob = $b",
                {"r": rid, "n": name, "b": json.dumps(blob_dict)},
            )

    _set_room(r_solar, "Lord's Solar", {"room_role": "solar", "plan_key": "solar", "owner_cids": [pid, c_consort]}, clean_chamber=True)
    _ensure_one_bed(conn, keep_id, fort_id, r_solar)

    _set_room(r_hall, "Great Hall", {"room_role": "great_hall", "plan_key": "probe_hall", "owner_cids": []}, clean_chamber=True, poly=hall_poly)
    _set_room(r_guard, "Guard Room", {"room_role": "guard_room", "plan_key": "guard_room", "owner_cids": []})
    _set_room(r_dorm, "Servants' Dormitory", {"room_role": "servant_dorm", "plan_key": "servant_dorm", "owner_cids": []})
    _set_room(r_nursery, "Children's Nursery", {"room_role": "nursery", "plan_key": "nursery", "owner_cids": []})
    _set_room(r_guest, "Guest Chamber", {"room_role": "guest_chamber", "plan_key": "guest_chamber", "reserved": True, "owner_cids": []}, clean_chamber=True)
    _ensure_one_bed(conn, keep_id, fort_id, r_guest)

    _set_room(r_officer, "Castellan's Chamber", {"room_role": "officer_chamber", "plan_key": "officer_chamber", "owner_cids": []}, clean_chamber=True)
    _ensure_one_bed(conn, keep_id, fort_id, r_officer)

    _set_room(r_lodging1, "Retainers' Lodging", {"room_role": "lodging", "plan_key": "lodging_1", "owner_cids": [c_knight]}, clean_chamber=True)
    _ensure_one_bed(conn, keep_id, fort_id, r_lodging1)

    # Two bedless reserved tower spares (ct1_z1, gt1_z1) — NO BED initially!
    _set_room(r_tower1, "Corner Tower Chamber", {"room_role": "lodging", "plan_key": "ct1_z1", "reserved": True, "owner_cids": []}, clean_chamber=True)
    _set_room(r_tower2, "Gatehouse Tower Chamber", {"room_role": "lodging", "plan_key": "gt1_z1", "reserved": True, "owner_cids": []}, clean_chamber=True)

    # Additional spare tower rooms for remaining rooms so every test noble has a free room
    extra_tower_rids = rids[10:]
    for idx, erid in enumerate(extra_tower_rids):
        _set_room(
            erid,
            f"Tower Chamber {idx + 3}",
            {"room_role": "lodging", "plan_key": f"ct{idx + 2}_z1", "reserved": True, "owner_cids": []},
            clean_chamber=True,
        )

    check("tower spare r_tower1 starts with 0 beds and reserved=True",
          len(_room_beds(conn, r_tower1)) == 0 and _room_blob(conn, r_tower1).get("reserved") is True)

    # Set up the exact broken state described in the brief:
    # - Ruler and consort in Solar
    # - Household knight sharing r_lodging1 with the Physician and a Page
    # - Lady-in-Waiting in the Officer's Chamber (with her Handmaid)
    # - Castellan in the Great Hall
    # - Married noble couple (c_spouse_m in Guard Room, c_spouse_f in Great Hall)
    # - Companion, Ward, Concubine in Great Hall / Servant Dorm
    _set_sleeps_at(conn, pid, r_solar)
    _set_sleeps_at(conn, c_consort, r_solar)
    _set_sleeps_at(conn, c_page, r_lodging1)
    _set_sleeps_at(conn, c_knight, r_lodging1)
    _set_sleeps_at(conn, c_phys, r_lodging1)
    _set_sleeps_at(conn, c_lady, r_officer)
    _set_sleeps_at(conn, c_handmaid, r_officer)
    _set_sleeps_at(conn, c_castellan, r_hall)
    _set_sleeps_at(conn, c_spouse_m, r_guard)
    _set_sleeps_at(conn, c_spouse_f, r_hall)
    _set_sleeps_at(conn, c_comp, r_dorm)
    _set_sleeps_at(conn, c_ward, r_hall)
    _set_sleeps_at(conn, c_concubine, r_hall)
    _set_sleeps_at(conn, c_servant, r_dorm)
    _set_sleeps_at(conn, c_guard, r_guard)

    # Run rehouse_keep
    noble_lodging.rehouse_keep(conn, keep_id)

    check("ruler stays in Lord's Solar untouched", _sleeping_room(conn, pid) == r_solar)
    check("consort stays in Lord's Solar untouched", _sleeping_room(conn, c_consort) == r_solar)

    test_nobles = [
        c_knight, c_phys, c_lady, c_castellan,
        c_spouse_m, c_spouse_f, c_comp, c_ward, c_concubine,
    ]
    forbidden_rids = {r_solar, r_hall, r_guard, r_dorm, r_nursery, r_guest}

    for nc in test_nobles:
        s_rid = _sleeping_room(conn, nc)
        check(
            f"noble {nc} moved out of hall/dorm/guard/solar/nursery/guest into a private room",
            s_rid is not None and s_rid not in forbidden_rids,
            f"room={s_rid}",
        )

    # Check Castellan reclaimed officer_chamber while Lady-in-Waiting moved to a tower lodging
    check(
        "Castellan (officer) holds the officer_chamber",
        _sleeping_room(conn, c_castellan) == r_officer
        and c_castellan in (_room_blob(conn, r_officer).get("owner_cids") or []),
        f"castellan_room={_sleeping_room(conn, c_castellan)} blob={_room_blob(conn, r_officer)}",
    )
    check(
        "Lady-in-Waiting vacated officer_chamber for her own lodging",
        _sleeping_room(conn, c_lady) != r_officer,
        f"lady_room={_sleeping_room(conn, c_lady)}",
    )

    # Check married couple share the same private chamber and both are in owner_cids
    husb_room = _sleeping_room(conn, c_spouse_m)
    wife_room = _sleeping_room(conn, c_spouse_f)
    couple_owners = _room_blob(conn, husb_room).get("owner_cids") or [] if husb_room else []
    check(
        "married couple share their private chamber and both appear in owner_cids",
        husb_room is not None
        and husb_room == wife_room
        and c_spouse_m in couple_owners
        and c_spouse_f in couple_owners,
        f"husb={husb_room} wife={wife_room} owners={couple_owners}",
    )

    # Check every non-spouse noble has their OWN room while free rooms exist
    room_to_nobles = {}
    for nc in test_nobles:
        rm_id = _sleeping_room(conn, nc)
        room_to_nobles.setdefault(rm_id, []).append(nc)
    unmarried_sharing = [
        (rm_id, occs)
        for rm_id, occs in room_to_nobles.items()
        if len(occs) > 1 and set(occs) != {c_spouse_m, c_spouse_f}
    ]
    check(
        "every noble gets a room OF THEIR OWN while free rooms last (no unmarried sharing)",
        len(unmarried_sharing) == 0,
        f"shared={unmarried_sharing}",
    )

    # Check a bedless tower spare a noble took received ONE bed via Fitter, was
    # un-reserved, and has owner_cids set (which spare is first goes by plan
    # key since 11-05, so any of them)
    taken = []
    for trid in [r_tower1, r_tower2] + list(extra_tower_rids):
        tb = _room_blob(conn, trid)
        if tb.get("owner_cids"):
            taken.append((trid, _room_beds(conn, trid), tb))
    check(
        "bedless tower room r_tower1 gets ONE Bed placed, reserved cleared, and owner_cids set",
        bool(taken) and all(len(b) == 1 and not tb.get("reserved") for _r, b, tb in taken),
        f"taken={[(r, len(b), tb) for r, b, tb in taken][:4]}",
    )

    # Check attendant pallets: Page at ruler's bedside (r_solar), Handmaid at Lady-in-Waiting's bedside
    lady_room = _sleeping_room(conn, c_lady)
    check(
        "attendant pallets preserved: Page sleeps in Lord's Solar, Handmaid sleeps in Lady-in-Waiting's new room",
        _sleeping_room(conn, c_page) == r_solar and _sleeping_room(conn, c_handmaid) == lady_room,
        f"page_room={_sleeping_room(conn, c_page)} handmaid_room={_sleeping_room(conn, c_handmaid)} lady_room={lady_room}",
    )

    # Check guest_chamber kept free for guests, and a lodged guest can claim it
    guest_blob_before = _room_blob(conn, r_guest)
    check(
        "guest_chamber kept free and reserved while no guest is lodged in it",
        guest_blob_before.get("reserved") is True and not (guest_blob_before.get("owner_cids") or []),
        f"blob={guest_blob_before}",
    )
    guest_assigned = noble_lodging.lodge(conn, c_guest, keep_id)
    check(
        "lodged guest can be assigned to guest_chamber via lodge()",
        guest_assigned == r_guest and c_guest in (_room_blob(conn, r_guest).get("owner_cids") or []),
        f"guest_assigned={guest_assigned} r_guest={r_guest}",
    )

    # Check knights.assign_bed_for delegates to noble_lodging.lodge
    c_knight_del = _mk(
        "ch_nl_knight_del", "Sir Ranulf of Testkeep", "Male", True,
        ["Resident", "Household", "Household Knight"],
    )
    del_rid = knights.assign_bed_for(conn, c_knight_del, keep_id)
    check(
        "knights.assign_bed_for delegates to noble_lodging.lodge",
        del_rid is not None
        and del_rid not in forbidden_rids
        and c_knight_del in (_room_blob(conn, del_rid).get("owner_cids") or [])
        and len(_room_beds(conn, del_rid)) >= 1,
        f"del_rid={del_rid}",
    )

    # ------------------------------------------------------------------
    # 3. Idempotency across two runs
    # ------------------------------------------------------------------
    print("\n3. Idempotency across two runs")
    snapshot_beds_1 = {
        r[0]: (_room_blob(conn, r[0]).get("owner_cids"), len(_room_beds(conn, r[0])))
        for r in orig_rooms
    }
    snapshot_sleepers_1 = {nc: _sleeping_room(conn, nc) for nc in test_nobles + [pid, c_consort, c_knight_del]}

    moved_second = noble_lodging.rehouse_keep(conn, keep_id)
    snapshot_beds_2 = {
        r[0]: (_room_blob(conn, r[0]).get("owner_cids"), len(_room_beds(conn, r[0])))
        for r in orig_rooms
    }
    snapshot_sleepers_2 = {nc: _sleeping_room(conn, nc) for nc in test_nobles + [pid, c_consort, c_knight_del]}

    check(
        "rehouse_keep is idempotent on second run (0 moves, identical SLEEPS_AT and bed counts)",
        moved_second == 0 and snapshot_beds_1 == snapshot_beds_2 and snapshot_sleepers_1 == snapshot_sleepers_2,
        f"moved_second={moved_second}",
    )

    doc_names = [d.name for d in world_doctors.REGISTRY if d.phase == world_doctors.RUNTIME]
    check("world_doctors registers 'noble-lodging' in RUNTIME phase", "noble-lodging" in doc_names, str(doc_names))

    # ------------------------------------------------------------------
    # 4. Pairing only after all free private rooms are exhausted
    # ------------------------------------------------------------------
    print("\n4. Pairing when free private rooms run out (same-sex, like-rank, second bed placed, never with servant)")
    # Mark any still-empty extra tower rooms as guard_room so 0 free private rooms remain
    for erid in extra_tower_rids:
        eblob = _room_blob(conn, erid)
        if not (eblob.get("owner_cids") or []):
            _set_room(erid, "Guard Post", {"room_role": "guard_room", "plan_key": "guard_room", "owner_cids": []})

    check(
        "no free private room remains before pairing test",
        not noble_lodging._has_any_free_private_room(conn, keep_id),
    )

    c_pair_knight = _mk(
        "ch_nl_knight_pair", "Sir Walter of Testkeep", "Male", True,
        ["Resident", "Household", "Household Knight"],
    )
    pair_rid = noble_lodging.lodge(conn, c_pair_knight, keep_id)
    pair_blob = _room_blob(conn, pair_rid) if pair_rid else {}
    pair_owners = pair_blob.get("owner_cids") or []
    pair_beds = _room_beds(conn, pair_rid) if pair_rid else []
    partner_cids = [x for x in pair_owners if x != c_pair_knight]
    partner_cid = partner_cids[0] if partner_cids else None
    partner_info = noble_lodging._char_info(conn, partner_cid) if partner_cid else None

    check(
        "when no free room remains, lodge() pairs with a same-sex noble lodger of like rank and places a 2nd bed",
        pair_rid is not None
        and pair_rid not in forbidden_rids
        and len(pair_owners) == 2
        and c_pair_knight in pair_owners
        and partner_info is not None
        and partner_info["gender"] == "Male"
        and noble_lodging.is_noble_lodger(conn, partner_cid)
        and noble_lodging._rank_bucket(partner_info) == "courtier"
        and len(pair_beds) >= 2,
        f"pair_rid={pair_rid} owners={pair_owners} partner={partner_info} beds={len(pair_beds)}",
    )

    # ------------------------------------------------------------------
    # 5. THE GUEST RESERVE (user, 11-05), a guest who finds the keep full,
    #    and the visiting train's common beds
    # ------------------------------------------------------------------
    print("\n5. Guest reserve (4 spare rooms always free), lent rooms, the train's beds")
    posts = [erid for erid in extra_tower_rids
             if (_room_blob(conn, erid).get("room_role") == "guard_room")]
    extra5 = []
    if len(posts) < 7:
        print(f"  SKIP-5: only {len(posts)} spare rooms to stage the reserve on this world")
    else:
        g_rooms = posts[:4]
        for k, grid in enumerate(g_rooms):
            _set_room(grid, f"Guest Chamber {k + 2}",
                      {"room_role": "guest_chamber", "plan_key": f"guest_{k + 2}",
                       "reserved": True, "owner_cids": []}, clean_chamber=True)
            _ensure_one_bed(conn, keep_id, fort_id, grid)
        spare = posts[4]
        _set_room(spare, "West Tower Chamber",
                  {"room_role": "lodging", "plan_key": "ct9_z1", "reserved": True, "owner_cids": []},
                  clean_chamber=True)
        # the probe's first guest chamber (section 2) is taken by its guest
        rooms_now = noble_lodging._keep_room_state(conn, keep_id)
        pool = noble_lodging._free_pool(conn, rooms_now)
        check("5 free spare rooms staged (4 guest chambers + 1 tower lodging)",
              len(pool) >= 5 and spare in pool, f"pool={len(pool)}")
        n1 = _mk("ch_nl_res1", "Odo of Testkeep", "Male", True,
                 ["Resident", "Household", "Companion"])
        extra5.append(n1)
        r1 = noble_lodging.lodge(conn, n1, keep_id)
        r1_blob = _room_blob(conn, r1) if r1 else {}
        check("a household member takes the spare beyond the reserve (the tower lodging first)",
              r1 is not None and r1 not in g_rooms and r1_blob.get("room_role") == "lodging"
              and not r1_blob.get("was_guest_chamber"), f"r1={r1} spare={spare} blob={r1_blob}")
        rooms_now = noble_lodging._keep_room_state(conn, keep_id)
        left = noble_lodging._free_pool(conn, rooms_now)
        n2 = _mk("ch_nl_res2", "Ivo of Testkeep", "Male", True,
                 ["Resident", "Household", "Companion"])
        extra5.append(n2)
        r2 = noble_lodging.lodge(conn, n2, keep_id)
        check("with only the reserve left free, the next household member takes no guest room",
              len(left) > noble_lodging.GUEST_RESERVE or (r2 not in g_rooms and r2 not in left),
              f"r2={r2} free={len(left)}")
        rooms_now = noble_lodging._keep_room_state(conn, keep_id)
        check("the reserve still stands free after the household is lodged",
              len(noble_lodging._free_pool(conn, rooms_now)) >= noble_lodging.GUEST_RESERVE,
              f"free={len(noble_lodging._free_pool(conn, rooms_now))}")

        # Guests fill the reserve, then one more: a resident doubles up.
        guests5 = []
        for k in range(len(noble_lodging._free_pool(conn, rooms_now))):
            g = _mk(f"ch_nl_g5_{k}", f"Guest {k} of Elsewhere", "Male", True, ["Guest"])
            guests5.append(g)
            extra5.append(g)
            noble_lodging.lodge(conn, g, keep_id)
        # two lone male residents who can share
        m_rooms = posts[5:7]
        for k, mrid in enumerate(m_rooms):
            _set_room(mrid, f"North Tower Chamber {k}",
                      {"room_role": "lodging", "plan_key": f"ct{10 + k}_z1", "owner_cids": []},
                      clean_chamber=True)
            _ensure_one_bed(conn, keep_id, fort_id, mrid)
            m = _mk(f"ch_nl_lone{k}", f"Sir Lone {k}", "Male", True,
                    ["Resident", "Household", "Household Knight"])
            extra5.append(m)
            noble_lodging._write_sleeps_at_and_owners(conn, m, keep_id, mrid, [m])
        g_last = _mk("ch_nl_g5_last", "Lord Late of Elsewhere", "Male", True, ["Guest"])
        extra5.append(g_last)
        lent = noble_lodging.lodge(conn, g_last, keep_id)
        lb = _room_blob(conn, lent) if lent else {}
        displaced = (lb.get("lent_from") or [None])[0]
        d_room = _sleeping_room(conn, displaced) if displaced else None
        d_mates = [x for x in (_room_blob(conn, d_room).get("owner_cids") or []) if x != displaced] if d_room else []
        check("a guest who finds no free room is given a resident's room (lent_to recorded)",
              lent is not None and lb.get("lent_to") == g_last and _sleeping_room(conn, g_last) == lent,
              f"lent={lent} blob={lb}")
        check("the lowest-ranked lone resident doubles up with a resident of his own sex",
              displaced is not None and d_room not in (None, lent) and len(d_mates) == 1
              and noble_lodging._rank_order(conn, displaced, fort_id) == 3
              and len(_room_beds(conn, d_room)) >= 2,
              f"displaced={displaced} d_room={d_room} mates={d_mates}")
        back = noble_lodging.return_lent_rooms(conn, g_last)
        lb2 = _room_blob(conn, lent) if lent else {}
        check("when the guest rides home the resident has his room back",
              back == 1 and displaced and _sleeping_room(conn, displaced) == lent
              and "lent_to" not in lb2 and lb2.get("owner_cids") == [displaced],
              f"back={back} blob={lb2}")

        # The visiting train: a dozen guards, then the pallets taken up again.
        common_roles = {"guard_room", "barracks", "servant_dorm", "great_hall", "servants_hall"}
        got = []
        for k in range(12):
            gd = _mk(f"ch_nl_vguard{k}", f"Visiting Guard {k}", "Male", False,
                     ["Guard"])
            extra5.append(gd)
            got.append(noble_lodging.bed_visitor_common(conn, gd, keep_id, "probe_visit_5",
                                                         garrison_first=True))
        roles_got = {(_room_blob(conn, r).get("room_role") if r else None) for r in got}
        check("every visiting guard gets a common bed (guard room / dorm / a hall row)",
              all(got) and roles_got <= common_roles, f"roles={roles_got}")
        tagged = _rows(conn, "MATCH (a:LocationNode) WHERE a.type = 'AssetPoint' "
                             "AND a.blob CONTAINS 'probe_visit_5' RETURN a.id")
        print(f"  (train: rooms {sorted(r for r in roles_got if r)}, {len(tagged)} pallet(s) laid in a hall row)")
        check("a guard no free bed holds gets a pallet laid in a hall row",
              len(tagged) >= 1 or "great_hall" not in roles_got, f"laid={len(tagged)}")
        n_up = noble_lodging.release_visit_beds(conn, "probe_visit_5")
        left_tags = _rows(conn, "MATCH (a:LocationNode) WHERE a.type = 'AssetPoint' "
                                "AND a.blob CONTAINS 'probe_visit_5' RETURN a.id")
        check("the pallets laid for the train are taken up when it rides home",
              n_up == len(tagged) and not left_tags, f"laid={len(tagged)} up={n_up} left={len(left_tags)}")

    # ------------------------------------------------------------------
    # 6. THE RULER AND CONSORT KEEP THE SOLAR, a consort of either sex
    #    (castle-beds round 3: the long house's ruling countess's consort,
    #    Count Egil, was spilled by the plan onto a dormitory bunk, and lodge
    #    kept him there because he already slept somewhere)
    # ------------------------------------------------------------------
    print("\n6. A consort found in a common room takes the ruler's solar")
    c_mcons = _mk("ch_nl_mconsort", "Count Egil of Testkeep", "Male", True, ["Consort"])
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
        {"a": pid, "b": c_mcons},
    )
    sb = _room_blob(conn, r_solar)
    sb["owner_cids"] = [pid]
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": r_solar, "b": json.dumps(sb)})
    db_ = _room_blob(conn, r_dorm)
    db_["owner_cids"] = [x for x in (db_.get("owner_cids") or []) if x not in (c_consort, c_mcons)] + [c_mcons]
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": r_dorm, "b": json.dumps(db_)})
    _set_sleeps_at(conn, pid, r_solar)
    _set_sleeps_at(conn, c_mcons, r_dorm)     # the plan's spill: a bunk in the dorm
    _set_sleeps_at(conn, c_consort, r_hall)   # and a consort in the hall's rushes
    check("a consort in the dorm is a ruler-or-consort (the rule applies to him)",
          noble_lodging._is_ruler_or_consort(conn, c_mcons, fort_id))
    noble_lodging.rehouse_keep(conn, keep_id)
    check("the male consort found on a dorm bunk now sleeps in the ruler's solar",
          _sleeping_room(conn, c_mcons) == r_solar, f"got {_sleeping_room(conn, c_mcons)}")
    check("the consort found in the hall now sleeps in the ruler's solar",
          _sleeping_room(conn, c_consort) == r_solar, f"got {_sleeping_room(conn, c_consort)}")
    check("the ruler keeps the solar", _sleeping_room(conn, pid) == r_solar)
    check("the dorm's roll no longer names the consort (no serve deals him back)",
          c_mcons not in (_room_blob(conn, r_dorm).get("owner_cids") or []),
          str(_room_blob(conn, r_dorm).get("owner_cids")))
    check("the solar's roll names ruler and consort",
          {pid, c_mcons} <= set(_room_blob(conn, r_solar).get("owner_cids") or []),
          str(_room_blob(conn, r_solar).get("owner_cids")))
    noble_lodging.rehouse_keep(conn, keep_id)
    check("a second rehouse leaves the consort in the solar (idempotent)",
          _sleeping_room(conn, c_mcons) == r_solar)
    check("lodge keeps a consort already in the solar there",
          noble_lodging.lodge(conn, c_mcons, keep_id) == r_solar)

    # ------------------------------------------------------------------
    # 7. THE ROLLS ARE PUT AWAY: a room laying two or more pallets stands
    #    one Roll Rack (backend room_catalog.rack_spot)
    # ------------------------------------------------------------------
    print("\n7. Roll racks")
    from db.room_catalog import ROLL_RACK, ROLL_RACK_MIN
    noble_lodging.ensure_keep_roll_racks(conn, keep_id)
    per_room = {}
    for rid_, an in _rows(
        conn,
        "MATCH (:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
        "WHERE r.type = 'Room' AND a.type = 'AssetPoint' AND a.name IN $n RETURN r.id, a.name",
        {"k": keep_id, "n": ["Straw Pallet", ROLL_RACK]},
    ):
        per_room.setdefault(rid_, []).append(an)
    racks = {r: v.count(ROLL_RACK) for r, v in per_room.items() if ROLL_RACK in v}
    print(f"  ({len(racks)} rack(s); rooms with 2+ pallets: "
          f"{sum(1 for v in per_room.values() if v.count('Straw Pallet') >= ROLL_RACK_MIN)})")
    from db.room_catalog import racks_wanted
    check("no room stands more racks than its rolls want (one per 14, room_catalog.racks_wanted)",
          all(n <= racks_wanted(per_room[r].count("Straw Pallet")) for r, n in racks.items()), str(racks))
    check("every roll rack stands in a room laying 2+ pallets",
          all(per_room[r].count("Straw Pallet") >= ROLL_RACK_MIN for r in racks), str(per_room))
    # A bare 10 x 6 m hall (the probe's relabelled rooms keep whatever floor
    # they had): the first pallet laid for a visiting train rolls up alone,
    # the second brings the room's rack, the third finds it there.
    conn.execute("MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                 "WHERE a.type = 'AssetPoint' DETACH DELETE a", {"r": r_hall})
    conn.execute(
        "MATCH (r:LocationNode {id: $r}) SET r.polygon = $p, r.blob = $b",
        {"r": r_hall, "p": json.dumps([[[-5.0, -3.0], [5.0, -3.0], [5.0, 3.0], [-5.0, 3.0], [-5.0, -3.0]]]),
         "b": json.dumps({"room_role": "great_hall", "plan_key": "probe_hall_7", "owner_cids": []})})

    def _hall_names():
        return [a for (a,) in _rows(
            conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                  "WHERE a.type = 'AssetPoint' RETURN a.name", {"r": r_hall})]

    ok1 = noble_lodging._place_bed_in_room(conn, keep_id, fort_id, r_hall, "Straw Pallet", tag="probe_visit_7")
    one = _hall_names()
    ok2 = noble_lodging._place_bed_in_room(conn, keep_id, fort_id, r_hall, "Straw Pallet", tag="probe_visit_7")
    two = _hall_names()
    ok3 = noble_lodging._place_bed_in_room(conn, keep_id, fort_id, r_hall, "Straw Pallet", tag="probe_visit_7")
    three = _hall_names()
    check("one pallet in a hall stands no rack (a lone roll keeps to its wall)",
          ok1 and one.count(ROLL_RACK) == 0, str(one))
    check("the second pallet brings the hall's Roll Rack", ok2 and two.count(ROLL_RACK) == 1, str(two))
    check("a third pallet finds the rack there (still one)", ok3 and three.count(ROLL_RACK) == 1, str(three))
    # the rack against a wall, clear of every pallet by an aisle
    rk = _rows(conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                     "WHERE a.type = 'AssetPoint' RETURN a.name, a.local_x, a.local_y, a.blob", {"r": r_hall})
    from db import room_catalog as _rc
    shapes = []
    for n_, x_, y_, b_ in rk:
        yaw_ = float(json.loads(b_ or "{}").get("yaw", 0.0))
        shapes.append(_rc.footprint(n_, float(x_), float(y_), (math.sin(yaw_), math.cos(yaw_))))
    rack_s = [s for s in shapes if s.name == ROLL_RACK]
    if rack_s:
        s = rack_s[0]
        bx, by = s.cx - s.ux * s.hd, s.cy - s.uy * s.hd
        wall_gap = min(bx + 5.0, 5.0 - bx, by + 3.0, 3.0 - by)
        check("the rack's back stands at a wall", wall_gap <= 0.45, f"{wall_gap:.2f} m")
        gaps = [-_rc.penetration(s, o) for o in shapes if o.name == "Straw Pallet"]
        check("the rack keeps an aisle from every pallet", min(gaps) >= _rc.ROW_GAP - 0.01, str(gaps))
    noble_lodging.release_visit_beds(conn, "probe_visit_7")
    # More rolls than one rack holds (ROLL_RACK_SLOTS, 14): a 20 x 12 m hall
    # laid with fifteen pallets stands a SECOND rack (castle-beds last pass:
    # the fifteenth roll was left loose at its own wall)
    conn.execute("MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                 "WHERE a.type = 'AssetPoint' DETACH DELETE a", {"r": r_hall})
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.polygon = $p",
                 {"r": r_hall, "p": json.dumps([[[-10.0, -6.0], [10.0, -6.0], [10.0, 6.0],
                                                 [-10.0, 6.0], [-10.0, -6.0]]])})
    laid = [noble_lodging._place_bed_in_room(conn, keep_id, fort_id, r_hall, "Straw Pallet",
                                             tag="probe_visit_7b") for _ in range(15)]
    big = _hall_names()
    print(f"  (big hall: {sum(laid)} pallets laid, {big.count(ROLL_RACK)} rack(s))")
    check("fourteen rolls or fewer keep one rack, the fifteenth brings a second",
          sum(laid) == 15 and big.count(ROLL_RACK) == 2, f"laid={sum(laid)} racks={big.count(ROLL_RACK)}")
    noble_lodging.release_visit_beds(conn, "probe_visit_7b")

    # Restore original room blobs and sleepers and clean up minted characters
    for cid in minted + extra5 + [c_knight_del, c_pair_knight]:
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    for rid_orig, rname_orig, rblob_orig, rpoly_orig in orig_rooms:
        conn.execute(
            "MATCH (r:LocationNode {id: $r}) SET r.name = $n, r.blob = $b, r.polygon = $p",
            {"r": rid_orig, "n": rname_orig or "", "b": rblob_orig or "", "p": rpoly_orig or "[]"},
        )
    for cid, lid in stashed_locs:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": cid, "l": lid},
        )
    for cid, hid in stashed_homes:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": hid or ""},
        )
    for scid, srid in orig_sleepers:
        _set_sleeps_at(conn, scid, srid)

    conn.close()
    db.close()

    print(f"\nnoble_lodging_probe: {PASS} passed, {FAIL} failed")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    main()
