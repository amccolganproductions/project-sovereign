"""Commodities Waves 2–5 — Phase B4 probe (db/market_crimes_probe.py).

Verifies:
1. Crime registration across all touch points:
   - justice_model.CRIMES has forestalling, false_measure, smuggling (class 'theft').
   - deed_catalog.CATALOG, deeds.KINDS, deeds.CASE_KINDS, deeds.law_of,
     deeds.render_secret, deeds.render_known, deed_catalog.REACTIONS.
   - virtues.DEED_VIRTUES entries for all three crimes.
   - moot_prompts.DOOM_WORDS stub entries present.
   - justice_engine.dooms_for and drama_actions._hall_case support all three.
2. market_crimes.weekly mechanics:
   - forestalling: greedy merchant in a Lean/Dearth/Famine county records a
     forestalling deed and opens an accused hall CaseNode; Enough/Plenty skips.
   - false_measure: greedy bound industry master records a false_measure deed
     and opens an accused hall CaseNode; false_measure_chance < forestall_chance.
   - smuggling (RV F10): cog_log entry with customs_d > 0 or exempt=True is
     ignored; customs_d == 0 and not exempt records a smuggling deed and opens
     an accused hall CaseNode.
   - Cap: at most 2 crimes per week realm-wide, idempotent within the same week.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe market_crimes_probe
"""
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


def run(conn):
    import moot_prompts as mp
    from db import (
        deed_catalog,
        deeds,
        drama_actions as da,
        econ,
        econ_catalog as ec,
        justice_engine as je,
        justice_model as jm,
        market_crimes as mc,
        virtues as V,
    )

    # ---- 1. Static touch points ----
    for k in mc.MARKET_CRIMES:
        spec = jm.spec_or_none(k)
        check(f"1. justice_model.CRIMES has {k}",
              spec is not None and spec.get("class") == "theft"
              and int(spec.get("bot") or 0) > 0 and int(spec.get("wite") or 0) > 0,
              str(spec))
        check(f"1. deed_catalog.CATALOG & CASE_KINDS has {k}",
              k in deed_catalog.CATALOG and deeds.CASE_KINDS.get(k) == k
              and k in deed_catalog.REACTIONS,
              f"in_cat={k in deed_catalog.CATALOG}, case={deeds.CASE_KINDS.get(k)}")
        ck, forum = deeds.law_of(conn, k)
        check(f"1. deeds.law_of({k}) -> ({k}, 'secular')",
              (ck, forum) == (k, "secular"), f"got {(ck, forum)}")
        check(f"1. virtues.DEED_VIRTUES has non-empty betrays for {k}",
              k in V.DEED_VIRTUES and bool(V.DEED_VIRTUES[k][1]),
              str(V.DEED_VIRTUES.get(k)))
        # DOOM_WORDS is keyed by DOOM (bot, wite, gaol...), not by crime: the
        # market crimes take the theft dooms, which already have their words
        check(f"1. no crime-keyed DOOM_WORDS entry for {k} (dooms carry the words)",
              k not in mp.DOOM_WORDS, str(mp.DOOM_WORDS.get(k)))

    check("1. false_measure_chance is rarer than forestall_chance for greedy souls",
          all(0 < mc.false_measure_chance(g) < mc.forestall_chance(g)
              for g in (25, 40, 60, 80)),
          f"fm={mc.false_measure_chance(50)} vs fs={mc.forestall_chance(50)}")

    # ---- 2. Pick test counties and living non-player commoners ----
    w_ord, w_date = econ.world_date(conn)
    st = econ.load(conn)
    econ.ensure_seeded(conn, st, today_ord=w_ord, d=w_date)

    # Prefer the player's own county for cty1 so _hall_case (which gates on the
    # player judging that fort's moot and being told of the case) can be tested
    # directly on it.
    player_county_rows = _rows(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
        "(c:LocationNode {type: 'County'}) "
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
        "WHERE 'Player' IN h.roles "
        "RETURN c.id, h.id ORDER BY c.id LIMIT 1",
    )
    other_county_rows = _rows(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
        "(c:LocationNode {type: 'County'}) "
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
        "WHERE NOT ('Player' IN h.roles) "
        "RETURN c.id, h.id ORDER BY c.id LIMIT 2",
    )
    county_rows = player_county_rows + other_county_rows
    check("2. found seated counties for crime tests", len(county_rows) >= 2, str(county_rows))
    if len(county_rows) < 2:
        return
    cty1, lord1 = county_rows[0][0], county_rows[0][1]
    cty2, lord2 = county_rows[1][0], county_rows[1][1]

    # True commoners: coalesce(c.is_noble, false) = false and holding no TitleNode
    # (set difference in Python per Kuzu Law 1; justice_engine._is_noble checks
    # c.is_noble and HOLDS_TITLE, routing nobles to 'shire' and commoners to 'hall').
    titled = {
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id ORDER BY c.id",
        )
    }
    commoners = [
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_noble, false) = false "
            "AND NOT ('Player' IN c.roles) "
            "AND c.id <> $l1 AND c.id <> $l2 "
            "RETURN c.id ORDER BY c.id LIMIT 30",
            {"l1": lord1, "l2": lord2},
        )
        if r[0] not in titled
    ]
    check("2. found living commoners for crime tests", len(commoners) >= 5, str(len(commoners)))
    if len(commoners) < 5:
        return

    # Make our 5 test actors deterministically greedy (Greedy + Embezzler + Callous -> greed 100)
    # and ensure they start free of gaol, outlawry, or pre-existing open cases.
    je.configure(conn)
    for cid in commoners[:5]:
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.visible_traits = ['Greedy', 'Callous', 'Ambitious'], "
            "c.hidden_traits = ['Embezzler'], c.values = ['Greedy'], "
            "c.gaoled_until_day = 0, c.outlawed = false",
            {"id": cid},
        )
    conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id IN $ids SET k.state = 'settled'",
        {"ids": commoners[:5]},
    )

    merch_cid, master_cid, smug_cid, extra1_cid, extra2_cid = commoners[:5]

    # Pick a week index where h01 rolls pass for merch_cid and master_cid
    base_day = max(70, int(w_ord))
    forestall_day = base_day
    for w_try in range(20, 60):
        if mc.h01("forestalling", cty1, merch_cid, w_try) < mc.forestall_chance(100):
            forestall_day = w_try * 7
            break

    false_m_day = forestall_day + 70
    for w_try in range(60, 120):
        if mc.h01("false_measure", cty1, master_cid, w_try) < mc.false_measure_chance(100):
            false_m_day = w_try * 7
            break

    # ---- 3. Forestalling test ----
    econ_fs = {
        "counties": {
            cty1: {"band": ec.BAND_ENOUGH, "industries": []},
        },
        "merchants": {cty1: [merch_cid]},
        "cog_log": [],
        "deed_marks": {},
    }
    res_enough = mc.weekly(conn, econ_fs, {}, forestall_day)
    check("3. forestalling does not fire in Enough band",
          res_enough["count"] == 0, str(res_enough))

    econ_fs["counties"][cty1]["band"] = ec.BAND_LEAN
    res_lean = mc.weekly(conn, econ_fs, {}, forestall_day)
    check("3. forestalling fires for greedy merchant in Lean county",
          res_lean["count"] == 1 and res_lean["crimes"][0]["kind"] == "forestalling",
          str(res_lean))
    if res_lean["crimes"]:
        c_info = res_lean["crimes"][0]
        case_node = je.case_of(conn, c_info["case"])
        check("3. forestalling opens an accused hall CaseNode with lord as victim",
              case_node is not None and case_node["crime"] == "forestalling"
              and case_node["state"] == "accused" and case_node["court"] == "hall"
              and case_node["victim_id"] == lord1,
              str(case_node))
        dooms = je.dooms_for(case_node, conn=conn)
        check("3. dooms_for(forestalling) offers theft-class dooms",
              "doom_bot" in dooms and "doom_wite" in dooms and "doom_gaol" in dooms,
              str(dooms))
        deed_row = deeds.get(conn, c_info["deed"])
        now_m = int(case_node.get("minted_minute") or 0) + 60
        check("3. forestalling deed renders secret and known lines",
              bool(deed_row and deeds.render_secret(conn, merch_cid, deed_row))
              and bool(deeds.render_known(conn, lord1, deed_row, "told", now_m)),
              str(deed_row))
        from db import moot_session as ms
        ms.dismiss_justice(conn, lord1)
        je.mark_lord_told(conn, c_info["case"], now_m)
        found_hall = da._hall_case(conn, merch_cid, c_info["fort_id"], True, player_id=lord1)
        check("3. drama_actions._hall_case finds forestalling case",
              found_hall is not None and found_hall["id"] == c_info["case"],
              str(found_hall))

    # ---- 4. False measure test ----
    econ_fm = {
        "counties": {
            cty1: {
                "band": ec.BAND_PLENTY,
                "industries": [{"kind": "bakery", "master_cid": master_cid, "vacant_since": 0}],
            },
        },
        "merchants": {},
        "cog_log": [],
        "deed_marks": {},
    }
    res_fm = mc.weekly(conn, econ_fm, {}, false_m_day)
    check("4. false_measure fires for greedy bound industry master",
          res_fm["count"] == 1 and res_fm["crimes"][0]["kind"] == "false_measure",
          str(res_fm))
    if res_fm["crimes"]:
        c_info = res_fm["crimes"][0]
        case_node = je.case_of(conn, c_info["case"])
        check("4. false_measure opens an accused hall CaseNode",
              case_node is not None and case_node["crime"] == "false_measure"
              and case_node["state"] == "accused" and case_node["court"] == "hall",
              str(case_node))
        deed_row = deeds.get(conn, c_info["deed"])
        now_m = int(case_node.get("minted_minute") or 0) + 60
        check("4. false_measure deed renders secret and known lines",
              bool(deed_row and deeds.render_secret(conn, master_cid, deed_row))
              and bool(deeds.render_known(conn, lord1, deed_row, "told", now_m)),
              str(deed_row))

    # ---- 5. Smuggling & Review RV F10 (customs_d == 0 and not exempt) ----
    smug_day = false_m_day + 70
    econ_sm = {
        "counties": {cty2: {"band": ec.BAND_PLENTY, "industries": []}},
        "merchants": {},
        "cog_log": [
            # Paid customs -> NOT smuggling
            {"cog_id": "cog_paid", "master": smug_cid, "port_county": cty2,
             "customs_d": 25, "day": smug_day},
            # Exempt (charter waiver) -> NOT smuggling
            {"cog_id": "cog_exempt", "master": smug_cid, "port_county": cty2,
             "customs_d": 0, "exempt": True, "day": smug_day},
        ],
        "deed_marks": {},
    }
    res_sm_none = mc.weekly(conn, econ_sm, {}, smug_day)
    check("5. RV F10: paid customs or exempt cog_log entries never trigger smuggling",
          res_sm_none["count"] == 0, str(res_sm_none))

    econ_sm["cog_log"].append({
        "cog_id": "cog_smug",
        "master": smug_cid,
        "port_county": cty2,
        "customs_d": 0,
        "exempt": False,
        "day": smug_day,
    })
    res_sm = mc.weekly(conn, econ_sm, {}, smug_day)
    check("5. smuggling fires when customs_d == 0 and not exempt",
          res_sm["count"] == 1 and res_sm["crimes"][0]["kind"] == "smuggling",
          str(res_sm))
    if res_sm["crimes"]:
        c_info = res_sm["crimes"][0]
        case_node = je.case_of(conn, c_info["case"])
        check("5. smuggling opens an accused hall CaseNode",
              case_node is not None and case_node["crime"] == "smuggling"
              and case_node["state"] == "accused" and case_node["victim_id"] == lord2,
              str(case_node))
        deed_row = deeds.get(conn, c_info["deed"])
        now_m = int(case_node.get("minted_minute") or 0) + 60
        check("5. smuggling deed renders secret and known lines",
              bool(deed_row and deeds.render_secret(conn, smug_cid, deed_row))
              and bool(deeds.render_known(conn, lord2, deed_row, "told", now_m)),
              str(deed_row))

    # ---- 6. Weekly realm-wide cap (at most 2 crimes a week) ----
    # Settle smug_cid's case from section 5 so all 3 smugglers are eligible to test the cap.
    conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id = $id SET k.state = 'settled'",
        {"id": smug_cid},
    )
    cap_day = smug_day + 70
    econ_cap = {
        "counties": {
            cty1: {"band": ec.BAND_DEARTH, "industries": []},
            cty2: {"band": ec.BAND_FAMINE, "industries": []},
        },
        "merchants": {},
        "cog_log": [
            {"cog_id": "cog_c1", "master": smug_cid, "port_county": cty1,
             "customs_d": 0, "day": cap_day},
            {"cog_id": "cog_c2", "master": extra1_cid, "port_county": cty1,
             "customs_d": 0, "day": cap_day},
            {"cog_id": "cog_c3", "master": extra2_cid, "port_county": cty2,
             "customs_d": 0, "day": cap_day},
        ],
        "deed_marks": {},
    }
    res_cap1 = mc.weekly(conn, econ_cap, {}, cap_day)
    res_cap2 = mc.weekly(conn, econ_cap, {}, cap_day + 1)
    check("6. weekly cap limits realm-wide market crimes to at most 2 per week",
          res_cap1["count"] == 2 and res_cap2["count"] == 0,
          f"first={res_cap1['count']}, second_in_same_week={res_cap2['count']}")

    # ---- 7. Review F06 fixes: gaoled, outlawed, open-case exclusion, 4-week cooldown, rotated walk ----
    conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id IN $ids SET k.state = 'settled'",
        {"ids": commoners[:5]},
    )

    f06_week = (cap_day // 7) + 10
    for w_try in range(f06_week, f06_week + 120):
        if all(
            mc.h01("forestalling", cty1, merch_cid, w_try + dw) < mc.forestall_chance(100)
            for dw in range(6)
        ):
            f06_week = w_try
            break
    f06_day = f06_week * 7

    econ_f06 = {
        "counties": {cty1: {"band": ec.BAND_DEARTH, "industries": []}},
        "merchants": {cty1: [merch_cid]},
        "cog_log": [],
        "deed_marks": {},
    }

    # 7a. Gaoled soul (gaoled_until_day > today) is excluded
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d",
        {"id": merch_cid, "d": f06_day + 5},
    )
    res_gaoled = mc.weekly(conn, econ_f06, {}, f06_day)
    check("7a. F06: gaoled soul (gaoled_until_day > today) is excluded from market crimes",
          res_gaoled["count"] == 0
          and merch_cid not in mc._filter_alive_non_player(conn, [merch_cid], f06_day),
          str(res_gaoled))
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0",
        {"id": merch_cid},
    )

    # 7b. Outlawed soul (outlawed = true) is excluded
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.outlawed = true",
        {"id": merch_cid},
    )
    res_outlawed = mc.weekly(conn, econ_f06, {}, f06_day)
    check("7b. F06: outlawed soul (outlawed = true) is excluded from market crimes",
          res_outlawed["count"] == 0
          and merch_cid not in mc._filter_alive_non_player(conn, [merch_cid], f06_day),
          str(res_outlawed))
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.outlawed = false",
        {"id": merch_cid},
    )

    # 7c. Soul with an open CaseNode already is excluded (no stacking cases)
    res_open_mint = mc.weekly(conn, econ_f06, {}, f06_day)
    open_day = (f06_week + 5) * 7
    econ_open_only = {
        "counties": {cty1: {"band": ec.BAND_DEARTH, "industries": []}},
        "merchants": {cty1: [merch_cid]},
        "cog_log": [],
        "deed_marks": {},
    }
    res_while_accused = mc.weekly(conn, econ_open_only, {}, open_day)
    check("7c. F06: soul with an open CaseNode is excluded from committing another crime",
          res_open_mint["count"] == 1
          and res_while_accused["count"] == 0
          and merch_cid not in mc._filter_alive_non_player(conn, [merch_cid], open_day),
          f"mint={res_open_mint['count']}, while_accused={res_while_accused['count']}")

    # Settle the open case so only the 4-week cooldown in econ_f06["deed_marks"] blocks merch_cid
    conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id = $id SET k.state = 'settled'",
        {"id": merch_cid},
    )
    res_cd_w1 = mc.weekly(conn, econ_f06, {}, f06_day + 7)
    res_cd_w2 = mc.weekly(conn, econ_f06, {}, f06_day + 14)
    res_cd_w3 = mc.weekly(conn, econ_f06, {}, f06_day + 21)
    res_cd_w4 = mc.weekly(conn, econ_f06, {}, f06_day + 28)
    check("7d. F06: 4-week cooldown in deed_marks blocks crimes for 3 weeks and expires at week 4",
          econ_f06["deed_marks"].get(f"market_crime:cooldown:{merch_cid}") == f06_day + 28
          and res_cd_w1["count"] == 0
          and res_cd_w2["count"] == 0
          and res_cd_w3["count"] == 0
          and res_cd_w4["count"] == 1,
          f"w1={res_cd_w1['count']}, w2={res_cd_w2['count']}, "
          f"w3={res_cd_w3['count']}, w4={res_cd_w4['count']}")
    conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id = $id SET k.state = 'settled'",
        {"id": merch_cid},
    )

    # 7e. County walk rotates non-player counties by h01(week) offset while prioritizing player counties
    all_ctys = sorted(st.get("counties", {}).keys())
    rot_ctys = sorted(c for c in all_ctys if c != cty1)[:3]
    if len(rot_ctys) < 3:
        cty3 = county_rows[2][0] if len(county_rows) >= 3 else next(
            (c for c in all_ctys if c not in (cty1, cty2)), cty2
        )
        rot_ctys = sorted({cty1, cty2, cty3})
    seen_first = {mc._rotate_counties(rot_ctys, w)[0] for w in range(1, 40)}
    rot_week = f06_week + 20
    for w_try in range(f06_week + 20, f06_week + 200):
        if int(mc.h01(w_try) * len(rot_ctys)) % len(rot_ctys) == len(rot_ctys) - 1 and all(
            mc.h01("forestalling", c, m, w_try) < mc.forestall_chance(100)
            for c, m in zip(rot_ctys, (merch_cid, extra1_cid, extra2_cid))
        ):
            rot_week = w_try
            break
    econ_rot = {
        "counties": {c: {"band": ec.BAND_DEARTH, "industries": []} for c in rot_ctys},
        "merchants": {
            c: [m] for c, m in zip(rot_ctys, (merch_cid, extra1_cid, extra2_cid))
        },
        "cog_log": [],
        "deed_marks": {},
    }
    res_rot = mc.weekly(conn, econ_rot, {}, rot_week * 7)
    check("7e. F06: county walk rotates by h01(week) offset so last sorted county is reached first",
          seen_first == set(rot_ctys)
          and res_rot["count"] == min(mc.MAX_WEEKLY_CRIMES, len(rot_ctys))
          and bool(res_rot["crimes"])
          and res_rot["crimes"][0]["county"] == rot_ctys[-1],
          f"seen_first={seen_first}, first_crime={res_rot['crimes'][0] if res_rot['crimes'] else None}")


def main():
    work = tempfile.mkdtemp(prefix="market_crimes_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "market_crimes_probe"))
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


if __name__ == "__main__":
    sys.exit(main())
