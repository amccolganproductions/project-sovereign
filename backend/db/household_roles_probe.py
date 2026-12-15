"""
household_roles_probe.py — offline verification for household-roles (spec v1, 2026-10-14).

Verifies:
  1. Catalog entries (Keeper of the linen, Squire, Companion), synonyms, and
     schedule_model.castle_room_target keying lady_in_waiting, companion, and
     squire to their charge (`serves_cid`).
  2. Existing world doctor (`household_roles.doctor_all`): idempotent (run twice
     = same graph), never mints or deletes a soul, never removes an existing
     handmaid, never mints HAS_MET, and every lady-in-waiting has a living
     mistress in the chain or the documented empty case.
  3. Fresh keep staffing (`ensure_castle_household`):
     - Officer wives fill lady-in-waiting places first (counted in the quota).
     - Ladies-in-waiting on a newly staffed keep are exempt from the noble
       attendant law (no handmaid minted for them).
     - Keep with an empty lady chain: officer wife becomes Keeper of the linen
       (`serves_cid == ''`), and zero stranger ladies-in-waiting are minted.
     - Officer son 11-16 is picked as a Page before a local county recruit;
       son under 11 has no role; son 17-21 is a Squire to the knight with
       fewest squires, else the Marshal.
     - Officer daughter 11-16 is offered first as a Handmaid when a noble lady
       needs one; otherwise 7-16 is a Companion to the nearest-age daughter of
       the lord, else the lady of the chain; 17+ unmarried is a Lady-in-waiting
       when the lady exists.
  4. Re-pointing (`reassign`, `death_engine.kill`, `on_marriage`, council hooks):
     - Killing the mistress re-points her ladies-in-waiting along the chain
       (wife -> mother -> eldest daughter 12+ -> eldest sister -> none).
     - Killing a companion's charge re-points her to the next daughter or the lady.
     - Killing a squire's knight re-points him to another knight or the Marshal.
     - A lord who marries after world-gen gives his new wife the keep's ladies;
       a lady who leaves the keep by marriage re-points her attendants.
  5. Dossier `serves` strings and `gentle_born` standing (`_character_dossier_impl`
     and `format_dossier_serves`), including the unknown-name mask
     ("a lady of the house").

Run through the runner (hands every probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe household_roles_probe
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import death_engine as de  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import household_roles as hr  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


try:
    # -----------------------------------------------------------------------
    # 1. Catalog & pure schedule oracle
    # -----------------------------------------------------------------------
    check(
        "R1 catalog entries exist with zero quota counts",
        all(k in hg.ROLE_CATALOG for k in ("keeper_of_linen", "squire", "companion"))
        and hg.ROLE_CATALOG["keeper_of_linen"]["counts"] == (0, 0, 0, 0, 0)
        and hg.ROLE_CATALOG["squire"]["counts"] == (0, 0, 0, 0, 0)
        and hg.ROLE_CATALOG["companion"]["counts"] == (0, 0, 0, 0, 0),
    )
    check(
        "R1b role_key_of resolves Keeper of the linen, Squire, Companion",
        hg.role_key_of(["Resident", "Household", "Keeper of the linen"]) == "keeper_of_linen"
        and hg.role_key_of(["Resident", "Household", "Squire"]) == "squire"
        and hg.role_key_of(["Resident", "Household", "Companion"]) == "companion",
    )
    check(
        "R1c CASTLE_DAY entries exist for all three new roles",
        sm.CASTLE_DAY.get("keeper_of_linen") is not None
        and sm.CASTLE_DAY.get("squire") is not None
        and sm.CASTLE_DAY.get("companion") is not None,
    )

    DAY = "1066-05-10"
    POOLS = {
        "great_hall": ["gh1", "gh2"],
        "solar": ["sol1"],
        "garden": ["gd1", "gd2"],
        "library": ["lib1", "lib2"],
        "gallery": ["gal1"],
        "courtyard": ["cy1", "cy2"],
        "armoury": ["arm1"],
        "laundry": ["laun1"],
        "servant_dorm": ["dorm1"],
        "__fort__": ["fort1"],
    }
    CHAMBERS = ["ch1", "ch2"]
    saved_serves = dict(sm._SERVES.get("map") or {})
    saved_marshals = set(sm._SERVES.get("marshals") or ())
    try:
        sm._SERVES["map"] = {
            "liw_1": "lady_main",
            "comp_1": "daughter_1",
            "sq_knight": "knight_1",
            "sq_marshal": "marshal_1",
        }
        sm._SERVES["marshals"] = {"marshal_1"}
        # Afternoon hour (14:00): family_hour is FAMILY_AFTERNOON, spread across leisure rooms
        lady_room_14 = sm.castle_room_target("lady_main", None, 14, DAY, POOLS, CHAMBERS, "ch1")
        liw_room_14 = sm.castle_room_target("liw_1", "lady_in_waiting", 14, DAY, POOLS, CHAMBERS, "ch2")
        dtr_room_14 = sm.castle_room_target("daughter_1", None, 14, DAY, POOLS, CHAMBERS, "ch1")
        comp_room_14 = sm.castle_room_target("comp_1", "companion", 14, DAY, POOLS, CHAMBERS, "dorm1")
        check(
            "R1d schedule: lady-in-waiting shares her mistress's room in the afternoon",
            liw_room_14 == lady_room_14,
            f"liw={liw_room_14} lady={lady_room_14}",
        )
        check(
            "R1e schedule: companion shares her charge's room in the afternoon",
            comp_room_14 == dtr_room_14,
            f"comp={comp_room_14} daughter={dtr_room_14}",
        )
        knight_room_10 = sm.castle_room_target("knight_1", "household_knight", 10, DAY, POOLS, CHAMBERS, "ch2")
        sq_k_room_10 = sm.castle_room_target("sq_knight", "squire", 10, DAY, POOLS, CHAMBERS, "dorm1")
        marshal_room_10 = sm.castle_room_target("marshal_1", "marshal", 10, DAY, POOLS, CHAMBERS, "ch2")
        sq_m_room_10 = sm.castle_room_target("sq_marshal", "squire", 10, DAY, POOLS, CHAMBERS, "dorm1")
        linen_room_10 = sm.castle_room_target("linen_1", "keeper_of_linen", 10, DAY, POOLS, CHAMBERS, "ch2")
        check(
            "R1f schedule: squire to a knight shares his knight's courtyard pool slot",
            sq_k_room_10 == knight_room_10 and sq_k_room_10 in POOLS["courtyard"],
            f"sq={sq_k_room_10} knight={knight_room_10}",
        )
        check(
            "R1g schedule: squire to the marshal works in the armoury with the marshal",
            sq_m_room_10 == marshal_room_10 == "arm1",
            f"sq_m={sq_m_room_10} marshal={marshal_room_10}",
        )
        check(
            "R1h schedule: keeper of the linen works in the laundry room",
            linen_room_10 == "laun1",
            f"linen={linen_room_10}",
        )
    finally:
        sm._SERVES["map"] = saved_serves
        sm._SERVES["marshals"] = saved_marshals

    # -----------------------------------------------------------------------
    # 2. Existing world doctor checks (idempotency, no soul mint/delete,
    #    no handmaid removed, no HAS_MET minted)
    # -----------------------------------------------------------------------
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    from db import schema  # noqa: E402
    schema.ensure_migrations(conn)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    today = hg._game_date(conn)
    if isinstance(today, dt.datetime):
        today = today.date()

    def years_ago(y, days=0):
        return dt.date(today.year - y, today.month, min(today.day, 28)) - dt.timedelta(days=days)

    def snapshot_graph():
        chars = rows(
            "MATCH (c:Character) RETURN c.id, c.roles, coalesce(c.serves_cid, ''), "
            "coalesce(c.is_noble, false) ORDER BY c.id"
        )
        met_cnt = rows("MATCH (:Character)-[r:HAS_MET]->(:Character) RETURN count(r)")[0][0]
        handmaids = rows(
            "MATCH (c:Character) WHERE ('Handmaid' IN c.roles OR 'handmaid' IN c.roles) "
            "AND coalesce(c.serves_cid, '') <> '' RETURN c.id, c.serves_cid ORDER BY c.id"
        )
        return chars, met_cnt, handmaids

    # Ensure doctor has run once, then verify idempotency on second run
    hr.doctor_all(conn)
    snap1_chars, snap1_met, snap1_hm = snapshot_graph()
    second_changes = hr.doctor_all(conn)
    snap2_chars, snap2_met, snap2_hm = snapshot_graph()

    check(
        "R2a world doctor is idempotent (second run changes 0 rows and produces identical graph)",
        second_changes == 0 and snap1_chars == snap2_chars,
        f"second_changes={second_changes}",
    )
    check(
        "R2b world doctor never mints or deletes a Character",
        len(snap1_chars) == len(snap2_chars),
    )
    check(
        "R2c world doctor never removes an existing handmaid",
        snap1_hm == snap2_hm,
    )
    check(
        "R2d world doctor never mints HAS_MET edges",
        snap1_met == snap2_met,
    )

    # Check every existing Lady-in-waiting across all forts
    bad_liw = []
    for cid, roles, serves_cid in rows(
        "MATCH (c:Character) WHERE 'Lady-in-waiting' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.serves_cid, '') ORDER BY c.id"
    ):
        fid = hr.fort_of(conn, cid)
        if not fid:
            continue
        expected = hr.lady_of_keep(conn, fid, allow_noble_fallback=True, exclude_cids={cid}) or ""
        if serves_cid != expected:
            bad_liw.append((cid, fid, serves_cid, expected))
    check(
        "R2e every existing Lady-in-waiting serves a living mistress in the keep's chain (or documented empty case)",
        not bad_liw,
        str(bad_liw[:5]),
    )

    # Check officers and their kin stay commoners (is_noble = False) and gentle_born = True
    player_row = one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    pid = player_row[0] if player_row else None
    player_fort = hr.fort_of(conn, pid) if pid else None
    p_kin = hr.fort_officer_kin(conn, player_fort) if player_fort else {"officers": [], "wives": [], "sons": [], "daughters": []}
    check(
        "R2f player's keep has commoner council officers",
        bool(p_kin["officers"]),
        str(p_kin["officers"]),
    )
    check(
        "R2g commoner officers and their kin keep is_noble=False and read as gentle_born=True",
        all(hr.is_gentle_born(conn, ocid) for ocid in p_kin["officers"])
        and all(not w["is_noble"] and hr.is_gentle_born(conn, w["cid"]) for w in p_kin["wives"])
        and all(not s["is_noble"] and hr.is_gentle_born(conn, s["cid"]) for s in p_kin["sons"] + p_kin["daughters"]),
    )

    # -----------------------------------------------------------------------
    # 3. Fresh keep staffing checks (quota, attendant preference, exemption,
    #    squire, companion, empty-chain keeper of the linen)
    # -----------------------------------------------------------------------
    # Find two unstaffed forts (no Chambermaid yet)
    all_forts = [
        r[0] for r in rows(
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id"
        )
    ]
    unstaffed = []
    seen_lords = {pid}
    for fid in all_forts:
        if fid == player_fort:
            continue
        has_staff = one(
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
            "WHERE 'Chambermaid' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1",
            {"f": fid},
        )
        lord_fid = hr.lord_of_keep(conn, fid)
        if (
            not has_staff
            and lord_fid
            and lord_fid not in seen_lords
            and hr.fort_of(conn, lord_fid) in (None, fid)
        ):
            unstaffed.append(fid)
            seen_lords.add(lord_fid)
        if len(unstaffed) >= 4:
            break

    check("R3a found unstaffed forts for fresh staffing verification", len(unstaffed) >= 2, str(unstaffed))
    fort_a = unstaffed[0]
    fort_b = unstaffed[1]

    # Helper to mint a test character anchored at a fort (obeying Kuzu Law 10 via insert_placeholder_char)
    seq = [0]

    def mint_at_fort(fort_id, name, dob, gender, is_noble=False, roles=None, council_of=""):
        seq[0] += 1
        cid = f"ch_hr_probe_{seq[0]:03d}"
        insert_placeholder_char(
            conn, cid, name, dob, gender, is_noble=is_noble,
            roles=list(roles or ["Resident", "Household"]),
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) "
            "CREATE (c)-[:LOCATED_IN]->(f)",
            {"c": cid, "f": fort_id},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $f, c.council_of = $co",
            {"c": cid, "f": fort_id, "co": str(council_of or "")},
        )
        return cid

    def link_married(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO]->(b)",
                {"a": x, "b": y},
            )

    def link_parent_child(p, k):
        conn.execute(
            "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
            "CREATE (p)-[:IS_PARENT_OF]->(k), (k)-[:IS_CHILD_OF]->(p)",
            {"p": p, "k": k},
        )

    # Set up fort_a: ensure the lord has a wife, two daughters (aged 10 and 14),
    # a mother, and a sister at court; and a commoner Steward with:
    # - a wife (should fill a lady-in-waiting quota slot before strangers)
    # - a son aged 13 (should be picked FIRST as a Page by ensure_noble_attendants)
    # - a son aged 19 (should become a Squire to a Household Knight)
    # - a son aged 8 (under 11 -> no role)
    # - a daughter aged 9 (7-16 -> Companion to the lord's 10-year-old daughter, nearest age)
    lord_a = hr.lord_of_keep(conn, fort_a)
    lord_b_keep = hr.lord_of_keep(conn, fort_b)
    # Ensure lord_a is Male and has an exact, unpolluted kin/court slate at fort_a
    # (sever pre-existing spouses, children, parents and siblings via shared parents,
    # and clear pre-existing non-ruler residents at fort_a so only our minted cast stands).
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = 'Male'", {"id": lord_a})
    protected_lords = {c for c in (lord_a, lord_b_keep, pid) if c}
    for rid in hr._fort_resident_ids(conn, fort_a):
        if rid in protected_lords:
            continue
        if not rows("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"id": rid}):
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": rid})
    for (ocid,) in rows("MATCH (c:Character) WHERE c.council_of = $id RETURN c.id", {"id": lord_a}):
        if ocid not in protected_lords:
            conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = ''", {"id": ocid})
    for q_del in (
        "MATCH (l:Character {id: $id})-[r:MARRIED_TO]->(:Character) DELETE r",
        "MATCH (:Character)-[r:MARRIED_TO]->(l:Character {id: $id}) DELETE r",
        "MATCH (l:Character {id: $id})-[r:IS_PARENT_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_PARENT_OF]->(l:Character {id: $id}) DELETE r",
        "MATCH (l:Character {id: $id})-[r:IS_CHILD_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_CHILD_OF]->(l:Character {id: $id}) DELETE r",
    ):
        conn.execute(q_del, {"id": lord_a})

    lady_wife_a = mint_at_fort(fort_a, "Ysolde", years_ago(28), "Female", is_noble=True, roles=["Resident", "Consort"])
    link_married(lord_a, lady_wife_a)
    lady_mother_a = mint_at_fort(fort_a, "Adela", years_ago(52), "Female", is_noble=True, roles=["Resident"])
    link_parent_child(lady_mother_a, lord_a)
    lady_sister_a = mint_at_fort(fort_a, "Matilda", years_ago(25), "Female", is_noble=True, roles=["Resident"])
    link_parent_child(lady_mother_a, lady_sister_a)
    lord_dtr_14 = mint_at_fort(fort_a, "Aveline", years_ago(14), "Female", is_noble=True, roles=["Resident"])
    lord_dtr_10 = mint_at_fort(fort_a, "Beatrice", years_ago(10), "Female", is_noble=True, roles=["Resident"])
    link_parent_child(lord_a, lord_dtr_14)
    link_parent_child(lady_wife_a, lord_dtr_14)
    link_parent_child(lord_a, lord_dtr_10)
    link_parent_child(lady_wife_a, lord_dtr_10)

    steward_a = mint_at_fort(
        fort_a, "Osbert Steward", years_ago(40), "Male", is_noble=False,
        roles=["Resident", "Household", "Steward"], council_of=lord_a,
    )
    steward_wife_a = mint_at_fort(
        fort_a, "Edith Steward", years_ago(36), "Female", is_noble=False,
        roles=["Resident", "Household"],
    )
    link_married(steward_a, steward_wife_a)
    son_13 = mint_at_fort(fort_a, "Giles Steward", years_ago(13), "Male", is_noble=False, roles=["Resident", "Household"])
    son_19 = mint_at_fort(fort_a, "roger Steward", years_ago(19), "Male", is_noble=False, roles=["Resident", "Household"])
    son_8 = mint_at_fort(fort_a, "Wat Steward", years_ago(8), "Male", is_noble=False, roles=["Resident", "Household"])
    dtr_9 = mint_at_fort(fort_a, "Alice Steward", years_ago(9), "Female", is_noble=False, roles=["Resident", "Household"])
    for k in (son_13, son_19, son_8, dtr_9):
        link_parent_child(steward_a, k)
        link_parent_child(steward_wife_a, k)

    # Clear any existing page on lord_a so lord_a needs a page when ensure_castle_household runs
    for (pg,) in rows("MATCH (p:Character) WHERE p.serves_cid = $id RETURN p.id", {"id": lord_a}):
        conn.execute("MATCH (p:Character {id: $id}) SET p.serves_cid = ''", {"id": pg})

    hg.ensure_castle_household(conn, fort_a)

    # Check officer's wife role & serves_cid
    w_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid, c.is_noble", {"id": steward_wife_a})
    check(
        "R3b officer's wife becomes Lady-in-waiting serving the lord's wife (and stays is_noble=False)",
        w_row is not None
        and "Lady-in-waiting" in (w_row[0] or [])
        and w_row[1] == lady_wife_a
        and not bool(w_row[2]),
        str(w_row),
    )

    # Check quota: total ladies-in-waiting at fort_a equals max(quota, officer wives/daughters),
    # meaning officer's wife was counted BEFORE strangers were minted
    tier_a = hg.castle_tier(conn, fort_a)
    quota_liw = hg.ROLE_CATALOG["lady_in_waiting"]["counts"][tier_a - 1]
    res_a = hr._fort_resident_ids(conn, fort_a)
    liw_at_a = [
        r[0] for r in rows(
            "MATCH (c:Character) WHERE c.id IN $ids AND 'Lady-in-waiting' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
            {"ids": sorted(res_a)},
        )
    ]
    noble_liw_at_a = [
        r[0] for r in rows(
            "MATCH (c:Character) WHERE c.id IN $ids AND 'Lady-in-waiting' IN c.roles "
            "AND coalesce(c.is_noble, false) = true AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": sorted(res_a)},
        )
    ]
    check(
        "R3c officer's wife counts toward lady-in-waiting quota before strangers are minted",
        len(noble_liw_at_a) <= max(0, quota_liw - 1),
        f"tier={tier_a} quota={quota_liw} noble_minted={len(noble_liw_at_a)} total={len(liw_at_a)}",
    )

    # Check lady-in-waiting exemption from noble attendant law on a newly staffed keep
    liw_with_handmaids = [
        lid for lid in liw_at_a if hg.page_of(conn, lid) is not None
    ]
    check(
        "R3d ladies-in-waiting on a newly staffed keep are exempt from the noble attendant law (no handmaid)",
        not liw_with_handmaids,
        str(liw_with_handmaids),
    )

    # Check officer son 11-16 was picked FIRST as a Page by ensure_noble_attendants
    son13_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid, c.is_noble", {"id": son_13})
    check(
        "R3e officer's son aged 11-16 is picked first as a Page to a male noble",
        son13_row is not None
        and "Page" in (son13_row[0] or [])
        # the spec: page to the lord OR his sons — any male noble at the keep
        and bool(one("MATCH (c:Character {id: $id}) RETURN c.is_noble",
                     {"id": son13_row[1] or ""}) or [False])
        and bool((one("MATCH (c:Character {id: $id}) RETURN c.is_noble",
                      {"id": son13_row[1] or ""}) or [False])[0])
        and not bool(son13_row[2]),
        str(son13_row),
    )

    # Check officer son under 11 has no service role
    son8_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": son_8})
    check(
        "R3f officer's son under 11 has no service role",
        son8_row is not None
        and hg.role_key_of(son8_row[0] or []) is None
        and (son8_row[1] or "") == "",
        str(son8_row),
    )

    # Check officer son 17-21 is a Squire to a household knight (or Marshal if tier 1)
    son19_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": son_19})
    son19_target = one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": son19_row[1]}) if son19_row and son19_row[1] else None
    target_rk = hg.role_key_of(son19_target[0] if son19_target else [])
    check(
        "R3g officer's son aged 17-21 is a Squire serving a Household Knight or Marshal",
        son19_row is not None
        and "Squire" in (son19_row[0] or [])
        and target_rk in ("household_knight", "marshal"),
        f"son19={son19_row} target_rk={target_rk}",
    )

    # Check officer daughter aged 9 (7-16) is a Companion to the nearest-age lord's daughter (lord_dtr_10)
    dtr9_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": dtr_9})
    check(
        "R3h officer's daughter aged 9 is a Companion serving the nearest-age daughter (aged 10, not 14)",
        dtr9_row is not None
        and "Companion" in (dtr9_row[0] or [])
        and dtr9_row[1] == lord_dtr_10,
        f"dtr9={dtr9_row} want={lord_dtr_10}",
    )

    # -----------------------------------------------------------------------
    # 4. Re-pointing on death and marriage, and empty-chain keep (fort_b)
    # -----------------------------------------------------------------------
    # Kill the lord's 10-year-old daughter -> dtr_9 (Companion) re-points to the 14-year-old daughter
    de.kill(conn, lord_dtr_10, cause="fever")
    dtr9_after_1 = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": dtr_9})
    check(
        "R4a killing a companion's charge re-points her to the next daughter in age",
        dtr9_after_1 is not None
        and "Companion" in (dtr9_after_1[0] or [])
        and dtr9_after_1[1] == lord_dtr_14,
        str(dtr9_after_1),
    )

    # Kill the lord's wife (lady_wife_a) -> ladies-in-waiting re-point to the lord's mother (lady_mother_a)
    de.kill(conn, lady_wife_a, cause="fever")
    w_after_wife = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_a})
    check(
        "R4b killing the lord's wife re-points her ladies-in-waiting to his mother",
        w_after_wife is not None
        and "Lady-in-waiting" in (w_after_wife[0] or [])
        and w_after_wife[1] == lady_mother_a,
        str(w_after_wife),
    )

    # Kill the lord's mother -> ladies-in-waiting re-point to his eldest daughter aged 12+ (lord_dtr_14)
    de.kill(conn, lady_mother_a, cause="old_age")
    w_after_mother = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_a})
    check(
        "R4c killing the lord's mother re-points ladies-in-waiting to his eldest daughter aged 12+",
        w_after_mother is not None
        and "Lady-in-waiting" in (w_after_mother[0] or [])
        and w_after_mother[1] == lord_dtr_14,
        str(w_after_mother),
    )

    # Now lord_dtr_14 leaves fort_a by marriage to fort_b's lord -> re-points to lord's sister (lady_sister_a)
    lord_b = hr.lord_of_keep(conn, fort_b)
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": lord_dtr_14})
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"id": lord_dtr_14})
    conn.execute(
        "MATCH (c:Character {id: $id}), (f:LocationNode {id: $f}) CREATE (c)-[:LOCATED_IN]->(f)",
        {"id": lord_dtr_14, "f": fort_b},
    )
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $f", {"id": lord_dtr_14, "f": fort_b})
    hr.on_marriage(conn, lord_b, lord_dtr_14, mover_cid=lord_dtr_14, old_fort_id=fort_a)

    w_after_marry = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_a})
    dtr9_after_marry = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": dtr_9})
    check(
        "R4d when the daughter leaves the keep by marriage, ladies and companions re-point to the lord's sister at court",
        w_after_marry is not None
        and w_after_marry[1] == lady_sister_a
        and dtr9_after_marry is not None
        and dtr9_after_marry[1] == lady_sister_a,
        f"wife={w_after_marry} comp={dtr9_after_marry}",
    )

    # Kill the lord's sister -> chain is now empty! Officer's wife becomes Keeper of the linen,
    # and the companion returns to her mother's charge (no service role).
    de.kill(conn, lady_sister_a, cause="fever")
    w_after_sister = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_a})
    dtr9_after_sister = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": dtr_9})
    check(
        "R4e when the lady's chain becomes empty, the officer's wife becomes Keeper of the linen and the companion has no role",
        w_after_sister is not None
        and "Keeper of the linen" in (w_after_sister[0] or [])
        and (w_after_sister[1] or "") == ""
        and dtr9_after_sister is not None
        and hg.role_key_of(dtr9_after_sister[0] or []) is None
        and (dtr9_after_sister[1] or "") == "",
        f"wife={w_after_sister} comp={dtr9_after_sister}",
    )

    # Squire re-pointing: kill every household knight at fort_a -> squire re-points to the Marshal
    res_a_now = hr._fort_resident_ids(conn, fort_a)
    knights_a = [
        r[0] for r in rows(
            "MATCH (c:Character) WHERE c.id IN $ids AND 'Household Knight' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
            {"ids": sorted(res_a_now)},
        )
    ]
    for kcid in knights_a:
        de.kill(conn, kcid, cause="battle")
    son19_after_knights = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": son_19})
    marshal_row = one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": son19_after_knights[1]}) if son19_after_knights and son19_after_knights[1] else None
    check(
        "R4f when all household knights die, a squire re-points to the Marshal",
        son19_after_knights is not None
        and "Squire" in (son19_after_knights[0] or [])
        and hg.role_key_of(marshal_row[0] if marshal_row else []) == "marshal",
        f"son19={son19_after_knights} marshal_roles={marshal_row}",
    )

    # Test empty-chain fresh staffing on fort_b:
    # Make fort_b have a single male lord with NO female kin or noble women at fort_b
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = 'Male'", {"id": lord_b})
    for q_del_b in (
        "MATCH (l:Character {id: $id})-[r:MARRIED_TO]->(:Character) DELETE r",
        "MATCH (:Character)-[r:MARRIED_TO]->(l:Character {id: $id}) DELETE r",
        "MATCH (l:Character {id: $id})-[r:IS_PARENT_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_PARENT_OF]->(l:Character {id: $id}) DELETE r",
        "MATCH (l:Character {id: $id})-[r:IS_CHILD_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_CHILD_OF]->(l:Character {id: $id}) DELETE r",
    ):
        conn.execute(q_del_b, {"id": lord_b})
    for rid in hr._fort_resident_ids(conn, fort_b):
        if rid == lord_b:
            continue
        rinfo = one("MATCH (c:Character {id: $id}) RETURN c.gender, coalesce(c.is_noble, false)", {"id": rid})
        if rinfo and rinfo[0] == "Female":
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": rid})

    steward_b = mint_at_fort(
        fort_b, "warin Steward", years_ago(38), "Male", is_noble=False,
        roles=["Resident", "Household", "Steward"], council_of=lord_b,
    )
    steward_wife_b = mint_at_fort(
        fort_b, "Maud Steward", years_ago(34), "Female", is_noble=False,
        roles=["Resident", "Household"],
    )
    link_married(steward_b, steward_wife_b)
    # The household quota mints household knights by the faith rule (Knights II: women may be knights), so
    # on some worlds the quota mints a DAME - a noble woman resident - and she, not nobody, is then the
    # keep's fallback mistress. This section pins "a keep with no lady", so seat the knights' quota with
    # men first (the quota counts what is there and mints nothing more).
    for _ki in range(8):
        mint_at_fort(
            fort_b, f"Sir Probe{_ki}", years_ago(30), "Male", is_noble=True,
            roles=["Resident", "Household", "Household Knight"],
        )
    hg.ensure_castle_household(conn, fort_b)

    res_b = hr._fort_resident_ids(conn, fort_b)
    liw_at_b = rows(
        "MATCH (c:Character) WHERE c.id IN $ids AND 'Lady-in-waiting' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": sorted(res_b)},
    )
    wb_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_b})
    check(
        "R4g fresh keep with no lady: quota mints 0 ladies-in-waiting and officer's wife is Keeper of the linen",
        len(liw_at_b) == 0
        and wb_row is not None
        and "Keeper of the linen" in (wb_row[0] or [])
        and (wb_row[1] or "") == "",
        f"liw_at_b={liw_at_b} wb={wb_row}",
    )

    # Now lord_b marries a new bride after world-gen -> officer's wife becomes Lady-in-waiting to the new bride!
    new_bride_b = mint_at_fort(fort_b, "Lady Constance", years_ago(22), "Female", is_noble=True, roles=["Resident", "Consort"])
    link_married(lord_b, new_bride_b)
    hr.on_marriage(conn, lord_b, new_bride_b, mover_cid=new_bride_b, old_fort_id=None)
    wb_after_wed = one("MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid", {"id": steward_wife_b})
    check(
        "R4h when a lord with no lady marries in play, his officer's wife becomes Lady-in-waiting to the new bride",
        wb_after_wed is not None
        and "Lady-in-waiting" in (wb_after_wed[0] or [])
        and wb_after_wed[1] == new_bride_b,
        str(wb_after_wed),
    )

    # -----------------------------------------------------------------------
    # 5. Dossier `serves` strings and `gentle_born` standing
    # -----------------------------------------------------------------------
    from db.name_knowledge import ensure_knows_name, perceived_npc  # noqa: E402
    from player_api import _character_dossier_impl  # noqa: E402

    # Ensure player knows new_bride_b's name -> "Lady-in-waiting to Lady Constance"
    # First test when player does NOT know new_bride_b's name -> "Lady-in-waiting to a lady of the house"
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
        {"a": pid, "b": new_bride_b},
    )
    # Kuzu refuses an undirected DELETE: two directed ones.
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
        {"a": pid, "b": new_bride_b},
    )
    conn.execute(
        "MATCH (b:Character {id: $b})-[r:HAS_MET]->(a:Character {id: $a}) DELETE r",
        {"a": pid, "b": new_bride_b},
    )
    unknown_str = hr.format_dossier_serves(
        conn, pid, steward_wife_b, ["Resident", "Household", "Lady-in-waiting"],
        "", new_bride_b, perceived_npc,
    )
    check(
        "R5a dossier serves string masks an unknown mistress as 'a lady of the house'",
        unknown_str == "Lady-in-waiting to a lady of the house",
        str(unknown_str),
    )

    ensure_knows_name(conn, pid, new_bride_b, "probe", 0)
    known_str = hr.format_dossier_serves(
        conn, pid, steward_wife_b, ["Resident", "Household", "Lady-in-waiting"],
        "", new_bride_b, perceived_npc,
    )
    check(
        "R5b dossier serves string shows 'Lady-in-waiting to Lady Constance' when known",
        known_str == "Lady-in-waiting to Lady Constance",
        str(known_str),
    )

    # Companion, Squire, Page, Handmaid, and Councillor strings
    comp_str = hr.format_dossier_serves(
        conn, pid, dtr_9, ["Resident", "Household", "Companion"],
        "", new_bride_b, perceived_npc,
    )
    ensure_knows_name(conn, pid, lord_a, "probe", 0)
    page_str = hr.format_dossier_serves(
        conn, pid, son_13, ["Resident", "Household", "Page"],
        "", lord_a, perceived_npc,
    )
    knight_probe = mint_at_fort(
        fort_b, "Sir Ranulf", years_ago(30), "Male", is_noble=True,
        roles=["Resident", "Household", "Household Knight"],
    )
    ensure_knows_name(conn, pid, knight_probe, "probe", 0)
    squire_str = hr.format_dossier_serves(
        conn, pid, son_19, ["Resident", "Household", "Squire"],
        "", knight_probe, perceived_npc,
    )
    hm_str = hr.format_dossier_serves(
        conn, pid, dtr_9, ["Resident", "Household", "Handmaid"],
        "", new_bride_b, perceived_npc,
    )
    council_str = hr.format_dossier_serves(
        conn, pid, steward_a, ["Resident", "Household", "Steward"],
        lord_a, "", perceived_npc,
    )
    check(
        "R5c dossier serves strings for Companion, Squire, Page, Handmaid, and Councillor match spec",
        comp_str == "Companion to Lady Constance"
        and squire_str == "Squire to Sir Ranulf"
        and page_str.startswith("Page to ")
        and hm_str == "Handmaid to Lady Constance"
        and council_str.startswith("Serves "),
        f"comp={comp_str!r} squire={squire_str!r} page={page_str!r} hm={hm_str!r} council={council_str!r}",
    )

    # Full _character_dossier_impl check on the steward's wife (debug=True so show_person=True)
    # The dossier reads through player_api's thread-local connection (the
    # route sets it to a reader); point it at this probe's copy.
    import player_api as _pa
    _saved_pa_conn = getattr(_pa, "_conn", None)
    _pa._conn = conn
    _pa._tls.conn = conn
    try:
        dossier_w = _character_dossier_impl(steward_wife_b, debug=True)
    finally:
        _pa._tls.conn = None
        _pa._conn = _saved_pa_conn
    check(
        "R5d _character_dossier_impl returns serves, gentle_born=True, standing='Gentle-born', is_noble=False",
        dossier_w.get("serves") == "Lady-in-waiting to Lady Constance"
        and dossier_w.get("gentle_born") is True
        and dossier_w.get("standing") == "Gentle-born"
        and dossier_w.get("is_noble") is False,
        f"serves={dossier_w.get('serves')!r} gentle_born={dossier_w.get('gentle_born')} standing={dossier_w.get('standing')!r}",
    )

    # K6: squireship by faith rule for women (17-21) & doctor_all freeing a page bound to a Household Knight
    from db import religion_catalog as rc_mod
    dtr_19 = mint_at_fort(fort_b, "Sybil of Fort B", years_ago(19), "Female", is_noble=True, roles=["Resident"])
    orig_rc_share = rc_mod.female_officer_share
    try:
        rc_mod.female_officer_share = lambda _fid: 0.0
        roles_f0, _why0 = hr.eligible_service_roles(conn, fort_b, dtr_19)
        rc_mod.female_officer_share = lambda _fid: 1.0
        roles_f1, _why1 = hr.eligible_service_roles(conn, fort_b, dtr_19)
    finally:
        rc_mod.female_officer_share = orig_rc_share
    check(
        "K6: eligible_service_roles excludes 'Squire' for a 19yo woman at share 0.0 and includes 'Squire' at share 1.0",
        "Squire" not in roles_f0 and "Squire" in roles_f1,
        f"share0=({roles_f0}, {_why0!r}) share1=({roles_f1}, {_why1!r})",
    )

    page_for_knight = mint_at_fort(
        fort_b, "Young Leofric", years_ago(13), "Male", is_noble=False,
        roles=["Resident", "Household", "Page"],
    )
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
        {"id": page_for_knight, "s": knight_probe},
    )
    hr.doctor_all(conn)
    pfk_row = one("MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.serves_cid, '')", {"id": page_for_knight})
    pfk_loc = one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"id": page_for_knight})
    check(
        "K6: doctor_all clears serves_cid on a Page bound to a Household Knight while keeping Page role and LOCATED_IN",
        pfk_row is not None
        and "Page" in (pfk_row[0] or [])
        and pfk_row[1] == ""
        and pfk_loc is not None,
        f"row={pfk_row} loc={pfk_loc}",
    )

    # K6 / K9 review fixes:
    # 1. ensure_fort_household_roles assigns Squire to an officer's daughter aged 17-21 who passes _woman_may_be_squire
    off_dtr_19 = mint_at_fort(
        fort_b, "Gillian Steward", years_ago(19), "Female", is_noble=False,
        roles=["Resident", "Household"],
    )
    link_parent_child(steward_b, off_dtr_19)
    link_parent_child(steward_wife_b, off_dtr_19)

    orig_rc_share = rc_mod.female_officer_share
    try:
        rc_mod.female_officer_share = lambda _fid: 1.0
        hr.ensure_fort_household_roles(conn, fort_b)
        dtr_row1 = one(
            "MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid",
            {"id": off_dtr_19},
        )
        rc_mod.female_officer_share = lambda _fid: 0.0
        hr.ensure_fort_household_roles(conn, fort_b)
        dtr_row0 = one(
            "MATCH (c:Character {id: $id}) RETURN c.roles, c.serves_cid",
            {"id": off_dtr_19},
        )
    finally:
        rc_mod.female_officer_share = orig_rc_share

    # the soul she serves must be a household knight (no _fort_knights helper
    # exists - read the served soul's own roles)
    _served = (dtr_row1[1] if dtr_row1 else "") or ""
    _srow = conn.execute("MATCH (k:Character {id: $k}) RETURN k.roles", {"k": _served})
    fort_b_knight_ids = ({_served} if _srow.has_next() and "Household Knight" in (_srow.get_next()[0] or []) else set())
    check(
        "K6: ensure_fort_household_roles assigns Squire to 19yo officer daughter at share 1.0 and replaces with Lady-in-waiting at share 0.0",
        dtr_row1 is not None
        and "Squire" in (dtr_row1[0] or [])
        and bool(dtr_row1[1])
        and dtr_row1[1] in fort_b_knight_ids
        and dtr_row0 is not None
        and "Squire" not in (dtr_row0[0] or [])
        and "Lady-in-waiting" in (dtr_row0[0] or [])
        and dtr_row0[1] == new_bride_b,
        f"share1={dtr_row1} share0={dtr_row0} knights={fort_b_knight_ids}",
    )

    # 2. hire_replacement mints "squire" at faith's female share
    try:
        rc_mod.female_officer_share = lambda _fid: 1.0
        sq_f_cid = hg.hire_replacement(conn, fort_b, "squire", "seed_sq_female_k6")
        sq_f_row = one(
            "MATCH (c:Character {id: $id}) RETURN c.gender, c.roles",
            {"id": sq_f_cid},
        )
        rc_mod.female_officer_share = lambda _fid: 0.0
        sq_m_cid = hg.hire_replacement(conn, fort_b, "squire", "seed_sq_male_k6")
        sq_m_row = one(
            "MATCH (c:Character {id: $id}) RETURN c.gender, c.roles",
            {"id": sq_m_cid},
        )
    finally:
        rc_mod.female_officer_share = orig_rc_share

    check(
        "K6: hire_replacement mints female squire at faith share 1.0 and male squire at share 0.0",
        sq_f_row is not None
        and sq_f_row[0] == "Female"
        and "Squire" in (sq_f_row[1] or [])
        and sq_m_row is not None
        and sq_m_row[0] == "Male"
        and "Squire" in (sq_m_row[1] or []),
        f"female_sq={sq_f_row} male_sq={sq_m_row}",
    )

    # 3. K9 travel_events knight_patrol narration (no 'his')
    from db import travel_events as te_mod
    patrol_cross = te_mod._crossing(ev={"data": {"kind": "knight_patrol", "name": "Dame Sybil"}}, choice="press_on")
    check(
        "K9: knight_patrol crossing narration uses gender-neutral phrasing without 'his'",
        "dips the pennon in salute and leads the lance on" in patrol_cross.get("narration", "")
        and " his " not in patrol_cross.get("narration", ""),
        f"narration={patrol_cross.get('narration')!r}",
    )

    # 4. K9 council_division raise_retinue uses 'household knight(s)', not 'sworn knight(s)'
    from db import council_division as cd_mod
    from db import lieges
    p_top = lieges.top_title(conn, pid) if pid else None
    if p_top:
        facts_retinue = cd_mod.table_facts(conn, {"kind": "raise_retinue"})
        check(
            "K9: council_division raise_retinue facts text uses 'household knight(s)'",
            "household knight" in facts_retinue and "sworn knight" not in facts_retinue,
            f"facts_retinue={facts_retinue!r}",
        )

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("household_roles_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
