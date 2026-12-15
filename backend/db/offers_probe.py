"""
offers_probe.py — Offline probe for Knights epic P5a:
  1. Kind map (`offers.OFFER_TO_CONTRACT_KIND`, `CONTRACT_TO_OFFER_KIND`) and
     alias map (`offer_eligibility.KIND_ALIASES` / `one()`).
  2. `household_roles.take_into_service(conn, lord_id, cid, role, day)`:
     assigns role, clears old `serves_cid`, moves `home_id` / `LOCATED_IN` /
     `SLEEPS_AT` (`knights.assign_bed_for`).
  3. Guard 6 (`household_service` eligibility): refuses landed rulers,
     councillors, heralds, posted envoys, captives, married spouses keeping
     another court, and souls already in the player's household.
  4. Guard 1 (`knighting`): refuses `channel='letter'`, schedules ceremony on
     `parley`/`military`, and refuses a second knighting while a ceremony is
     scheduled.
  5. Guard 7 (duplicate-offer guard): refuses a second offer of the same
     `kind + target` while an open contract or riding instrument exists.
  6. `offers_api` (`GET /api/offers` and `POST /api/offer`).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe offers_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
ROOT = os.path.dirname(BACKEND)
for p in (BACKEND, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import kuzu  # noqa: E402
import offers_api  # noqa: E402
from db import (  # noqa: E402
    diplomacy as dp,
    dungeon,
    herald,
    household_generator as hg,
    household_roles,
    knights,
    lieges,
    name_knowledge,
    offer_eligibility as oe,
    offers,
    placeholder_generator as pg,
    religion,
    war_engine as we,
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


def _find_world_src():
    env_db = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env_db and os.path.exists(env_db):
        return env_db
    env_w = os.environ.get("SOVEREIGN_PROBE_WORLD")
    if env_w and os.path.exists(env_w):
        return env_w
    from db import world_paths
    cand = world_paths.db_file()
    if cand and os.path.exists(cand):
        return cand
    worlds_dir = os.path.join(BACKEND, "worlds")
    if not os.path.isdir(worlds_dir):
        main_root = os.path.abspath(os.path.join(ROOT, "..", "..", ".."))
        worlds_dir = os.path.join(main_root, "backend", "worlds")
    if os.path.isdir(worlds_dir):
        for sub in sorted(os.listdir(worlds_dir)):
            cand = os.path.join(worlds_dir, sub, "world.kuzu")
            if os.path.exists(cand):
                return cand
    raise RuntimeError("No world.kuzu found for offers_probe")


def _copy_world():
    src = _find_world_src()
    base_tmp = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    os.makedirs(base_tmp, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="offers_probe_", dir=base_tmp)
    dst = os.path.join(tmp, "world.kuzu")
    if os.path.isdir(src):
        cand = os.path.join(src, "world.kuzu")
        if os.path.exists(cand):
            shutil.copy2(cand, dst)
            if os.path.exists(cand + ".wal"):
                shutil.copy2(cand + ".wal", dst + ".wal")
        else:
            shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
        wal = src + ".wal"
        if os.path.exists(wal):
            shutil.copy2(wal, dst + ".wal")
    return tmp, dst


def _mint_char(
    conn,
    cid,
    name,
    age_years,
    gender,
    today_date,
    *,
    is_noble=False,
    roles=None,
    loc_id=None,
    faith_id="rel_catholic",
    dynasty="",
    serves_cid="",
    council_of="",
    known_by_player=True,
):
    try:
        dob = today_date.replace(year=today_date.year - age_years)
    except ValueError:
        dob = today_date.replace(year=today_date.year - age_years, day=28)
    roles_list = list(roles if roles is not None else ["Resident"])
    knights._ensure_home_col(conn)
    hg._ensure_serves_column(conn)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        gender,
        is_noble=bool(is_noble),
        roles=roles_list,
        dynasty=dynasty or ("of Test" if is_noble else ""),
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $home, c.serves_cid = $serves, c.council_of = $council",
        {"c": cid, "home": loc_id or "", "serves": serves_cid or "", "council": council_of or ""},
    )
    if loc_id:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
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
    tmp, db_path = _copy_world()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        name_knowledge.ensure_schema(conn)
        religion.ensure_religions(conn)
        dp.configure(conn)
        dungeon.ensure_schema(conn)
        offers_api.configure(conn)

        today_date, today_ord = oe._norm_today(conn)
        pid = lieges.player_id(conn)
        p_top = lieges.top_title(conn, pid)
        if isinstance(p_top, (tuple, list)):
            p_top = p_top[0]
        p_fort = household_roles.fort_of(conn, pid)
        p_keep = knights.keep_of_fort(conn, p_fort) if p_fort else None
        p_info = oe._char_info(conn, pid)
        p_gender = p_info["gender"] if p_info else "Male"
        opp_gender = "Female" if p_gender == "Male" else "Male"
        p_faith, _ = religion.religion_of(conn, pid)
        p_faith = p_faith or "rel_catholic"

        check("player and fort resolved", bool(pid and p_top and p_fort), f"{pid} / {p_top} / {p_fort}")

        other_rulers = we._rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE coalesce(c.is_dead, false) = false AND c.id <> $p "
            "RETURN DISTINCT c.id, t.id ORDER BY c.id",
            {"p": pid},
        )
        other_ruler_cid = other_rulers[0][0] if other_rulers else None
        other_fort = household_roles.fort_of(conn, other_ruler_cid) if other_ruler_cid else p_fort

        # ------------------------------------------------------------------
        # 1. Kind map and alias map
        # ------------------------------------------------------------------
        print("\n--- 1. Kind map & alias map ---")
        check(
            "offers.OFFER_TO_CONTRACT_KIND maps 5 arrangement kinds (+ conversion, CONVERSION V3)",
            offers.OFFER_TO_CONTRACT_KIND == {
                "concubine": "concubinage",
                "fostering": "fosterage",
                "household_service": "service",
                "proposal": "proposal",
                "conversion": "conversion",
            },
        )
        check(
            "offer_eligibility.canonical_kind resolves aliases",
            oe.canonical_kind("concubinage") == "concubine"
            and oe.canonical_kind("fosterage") == "fostering"
            and oe.canonical_kind("service") == "household_service"
            and oe.canonical_kind("betrothal") == "proposal",
        )

        # ------------------------------------------------------------------
        # 2. household_roles.take_into_service
        # ------------------------------------------------------------------
        print("\n--- 2. household_roles.take_into_service ---")
        svc_cand = _mint_char(
            conn,
            "ch_ofp_svc01",
            "Giles Fletcher",
            19,
            "Male",
            today_date,
            is_noble=False,
            roles=["Resident", "Courtier"],
            loc_id=other_fort,
            faith_id=p_faith,
            serves_cid=other_ruler_cid or "old_lord",
        )
        tis = household_roles.take_into_service(conn, pid, svc_cand, "Squire", today_ord)
        svc_after = oe._char_info(conn, svc_cand)
        loc_row = oe._one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": svc_cand},
        )
        bed_row = oe._one(
            conn,
            "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1",
            {"c": svc_cand},
        )
        expected_home = p_keep or p_fort
        check(
            "take_into_service assigns role, clears old serves_cid, moves home_id/LOCATED_IN/SLEEPS_AT",
            tis.get("ok") is True
            and "Squire" in (svc_after or {}).get("roles", [])
            and "Household" in (svc_after or {}).get("roles", [])
            and "Courtier" not in (svc_after or {}).get("roles", [])
            and (svc_after or {}).get("serves_cid") != (other_ruler_cid or "old_lord")
            and bool((svc_after or {}).get("serves_cid"))
            and (svc_after or {}).get("home_id") == expected_home
            and (loc_row[0] if loc_row else None) == expected_home
            and bool(bed_row and bed_row[0]),
            f"tis={tis}, after={svc_after}, loc={loc_row}, bed={bed_row}",
        )

        # ------------------------------------------------------------------
        # 3. Guard 6 — household_service refusal guards
        # ------------------------------------------------------------------
        print("\n--- 3. Guard 6: household_service refusal guards ---")
        # (a) already in player's household (svc_cand was just taken into service)
        g6_in_hh = oe.one(conn, pid, svc_cand, "household_service", today_date)
        check("Guard 6a: refuses soul already in player's household", g6_in_hh["ok"] is False, f"{g6_in_hh}")

        # (b) landed ruler
        g6_landed = oe.one(conn, pid, other_ruler_cid, "service", today_date)
        check(
            "Guard 6b: refuses landed ruler (via 'service' alias)",
            g6_landed["ok"] is False and g6_landed["kind"] == "household_service",
            f"{g6_landed}",
        )

        # (c) councillor
        councillor_cid = _mint_char(
            conn,
            "ch_ofp_counc01",
            "Hugh of the Exchequer",
            20,
            "Male",
            today_date,
            loc_id=p_fort,
            faith_id=p_faith,
            council_of=other_ruler_cid or pid,
        )
        g6_council = oe.one(conn, pid, councillor_cid, "household_service", today_date)
        check("Guard 6c: refuses council officer", g6_council["ok"] is False, f"{g6_council}")

        # (d) herald
        herald_cid = _mint_char(
            conn,
            "ch_ofp_herald01",
            "Master Clarion",
            20,
            "Male",
            today_date,
            roles=["Resident", "Herald"],
            loc_id=p_fort,
            faith_id=p_faith,
        )
        g6_herald = oe.one(conn, pid, herald_cid, "household_service", today_date)
        check("Guard 6d: refuses herald", g6_herald["ok"] is False and "herald" in g6_herald["reason"], f"{g6_herald}")

        # (e) posted envoy
        envoy_cid = _mint_char(
            conn,
            "ch_ofp_envoy01",
            "Ranulf the Envoy",
            20,
            "Male",
            today_date,
            roles=["Resident"],
            loc_id=p_fort,
            faith_id=p_faith,
        )
        st = dp.load_state(conn)
        st.setdefault("envoys", {})["env_probe_1"] = {
            "id": "env_probe_1",
            "cid": envoy_cid,
            "from_cid": other_ruler_cid or pid,
            "to_cid": pid,
            "to_top": p_top,
            "state": "posted",
            "sent_day": int(today_ord) - 5,
        }
        dp.save_state(conn, st)
        g6_envoy = oe.one(conn, pid, envoy_cid, "household_service", today_date)
        check("Guard 6e: refuses posted envoy", g6_envoy["ok"] is False and "envoy" in g6_envoy["reason"], f"{g6_envoy}")
        st = dp.load_state(conn)
        st.get("envoys", {}).pop("env_probe_1", None)
        dp.save_state(conn, st)

        # (f) captive
        cap_svc_cid = _mint_char(
            conn,
            "ch_ofp_cap01",
            "Wulfric the Bound",
            20,
            "Male",
            today_date,
            roles=["Resident"],
            loc_id=p_fort,
            faith_id=p_faith,
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 80}]->(t)",
            {"c": cap_svc_cid, "t": p_top, "d": int(today_ord)},
        )
        g6_cap = oe.one(conn, pid, cap_svc_cid, "household_service", today_date)
        esr_cap, esr_why = household_roles.eligible_service_roles(conn, p_fort, cap_svc_cid, today_date)
        check(
            "Guard 6f: refuses captive in both offer_eligibility and eligible_service_roles",
            g6_cap["ok"] is False and esr_cap == [],
            f"oe={g6_cap}, esr=({esr_cap}, {esr_why})",
        )
        conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": cap_svc_cid})

        # (g) married spouse living at another court
        foreign_spouse_a = _mint_char(
            conn,
            "ch_ofp_fsp_a",
            "Maud of Outcourt",
            20,
            "Female",
            today_date,
            roles=["Resident"],
            loc_id=other_fort,
            faith_id=p_faith,
        )
        foreign_spouse_b = _mint_char(
            conn,
            "ch_ofp_fsp_b",
            "Roger of Outcourt",
            22,
            "Male",
            today_date,
            roles=["Resident"],
            loc_id=other_fort,
            faith_id=p_faith,
        )
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
            {"a": foreign_spouse_a, "b": foreign_spouse_b},
        )
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO {matrilineal: false}]->(b)",
            {"a": foreign_spouse_b, "b": foreign_spouse_a},
        )
        g6_spouse = oe.one(conn, pid, foreign_spouse_a, "household_service", today_date)
        check(
            "Guard 6g: refuses married spouse living at another court",
            g6_spouse["ok"] is False and "court" in g6_spouse["reason"],
            f"{g6_spouse}",
        )

        # ------------------------------------------------------------------
        # 4. Guard 1 & knighting channel / duplicate ceremony guard
        # ------------------------------------------------------------------
        print("\n--- 4. Guard 1: knighting channel & ceremony duplicate guard ---")
        # Free up knight cap temporarily if needed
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

        k_cand = _mint_char(
            conn,
            "ch_ofp_knt01",
            "Baldwin of the Yard",
            20,
            "Male",
            today_date,
            is_noble=False,
            roles=["Resident", "Household", "Squire"],
            loc_id=p_fort,
            faith_id=p_faith,
            serves_cid=pid,
        )
        elig_parley = [r["kind"] for r in offers.eligible_for(conn, pid, k_cand, channel="parley", today=today_date)]
        elig_letter = [r["kind"] for r in offers.eligible_for(conn, pid, k_cand, channel="letter", today=today_date)]
        check(
            "knighting included in parley eligible_for but excluded from letter eligible_for",
            "knighting" in elig_parley and "knighting" not in elig_letter,
            f"parley={elig_parley}, letter={elig_letter}",
        )

        k_letter_ref = offers.make(conn, pid, k_cand, "knighting", channel="letter", day=today_ord)
        check(
            "offers.make refuses knighting on letter channel",
            k_letter_ref["ok"] is False and k_letter_ref["status"] == "refused",
            f"{k_letter_ref}",
        )

        k_sched = offers.make(
            conn,
            pid,
            k_cand,
            "knighting",
            detail={"day_ord": int(today_ord) + 2, "hour": 12, "guest_ids": []},
            channel="parley",
            day=today_ord,
        )
        check(
            "offers.make schedules knighting ceremony on parley channel",
            k_sched["ok"] is True and k_sched["status"] == "scheduled",
            f"{k_sched}",
        )

        k_dup_elig = oe.one(conn, pid, k_cand, "knighting", today_date)
        k_dup_make = offers.make(conn, pid, k_cand, "knighting", channel="military", day=today_ord)
        check(
            "Guard 1 & 7: second knighting refused while ceremony is scheduled",
            k_dup_elig["ok"] is False and k_dup_make["ok"] is False and k_dup_make["status"] == "refused",
            f"elig={k_dup_elig}, make={k_dup_make}",
        )

        for rcid, rroles in saved_knights:
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": rcid, "r": rroles})

        # ------------------------------------------------------------------
        # 5. Guard 7 — duplicate offer guard across contracts & riding instruments
        # ------------------------------------------------------------------
        print("\n--- 5. Guard 7: duplicate offer guard ---")
        # (a) household_service contract
        svc_cand2 = _mint_char(
            conn,
            "ch_ofp_svc02",
            "Wat Carpenter",
            19,
            "Male",
            today_date,
            is_noble=False,
            roles=["Resident"],
            loc_id=p_fort,
            faith_id=p_faith,
        )
        svc_make1 = offers.make(
            conn,
            pid,
            svc_cand2,
            "household_service",
            detail={"role": "Squire"},
            channel="letter",
            day=today_ord,
        )
        check(
            "offers.make opens service contract",
            svc_make1["ok"] is True
            and svc_make1["status"] == "contract"
            and svc_make1["contract_kind"] == "service"
            and bool(svc_make1.get("contract_id")),
            f"{svc_make1}",
        )
        svc_dup_oe = oe.one(conn, pid, svc_cand2, "household_service", today_date)
        svc_dup_alias = oe.one(conn, pid, svc_cand2, "service", today_date)
        svc_make2 = offers.make(
            conn,
            pid,
            svc_cand2,
            "household_service",
            detail={"role": "Squire"},
            channel="parley",
            day=today_ord,
        )
        check(
            "Guard 7a: duplicate household_service offer refused while contract is open",
            svc_dup_oe["ok"] is False
            and svc_dup_alias["ok"] is False
            and svc_make2["ok"] is False
            and svc_make2["status"] == "refused",
            f"oe={svc_dup_oe}, make2={svc_make2}",
        )

        # (b) concubine contract
        religion.follow(conn, pid, "rel_norse")
        conc_cand = _mint_char(
            conn,
            "ch_ofp_conc01",
            "Sigrid of the Mere",
            22,
            opp_gender,
            today_date,
            is_noble=False,
            roles=["Resident"],
            loc_id=other_fort,
            faith_id=p_faith,
        )
        conc_make1 = offers.make(conn, pid, conc_cand, "concubine", channel="letter", day=today_ord)
        conc_dup = oe.one(conn, pid, conc_cand, "concubinage", today_date)
        prop_blocked = oe.one(conn, pid, conc_cand, "proposal", today_date)
        check(
            "Guard 7b: open concubinage contract blocks second concubine offer and proposal",
            conc_make1["ok"] is True
            and conc_make1["status"] == "contract"
            and conc_dup["ok"] is False
            and prop_blocked["ok"] is False,
            f"make1={conc_make1}, dup={conc_dup}, prop={prop_blocked}",
        )
        religion.follow(conn, pid, p_faith)

        # (c) fostering contract
        ward_cand = _mint_char(
            conn,
            "ch_ofp_ward01",
            "Ivo of Outcourt",
            8,
            "Male",
            today_date,
            is_noble=True,
            roles=["Resident"],
            loc_id=other_fort,
            faith_id=p_faith,
            dynasty="of Outcourt",
        )
        if other_ruler_cid:
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"p": other_ruler_cid, "c": ward_cand},
            )
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (c)-[:IS_CHILD_OF]->(p)",
                {"p": other_ruler_cid, "c": ward_cand},
            )
        fost_make1 = offers.make(conn, pid, ward_cand, "fostering", channel="letter", day=today_ord)
        fost_dup = oe.one(conn, pid, ward_cand, "fosterage", today_date)
        check(
            "Guard 7c: open fosterage contract blocks duplicate fostering offer",
            fost_make1["ok"] is True
            and fost_make1["status"] == "contract"
            and fost_dup["ok"] is False,
            f"make1={fost_make1}, dup={fost_dup}",
        )

        # ------------------------------------------------------------------
        # 6. offers_api (GET /api/offers and POST /api/offer)
        # ------------------------------------------------------------------
        print("\n--- 6. offers_api ---")
        svc_cand3 = _mint_char(
            conn,
            "ch_ofp_svc03",
            "Piers Bowman",
            19,
            "Male",
            today_date,
            is_noble=False,
            roles=["Resident"],
            loc_id=p_fort,
            faith_id=p_faith,
        )
        get_res = offers_api.api_get_offers(target_id=svc_cand3, channel="parley")
        kinds_offered = [o["kind"] for o in get_res.get("offers", [])]
        has_labels = all(bool(o.get("label")) and o.get("ok") is True for o in get_res.get("offers", []))
        check(
            "GET /api/offers returns eligible offers filtered to ok with labels",
            get_res.get("ok") is True and "household_service" in kinds_offered and has_labels,
            f"{get_res}",
        )

        post_res = offers_api.api_post_offer(
            offers_api.OfferBody(
                target_id=svc_cand3,
                kind="household_service",
                detail={"role": "Squire"},
                channel="parley",
            )
        )
        check(
            "POST /api/offer dispatches household_service and returns contract status",
            post_res.get("ok") is True and post_res.get("status") == "contract",
            f"{post_res}",
        )

        # ------------------------------------------------------------------
        # 7. Final-review regressions (Q5 ransom cooldown, Q7 counterparty)
        # ------------------------------------------------------------------
        print("\n--- 7. Final-review regressions ---")
        if other_ruler_cid:
            # Q7: open concubinage contract for conc_cand (whose guardian/ruler is other_ruler_cid)
            # must NOT mark other_ruler_cid himself as having a duplicate concubine/proposal offer
            dup_on_guardian = oe._has_duplicate_offer(conn, pid, other_ruler_cid, "proposal")
            check(
                "Q7: open contract on subject does not block guardian counterparty as duplicate",
                dup_on_guardian is None,
                f"dup_on_guardian={dup_on_guardian}",
            )

            # Q5: parley ransom refusal stamps tried['ransom'] and blocks immediate re-demand
            pris_q5 = _mint_char(
                conn,
                "ch_ofp_pris_q5",
                "Godwin of Outcourt",
                24,
                "Male",
                today_date,
                is_noble=True,
                roles=["Resident"],
                loc_id=p_fort,
                faith_id=p_faith,
                dynasty="of Outcourt",
            )
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"p": other_ruler_cid, "c": pris_q5},
            )
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (c)-[:IS_CHILD_OF]->(p)",
                {"p": other_ruler_cid, "c": pris_q5},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 999999}]->(t)",
                {"c": pris_q5, "t": p_top, "d": int(today_ord) - 3},
            )
            r_make_poor = offers.make(
                conn, pid, other_ruler_cid, "ransom",
                detail={"prisoner_id": pris_q5, "price": 999999},
                channel="parley", day=today_ord,
            )
            r_after_poor = oe.one(conn, pid, other_ruler_cid, "ransom", today_date)
            check(
                "Q5: refused/poor parley ransom stamps cooldown and blocks immediate re-demand",
                r_make_poor.get("accepted") is False
                and r_after_poor["ok"] is False
                and "recently refused" in r_after_poor["reason"],
                f"make={r_make_poor}, after={r_after_poor}",
            )
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
                {"c": pris_q5},
            )

    finally:
        conn.close()
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
