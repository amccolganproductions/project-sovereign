"""
justice_pardon_ui_probe.py - Case-File & Dungeon Pardon + Bounded Spectacle Prompt Awareness
(Epic 2.5 Wave 1b).

Run through the runner (pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe justice_pardon_ui_probe

Sections:
  A. Case-file pardon before dawn walk-out (condemned hanging -> released, judgement deed,
     execution cancelled, second pardon 400; justice_api roll rows carry pardonable_staged).
  B. Staged pillory & flogging metadata + pardon before noon vs 400 refusal after lash falls.
  C. Unauthorised pardon refusal (403 on sheriff's hanging in unheld county, 404 on missing case)
     vs county-lord prerogative in directly held county.
  D. Dungeon prisoner pardonable_staged metadata (both `prisoners` with PRISONER_OF and
     `sentenced` condemned cell holds, plus cleanup after pardon).
  E. Bounded 1-sentence spectacle grounding in `scene_context.py` (stocks, pillory, hanging
     walk-out, subject POV, indoor room in same town, priority cap when 2 live, absent in
     other town / before noon / after pardon / after expiry, <= 140 chars, zero quotes).
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from fastapi import HTTPException  # noqa: E402
import cases_api  # noqa: E402
import dungeon_api  # noqa: E402
import justice_api  # noqa: E402
import scene_context  # noqa: E402
import war_api  # noqa: E402
from db import deeds, dungeon, justice_engine as je, probe_fixtures  # noqa: E402
from db import public_justice as pj, punishments as pun, shire_session, world_paths  # noqa: E402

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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 389000


def _set_clock(conn, abs_min):
    d = datetime.date.fromordinal(max(1, int(abs_min) // 1440))
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(abs_min) % 1440})


def _soul(conn, cid, name, at=None, health=100):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(
        conn, "CREATE (c:Character {id: $id, name: $nm, gold: 0, health: $h})",
        {"id": cid, "nm": name, "h": int(health)})
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = false, c.dob = $dob",
                 {"id": cid, "dob": datetime.date(1030, 5, 1)})
    if at:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": at})


def _case(conn, key, crime, who, county, fort="", court="hall", state="accused", minted=0, pid=""):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    det = {"identified": True, "lord_told": int(minted or 1)}
    cid = je.mint_case(conn, key, crime, accused_id=who, accuser_id=pid, victim_id=pid,
                       fort_id=fort, county_id=county, court=court, state=state,
                       minted_minute=int(minted), detail=det)
    return je.case_of(conn, cid)


def _expect_http(fn, want_status):
    try:
        fn()
        return False, "no HTTPException raised"
    except HTTPException as exc:
        return exc.status_code == want_status, f"status={exc.status_code} detail={exc.detail}"


def _setup_world(conn):
    pid = pun._player_id(conn)
    held = pun.held_counties(conn, pid)
    my_cty = held[0] if held else ""
    my_town_r = pun._town_of(conn, my_cty) if my_cty else None
    my_town = my_town_r[0] if my_town_r else ""
    fort_r = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                  {"c": my_cty}) if my_cty else None
    fort = fort_r[0] if fort_r else ""
    other_cty, other_town = "", ""
    for (cty,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id"):
        if cty in held:
            continue
        t = pun._town_of(conn, cty)
        if t:
            other_cty, other_town = cty, t[0]
            break
    house_r = _one(conn, "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode) "
                         "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
                   {"t": my_town}) if my_town else None
    room_r = _one(conn, "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode)"
                        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                        "RETURN r.id ORDER BY r.id LIMIT 1", {"t": my_town}) if my_town else None
    return pid, my_cty, my_town, fort, other_cty, other_town, (house_r[0] if house_r else my_town), (room_r[0] if room_r else "")


def section_a(conn, pid, my_cty, fort, my_house):
    print("\nA. Case-file pardon before dawn walk-out (condemned hanging)")
    base = (_today_ord(conn) + 40) * 1440 + 10 * 60
    _set_clock(conn, base)
    _soul(conn, "jp_a_cond", "Aldred the Baker", at=my_house)
    c = _case(conn, "jp_a_hang", "murder", "jp_a_cond", my_cty, fort=fort, minted=base - 60, pid=pid)
    je.apply_doom(conn, c, "hang", by="lord", at_abs=base)
    c = je.case_of(conn, c["id"])
    ev_id = pun.exec_event_id(c["id"])
    dawn = pun._exec_row(conn, ev_id)["abs_minute"]

    # Before dawn walk-out: case file & justice roll both advertise pardonable_staged
    cf = cases_api.case_file(conn, pid, c["id"])
    check("A1 case_file surfaces pardonable_staged=True and exact label on case detail",
          bool(cf) and cf["case"].get("pardonable_staged") is True
          and cf["case"].get("pardon_label") == "Pardon the condemned",
          str(cf and cf.get("case")))
    row = justice_api._row(c)
    check("A2 justice_api._row surfaces pardonable_staged=True and exact label",
          row.get("pardonable_staged") is True and row.get("pardon_label") == "Pardon the condemned",
          str(row))
    past = justice_api.moot_past("", county_id=my_cty)
    prow = next((r for r in (past.get("cases") or []) if r["id"] == c["id"]), None)
    check("A3 moot_past carries pardonable_staged=True on condemned case",
          bool(prow) and prow.get("pardonable_staged") is True
          and prow.get("pardon_label") == "Pardon the condemned", str(prow))

    # Pardon via POST /api/cases/{case_id}/pardon before dawn walk-out
    res = cases_api.post_case_pardon(c["id"])
    gday = _one(conn, "MATCH (x:Character {id: 'jp_a_cond'}) RETURN coalesce(x.gaoled_until_day, 0)")[0]
    ev_after = pun._exec_row(conn, ev_id)
    c_after = je.case_of(conn, c["id"])
    jd = [r for r in _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $c "
                                 "RETURN d.id, d.facts ORDER BY d.id", {"c": c["id"]})
          if "doom:pardon" in (r[1] or "")]
    check("A4 POST /api/cases/{id}/pardon cancels execution, clears gaol, rewrites doom & mints judgement deed",
          res.get("ok") is True and res.get("doom") == "pardon"
          and ev_after["state"] == "pardoned" and int(gday) == 0
          and (c_after["detail_obj"].get("doom") or {}).get("kind") == "pardon"
          and bool(jd), f"res={res} ev={ev_after} gday={gday} jd={jd}")

    # Advancing past dawn must NOT hang the pardoned soul
    _set_clock(conn, dawn + 30)
    pun.run_due(conn, dawn + 30, locations={})
    check("A5 advancing past dawn does not execute pardoned prisoner",
          pun._alive(conn, "jp_a_cond"), "condemned died despite pardon")

    # Case file no longer offers pardon; second pardon returns 400
    cf2 = cases_api.case_file(conn, pid, c["id"])
    check("A6 case_file after pardon sets pardonable_staged=False and empty label",
          bool(cf2) and cf2["case"].get("pardonable_staged") is False
          and cf2["case"].get("pardon_label") == "", str(cf2 and cf2.get("case")))
    ok400, msg400 = _expect_http(lambda: cases_api.post_case_pardon(c["id"]), 400)
    check("A7 second pardon on already-pardoned case returns HTTP 400", ok400, msg400)


def section_b(conn, pid, my_cty, fort, my_house):
    print("\nB. Staged pillory & flogging pardon + post-flog refusal")
    base = (_today_ord(conn) + 55) * 1440 + 9 * 60
    _set_clock(conn, base)
    # Pillory (false_measure -> stocks)
    _soul(conn, "jp_b_pil", "Giles the Chandler", at=my_house)
    c_pil = _case(conn, "jp_b_pil", "false_measure", "jp_b_pil", my_cty, fort=fort, minted=base - 30, pid=pid)
    je.apply_doom(conn, c_pil, "stocks", by="lord", at_abs=base)
    cf_pil = cases_api.case_file(conn, pid, c_pil["id"])
    check("B1 staged pillory shows exact pillory pardon label on case_file",
          bool(cf_pil) and cf_pil["case"].get("pardonable_staged") is True
          and cf_pil["case"].get("pardon_label") == "Pardon — release from the pillory",
          str(cf_pil and cf_pil.get("case")))
    ev_pil = pun.staged_event_id(c_pil["id"])
    noon_pil = pj.get(conn, ev_pil)["start"]
    r_pil = cases_api.post_case_pardon(c_pil["id"])
    pj.fire_due(conn, noon_pil + 5, blocked=set(), locations={})
    check("B2 pardoning scheduled pillory prevents noon staging",
          r_pil.get("ok") is True and pun._exec_row(conn, ev_pil)["state"] == "pardoned"
          and not pun.in_stocks(conn, "jp_b_pil", noon_pil + 5), str(r_pil))

    # Flogging: pardonable before noon, refused 400 after noon
    _soul(conn, "jp_b_flg", "Hobb the Carter", at=my_house, health=90)
    c_flg = _case(conn, "jp_b_flg", "assault", "jp_b_flg", my_cty, fort=fort, minted=base - 20, pid=pid)
    je.apply_doom(conn, c_flg, "flog", by="lord", at_abs=base)
    cf_flg = cases_api.case_file(conn, pid, c_flg["id"])
    check("B3 staged flogging shows 'Pardon — remit the lash' before noon",
          bool(cf_flg) and cf_flg["case"].get("pardonable_staged") is True
          and cf_flg["case"].get("pardon_label") == "Pardon — remit the lash",
          str(cf_flg and cf_flg.get("case")))
    ev_flg = pun.staged_event_id(c_flg["id"])
    noon_flg = pj.get(conn, ev_flg)["start"]
    _set_clock(conn, noon_flg + 5)
    pj.fire_due(conn, noon_flg, blocked=set(), locations={})
    cf_flg2 = cases_api.case_file(conn, pid, c_flg["id"])
    ok_after, msg_after = _expect_http(lambda: cases_api.post_case_pardon(c_flg["id"]), 400)
    check("B4 flogging already carried out is not pardonable and returns HTTP 400",
          bool(cf_flg2) and cf_flg2["case"].get("pardonable_staged") is False and ok_after,
          f"{msg_after} cf={cf_flg2 and cf_flg2.get('case')}")

    # B5 regression (Blocker 2A): dead subject cannot be pardoned on condemned, staged stocks, or staged flog
    base2 = noon_flg + 1440
    _set_clock(conn, base2)
    _soul(conn, "jp_b_dead_h", "Dead Condemned", at=my_house)
    _soul(conn, "jp_b_dead_s", "Dead Stocked", at=my_house)
    _soul(conn, "jp_b_dead_f", "Dead Flogged", at=my_house)
    c_dh = _case(conn, "jp_b_dead_h", "murder", "jp_b_dead_h", my_cty, fort=fort, minted=base2 - 20, pid=pid)
    c_ds = _case(conn, "jp_b_dead_s", "theft", "jp_b_dead_s", my_cty, fort=fort, minted=base2 - 20, pid=pid)
    c_df = _case(conn, "jp_b_dead_f", "assault", "jp_b_dead_f", my_cty, fort=fort, minted=base2 - 20, pid=pid)
    je.apply_doom(conn, c_dh, "hang", by="lord", at_abs=base2)
    je.apply_doom(conn, c_ds, "stocks", by="lord", at_abs=base2)
    je.apply_doom(conn, c_df, "flog", by="lord", at_abs=base2)
    for dead_id in ("jp_b_dead_h", "jp_b_dead_s", "jp_b_dead_f"):
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_id})
    c_dh, c_ds, c_df = je.case_of(conn, c_dh["id"]), je.case_of(conn, c_ds["id"]), je.case_of(conn, c_df["id"])
    check("B5 dead subjects are refused by pardonable_for, is_pardonable_staged, apply_doom('pardon'), and pardon_case",
          pun.pardonable_for(conn, pid, "jp_b_dead_h", now_min=base2) is None
          and pun.pardonable_for(conn, pid, "jp_b_dead_s", now_min=base2) is None
          and pun.pardonable_for(conn, pid, "jp_b_dead_f", now_min=base2) is None
          and not pun.is_pardonable_staged(conn, c_ds, now_min=base2)
          and not pun.is_pardonable_staged(conn, c_df, now_min=base2)
          and not je.apply_doom(conn, c_dh, "pardon", by="lord", at_abs=base2).get("ok")
          and not je.apply_doom(conn, c_ds, "pardon", by="lord", at_abs=base2).get("ok")
          and not je.apply_doom(conn, c_df, "pardon", by="lord", at_abs=base2).get("ok")
          and not cases_api.pardon_case(conn, pid, c_dh["id"], now_min=base2).get("ok")
          and not cases_api.pardon_case(conn, pid, c_ds["id"], now_min=base2).get("ok")
          and pun._exec_row(conn, pun.exec_event_id(c_dh["id"]))["state"] == "scheduled",
          "dead soul was allowed to be pardoned")

    # B6 regression (Blocker 2B): pardoning a scheduled flogging must NOT wipe an unrelated active stocks term
    _soul(conn, "jp_b_dual", "Oswin the Dual", at=my_house)
    c_dual_s = _case(conn, "jp_b_dual_s", "theft", "jp_b_dual", my_cty, fort=fort, minted=base2 - 15, pid=pid)
    je.apply_doom(conn, c_dual_s, "stocks", by="lord", at_abs=base2)
    ev_ds = pun.staged_event_id(c_dual_s["id"])
    noon_ds = pj.get(conn, ev_ds)["start"]
    _set_clock(conn, noon_ds + 10)
    pj.fire_due(conn, noon_ds, blocked=set(), locations={})
    c_dual_f = _case(conn, "jp_b_dual_f", "assault", "jp_b_dual", my_cty, fort=fort, minted=noon_ds + 5, pid=pid)
    je.apply_doom(conn, c_dual_f, "flog", by="lord", at_abs=noon_ds + 10)
    r_df = je.apply_doom(conn, je.case_of(conn, c_dual_f["id"]), "pardon", by="lord", at_abs=noon_ds + 12)
    still_until = int(_one(conn, "MATCH (c:Character {id: 'jp_b_dual'}) RETURN coalesce(c.stocks_until_min, 0)")[0])
    check("B6 pardoning a scheduled flogging leaves an unrelated active stocks_until_min untouched",
          r_df.get("ok") is True and still_until > noon_ds + 12
          and pun.in_stocks(conn, "jp_b_dual", noon_ds + 12),
          f"r_df={r_df} still_until={still_until} now={noon_ds + 12}")


def section_c(conn, pid, my_cty, other_cty, other_town, my_house):
    print("\nC. Unauthorised pardon refusal (403/404) & county-lord prerogative")
    base = (_today_ord(conn) + 70) * 1440 + 10 * 60
    _set_clock(conn, base)
    ok404, msg404 = _expect_http(lambda: cases_api.post_case_pardon("case_nonexistent_999"), 404)
    check("C1 unknown case_id returns HTTP 404", ok404, msg404)

    if other_cty:
        shire_session.sheriff_of(conn, other_cty, create=True)
        _soul(conn, "jp_c_unheld", "Odo of Farshire", at=other_town)
        c_un = _case(conn, "jp_c_unheld", "murder", "jp_c_unheld", other_cty, court="shire",
                     state="bound_over", minted=base - 60)
        je.apply_doom(conn, c_un, "hang", by="shire", at_abs=base)
        st_un, lbl_un, _ = cases_api.pardon_status(conn, pid, je.case_of(conn, c_un["id"]), now_min=base + 5)
        ok403, msg403 = _expect_http(lambda: cases_api.post_case_pardon(c_un["id"]), 403)
        ev_un = pun._exec_row(conn, pun.exec_event_id(c_un["id"]))
        check("C2 sheriff hanging in UNHELD county returns 403 and stays scheduled",
              st_un is False and lbl_un == "" and ok403 and ev_un["state"] == "scheduled",
              f"{msg403} ev={ev_un}")

    # Sheriff hanging in player's DIRECTLY HELD county -> authorised via county-lord prerogative
    shire_session.sheriff_of(conn, my_cty, create=True)
    _soul(conn, "jp_c_held", "Wulfstan the Poacher", at=my_house)
    c_hl = _case(conn, "jp_c_held", "murder", "jp_c_held", my_cty, court="shire",
                 state="bound_over", minted=base - 50)
    je.apply_doom(conn, c_hl, "hang", by="shire", at_abs=base)
    r_hl = cases_api.post_case_pardon(c_hl["id"])
    check("C3 county-lord prerogative pardons sheriff hanging in directly held county",
          r_hl.get("ok") is True and pun._exec_row(conn, pun.exec_event_id(c_hl["id"]))["state"] == "pardoned",
          str(r_hl))


def section_d(conn, pid, my_cty, fort, my_house):
    print("\nD. Dungeon prisoner pardonable_staged metadata")
    base = (_today_ord(conn) + 85) * 1440 + 10 * 60
    _set_clock(conn, base)
    # D1: condemned without PRISONER_OF appears in view["sentenced"] with pardon fields
    _soul(conn, "jp_d_sent", "Brictric the Cutpurse", at=my_house)
    c_s = _case(conn, "jp_d_sent", "murder", "jp_d_sent", my_cty, fort=fort, minted=base - 40, pid=pid)
    je.apply_doom(conn, c_s, "hang", by="lord", at_abs=base)
    dv1 = dungeon_api.dungeon_view()
    srow = next((s for s in (dv1.get("sentenced") or []) if s["cid"] == "jp_d_sent"), None)
    check("D1 condemned cell hold appears in dungeon_view().sentenced with pardonable_staged metadata",
          bool(srow) and srow.get("pardonable_staged") is True
          and srow.get("pardon_case_id") == c_s["id"]
          and srow.get("pardon_label") == "Pardon the condemned", str(srow))
    cases_api.post_case_pardon(c_s["id"])
    dv1_after = dungeon_api.dungeon_view()
    check("D2 after pardon, condemned soul leaves dungeon_view().sentenced",
          not any(s["cid"] == "jp_d_sent" for s in (dv1_after.get("sentenced") or [])),
          str(dv1_after.get("sentenced")))

    # D3: PRISONER_OF captive with staged stocks/pillory vs plain captive
    _p, tops = dungeon.player_tops(conn)
    top = sorted(tops)[0] if tops else ""
    check("D3 player holds a top title for dungeon capture", bool(top), str(tops))
    if top:
        _soul(conn, "jp_d_cap", "Tostig the Smuggler", at=my_house)
        _soul(conn, "jp_d_plain", "Edric the Captive", at=my_house)
        day_ord = int(base) // 1440
        dungeon.capture(conn, "jp_d_cap", top, day_ord, "war")
        dungeon.capture(conn, "jp_d_plain", top, day_ord, "war")
        c_cap = _case(conn, "jp_d_cap", "smuggling", "jp_d_cap", my_cty, fort=fort, minted=base - 30, pid=pid)
        je.apply_doom(conn, c_cap, "stocks", by="lord", at_abs=base)
        dv2 = dungeon_api.dungeon_view()
        prow_cap = next((p for p in (dv2.get("prisoners") or []) if p["cid"] == "jp_d_cap"), None)
        prow_plain = next((p for p in (dv2.get("prisoners") or []) if p["cid"] == "jp_d_plain"), None)
        check("D4 PRISONER_OF row with staged pillory carries pardonable_staged=True, case_id, label",
              bool(prow_cap) and prow_cap.get("pardonable_staged") is True
              and prow_cap.get("pardon_case_id") == c_cap["id"]
              and prow_cap.get("pardon_label") == "Pardon — release from the pillory",
              str(prow_cap))
        check("D5 plain PRISONER_OF row without staged punishment has pardonable_staged=False",
              bool(prow_plain) and prow_plain.get("pardonable_staged") is False
              and prow_plain.get("pardon_case_id") == ""
              and prow_plain.get("pardon_label") == "", str(prow_plain))
        # Cleanup captures
        dungeon.release(conn, "jp_d_cap", "released", day_ord)
        dungeon.release(conn, "jp_d_plain", "released", day_ord)

        # D6 regression: pardoning a dungeon-held condemned prisoner via parley chip (apply_doom) clears PRISONER_OF
        _soul(conn, "jp_d_parley", "Wulf the Poacher", at=my_house)
        c_dp = _case(conn, "jp_d_parley", "murder", "jp_d_parley", my_cty, fort=fort, minted=base - 15, pid=pid)
        dungeon.capture(conn, "jp_d_parley", top, day_ord, "crime")
        dst = dungeon.load_state(conn)
        dst.setdefault("p", {}).setdefault("jp_d_parley", {})["case"] = c_dp["id"]
        dungeon.save_state(conn, dst)
        je.apply_doom(conn, c_dp, "hang", by="lord", at_abs=base)
        c_dp = je.case_of(conn, c_dp["id"])
        r_dp = je.apply_doom(conn, c_dp, "pardon", by="lord", at_abs=base + 10)
        check("D6 parley-chip pardon (apply_doom -> pardon_condemned) also clears PRISONER_OF hold",
              r_dp.get("ok") is True and dungeon.edge_of(conn, "jp_d_parley") is None,
              f"res={r_dp} edge={dungeon.edge_of(conn, 'jp_d_parley')}")


def _pj_lines(block):
    return [ln for ln in (block or "").splitlines() if "Public justice:" in ln]


def section_e(conn, pid, my_cty, my_town, other_town, my_house, my_room):
    print("\nE. Bounded 1-sentence spectacle prompt awareness (scene_context.py)")
    player = {"id": pid, "name": "Lord Tester", "is_noble": True}
    bystander = {"id": "jp_e_watch", "name": "Bystander"}
    base = (_today_ord(conn) + 110) * 1440 + 9 * 60
    _set_clock(conn, base)

    # Clear any pre-existing spectacles in this window
    sc_quiet = scene_context.build_scene_context(conn, player, {pid: my_town})
    blk_quiet = scene_context.scene_prompt_block(sc_quiet, player, bystander)
    check("E1 no active spectacle -> zero noise in scene_context and scene_prompt_block",
          sc_quiet.get("spectacle") is None and not _pj_lines(blk_quiet),
          f"spec={sc_quiet.get('spectacle')} lines={_pj_lines(blk_quiet)}")

    # Stage stocks and fire at market-day noon
    _soul(conn, "jp_e_st", "Wat the Miller", at=my_house)
    c_st = _case(conn, "jp_e_st", "theft", "jp_e_st", my_cty, minted=base - 20, pid=pid)
    je.apply_doom(conn, c_st, "stocks", by="lord", at_abs=base)
    ev_st = pun.staged_event_id(c_st["id"])
    noon = pj.get(conn, ev_st)["start"]

    # Before noon (scheduled, not live yet) -> absent
    _set_clock(conn, noon - 30)
    sc_pre = scene_context.build_scene_context(conn, player, {pid: my_town})
    check("E2 scheduled stocks before noon is not yet live (zero noise)",
          sc_pre.get("spectacle") is None and not _pj_lines(scene_context.scene_prompt_block(sc_pre, player, bystander)))

    # At noon + 15 after fire_due -> live stocks!
    _set_clock(conn, noon + 15)
    pj.fire_due(conn, noon, blocked=set(), locations={})
    sc_live = scene_context.build_scene_context(conn, player, {pid: my_town})
    blk_live = scene_context.scene_prompt_block(sc_live, player, bystander)
    lns = _pj_lines(blk_live)
    check("E3 live stocks on town street adds exactly 1 plain-prose sentence <= 140 chars, zero quotes",
          len(lns) == 1 and len(lns[0]) <= 140 and '"' not in lns[0]
          and "Wat the Miller" in lns[0] and "stocks" in lns[0]
          and lns[0].count(".") == 1, str(lns))

    # Subject POV when talking to the person in the stocks
    blk_subj = scene_context.scene_prompt_block(sc_live, player, {"id": "jp_e_st", "name": "Wat the Miller"})
    lns_subj = _pj_lines(blk_subj)
    check("E4 subject POV addresses the held soul as 'You are' (<= 140 chars)",
          len(lns_subj) == 1 and "You are currently set in the stocks" in lns_subj[0]
          and len(lns_subj[0]) <= 140, str(lns_subj))

    # Indoor room in the SAME town also gets the single grounding line
    if my_room:
        sc_in = scene_context.build_scene_context(conn, player, {pid: my_room})
        lns_in = _pj_lines(scene_context.scene_prompt_block(sc_in, player, bystander))
        check("E5 indoor room in the same town inherits the 1-sentence spectacle grounding",
              len(lns_in) == 1 and "Wat the Miller" in lns_in[0] and len(lns_in[0]) <= 140, str(lns_in))

    # Another town -> zero noise
    if other_town:
        sc_far = scene_context.build_scene_context(conn, player, {pid: other_town})
        check("E6 other town has zero spectacle grounding noise",
              sc_far.get("spectacle") is None and not _pj_lines(scene_context.scene_prompt_block(sc_far, player, bystander)))

    # Hanging walk-out overlapping with stocks -> still AT MOST ONE sentence, gallows takes priority
    _soul(conn, "jp_e_hg", "Hengist the Brigand", at=my_house)
    c_hg = _case(conn, "jp_e_hg", "murder", "jp_e_hg", my_cty, minted=base - 10, pid=pid)
    je.apply_doom(conn, c_hg, "hang", by="lord", at_abs=base)
    ev_hg = pun.exec_event_id(c_hg["id"])
    # Move hanging dawn to noon + 25 so walk-out [noon+5, noon+25) overlaps active stocks at noon+15
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.abs_minute = $m", {"id": ev_hg, "m": noon + 25})
    pj.bump()
    sc_both = scene_context.build_scene_context(conn, player, {pid: my_town})
    lns_both = _pj_lines(scene_context.scene_prompt_block(sc_both, player, bystander))
    check("E7 concurrent hanging walk-out + stocks still emits AT MOST ONE sentence (gallows wins, <= 140 chars)",
          len(lns_both) == 1 and "Hengist the Brigand" in lns_both[0]
          and "gallows" in lns_both[0] and len(lns_both[0]) <= 140, str(lns_both))

    # Pardoning both clears prompt grounding completely (zero noise)
    cases_api.post_case_pardon(c_hg["id"])
    cases_api.post_case_pardon(c_st["id"])
    sc_gone = scene_context.build_scene_context(conn, player, {pid: my_town})
    check("E8 after pardons, spectacle grounding disappears completely",
          sc_gone.get("spectacle") is None and not _pj_lines(scene_context.scene_prompt_block(sc_gone, player, bystander)),
          str(sc_gone.get("spectacle")))

    # Pillory spectacle renders "pillory" cleanly
    _soul(conn, "jp_e_pil", "Ralf the Mercer", at=my_house)
    c_p = _case(conn, "jp_e_pil", "false_measure", "jp_e_pil", my_cty, minted=noon + 100, pid=pid)
    je.apply_doom(conn, c_p, "stocks", by="lord", at_abs=noon + 100)
    ev_p = pun.staged_event_id(c_p["id"])
    noon_p = pj.get(conn, ev_p)["start"]
    _set_clock(conn, noon_p + 10)
    pj.fire_due(conn, noon_p, blocked=set(), locations={})
    sc_p = scene_context.build_scene_context(conn, player, {pid: my_town})
    lns_p = _pj_lines(scene_context.scene_prompt_block(sc_p, player, bystander))
    check("E9 active pillory renders 'set in the pillory' in <= 140 chars with zero quotes",
          len(lns_p) == 1 and "Ralf the Mercer" in lns_p[0] and "pillory" in lns_p[0]
          and '"' not in lns_p[0] and len(lns_p[0]) <= 140, str(lns_p))


def main():
    print("=== justice pardon UI & spectacle prompt probe (Epic 2.5 Wave 1b) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        try:
            deeds.configure(conn)
        except Exception:
            pass
        pun.ensure_schema(conn)
        cases_api.configure(conn)
        justice_api.configure(conn)
        war_api._conn = conn

        pid, my_cty, my_town, fort, other_cty, other_town, my_house, my_room = _setup_world(conn)
        check("world has player with directly held county and town",
              bool(pid and my_cty and my_town), f"pid={pid} cty={my_cty} town={my_town}")
        if not (pid and my_cty and my_town):
            return
        section_a(conn, pid, my_cty, fort, my_house)
        section_b(conn, pid, my_cty, fort, my_house)
        section_c(conn, pid, my_cty, other_cty, other_town, my_house)
        section_d(conn, pid, my_cty, fort, my_house)
        section_e(conn, pid, my_cty, my_town, other_town, my_house, my_room)
    finally:
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
