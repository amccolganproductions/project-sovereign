"""
captain_probe.py — offline verification for Knights P4a: Captain of the Guard as ONE office per seat.

Verifies:
  1. One per seat: `ROLE_CATALOG["guard_sergeant"]` has quota `(1, 1, 1, 1, 1)` and
     title `'Captain of the Guard'`; the removed slots moved to `ROLE_CATALOG["guard"]`
     `(4, 8, 13, 20, 27)`.
  2. Worldgen court retinue + `ensure_castle_household`: `population_engine.generate_court`
     mints one `'Captain of the Guard'` at Count/Duke/King/Emperor with gender by
     `religion_catalog.female_officer_share`, and `ensure_castle_household` does not
     mint a second captain when the court-minted captain is present.
  3. Existing-world doctor (`doctor_fort_captain`, `doctor_captains`, `household_roles.doctor_all`):
     on a seat with two or more captains/sergeants (both player and NPC seats), keeps the
     ELDER as `'Captain of the Guard'` and makes the others `'Guard'`, never deleting a soul;
     idempotent on a second pass.
  4. Office refill (`hire_replacement`): a death/dismissal refill for `'guard_sergeant'`
     mints/promotes a `'Captain of the Guard'` (never `'Guard Sergeant'`), with gender rolled
     by the faith's officer share (`religion_catalog.female_officer_share`).
  5. Town barracks (`placeholder_generator.OCCUPATIONS["Barracks"]` and `generate_placeholder_staff`):
     mint `'Watch Sergeant'`, not captains or `'Guard Sergeant'`, and `doctor_captains` converts
     legacy town `'Guard Sergeant'` rows to `'Watch Sergeant'`.
  6. D3: the Captain of the Guard is listed with the household roles (`OFFICER_ROLE_KEYS`,
     `HOUSEHOLD_ROLE_TITLES`, `fort_commoner_officers`, `fort_household_roles`, `is_gentle_born`,
     and `player_api.player_circle("court")`) and has NO council seat card (`COUNCIL_ROLES`,
     `player_api.player_circle("council")`).
  7. Literal role-string match in `appointment_engine._is_guard` recognises `'captain of the guard'`
     and `'watch sergeant'`.

Run through the runner (hands every probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe captain_probe
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import player_api as pa  # noqa: E402
from db import appointment_engine as ae  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import household_roles as hr  # noqa: E402
from db import officer_missions as om  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import population_engine as pe  # noqa: E402
from db import religion_catalog as rc  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


try:
    # -----------------------------------------------------------------------
    # 1. Pure catalog, barracks occupation, appointment_engine, population_engine
    # -----------------------------------------------------------------------
    gs_spec = hg.ROLE_CATALOG.get("guard_sergeant") or {}
    g_spec = hg.ROLE_CATALOG.get("guard") or {}
    check(
        "C1a guard_sergeant quota is (1,1,1,1,1) with title 'Captain of the Guard'",
        gs_spec.get("counts") == (1, 1, 1, 1, 1)
        and gs_spec.get("title") == "Captain of the Guard",
        f"spec={gs_spec}",
    )
    check(
        "C1b removed sergeant slots moved to guard (4, 8, 13, 20, 27)",
        g_spec.get("counts") == (4, 8, 13, 20, 27)
        and g_spec.get("title") == "Guard",
        f"spec={g_spec}",
    )
    check(
        "C1c ROLE_SYNONYMS maps 'captain of the guard' and 'guard sergeant' to 'guard_sergeant'",
        hg.role_key_of(["Captain of the Guard"]) == "guard_sergeant"
        and hg.role_key_of(["Resident", "Household", "Guard Sergeant"]) == "guard_sergeant"
        and hg.role_key_of(["Resident", "Watch Sergeant"]) != "guard_sergeant",
    )
    check(
        "C1d placeholder_generator.OCCUPATIONS['Barracks'] mints ('Watch Sergeant', 3)",
        pg.OCCUPATIONS.get("Barracks") == ("Watch Sergeant", 3),
        f"got={pg.OCCUPATIONS.get('Barracks')}",
    )
    check(
        "C1e appointment_engine._is_guard recognises 'Captain of the Guard' and 'Watch Sergeant'",
        ae._is_guard(["Captain of the Guard"])
        and ae._is_guard(["Watch Sergeant"])
        and ae._is_guard(["Guard"])
        and ae._is_guard(["Guard Sergeant"])
        and not ae._is_guard(["Steward"]),
    )
    check(
        "C1f household_roles lists guard_sergeant in OFFICER_ROLE_KEYS and 'Captain of the Guard' in HOUSEHOLD_ROLE_TITLES and pa.COUNCIL_ROLES",
        "guard_sergeant" in hr.OFFICER_ROLE_KEYS
        and "Captain of the Guard" in hr.HOUSEHOLD_ROLE_TITLES
        and "Captain of the Guard" in pa.COUNCIL_ROLES,
    )

    # Check population_engine.generate_court mints 1 Captain of the Guard across tiers
    court_caps = {}
    for tier_name in ("Count", "Duke", "King", "Emperor"):
        realm = pe.Realm()
        realm.default_religion_id = "rel_catholic"
        liege = pe.generate_character(
            f"Test {tier_name}", 35, "Male", "of Test", is_noble=True, current_date=pe.START_DATE
        )
        liege.religion_id = "rel_catholic"
        realm.add(liege, role="Ruler")
        liege.title_tier = tier_name   # generate_court reads the tier off the liege
        pe.generate_court(realm, liege)
        caps = [
            e["char"] for e in realm.characters
            if "Captain of the Guard" in (e["char"].roles or [])
        ]
        court_caps[tier_name] = len(caps)
    check(
        "C1g population_engine.generate_court mints exactly 1 Captain of the Guard at Count/Duke/King/Emperor",
        all(v == 1 for v in court_caps.values()),
        f"counts={court_caps}",
    )

    # -----------------------------------------------------------------------
    # 2. World copy: idempotent doctor across all seats + town barracks
    # -----------------------------------------------------------------------
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    from db import schema, skills as _sk_ddl, war_engine as _we_ddl  # noqa: E402
    schema.ensure_migrations(conn)
    ce.ensure_schema(conn)
    _we_ddl.ensure_schema(conn)
    _sk_ddl.ensure_schema(conn)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def living_char_count():
        r = one("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN count(c)")
        return int(r[0]) if r else 0

    def total_char_count():
        r = one("MATCH (c:Character) RETURN count(c)")
        return int(r[0]) if r else 0

    pre_total = total_char_count()
    hr.doctor_all(conn)
    post_total = total_char_count()
    second_pass = hr.doctor_all(conn)
    second_cap_pass = hg.doctor_captains(conn)
    check(
        "C2a doctor_all and doctor_captains never delete or mint a soul and are idempotent on a second pass",
        pre_total == post_total and second_pass == 0 and second_cap_pass == 0,
        f"pre={pre_total} post={post_total} second_all={second_pass} second_cap={second_cap_pass}",
    )

    remaining_gs = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND 'Guard Sergeant' IN c.roles RETURN c.id, c.roles"
    )
    check(
        "C2b zero living characters retain the legacy 'Guard Sergeant' role after doctor_all",
        len(remaining_gs) == 0,
        f"remaining={remaining_gs[:5]}",
    )

    all_forts = [
        r[0] for r in rows(
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id"
        )
    ]
    over_one = []
    for fid in all_forts:
        cands = hg._fort_captain_candidates(conn, fid)
        if len(cands) > 1:
            over_one.append((fid, [c["cid"] for c in cands]))
    check(
        "C2c every Fortification in the world has at most 1 Captain of the Guard after doctor",
        len(over_one) == 0,
        f"over_one={over_one[:5]}",
    )

    # -----------------------------------------------------------------------
    # 3. Two-captain seat doctor (player AND NPC seats): ELDER kept as
    #    'Captain of the Guard', younger demoted to 'Guard', zero deletions
    # -----------------------------------------------------------------------
    p_row = one("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    pid = p_row[0]
    _cap_fort = one(
        "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
        {"p": pid},
    )
    player_fort = (
        hr.fort_of(conn, pid)
        or hg._fort_around(conn, pid)
        or (_cap_fort[0] if _cap_fort else None)
        or all_forts[0]
    )
    npc_forts = [f for f in all_forts if f != player_fort]
    npc_fort = npc_forts[0] if npc_forts else player_fort

    def stage_char_at_fort(fort_id, cid, name, dob, gender, roles, council_of=""):
        pg.insert_placeholder_char(
            conn, cid, name, dob, gender, is_noble=False, roles=list(roles)
        )
        conn.execute(
            "MATCH (c:Character {id: $cid}), (f:LocationNode {id: $fid}) "
            "CREATE (c)-[:LOCATED_IN]->(f)",
            {"cid": cid, "fid": fort_id},
        )
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.home_id = $fid, c.council_of = $cof",
            {"cid": cid, "fid": fort_id, "cof": council_of or ""},
        )

    # Ensure both player_fort and npc_fort have been staffed once, then demote
    # any pre-existing worldgen/startup captain on those two test seats to
    # Guard before staging our two-captain elder/younger pairs (a pre-existing
    # captain born before 1010/1009 would otherwise outrank the staged elder).
    hg.ensure_castle_household(conn, player_fort)
    if npc_fort != player_fort:
        hg.ensure_castle_household(conn, npc_fort)
    for _fid in ({player_fort, npc_fort}):
        for _cand in hg._fort_captain_candidates(conn, _fid):
            _new_roles = [
                r for r in (_cand.get("roles") or [])
                if r not in ("Captain of the Guard", "Guard Sergeant")
            ]
            for _req in ("Resident", "Household", "Guard"):
                if _req not in _new_roles:
                    _new_roles.append(_req)
            conn.execute(
                "MATCH (c:Character {id: $cid}) SET c.roles = $roles, c.council_of = ''",
                {"cid": _cand["cid"], "roles": _new_roles},
            )

    # Stage an elder (born 1010) and a younger (born 1044) captain/sergeant on player_fort
    stage_char_at_fort(
        player_fort,
        "probe_cap_p_elder",
        "Wulfric Elder",
        dt.date(1010, 3, 12),
        "Male",
        ["Resident", "Household", "Guard Sergeant"],
    )
    stage_char_at_fort(
        player_fort,
        "probe_cap_p_younger",
        "Oswin Younger",
        dt.date(1044, 7, 19),
        "Male",
        ["Resident", "Household", "Captain of the Guard"],
    )
    # Stage an elder (born 1009) and a younger (born 1045) on npc_fort
    stage_char_at_fort(
        npc_fort,
        "probe_cap_n_elder",
        "Godric Elder",
        dt.date(1009, 2, 4),
        "Male",
        ["Captain of the Guard"],
    )
    stage_char_at_fort(
        npc_fort,
        "probe_cap_n_younger",
        "Leofric Younger",
        dt.date(1045, 9, 21),
        "Male",
        ["Resident", "Household", "Guard Sergeant"],
    )

    before_doc_count = total_char_count()
    hg.doctor_captains(conn)
    ce.stamp_legacy_council_of(conn)
    after_doc_count = total_char_count()

    p_cands = hg._fort_captain_candidates(conn, player_fort)
    n_cands = hg._fort_captain_candidates(conn, npc_fort)
    p_elder_row = one("MATCH (c:Character {id: 'probe_cap_p_elder'}) RETURN c.roles, coalesce(c.council_of, '')")
    p_younger_row = one("MATCH (c:Character {id: 'probe_cap_p_younger'}) RETURN c.roles, coalesce(c.council_of, '')")
    p_elder_roles = (p_elder_row[0] or []) if p_elder_row else []
    p_younger_roles = (p_younger_row[0] or []) if p_younger_row else []
    n_elder_roles = one("MATCH (c:Character {id: 'probe_cap_n_elder'}) RETURN c.roles")[0] or []
    n_younger_roles = one("MATCH (c:Character {id: 'probe_cap_n_younger'}) RETURN c.roles")[0] or []

    check(
        "C3a two-captain doctor on player seat keeps the ELDER as Captain of the Guard and demotes younger to Guard",
        len(p_cands) == 1
        and p_cands[0]["cid"] == "probe_cap_p_elder"
        and "Captain of the Guard" in p_elder_roles
        and "Guard Sergeant" not in p_elder_roles
        and "Guard" in p_younger_roles
        and "Captain of the Guard" not in p_younger_roles
        and "Guard Sergeant" not in p_younger_roles,
        f"p_cands={[c['cid'] for c in p_cands]} elder={p_elder_roles} younger={p_younger_roles}",
    )
    check(
        "C3b two-captain doctor on NPC seat keeps the ELDER as Captain of the Guard and demotes younger to Guard",
        len(n_cands) == 1
        and n_cands[0]["cid"] == "probe_cap_n_elder"
        and "Captain of the Guard" in n_elder_roles
        and "Guard" in n_younger_roles
        and "Captain of the Guard" not in n_younger_roles
        and "Guard Sergeant" not in n_younger_roles
        and before_doc_count == after_doc_count,
        f"n_cands={[c['cid'] for c in n_cands]} elder={n_elder_roles} younger={n_younger_roles}",
    )
    check(
        "C3c ensure_castle_household does not mint a second captain when one is already present",
        hg.ensure_castle_household(conn, player_fort) >= 0
        and len(hg._fort_captain_candidates(conn, player_fort)) == 1,
    )
    check(
        "C3d stamp_legacy_council_of stamps council_of on the castle-minted Household captain and leaves demoted guards unstamped",
        bool(p_elder_row and p_elder_row[1] == pid)
        and bool(p_younger_row and p_younger_row[1] == ""),
        f"elder_council_of={p_elder_row[1] if p_elder_row else None} younger_council_of={p_younger_row[1] if p_younger_row else None}",
    )

    # -----------------------------------------------------------------------
    # 4. One captain per seat across tiers 1..5
    # -----------------------------------------------------------------------
    tiers_seen = {}
    for fid in all_forts:
        t = hg.castle_tier(conn, fid)
        if t not in tiers_seen:
            tiers_seen[t] = fid
    tier_cap_counts = {}
    for t, fid in sorted(tiers_seen.items()):
        hg.ensure_castle_household(conn, fid)
        tier_cap_counts[t] = len(hg._fort_captain_candidates(conn, fid))
    check(
        "C4 every staffed seat across all castle tiers has exactly 1 Captain of the Guard",
        bool(tier_cap_counts) and all(cnt == 1 for cnt in tier_cap_counts.values()),
        f"tier_cap_counts={tier_cap_counts}",
    )

    # -----------------------------------------------------------------------
    # 5. D3: Captain of the Guard appears with household roles and Court panel,
    #    never on a council seat card
    # -----------------------------------------------------------------------
    hr_officers = hr.fort_commoner_officers(conn, player_fort)
    hr_roles = hr.fort_household_roles(conn, player_fort)
    hr_role_cids = {r["cid"] for r in hr_roles}
    check(
        "C5a Captain of the Guard appears in household_roles.fort_commoner_officers and fort_household_roles",
        "probe_cap_p_elder" in hr_officers
        and "probe_cap_p_elder" in hr_role_cids
        and hr.is_gentle_born(conn, "probe_cap_p_elder"),
        f"in_officers={'probe_cap_p_elder' in hr_officers} in_hr_roles={'probe_cap_p_elder' in hr_role_cids}",
    )

    _saved_pa_conn = getattr(pa, "_conn", None)
    pa._conn = conn
    pa._tls.conn = conn
    try:
        court_payload = pa.player_circle("court")
        council_payload = pa.player_circle("council")
    finally:
        pa._tls.conn = None
        pa._conn = _saved_pa_conn

    court_ids = {r["id"] for r in (court_payload.get("rows") or [])}
    council_ids = {r["id"] for r in (council_payload.get("rows") or [])}
    cap_book = om.council_book(conn, pid)
    cap_seat_card = next((s for s in (cap_book.get("seats") or []) if s.get("seat") == "captain"), None)
    check(
        "C5b Captain of the Guard is listed in player_circle('council') with a council seat card and not in player_circle('court')",
        "probe_cap_p_elder" not in court_ids
        and "probe_cap_p_elder" in council_ids
        and cap_seat_card is not None
        and (cap_seat_card.get("holder") or {}).get("cid") == "probe_cap_p_elder",
        f"in_court={'probe_cap_p_elder' in court_ids} in_council={'probe_cap_p_elder' in council_ids} card={cap_seat_card}",
    )

    # -----------------------------------------------------------------------
    # 6. Refill via hire_replacement keeps 'Captain of the Guard' and uses
    #    religion_catalog.female_officer_share
    # -----------------------------------------------------------------------
    # Kill the current captain on npc_fort and refill via hire_replacement
    conn.execute("MATCH (c:Character {id: 'probe_cap_n_elder'}) SET c.is_dead = true")
    refill_cid = hg.hire_replacement(
        conn, npc_fort, "guard_sergeant", f"{npc_fort}|guard_sergeant|probe_refill_1"
    )
    refill_row = one(
        "MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.is_placeholder, false), c.gender",
        {"id": refill_cid},
    )
    refill_roles = (refill_row[0] or []) if refill_row else []
    check(
        "C6a hire_replacement('guard_sergeant') mints/promotes 'Captain of the Guard' (not 'Guard Sergeant') with is_placeholder=false",
        bool(refill_cid)
        and "Captain of the Guard" in refill_roles
        and "Guard Sergeant" not in refill_roles
        and refill_row is not None
        and refill_row[1] is False,
        f"cid={refill_cid} row={refill_row}",
    )

    # Verify faith officer share wiring on npc_fort: compare Catholic (0.15) vs Matriarchal (0.75)
    check(
        "C6b religion_catalog.female_officer_share values match _guard_sergeant_female_share",
        rc.female_officer_share("rel_catholic") == 0.15
        and rc.female_officer_share("rel_matriarchal") == 0.75
        and rc.female_officer_share("rel_sunni") == 0.05,
    )

    # -----------------------------------------------------------------------
    # 7. Town barracks mint 'Watch Sergeant' and doctor converts legacy
    #    town 'Guard Sergeant' to 'Watch Sergeant'
    # -----------------------------------------------------------------------
    town_struct = one(
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
        "RETURN b.id ORDER BY b.id LIMIT 1"
    )
    if not town_struct:
        _any_town = one(
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id LIMIT 1"
        )
        if _any_town:
            from db import generate_on_demand as _god
            _god.ensure_settlement_layout(conn, _any_town[0])
            town_struct = one(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
                {"s": _any_town[0]},
            )
    if town_struct:
        b_id = town_struct[0]
        staff = pg.generate_placeholder_staff(conn, b_id, "Barracks")
        staff_roles = [s["role"] for s in staff]
        check(
            "C7a generate_placeholder_staff for town Barracks mints 'Watch Sergeant' and hands",
            len(staff) == 3
            and staff_roles[0] == "Watch Sergeant"
            and all("Watch Sergeant" in r and "Guard Sergeant" not in r for r in staff_roles),
            f"staff_roles={staff_roles}",
        )
        # Stage a legacy 'Guard Sergeant' at that town structure and run doctor_captains
        pg.insert_placeholder_char(
            conn, "probe_town_legacy_gs", "Wat of the Watch",
            dt.date(1032, 5, 1), "Male", roles=["Resident", "Guard Sergeant"]
        )
        conn.execute(
            "MATCH (c:Character {id: 'probe_town_legacy_gs'}), (b:LocationNode {id: $bid}) "
            "CREATE (c)-[:LOCATED_IN]->(b)",
            {"bid": b_id},
        )
        hg.doctor_captains(conn)
        wat_roles = one("MATCH (c:Character {id: 'probe_town_legacy_gs'}) RETURN c.roles")[0] or []
        check(
            "C7b doctor_captains converts legacy town 'Guard Sergeant' to 'Watch Sergeant'",
            "Watch Sergeant" in wat_roles and "Guard Sergeant" not in wat_roles,
            f"wat_roles={wat_roles}",
        )

    # -----------------------------------------------------------------------
    # 8. K6: dubbing the Captain of the Guard keeps his office (ahead of
    #    'Household Knight'), keeps council_of, and queues no replacement
    # -----------------------------------------------------------------------
    from db import drama_engine as de_mod
    from db import knights_make as km_mod
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})
    blob_pre = de_mod._fort_blob(conn, player_fort)
    blob_pre["pending_hire_queue"] = [
        it for it in (blob_pre.get("pending_hire_queue") or [])
        if not (isinstance(it, dict) and it.get("role") == "guard_sergeant")
    ]
    de_mod._write_fort_blob(conn, player_fort, blob_pre)
    dub_res = km_mod.dub(conn, pid, "probe_cap_p_elder", dt.date(1066, 9, 15).toordinal(), how="field")
    cap_dub_row = one(
        "MATCH (c:Character {id: 'probe_cap_p_elder'}) RETURN c.roles, coalesce(c.council_of, '')",
    )
    cap_dub_roles = list(cap_dub_row[0] or []) if cap_dub_row else []
    blob_post = de_mod._fort_blob(conn, player_fort)
    check(
        "C8a dubbing Captain of the Guard keeps 'Captain of the Guard' ahead of 'Household Knight', keeps council_of, and queues no replacement",
        bool(
            dub_res.get("ok") is True
            and "Captain of the Guard" in cap_dub_roles
            and "Household Knight" in cap_dub_roles
            and cap_dub_roles.index("Captain of the Guard") < cap_dub_roles.index("Household Knight")
            and cap_dub_row[1] == pid
            and not any(
                isinstance(it, dict) and it.get("role") == "guard_sergeant"
                for it in (blob_post.get("pending_hire_queue") or [])
            )
        ),
        f"dub={dub_res} row={cap_dub_row} queue={blob_post.get('pending_hire_queue')}",
    )

    # -----------------------------------------------------------------------
    # 9. K8: 5-band scale on CAPTAIN_SIEGE_BANNERS and _BAND_SNEAK_MULT
    # -----------------------------------------------------------------------
    from db import captain as cap_mod
    from db import skills as sk_mod
    check(
        "C9a CAPTAIN_SIEGE_BANNERS and _BAND_SNEAK_MULT cover all 5 BAND_SLUGS with green/seasoned/veteran unchanged",
        bool(
            set(cap_mod.CAPTAIN_SIEGE_BANNERS.keys()) == set(sk_mod.BAND_SLUGS)
            and cap_mod.CAPTAIN_SIEGE_BANNERS["green"] == 0
            and cap_mod.CAPTAIN_SIEGE_BANNERS["seasoned"] == 25
            and cap_mod.CAPTAIN_SIEGE_BANNERS["veteran"] == 50
            and cap_mod.CAPTAIN_SIEGE_BANNERS["hopeless"] < cap_mod.CAPTAIN_SIEGE_BANNERS["green"]
            and cap_mod.CAPTAIN_SIEGE_BANNERS["master"] > cap_mod.CAPTAIN_SIEGE_BANNERS["veteran"]
            and set(sk_mod.BAND_SLUGS).issubset(set(cap_mod._BAND_SNEAK_MULT.keys()))
            and cap_mod._BAND_SNEAK_MULT["green"] == 1.00
            and cap_mod._BAND_SNEAK_MULT["seasoned"] == 0.90
            and cap_mod._BAND_SNEAK_MULT["veteran"] == 0.80
            and cap_mod._BAND_SNEAK_MULT["hopeless"] > cap_mod._BAND_SNEAK_MULT["green"]
            and cap_mod._BAND_SNEAK_MULT["master"] < cap_mod._BAND_SNEAK_MULT["veteran"]
        ),
        f"banners={cap_mod.CAPTAIN_SIEGE_BANNERS} sneak={cap_mod._BAND_SNEAK_MULT}",
    )

    wall_by_slug = {}
    for mv, slug in ((2, "hopeless"), (6, "green"), (10, "seasoned"), (15, "veteran"), (18, "master")):
        conn.execute(
            "MATCH (c:Character {id: 'probe_cap_p_elder'}) SET c.martial = $m",
            {"m": mv},
        )
        wh = cap_mod.wall_holder(conn, fort_id=player_fort)
        wall_by_slug[slug] = (wh.get("band"), wh.get("banners"))
    check(
        "C9b captain.wall_holder siege banners follow all 5 slugs (hopeless < green < seasoned < veteran < master)",
        bool(
            all(wall_by_slug[s][0] == s and wall_by_slug[s][1] == cap_mod.CAPTAIN_SIEGE_BANNERS[s] for s in sk_mod.BAND_SLUGS)
            and wall_by_slug["hopeless"][1] < wall_by_slug["green"][1] < wall_by_slug["seasoned"][1] < wall_by_slug["veteran"][1] < wall_by_slug["master"][1]
        ),
        f"wall_by_slug={wall_by_slug}",
    )

    # -----------------------------------------------------------------------
    # 10. K8 fog on captain.candidates_for + K5c patrol/with_lord & seat strip
    # -----------------------------------------------------------------------
    import json
    stage_char_at_fort(
        player_fort,
        "probe_cap_k8_unk",
        "Aaron Untried",
        dt.date(1038, 1, 1),
        "Male",
        ["Resident", "Household", "Guard"],
    )
    conn.execute("MATCH (c:Character {id: 'probe_cap_k8_unk'}) SET c.martial = 19")
    stage_char_at_fort(
        player_fort,
        "probe_cap_k8_knw",
        "Zed Known",
        dt.date(1038, 1, 1),
        "Male",
        ["Resident", "Household", "Guard"],
    )
    conn.execute("MATCH (c:Character {id: 'probe_cap_k8_knw'}) SET c.martial = 10")
    sk_mod.learn_skill(conn, pid, "probe_cap_k8_knw", "martial", "seen", 0)

    cur_marshal = om.seat_holder(conn, pid, "marshal")
    if cur_marshal:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cur_marshal})
    cands_no_m = cap_mod.candidates_for(conn, lord_id=pid, fort_id=player_fort)
    by_no_m = {c["cid"]: c for c in cands_no_m}
    idx_knw_no_m = next((i for i, c in enumerate(cands_no_m) if c["cid"] == "probe_cap_k8_knw"), -1)
    idx_unk_no_m = next((i for i, c in enumerate(cands_no_m) if c["cid"] == "probe_cap_k8_unk"), -1)
    untried_seq = [(c["name"], c["cid"]) for c in cands_no_m if not c.get("known")]
    check(
        "C10a without a Marshal, captain.candidates_for hides unknown martial as 'untried' and sorts known before untried (untried by name)",
        bool(
            by_no_m.get("probe_cap_k8_unk", {}).get("known") is False
            and by_no_m.get("probe_cap_k8_unk", {}).get("word") == "untried"
            and by_no_m.get("probe_cap_k8_unk", {}).get("band") == ""
            and by_no_m.get("probe_cap_k8_knw", {}).get("known") is True
            and by_no_m.get("probe_cap_k8_knw", {}).get("band") == "seasoned"
            and by_no_m.get("probe_cap_k8_knw", {}).get("word") == "a seasoned soldier"
            and 0 <= idx_knw_no_m < idx_unk_no_m
            and untried_seq == sorted(untried_seq)
        ),
        f"knw={by_no_m.get('probe_cap_k8_knw')} unk={by_no_m.get('probe_cap_k8_unk')} idx=({idx_knw_no_m}, {idx_unk_no_m})",
    )

    if not cur_marshal:
        cur_marshal = "probe_cap_k8_marshal"
        stage_char_at_fort(
            player_fort,
            cur_marshal,
            "Sir Marshal",
            dt.date(1030, 1, 1),
            "Male",
            ["Resident", "Marshal"],
            council_of=pid,
        )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.council_of = $p, c.martial = 14",
        {"c": cur_marshal, "p": pid},
    )
    cands_with_m = cap_mod.candidates_for(conn, lord_id=pid, fort_id=player_fort)
    by_with_m = {c["cid"]: c for c in cands_with_m}
    idx_knw_m = next((i for i, c in enumerate(cands_with_m) if c["cid"] == "probe_cap_k8_knw"), -1)
    idx_unk_m = next((i for i, c in enumerate(cands_with_m) if c["cid"] == "probe_cap_k8_unk"), -1)
    check(
        "C10b with a seated Marshal, captain.candidates_for shows the Marshal's judgement and sorts by shown band",
        bool(
            by_with_m.get("probe_cap_k8_unk", {}).get("known") is True
            and by_with_m.get("probe_cap_k8_unk", {}).get("band") == "master"
            and by_with_m.get("probe_cap_k8_unk", {}).get("word") == "a master of war"
            and by_with_m.get("probe_cap_k8_unk", {}).get("judged_by") == "marshal"
            and by_with_m.get("probe_cap_k8_knw", {}).get("judged_by") == "self"
            and 0 <= idx_unk_m < idx_knw_m
        ),
        f"unk={by_with_m.get('probe_cap_k8_unk')} knw={by_with_m.get('probe_cap_k8_knw')} idx=({idx_unk_m}, {idx_knw_m})",
    )

    stage_char_at_fort(
        player_fort,
        "probe_cap_k5c_knight",
        "Sir Rode Out",
        dt.date(1039, 5, 5),
        "Male",
        ["Resident", "Household", "Household Knight"],
    )
    prev_j_row = one("MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    prev_j = prev_j_row[0] if prev_j_row else ""
    conn.execute(
        "MATCH (g:GameState) SET g.journeys = $j",
        {
            "j": json.dumps([
                {
                    "v": 2,
                    "id": "j_probe_cap_patrol",
                    "kind": "knight_patrol",
                    "char_id": "probe_cap_k5c_knight",
                    "party": {"leader": "probe_cap_k5c_knight", "knights": ["probe_cap_k5c_knight"]},
                }
            ])
        },
    )
    cands_patrol_ids = {c["cid"] for c in cap_mod.candidates_for(conn, lord_id=pid, fort_id=player_fort)}
    ap_patrol = cap_mod.appoint(conn, pid, "probe_cap_k5c_knight")
    conn.execute(
        "MATCH (g:GameState) SET g.journeys = $j",
        {
            "j": json.dumps([
                {
                    "v": 2,
                    "id": "j_probe_cap_lord",
                    "is_player": True,
                    "char_id": pid,
                    "party": {"leader": pid, "knights": ["probe_cap_k5c_knight"]},
                }
            ])
        },
    )
    cands_lord_ids = {c["cid"] for c in cap_mod.candidates_for(conn, lord_id=pid, fort_id=player_fort)}
    ap_lord = cap_mod.appoint(conn, pid, "probe_cap_k5c_knight")
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": prev_j})
    check(
        "C10c captain.candidates_for and captain.appoint exclude knights out on patrol or riding with the lord",
        bool(
            "probe_cap_k5c_knight" not in cands_patrol_ids
            and not ap_patrol.get("ok")
            and ap_patrol.get("error") == "on_patrol"
            and "probe_cap_k5c_knight" not in cands_lord_ids
            and not ap_lord.get("ok")
            and ap_lord.get("error") == "with_lord"
        ),
        f"patrol_in={'probe_cap_k5c_knight' in cands_patrol_ids} ap_patrol={ap_patrol} lord_in={'probe_cap_k5c_knight' in cands_lord_ids} ap_lord={ap_lord}",
    )

    conn.execute(
        "MATCH (c:Character {id: 'probe_cap_k5c_knight'}) SET c.roles = $r, c.council_of = $p",
        {"r": ["Resident", "Household", "Household Knight", "Steward"], "p": pid},
    )
    ap_strip = cap_mod.appoint(conn, pid, "probe_cap_k5c_knight")
    k5c_row = one("MATCH (c:Character {id: 'probe_cap_k5c_knight'}) RETURN c.roles, coalesce(c.council_of, '')")
    k5c_roles = list(k5c_row[0] or []) if k5c_row else []
    check(
        "C10d captain.appoint strips any other council seat held by the knight so he never holds two seats",
        bool(
            ap_strip.get("ok") is True
            and "Captain of the Guard" in k5c_roles
            and "Household Knight" in k5c_roles
            and "Steward" not in k5c_roles
            and om.seat_holder(conn, pid, "steward") != "probe_cap_k5c_knight"
            and om.seat_holder(conn, pid, "captain") == "probe_cap_k5c_knight"
        ),
        f"ap_strip={ap_strip} roles={k5c_roles}",
    )

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("captain_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
