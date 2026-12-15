"""
town_muster_probe.py - offline probe for Living Towns P6 Muster Yard
(`backend/db/town_muster.py` and `backend/military_api.py`).

Runs offline on a COPY of any world (no server, no LLM):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_muster_probe

Checks:
  A. `_hire_options` opt-in blocked options & `/api/military/book` preservation:
     - Default `_hire_options` / `build_book(conn)` omits blocked options (`[]` when no war
       works stand) and keeps the `{kind, home_loc, home_name}` shape when works stand.
     - Opt-in `_hire_options(..., include_blocked=True)` / `build_book(conn, include_blocked=True)`
       returns blocked options with `blocked=True`, `ok=False`, `reason`, and non-empty `why_not`.
  B. Presence, sergeant, night, and county-ownership gates:
     - Outside the barracks or in a non-barracks shop -> refused (`not_here` / `not_barracks`).
     - Barracks in a county the lord does NOT hold (even with its sergeant present) -> refused
       with a reason (`not_your_county`), leaking no companies or hire options.
     - Sergeant away on the street in live `locations`, dead, or only a `Watch Sergeant's Hand`
       present -> refused (`no_sergeant`).
     - Household night -> refused (`night`).
  C. Open yard BEFORE `muster_yard` is built:
     - `GET /api/muster/state?structure_id=` returns the county's companies and levy share via
       the exact same `military_api` helpers as `/api/military/book` (shifting the levy target
       via `military_api.do_act('set_target')` updates both identically).
     - Hire options offer only `muster_yard` kinds (`spears`, `bows` — never `horse`), homed at
       the parent `Settlement` id (never the `Structure` id), each with its `why_not` reason.
     - `POST /api/muster/recruit` refuses while `muster_yard` is unbuilt (`no_work`).
  D. Open yard WITH `muster_yard` (and `stables`) built:
     - `spears` and `bows` become unblocked (`ok=True`, `why_not=""`); `horse` is still excluded
       from options and refused by `POST /api/muster/recruit` (`not_muster_yard_kind`).
     - `POST /api/muster/recruit` passes the parent `Settlement` id (never `structure_id`) to
       `finance_military.hire_company`: the raised company has `home_loc == settlement_id`,
       shows in both `/api/muster/state` and `/api/military/book`, and consumes the free slot.
     - Slot full (`no_slot`) and short treasury (`short_coin`) surface in `why_not` and refuse
       recruitment cleanly. No drilling hook or XP field exists.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import military_api as ma  # noqa: E402
import tick_engine  # noqa: E402
import war_api  # noqa: E402
from db import (  # noqa: E402
    econ as econ_m,
    finance_engine as fe,
    finance_works as fw,
    manpower,
    placeholder_generator as pg,
    probe_fixtures,
    town_muster as tm,
    war_engine as we,
    world_paths,
)

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def qrows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def qone(conn, query, params=None):
    r = qrows(conn, query, params)
    return r[0] if r else None


def mkloc(conn, lid, name, ltype, parent=None, blob=None):
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": lid,
        "name": name,
        "type": ltype,
        "blob": json.dumps(blob or {}),
    })
    if parent:
        conn.execute(
            "MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
            "CREATE (p)-[:CONTAINS]->(c)",
            {"p": parent, "c": lid},
        )


def mksoul(conn, cid, name, roles, where_id):
    pg.insert_placeholder_char(
        conn, cid, name, datetime.date(1032, 4, 10), "Male", roles=list(roles))
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": where_id},
    )
    return cid


def run(conn):
    fe.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    ma.configure(conn)

    pid, top, _ = we._player_war_title(conn)
    if not pid or not top:
        print("SKIP: no player war title in this world")
        return

    tids = we._player_and_titles(conn)[1]
    held_tid = None
    held_county = None
    for tid in tids:
        row = qone(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})
        cid = manpower.county_of_title(conn, tid) if row and row[0] == "Count" else None
        if cid:
            held_tid, held_county = tid, cid
            break
    if not held_tid or not held_county:
        print("SKIP: player holds no Count county in this world")
        return

    # Find or mint a chartered Settlement in the player's held county
    srow = qone(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN s.id, coalesce(s.name, '') ORDER BY s.id LIMIT 1",
        {"c": held_county},
    )
    if srow:
        own_town = srow[0]
    else:
        own_town = "loc_probe_muster_town"
        mkloc(conn, own_town, "Musterbridge", "Settlement",
              parent=held_county, blob={"kind": "Town"})

    # Mint deterministic Barracks structure + interior room + Bakery in player's town
    own_barracks = "loc_probe_muster_barracks"
    own_room = "loc_probe_muster_room"
    own_bakery = "loc_probe_muster_bakery"
    mkloc(conn, own_barracks, "Town Guardhouse", "Structure",
          parent=own_town, blob={"charter_subcategory": "Barracks",
                                 "parent_settlement_id": own_town})
    mkloc(conn, own_room, "Guardroom", "Room", parent=own_barracks)
    mkloc(conn, own_bakery, "Town Bakery", "Structure",
          parent=own_town, blob={"charter_subcategory": "Bakery",
                                 "parent_settlement_id": own_town})

    sgt_id = mksoul(conn, "ch_probe_muster_sgt", "Wat Sergeant",
                    ["Resident", "Watch Sergeant"], own_room)
    hand_id = mksoul(conn, "ch_probe_muster_hand", "Hob Hand",
                     ["Resident", "Watch Sergeant's Hand"], own_room)

    # Find or mint a foreign county NOT held by the player
    foreign_county = None
    for (fcid,) in qrows(conn, "MATCH (c:LocationNode {type: 'County'}) "
                               "RETURN c.id ORDER BY c.id"):
        if tm.held_county_title(conn, pid, fcid) is None:
            foreign_county = fcid
            break
    if not foreign_county:
        foreign_county = "loc_probe_foreign_county"
        mkloc(conn, foreign_county, "Strange Shire", "County", blob={"wealth_mult": 1.0})
    fsrow = qone(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"c": foreign_county},
    )
    if fsrow:
        foreign_town = fsrow[0]
    else:
        foreign_town = "loc_probe_foreign_town"
        mkloc(conn, foreign_town, "Strangeford", "Settlement",
              parent=foreign_county, blob={"kind": "Town"})
    foreign_barracks = "loc_probe_foreign_barracks"
    foreign_room = "loc_probe_foreign_room"
    mkloc(conn, foreign_barracks, "City Barracks", "Structure",
          parent=foreign_town, blob={"charter_subcategory": "Barracks",
                                     "parent_settlement_id": foreign_town})
    mkloc(conn, foreign_room, "Guardroom", "Room", parent=foreign_barracks)
    mksoul(conn, "ch_probe_foreign_sgt", "Ranulf Sergeant",
           ["Resident", "Watch Sergeant"], foreign_room)

    live_locs = {}
    prev_get_locs = tick_engine._get_locations
    tick_engine._get_locations = lambda: live_locs

    def set_works(county_id, *keys):
        blob = dict(fw._county_blob(conn, county_id) or {})
        blob["works"] = {
            "active": None,
            "built": {k: {"condition": 100} for k in keys},
        }
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                     {"i": county_id, "b": json.dumps(blob)})

    def reset_companies():
        st = fe._load_state(conn)
        mil_map = st.setdefault("military", {})
        if held_tid in mil_map and isinstance(mil_map[held_tid], dict):
            mil_map[held_tid]["companies"] = []
            mil_map[held_tid]["company_seq"] = 0
        if top in mil_map and isinstance(mil_map[top], dict):
            mil_map[top]["companies"] = []
            mil_map[top]["company_seq"] = 0
        fe._save_state(conn, st)
        return fe._load_state(conn)

    def set_title_gold(tid, g):
        # F1: a yard company is paid from the WAR title's coffers (the book's title), so the
        # county's coffers and the war title's are set together.
        for t in {tid, tm.book_title(conn, tid)}:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                         {"t": t, "g": int(g)})

    try:
        conn.execute("MATCH (g:GameState) SET g.current_time = 720")
        set_works(held_county)
        reset_companies()
        set_title_gold(held_tid, 5000)

        # Ensure county store has arms crates so coin math is deterministic
        try:
            est = econ_m.load(conn)
            crec = (est.get("counties") or {}).get(held_county)
            if isinstance(crec, dict):
                crec.setdefault("stock", {})["arms_crate"] = 10.0
                econ_m.save(conn, est)
        except Exception:
            pass

        # ------------------------------------------------------------------ A
        print("A. _hire_options opt-in blocked options & /api/military/book default")
        fstate = fe._load_state(conn)
        def_opts = ma._hire_options(conn, held_tid, fstate, county_id=held_county)
        check("A1 default _hire_options omits blocked options when no war work stands",
              def_opts == [], str(def_opts))

        blk_opts = ma._hire_options(conn, held_tid, fstate,
                                    include_blocked=True, county_id=held_county)
        check("A2 opt-in include_blocked=True returns blocked options with why_not",
              len(blk_opts) > 0
              and all(o["blocked"] is True and o["ok"] is False
                      and o["reason"] == "no_work"
                      and isinstance(o["why_not"], str) and bool(o["why_not"])
                      for o in blk_opts),
              str(blk_opts)[:240])
        check("A3 blocked options include spears and bows at the town",
              {"spears", "bows"} <= {o["kind"] for o in blk_opts
                                     if o["home_loc"] == own_town},
              str(blk_opts)[:240])

        if top == held_tid:
            book_def = ma.build_book(conn)
            book_blk = ma.build_book(conn, include_blocked=True)
            check("A4 build_book() default omits blocked options while opt-in includes them",
                  book_def["muster"]["hire_options"] == []
                  and len(book_blk["muster"]["hire_options"]) > 0
                  and all("why_not" in o for o in book_blk["muster"]["hire_options"]),
                  str(book_def["muster"]["hire_options"]))

        # ------------------------------------------------------------------ B
        print("B. presence, county ownership, sergeant, and night gates")
        live_locs[pid] = own_town
        st_out = ma.muster_state(structure_id=own_barracks)
        rc_out = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="spears"))
        check("B1 outside the barracks -> state and recruit refused (not_here)",
              st_out["ok"] is False and st_out["here"] is False
              and st_out.get("not_here") is True
              and rc_out["ok"] is False and rc_out.get("not_here") is True,
              f"{st_out} / {rc_out}")

        live_locs[pid] = own_bakery
        st_bak = ma.muster_state(structure_id=own_bakery)
        check("B2 non-barracks town shop -> refused (not_barracks)",
              st_bak["ok"] is False and st_bak["here"] is False
              and st_bak.get("code") == "not_barracks",
              str(st_bak))

        live_locs[pid] = foreign_room
        st_for = ma.muster_state(structure_id=foreign_barracks)
        rc_for = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=foreign_barracks, kind="spears"))
        check("B3 foreign county barracks -> refused with reason, leaks no roll",
              st_for["ok"] is False and st_for["here"] is True
              and st_for["open"] is False and st_for["held"] is False
              and st_for["code"] == "not_your_county"
              and bool(st_for["reason"])
              and "companies" not in st_for and "hire_options" not in st_for
              and rc_for["ok"] is False and rc_for["code"] == "not_your_county"
              and bool(rc_for["reason"]),
              f"{st_for} / {rc_for}")

        # Own county barracks, sergeant walked out to town street (only Hand remains inside)
        live_locs[pid] = own_room
        live_locs[sgt_id] = own_town
        live_locs[hand_id] = own_room
        st_away = ma.muster_state(structure_id=own_barracks)
        rc_away = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="spears"))
        check("B4 sergeant away on the street (only hand inside) -> refused (no_sergeant)",
              st_away["ok"] is False and st_away["open"] is False
              and st_away["code"] == "no_sergeant"
              and rc_away["ok"] is False and rc_away["code"] == "no_sergeant",
              f"{st_away} / {rc_away}")

        # Sergeant dead even while inside -> refused
        live_locs[sgt_id] = own_room
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": sgt_id})
        st_dead = ma.muster_state(structure_id=own_barracks)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": sgt_id})
        check("B5 dead sergeant -> refused (no_sergeant)",
              st_dead["ok"] is False and st_dead["code"] == "no_sergeant",
              str(st_dead))

        # F27: a gaoled or outlawed sergeant, or one away on a journey, staffs no yard
        far_day = datetime.date(2100, 1, 1).toordinal()
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d",
                     {"c": sgt_id, "d": far_day})
        st_gaol = ma.muster_state(structure_id=own_barracks)
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": sgt_id})
        conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = true", {"c": sgt_id})
        st_out = ma.muster_state(structure_id=own_barracks)
        conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = false", {"c": sgt_id})
        check("B5b F27 a gaoled or an outlawed sergeant does not staff the yard (no_sergeant)",
              st_gaol["ok"] is False and st_gaol["code"] == "no_sergeant"
              and st_out["ok"] is False and st_out["code"] == "no_sergeant",
              f"{st_gaol.get('code')} / {st_out.get('code')}")

        # Household night -> refused
        conn.execute("MATCH (g:GameState) SET g.current_time = 60")
        st_night = ma.muster_state(structure_id=own_barracks)
        conn.execute("MATCH (g:GameState) SET g.current_time = 720")
        check("B6 household night -> refused (night)",
              st_night["ok"] is False and st_night["open"] is False
              and st_night["code"] == "night",
              str(st_night))

        # ------------------------------------------------------------------ C
        print("C. open yard before muster_yard built: shared county read & blocked why_not")
        st0 = ma.muster_state(structure_id=own_barracks)
        book0 = ma.build_book(conn)
        b_county0 = next((c for c in book0["muster"]["counties"]
                          if c["county_id"] == held_county), None)
        check("C1 open state succeeds inside own county's barracks with sergeant present",
              st0["ok"] is True and st0["here"] is True and st0["open"] is True
              and st0["held"] is True
              and st0["settlement_id"] == own_town
              and st0["sergeant"]["cid"] == sgt_id,
              str(st0)[:240])
        sg = st0.get("sergeant") or {}
        check("C1b F27 the sergeant is named through perceived_npc: an unmet one is a descriptor",
              "known" in sg and (sg["known"] or sg.get("name") != "Wat Sergeant"), str(sg))
        check("C2 county levy share & people match /api/military/book county row",
              b_county0 is not None
              and st0["county"]["people"] == b_county0["people"]
              and st0["county"]["adders"] == b_county0["adders"]
              and st0["levy_share"] == int(b_county0["people"]["shares"]["arms"])
              and st0["levy_pool"] == b_county0["people"]["levy_pool"],
              f"{st0.get('county')} vs {b_county0}")

        # Shift county levy target via military_api and verify both move identically
        orig_arms = int(st0["county"]["people"]["target"]["arms"])
        new_arms = 20 if orig_arms != 20 else 15
        act_res = ma.do_act(conn, ma.MilitaryActBody(
            action="set_target", county_id=held_county, pool="arms", pct=new_arms))
        st_shift = ma.muster_state(structure_id=own_barracks)
        book_shift = ma.build_book(conn)
        b_county_shift = next((c for c in book_shift["muster"]["counties"]
                               if c["county_id"] == held_county), None)
        check("C3 set_target updates /api/muster/state and /api/military/book identically",
              act_res["ok"] is True
              and st_shift["levy_target"] == b_county_shift["people"]["target"]["arms"]
              and st_shift["county"]["people"] == b_county_shift["people"],
              f"{st_shift.get('levy_target')} vs {b_county_shift}")

        check("C4 hire_options offer only muster_yard kinds (spears, bows) at settlement_id, blocked with why_not",
              [o["kind"] for o in st0["hire_options"]] == ["spears", "bows"]
              and all(o["home_loc"] == own_town and o["home_loc"] != own_barracks
                      and o["blocked"] is True and o["ok"] is False
                      and o["reason"] == "no_work" and bool(o["why_not"])
                      for o in st0["hire_options"]),
              str(st0["hire_options"]))

        rc_nowork = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="spears"))
        check("C5 recruit before muster_yard built refuses with no_work and human reason",
              rc_nowork["ok"] is False and rc_nowork["code"] == "no_work"
              and "war work" in rc_nowork["reason"],
              str(rc_nowork))

        # ------------------------------------------------------------------ D
        print("D. recruiting at parent Settlement, kinds guard, slots & coin why_not, no drill")
        set_works(held_county, "muster_yard", "stables")
        reset_companies()
        set_title_gold(held_tid, 5000)

        st1 = ma.muster_state(structure_id=own_barracks)
        check("D1 with muster_yard + stables built, spears & bows are unblocked and horse is still omitted",
              [o["kind"] for o in st1["hire_options"]] == ["spears", "bows"]
              and all(o["ok"] is True and o["blocked"] is False and o["why_not"] == ""
                      and o["home_loc"] == own_town
                      for o in st1["hire_options"])
              and st1["slots_free"] == 1,
              str(st1["hire_options"]))

        rc_horse = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="horse"))
        check("D2 recruit('horse') refused at town muster yard even when county has stables",
              rc_horse["ok"] is False and rc_horse["code"] == "not_muster_yard_kind",
              str(rc_horse))

        rc_ok = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="bows"))
        check("D3 recruit('bows') succeeds with parent Settlement id as home_loc (never structure_id)",
              rc_ok["ok"] is True
              and rc_ok["company"]["kind"] == "bows"
              and rc_ok["company"]["home_loc"] == own_town
              and rc_ok["company"]["home_loc"] != own_barracks,
              str(rc_ok))

        st2 = ma.muster_state(structure_id=own_barracks)
        check("D4 raised company appears in /api/muster/state companies and consumes the slot",
              len(st2["companies"]) == 1
              and st2["companies"][0]["id"] == rc_ok["company"]["id"]
              and st2["companies"][0]["home_loc"] == own_town
              and st2["slots_free"] == 0,
              str(st2["companies"]))
        if top == held_tid:
            book2 = ma.build_book(conn)
            check("D4b raised company also appears in /api/military/book companies",
                  any(c["id"] == rc_ok["company"]["id"]
                      for c in book2["muster"]["companies"]),
                  str(book2["muster"]["companies"]))

        check("D5 with slot full, hire_options report no_slot why_not and recruit refuses",
              all(o["blocked"] is True and o["reason"] == "no_slot" and bool(o["why_not"])
                  for o in st2["hire_options"])
              and ma.muster_recruit(ma.MusterRecruitBody(
                  structure_id=own_barracks, kind="spears"))["code"] == "no_slot",
              str(st2["hire_options"]))

        # Add a second slot via castle barracks work, drain coffers below wage, test short_coin
        set_works(held_county, "muster_yard", "barracks")
        set_title_gold(held_tid, 50)
        st3 = ma.muster_state(structure_id=own_barracks)
        rc_poor = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="spears"))
        check("D6 short coffers report short_coin why_not and recruit refuses",
              st3["slots_free"] == 1
              and all(o["blocked"] is True and o["reason"] == "short_coin"
                      and "coffers" in o["why_not"]
                      for o in st3["hire_options"])
              and rc_poor["ok"] is False and rc_poor["code"] == "short_coin",
              f"{st3['hire_options']} / {rc_poor}")

        check("D7 no drilling hook or XP field exists on town_muster",
              not hasattr(tm, "drill") and "drill_xp" not in st3)

        # ------------------------------------------------------------------ E
        print("E. a lord ABOVE the county (towns-m2m6 F1): one store, the war title's slots")
        from db import finance_military as fmil
        trow_top = qone(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top})
        big_tier = "Duke" if (trow_top and trow_top[0] == "Count") else "Emperor"
        duke = "ttl_probe_muster_duke"
        duke_cap = "loc_probe_muster_duke_cap"
        mkloc(conn, duke_cap, "Dukes Capital Shire", "County", blob={"wealth_mult": 1.0})
        probe_fixtures.create_full(conn, "TitleNode", {
            "id": duke, "name": "Probe Duchy", "tier": big_tier, "gold": 5000,
            "military_strength": 1})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": duke})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                     "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": duke, "l": duke_cap})
        st = fe._load_state(conn)
        for tid in (held_tid, top, duke):
            m = st.setdefault("military", {}).get(tid)
            if isinstance(m, dict):
                m["companies"] = []
        fe._save_state(conn, st)
        set_works(held_county, "muster_yard", "barracks")
        set_title_gold(held_tid, 5000)
        set_title_gold(duke, 5000)
        live_locs[pid] = own_room
        live_locs[sgt_id] = own_room
        _p2, top2, _k2 = we._player_war_title(conn)
        check("E0 the player's war title is now the title above the county",
              top2 == duke, f"{top2} vs {duke}")
        st_d = ma.muster_state(structure_id=own_barracks)
        total_slots = fmil.company_slots_free(
            conn, duke, fe._load_state(conn), county_id=held_county)[0]
        check("E1 the yard reports the slots of the war title (county works counted)",
              st_d["ok"] is True and st_d["title_id"] == duke
              and st_d["slots_free"] == total_slots and total_slots >= 1
              and all(o["ok"] is True for o in st_d["hire_options"]),
              f"{st_d.get('title_id')} slots {st_d.get('slots_free')}/{total_slots} "
              f"{st_d.get('hire_options')}")
        raised = []
        for _i in range(total_slots):
            r = ma.muster_recruit(ma.MusterRecruitBody(
                structure_id=own_barracks, kind="spears"))
            if not r["ok"]:
                break
            raised.append(r["company"]["id"])
        stz = fe._load_state(conn)
        in_duke = {c.get("id") for c in fmil._companies(stz, duke)}
        in_count = {c.get("id") for c in fmil._companies(stz, held_tid)}
        check("E2 yard companies land on the war title's book, not the county title's",
              len(raised) == total_slots and set(raised) == in_duke
              and not (set(raised) & in_count)
              and all(cid.startswith("co_" + duke) for cid in raised),
              f"{raised} duke={in_duke} count={in_count}")
        book_e = ma.build_book(conn)
        check("E3 the Military book (the war title's roster) shows them",
              set(raised) <= {c["id"] for c in book_e["muster"]["companies"]},
              str(book_e["muster"]["companies"])[:240])
        st_full = ma.muster_state(structure_id=own_barracks)
        rc_full = ma.muster_recruit(ma.MusterRecruitBody(
            structure_id=own_barracks, kind="spears"))
        check("E4 the slot cap holds on the war title (no_slot), yard and refusal agree",
              st_full["slots_free"] == 0 and rc_full["ok"] is False
              and rc_full["code"] == "no_slot"
              and all(o["reason"] == "no_slot" for o in st_full["hire_options"]),
              f"{st_full.get('slots_free')} {rc_full}")
        conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "DELETE r", {"c": pid, "t": duke})
    finally:
        tick_engine._get_locations = prev_get_locs


def main():
    print("=== town muster probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        conn.close()
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
