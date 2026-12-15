"""
offer_eligibility_probe.py — offline probe for `db.offer_eligibility` (Knights epic, S1).

Verifies on an isolated copy of the world:
  1. Universal refusal cases across all 9 offer kinds:
     - the player himself as target
     - a dead target
     - a captive target (PRISONER_OF)
     - a young child target (under age 7)
  2. One `ok=True` and one `ok=False` (refused) case for each of the 9 kinds:
     - knighting
     - concubine
     - household_service
     - fostering (`take` and `send`)
     - proposal
     - fealty
     - peace_terms
     - faith_petition
     - ransom
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import kuzu_stmt_cache
kuzu_stmt_cache.install()
import kuzu

from db import (
    diplomacy as dp,
    dungeon,
    household_roles,
    lieges,
    name_knowledge,
    offer_eligibility as oe,
    placeholder_generator as pg,
    religion,
    religion_catalog,
    religion_mechanics as rm,
    schema,
    war_engine as we,
    world_paths,
)

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f" ({detail})" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))


def _dob_for_age(today_date, age_years):
    return datetime.date(max(1000, today_date.year - age_years), 1, 1)


def _mint_char(conn, cid, name, age, gender, today_date, is_noble=False,
               roles=None, loc_id=None, faith_id="rel_catholic", dynasty="",
               known_by_player=True):
    dob = _dob_for_age(today_date, age)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        gender,
        is_noble=is_noble,
        roles=list(roles or ["Resident"]),
        sexuality="Heterosexual",
        religion_id=faith_id,
        dynasty=dynasty or "",
    )
    if loc_id:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": cid, "l": loc_id},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $l",
            {"c": cid, "l": loc_id},
        )
    if faith_id:
        religion.follow(conn, cid, faith_id)
    if known_by_player:
        pid = lieges.player_id(conn)
        if pid and cid != pid:
            name_knowledge.ensure_knows_name(conn, pid, cid, "probe", 0)
    return cid


def main():
    src = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or world_paths.db_file()
    if not src or not os.path.exists(src):
        print(f"SKIP: no world at {src}")
        return

    base_tmp = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    tmp = tempfile.mkdtemp(prefix="offer_elig_probe_", dir=base_tmp)
    db_path = os.path.join(tmp, "world.kuzu")
    shutil.copy2(src, db_path)
    if os.path.exists(src + ".wal"):
        shutil.copy2(src + ".wal", db_path + ".wal")

    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn)
        name_knowledge.ensure_schema(conn)
        we.ensure_schema(conn)
        rm.ensure_schema(conn)
        religion.ensure_religions(conn)
        dp.configure(conn)
        dungeon.ensure_schema(conn)

        today_date, today_ord = oe._norm_today(conn)
        pid = lieges.player_id(conn)
        p_top = lieges.top_title(conn, pid)  # a title id (str) or None
        p_fort = household_roles.fort_of(conn, pid)
        p_info = oe._char_info(conn, pid)
        p_gender = p_info["gender"] if p_info else "Male"
        opp_gender = "Female" if p_gender == "Male" else "Male"
        p_faith, _ = religion.religion_of(conn, pid)
        p_faith = p_faith or "rel_catholic"

        check("player and fort exist", bool(pid and p_top and p_fort), f"{pid} / {p_top} / {p_fort}")

        # Find an outside landed ruler for cross-house tests
        other_rulers = we._rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE coalesce(c.is_dead, false) = false AND c.id <> $p "
            "RETURN DISTINCT c.id, t.id, t.tier ORDER BY c.id",
            {"p": pid},
        )
        other_ruler_cid = other_rulers[0][0] if other_rulers else None
        other_ruler_tid = other_rulers[0][1] if other_rulers else None
        other_fort = household_roles.fort_of(conn, other_ruler_cid) if other_ruler_cid else None
        check("outside ruler exists", bool(other_ruler_cid and other_ruler_tid), f"{other_ruler_cid}")

        # ------------------------------------------------------------------
        # 0. Universal refusal gates: self, dead, captive, young child
        # ------------------------------------------------------------------
        print("\n--- Universal Refusal Gates ---")
        self_res = oe.eligible(conn, pid, pid, today_date)
        check(
            "player himself refused for all 9 kinds",
            len(self_res) == len(oe.OFFER_KINDS) and all(not r["ok"] and r["reason"] for r in self_res),
            f"kinds={[r['kind'] for r in self_res if r['ok']]}",
        )

        dead_cid = _mint_char(
            conn, "ch_oe_dead01", "Aldhelm Ash", 28, "Male", today_date,
            loc_id=p_fort, faith_id=p_faith,
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dead_cid})
        dead_res = oe.eligible(conn, pid, dead_cid, today_date)
        check(
            "dead target refused for all 9 kinds",
            len(dead_res) == len(oe.OFFER_KINDS) and all(not r["ok"] and r["reason"] for r in dead_res),
            f"reasons={set(r['reason'] for r in dead_res)}",
        )

        captive_cid = _mint_char(
            conn, "ch_oe_captive01", "Godric Marsh", 25, opp_gender, today_date,
            is_noble=True, loc_id=p_fort, faith_id=p_faith, dynasty="of Marsh",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 100}]->(t)",
            {"c": captive_cid, "t": p_top, "d": int(today_ord)},
        )
        captive_res = oe.eligible(conn, pid, captive_cid, today_date)
        check(
            "captive target refused for all 9 kinds",
            len(captive_res) == len(oe.OFFER_KINDS) and all(not r["ok"] and r["reason"] for r in captive_res),
            f"reasons={set(r['reason'] for r in captive_res)}",
        )
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
            {"c": captive_cid},
        )

        young_child_cid = _mint_char(
            conn, "ch_oe_child01", "Edith Green", 4, opp_gender, today_date,
            is_noble=True, loc_id=other_fort or p_fort, faith_id=p_faith, dynasty="of Green",
        )
        child_res = oe.eligible(conn, pid, young_child_cid, today_date)
        check(
            "young child (age 4) refused for all 9 kinds",
            len(child_res) == len(oe.OFFER_KINDS) and all(not r["ok"] and r["reason"] for r in child_res),
            f"ok_kinds={[r['kind'] for r in child_res if r['ok']]}",
        )

        # ------------------------------------------------------------------
        # 1. knighting (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 1. knighting ---")
        # Temporarily clear 'Household Knight' on existing knights at p_fort so cap has room
        res_ids = sorted(household_roles._fort_resident_ids(conn, p_fort))
        saved_knights = []
        for rcid in res_ids:
            rinfo = oe._char_info(conn, rcid)
            if rinfo and not rinfo["dead"] and "Household Knight" in rinfo["roles"]:
                saved_knights.append((rcid, list(rinfo["roles"])))
                conn.execute(
                    "MATCH (c:Character {id: $c}) SET c.roles = $r",
                    {"c": rcid, "r": ["Resident", "Household"]},
                )

        squire_cand = _mint_char(
            conn, "ch_oe_squire01", "Oswin Ford", 19, "Male", today_date,
            is_noble=False, roles=["Resident", "Household", "Squire"],
            loc_id=p_fort, faith_id=p_faith,
        )
        k_ok = oe.one(conn, pid, squire_cand, "knighting", today_date)
        check(
            # Knights II K1: the player's knights have NO cap - detail.cap is None
            "knighting ok for free adult male squire in player's keep (no cap: detail.cap is None)",
            k_ok["ok"] is True and k_ok["reason"] == "" and k_ok["detail"]["cap"] is None,
            f"{k_ok}",
        )

        already_knight_cid = _mint_char(
            conn, "ch_oe_knight01", "Sir Guy of Ford", 26, "Male", today_date,
            is_noble=False, roles=["Resident", "Household", "Household Knight"],
            loc_id=p_fort, faith_id=p_faith,
        )
        k_ref = oe.one(conn, pid, already_knight_cid, "knighting", today_date)
        check(
            "knighting refused when target is already a Household Knight",
            k_ref["ok"] is False and bool(k_ref["reason"]),
            f"{k_ref}",
        )
        # Clean up temporary knight Roles so count stays accurate
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.roles = ['Resident']",
            {"c": already_knight_cid},
        )
        for rcid, rroles in saved_knights:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.roles = $r",
                {"c": rcid, "r": rroles},
            )

        # ------------------------------------------------------------------
        # 2. concubine (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 2. concubine ---")
        conc_cand = _mint_char(
            conn, "ch_oe_conc01", "Astrid Brook", 22, opp_gender, today_date,
            is_noble=False, roles=["Resident"], loc_id=other_fort or p_fort,
            faith_id=p_faith,
        )
        if other_ruler_cid:
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                "CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"p": other_ruler_cid, "c": conc_cand},
            )
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                "CREATE (c)-[:IS_CHILD_OF]->(p)",
                {"p": other_ruler_cid, "c": conc_cand},
            )

        # Under rel_catholic, concubines_max == 0 -> refused
        religion.follow(conn, pid, "rel_catholic")
        c_ref = oe.one(conn, pid, conc_cand, "concubine", today_date)
        check(
            "concubine refused when player's faith forbids concubines",
            c_ref["ok"] is False and "concubine" in c_ref["reason"],
            f"{c_ref}",
        )

        # Under rel_norse, concubines_max > 0 -> ok
        religion.follow(conn, pid, "rel_norse")
        c_ok = oe.one(conn, pid, conc_cand, "concubine", today_date)
        check(
            "concubine ok when player's faith permits concubines and target is unmarried adult",
            c_ok["ok"] is True and c_ok["reason"] == "" and c_ok["detail"]["guardian"] == other_ruler_cid,
            f"{c_ok}",
        )
        religion.follow(conn, pid, p_faith)

        # ------------------------------------------------------------------
        # 3. household_service (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 3. household_service ---")
        svc_cand = _mint_char(
            conn, "ch_oe_svc01", "Miles Weaver", 19, "Male", today_date,
            is_noble=False, roles=["Resident"], loc_id=p_fort, faith_id=p_faith,
        )
        hs_ok = oe.one(conn, pid, svc_cand, "household_service", today_date)
        check(
            "household_service ok for 19-year-old unattached male (Squire)",
            hs_ok["ok"] is True and hs_ok["reason"] == "" and "Squire" in hs_ok["detail"]["roles"],
            f"{hs_ok}",
        )

        hs_ref = oe.one(conn, pid, other_ruler_cid, "household_service", today_date)
        check(
            "household_service refused for landed ruler",
            hs_ref["ok"] is False and bool(hs_ref["reason"]) and hs_ref["detail"]["roles"] == [],
            f"{hs_ref}",
        )

        # ------------------------------------------------------------------
        # 4. fostering (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 4. fostering ---")
        ward_cand = _mint_char(
            conn, "ch_oe_ward01", "Fulk of Fen", 8, "Male", today_date,
            is_noble=True, roles=["Resident"], loc_id=other_fort or p_fort,
            faith_id=p_faith, dynasty="of Fen",
        )
        if other_ruler_cid:
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                "CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"p": other_ruler_cid, "c": ward_cand},
            )
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                "CREATE (c)-[:IS_CHILD_OF]->(p)",
                {"p": other_ruler_cid, "c": ward_cand},
            )
        f_take_ok = oe.one(conn, pid, ward_cand, "fostering", today_date)
        check(
            "fostering ok (direction='take') for 8-year-old child of another house",
            f_take_ok["ok"] is True
            and f_take_ok["detail"]["direction"] == "take"
            and f_take_ok["detail"]["child_ids"] == [ward_cand],
            f"{f_take_ok}",
        )

        teen_cand = _mint_char(
            conn, "ch_oe_teen01", "Simon of Fen", 14, "Male", today_date,
            is_noble=True, roles=["Resident"], loc_id=other_fort or p_fort,
            faith_id=p_faith, dynasty="of Fen",
        )
        f_ref = oe.one(conn, pid, teen_cand, "fostering", today_date)
        check(
            "fostering refused for 14-year-old outside annals 7..10 fosterage window",
            f_ref["ok"] is False and bool(f_ref["reason"]),
            f"{f_ref}",
        )

        # Also verify direction='send' when player has an 8-year-old child
        my_child = _mint_char(
            conn, "ch_oe_mykid01", "Leofric Jr", 8, "Male", today_date,
            is_noble=True, roles=["Resident"], loc_id=p_fort, faith_id=p_faith,
        )
        conn.execute(
            "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
            "CREATE (p)-[:IS_PARENT_OF]->(c)",
            {"p": pid, "c": my_child},
        )
        conn.execute(
            "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
            "CREATE (c)-[:IS_CHILD_OF]->(p)",
            {"p": pid, "c": my_child},
        )
        f_send_ok = oe.one(conn, pid, other_ruler_cid, "fostering", today_date)
        check(
            "fostering ok (direction='send') when offering to another house head with player child aged 8",
            f_send_ok["ok"] is True
            and f_send_ok["detail"]["direction"] == "send"
            and my_child in f_send_ok["detail"]["child_ids"],
            f"{f_send_ok}",
        )

        # ------------------------------------------------------------------
        # 5. proposal (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 5. proposal ---")
        # Save and temporarily remove player's existing MARRIED_TO / BETROTHED_TO edges if any
        saved_spouses = rm.spouses_of(conn, pid)
        for sp in saved_spouses:
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                {"a": pid, "b": sp},
            )
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                {"a": sp, "b": pid},
            )
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_wed_day = 0", {"c": pid})

        prop_ok = oe.one(conn, pid, conc_cand, "proposal", today_date)
        check(
            "proposal ok when both player and opposite-sex target are unmarried adults",
            prop_ok["ok"] is True
            and prop_ok["reason"] == ""
            and prop_ok["detail"]["guardian"] == other_ruler_cid,
            f"{prop_ok}",
        )

        # Refused when player is already married
        for sp in saved_spouses:
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
                {"a": pid, "b": sp},
            )
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
                {"a": sp, "b": pid},
            )
        if not saved_spouses:
            # Temporarily wed conc_cand to someone else to test married refusal
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
                {"a": conc_cand, "b": squire_cand},
            )
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
                {"a": squire_cand, "b": conc_cand},
            )
        prop_ref = oe.one(conn, pid, conc_cand, "proposal", today_date)
        check(
            "proposal refused when a party is already married",
            prop_ref["ok"] is False and "married" in prop_ref["reason"],
            f"{prop_ref}",
        )
        if not saved_spouses:
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                {"a": conc_cand, "b": squire_cand},
            )
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                {"a": squire_cand, "b": conc_cand},
            )

        # ------------------------------------------------------------------
        # 6. fealty (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 6. fealty ---")
        fealty_ref_unlanded = oe.one(conn, pid, squire_cand, "fealty", today_date)
        check(
            "fealty refused when target holds no lands",
            fealty_ref_unlanded["ok"] is False and "lands" in fealty_ref_unlanded["reason"],
            f"{fealty_ref_unlanded}",
        )

        # Find a Count ruler not in the player's liege chain, and temporarily grant player a King/Duke title
        king_rows = we._rows(
            conn,
            "MATCH (t:TitleNode) WHERE t.tier IN ['King', 'Duke'] RETURN t.id, t.tier ORDER BY t.id",
        )
        count_rows = we._rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE t.tier = 'Count' AND coalesce(c.is_dead, false) = false AND c.id <> $p "
            "RETURN c.id, t.id ORDER BY c.id",
            {"p": pid},
        )
        high_tid = king_rows[0][0] if king_rows else None
        count_cid, count_tid = None, None
        for ccid, ctid in count_rows:
            if len(dungeon._titles_of(conn, ccid)) == 1 and dungeon._top_tier(conn, ccid) == 1:
                count_cid, count_tid = ccid, ctid
                break
        if high_tid and count_cid:
            # Detach count_tid's existing DE_FACTO_VASSAL_OF temporarily so it is not already vassal
            old_lieges = we._rows(
                conn,
                "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                "RETURN l.id ORDER BY l.id",
                {"t": count_tid},
            )
            conn.execute(
                "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
                {"t": count_tid},
            )
            conn.execute(
                "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:HOLDS_TITLE]->(t)",
                {"p": pid, "t": high_tid},
            )
            fealty_ok = oe.one(conn, pid, count_cid, "fealty", today_date)
            check(
                "fealty ok when target is a lower-tier non-vassal landed ruler",
                fealty_ok["ok"] is True and fealty_ok["reason"] == "",
                f"{fealty_ok}",
            )
            conn.execute(
                "MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                {"p": pid, "t": high_tid},
            )
            for (olid,) in old_lieges:
                conn.execute(
                    "MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                    "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                    {"t": count_tid, "l": olid},
                )

        # ------------------------------------------------------------------
        # 7. peace_terms (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 7. peace_terms ---")
        pt_ref = oe.one(conn, pid, other_ruler_cid, "peace_terms", today_date)
        check(
            "peace_terms refused when not at war with target's house",
            pt_ref["ok"] is False and pt_ref["detail"]["war_id"] is None,
            f"{pt_ref}",
        )

        wid = "war_oe_probe_1"
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', attacker_title: $a, "
            "defender_title: $d, goal_title: $g, claimant_cid: '', "
            "started_day: $s, ended_day: 0, status: 'raging', outcome: '', "
            "score: 10, tier: 'A', holy: false, detail: $det, "
            "private: false})",
            {
                "id": wid,
                "a": p_top,
                "d": other_ruler_tid,
                "g": other_ruler_tid,
                "s": int(today_ord) - 30,
                "det": json.dumps({"attacker_seat": p_top, "defender_seat": other_ruler_tid}),
            },
        )
        pt_ok = oe.one(conn, pid, other_ruler_cid, "peace_terms", today_date)
        check(
            "peace_terms ok when player is in a raging war with target ruler's house",
            pt_ok["ok"] is True and pt_ok["reason"] == "" and pt_ok["detail"]["war_id"] == wid,
            f"{pt_ok}",
        )
        conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": wid})

        # ------------------------------------------------------------------
        # 8. faith_petition (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 8. faith_petition ---")
        fp_ref = oe.one(conn, pid, squire_cand, "faith_petition", today_date)
        check(
            "faith_petition refused when target is not a cleric of player's faith",
            fp_ref["ok"] is False and fp_ref["detail"]["kinds"] == [],
            f"{fp_ref}",
        )

        clergy_role = religion_catalog.clergy_title(p_faith, "court") or "Castle Chaplain"
        chaplain_cid = _mint_char(
            conn, "ch_oe_chaplain01", "Father Cuthbert", 42, "Male", today_date,
            is_noble=False, roles=["Resident", "Household", clergy_role, "Priest"],
            loc_id=p_fort, faith_id=p_faith,
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 60, c.gold = 500", {"c": pid})
        fp_ok = oe.one(conn, pid, chaplain_cid, "faith_petition", today_date)
        check(
            "faith_petition ok for priest/chaplain of player's faith with eligible petitions",
            fp_ok["ok"] is True and "bless" in fp_ok["detail"]["kinds"],
            f"{fp_ok}",
        )

        # ------------------------------------------------------------------
        # 9. ransom (one ok, one refused)
        # ------------------------------------------------------------------
        print("\n--- 9. ransom ---")
        r_ref = oe.one(conn, pid, other_ruler_cid, "ransom", today_date)
        check(
            "ransom refused when player holds none of target's kin or vassals",
            r_ref["ok"] is False and r_ref["detail"]["prisoner_ids"] == [],
            f"{r_ref}",
        )

        # Make conc_cand (whose parent is other_ruler_cid) a prisoner of player's title
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 120}]->(t)",
            {"c": conc_cand, "t": p_top, "d": int(today_ord)},
        )
        r_ok = oe.one(conn, pid, other_ruler_cid, "ransom", today_date)
        check(
            "ransom ok when player holds target's kin captive",
            r_ok["ok"] is True and conc_cand in r_ok["detail"]["prisoner_ids"],
            f"{r_ok}",
        )
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
            {"c": conc_cand},
        )

        # ------------------------------------------------------------------
        # 10. Final-review regression checks (B-3, Q1, Q5, Q6/L-1, Q7, N5)
        # ------------------------------------------------------------------
        print("\n--- 10. B-3, Q1, Q5, Q6/L-1, Q7 regressions ---")
        nameless_guard = _mint_char(
            conn, "ch_oe_nameless01", "A guard", 25, "Male", today_date,
            is_noble=False, roles=["Guard"], loc_id=p_fort, faith_id=p_faith,
        )
        nameless_all = oe.eligible(conn, pid, nameless_guard, today_date)
        check(
            "B-3: nameless placeholder ('A guard') refused for all 9 offer kinds",
            all((not item["ok"]) and "name" in item["reason"] for item in nameless_all),
            f"{nameless_all}",
        )

        unlearned_cand = _mint_char(
            conn, "ch_oe_unlearned01", "Walter Miller", 25, "Male", today_date,
            is_noble=False, roles=["Resident"], loc_id=p_fort, faith_id=p_faith,
            known_by_player=False,
        )
        unlearned_all = oe.eligible(conn, pid, unlearned_cand, today_date)
        check(
            "placeholder whose name the player has NOT learned gets no offers",
            len(unlearned_all) == len(oe.OFFER_KINDS) and all((not item["ok"]) and "name" in item["reason"] for item in unlearned_all),
            f"{unlearned_all}",
        )

        # Q6 / L-1: Count with clergy substring in title role or a non-petitions Monk is refused
        monk_cid = _mint_char(
            conn, "ch_oe_monk01", "Brother Aldhelm", 35, "Male", today_date,
            is_noble=False, roles=["Resident", "Monk"], loc_id=p_fort, faith_id=p_faith,
        )
        fp_monk = oe.one(conn, pid, monk_cid, "faith_petition", today_date)
        count_monkton = _mint_char(
            conn, "ch_oe_cmonk01", "Count Payne of Monkton", 40, "Male", today_date,
            is_noble=True, roles=["Ruler", "Count", "Count of Monkton"], loc_id=p_fort, faith_id=p_faith,
        )
        fp_count = oe.one(conn, pid, count_monkton, "faith_petition", today_date)
        check(
            "Q6/L-1: faith_petition refused for Monk and for Count with clergy-word title",
            fp_monk["ok"] is False and fp_count["ok"] is False,
            f"monk={fp_monk}, count={fp_count}",
        )

        # Q1: captive lower-tier ruler held by player is eligible for fealty
        if high_tid and count_cid and count_tid:
            old_lieges_q1 = we._rows(
                conn,
                "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                "RETURN l.id ORDER BY l.id",
                {"t": count_tid},
            )
            conn.execute(
                "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
                {"t": count_tid},
            )
            conn.execute(
                "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:HOLDS_TITLE]->(t)",
                {"p": pid, "t": high_tid},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 100}]->(t)",
                {"c": count_cid, "t": high_tid, "d": int(today_ord) - 5},
            )
            fealty_cap_one = oe.one(conn, pid, count_cid, "fealty", today_date)
            fealty_cap_all = {x["kind"]: x for x in oe.eligible(conn, pid, count_cid, today_date)}
            check(
                "Q1: captive ruler held by player is eligible for fealty while other kinds refuse captivity",
                fealty_cap_one["ok"] is True
                and fealty_cap_one["detail"].get("captive") is True
                and fealty_cap_all["fealty"]["ok"] is True
                and fealty_cap_all["proposal"]["ok"] is False,
                f"one={fealty_cap_one}",
            )
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
                {"c": count_cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                {"p": pid, "t": high_tid},
            )
            for (olid,) in old_lieges_q1:
                conn.execute(
                    "MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                    "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                    {"t": count_tid, "l": olid},
                )

    finally:
        conn.close()
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
