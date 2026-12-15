"""Commodities Wave 2 — Phase B3 probe (db/dearth_matter_probe.py).

Verifies:
1. Dearth matter & choices:
   - A held county in Dearth raises `dearth:{cid}` in `finance_matters.all_acute_matters`
     with all 5 motions (`econ_open_barn`, `econ_buy_grain`, `econ_forbid_export`,
     `econ_assize`, `econ_remit`) and presents them on the `matters.docket` card's
     `choices` (and verb choices).
2. `econ_open_barn`:
   - Moves up to 8 weeks of food need from the lord's barn into the county store in
     `EAT_ORDER` and records the `open_granary` deed when the county is in Dearth/Famine.
3. `econ_buy_grain`:
   - Buys up to 4 weeks of food need from the best-fed county within 3 road hops at
     its `price_d * 1.2`, paid from the title purse, and sets a 28-day `buy_grain` edict.
4. `econ_forbid_export`:
   - Sets a 56-day `forbid_export` edict and stops a merchant food run (`merchant_travel.sponsor`
     and `spawn_weekly`) from exporting food out of that county.
5. `econ_assize`:
   - Sets a 56-day `assize` edict, caps `econ.price_d(st, cid, "bread_batch")` at catalog
     base (12d), and halves bakery runs during `econ_step.week_step`.
6. `econ_remit`:
   - Sets a 90-day `remit` edict, lowers title unrest by 3, and causes `finance_engine._run_month`
     to skip that county's in-kind render (while NPC lords' non-remitted counties DO render
     in-kind into their barns).
7. Wrecks & `month_check`:
   - An open wreck on a held county raises `wreck:{wid}` with `econ_claim_wreck` and
     `econ_return_wreck`.
   - `econ_claim_wreck` moves food goods to the barn and non-food goods to the county store,
     records `claim_wreck`, and refuses a second claim/return.
   - `econ_return_wreck` restores goods to the `bound_for` port's county store and records
     `return_wreck`.
   - `econ_edicts.month_check` lapses open wrecks older than 30 days into the county store,
     records/spreads `hoard_in_dearth` (once per 180 days per lord in `deed_marks`), and
     flushes queued AI deeds from in-memory `econ_edicts.apply(..., econ_st=..., fin_state=...)`.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dearth_matter_probe
"""
import copy
import datetime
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


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main():
    work = tempfile.mkdtemp(prefix="dearth_matter_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "dearth_matter_probe"))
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


def run(conn):
    from db import council_session as cs
    from db import deeds
    from db import econ
    from db import econ_catalog as ec
    from db import econ_edicts
    from db import econ_step
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import finance_sweep as fsw
    from db import matters
    from db import merchant_travel as mt
    from db import purse

    d_ord, d = econ.world_date(conn)
    st = econ.load(conn)
    econ.ensure_seeded(conn, st, d_ord, d)
    econ.save(conn, st)

    pid = matters.player_id(conn)
    title = matters.lord_title(conn, pid)
    if not pid or not title:
        print("SKIP: player holds no title")
        return
    tid = title["id"]
    blobs = cs.fiscal_blobs(conn, tid)
    held_counties = sorted(blobs.keys())
    if not held_counties:
        print("SKIP: player title holds no county")
        return
    cid = held_counties[0]
    seat = fe._seat_fort(conn, tid)

    # ------------------------------------------------------------------
    # 1. Dearth county raises `dearth:{cid}` with 5 motions & docket choices
    # ------------------------------------------------------------------
    st = econ.load(conn)
    c_rec = econ.county(st, cid)
    c_rec["band"] = ec.BAND_DEARTH
    c_rec["band_since"] = d_ord - 35
    for g in list(c_rec["stock"]):
        if ec.is_food(g):
            c_rec["stock"][g] = 0.0
    econ.reprice_county(st, cid)
    econ.save(conn, st)

    fin_st = fe._load_state(conn)
    found = fmat.all_acute_matters(conn, fin_st, title, blobs, d_ord, include_claims=False)
    dearth_entries = [e for e in found if e[0] == f"dearth:{cid}"]
    expected_kinds = [
        "econ_open_barn",
        "econ_buy_grain",
        "econ_forbid_export",
        "econ_assize",
        "econ_remit",
    ]
    check(
        "1a. Dearth county raises dearth:{cid} with 5 structured motions",
        len(dearth_entries) == 1
        and len(dearth_entries[0]) >= 4
        and [m["kind"] for m in dearth_entries[0][3]] == expected_kinds
        and all(m["args"] == {"county_id": cid} for m in dearth_entries[0][3]),
        f"dearth_entries={dearth_entries}",
    )

    dk = matters.docket(conn, pid)
    dcard = next((m for m in dk if m["id"] == f"fiscal:{tid}:dearth:{cid}"), None)
    dec_verb = next((v for v in (dcard or {}).get("verbs", []) if v["id"] == "decree"), None)
    check(
        "1b. Docket card for dearth:{cid} presents the 5 motions as choices",
        dcard is not None
        and [c["id"] for c in (dcard.get("choices") or [])] == expected_kinds
        and dec_verb is not None
        and [c["id"] for c in (dec_verb.get("choices") or [])] == expected_kinds,
        f"dcard={dcard}",
    )

    # ------------------------------------------------------------------
    # 2. `econ_open_barn` moves food from barn to county store and records `open_granary`
    # ------------------------------------------------------------------
    st = econ.load(conn)
    b = econ.barn(st, seat)
    b.clear()
    b["grain_sack"] = 80.0
    b["cattle_head"] = 10.0
    barn_before_pd = econ.barn_food_pd(st, seat)
    store_before_pd = econ.food_pd(econ.county(st, cid)["stock"])
    econ.save(conn, st)

    act_open = matters.act(conn, pid, f"fiscal:{tid}:dearth:{cid}", "decree",
                           {"choice": "econ_open_barn"})
    st = econ.load(conn)
    barn_after_pd = econ.barn_food_pd(st, seat)
    store_after_pd = econ.food_pd(econ.county(st, cid)["stock"])
    actor_deeds = deeds.deeds_of(conn, pid, limit=50)
    has_open_deed = any(dd.get("kind") == "open_granary" for dd in actor_deeds)
    check(
        "2. econ_open_barn moves food from barn to county store and records open_granary",
        bool(act_open.get("ok"))
        and barn_after_pd < barn_before_pd
        and store_after_pd > store_before_pd
        and (barn_before_pd - barn_after_pd) == (store_after_pd - store_before_pd)
        and has_open_deed,
        f"act={act_open}, barn={barn_before_pd}->{barn_after_pd}, store={store_before_pd}->{store_after_pd}, has_deed={has_open_deed}",
    )

    # ------------------------------------------------------------------
    # 3. `econ_buy_grain` moves grain from best-fed neighbor within 3 hops, costs coin, sets edict
    # ------------------------------------------------------------------
    hops = (mt.hop_table(conn).get("hops") or {}).get(cid) or {}
    reach = [other for other, h in sorted(hops.items()) if 0 < h <= 3 and other != cid]
    src_cid = reach[0] if reach else next((c for c in sorted(st["counties"]) if c != cid), cid)

    st = econ.load(conn)
    # Drain cid food again and stock src_cid richly
    for g in list(econ.county(st, cid)["stock"]):
        if ec.is_food(g):
            econ.county(st, cid)["stock"][g] = 0.0
    econ.county(st, cid)["band"] = ec.BAND_DEARTH
    econ.reprice_county(st, cid)

    econ.give(st, src_cid, "grain_sack", 1500.0)
    econ.county(st, src_cid)["band"] = ec.BAND_PLENTY
    econ.reprice_county(st, src_cid)
    src_grain_before = float(econ.county(st, src_cid)["stock"].get("grain_sack", 0.0))
    econ.save(conn, st)

    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": tid})
    # The buy pays from the RICHER of this title and the lord's top title
    # (econ_edicts econ_buy_grain, chosen_payer): watch every chest he holds.
    held_tids = [r[0] for r in conn.execute(
        "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id",
        {"p": pid}).get_all()] or [tid]
    gold_before = sum(purse.balance(conn, ("title", x)) for x in held_tids)

    res_buy = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_buy_grain", "args": {"county_id": cid}},
        by="decree",
    )
    st = econ.load(conn)
    src_grain_after = float(econ.county(st, src_cid)["stock"].get("grain_sack", 0.0))
    dst_grain_after = float(econ.county(st, cid)["stock"].get("grain_sack", 0.0))
    gold_after = sum(purse.balance(conn, ("title", x)) for x in held_tids)
    check(
        "3. econ_buy_grain moves grain from neighbor, costs coin, and sets 28-day buy_grain edict",
        bool(res_buy.get("ok"))
        and dst_grain_after > 0.0
        and src_grain_after < src_grain_before
        and abs((src_grain_before - src_grain_after) - dst_grain_after) < 1e-5
        and gold_after < gold_before
        and econ.edict_active(st, cid, "buy_grain", d_ord)
        and econ.edict_active(st, cid, "buy_grain", d_ord + 27)
        and not econ.edict_active(st, cid, "buy_grain", d_ord + 28),
        f"res_buy={res_buy}, dst={dst_grain_after}, src={src_grain_before}->{src_grain_after}, gold={gold_before}->{gold_after}",
    )

    # ------------------------------------------------------------------
    # 4. `econ_forbid_export` sets 56-day edict and blocks merchant food run out of cid
    # ------------------------------------------------------------------
    res_forbid = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_forbid_export", "args": {"county_id": cid}},
        by="decree",
    )
    st = econ.load(conn)
    # Give cid a large grain surplus so it would otherwise export grain_sack
    econ.give(st, cid, "grain_sack", 2000.0)
    econ.save(conn, st)

    # Find or verify a market in cid for merchant_travel.sponsor
    mkt_rows = _rows(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(m:LocationNode {type: 'Structure'}) "
        "WHERE m.name CONTAINS 'Market' RETURN m.id ORDER BY m.id LIMIT 1",
        {"c": cid},
    )
    sponsor_blocked = True
    if mkt_rows:
        mkt_id = mkt_rows[0][0]
        sp_res = mt.sponsor(conn, pid, mkt_id, "grain_sack")
        sponsor_blocked = (not sp_res.get("ok")) and sp_res.get("reason") == "forbid_export"

    # Also test spawn_weekly: no spawned train may export a food good out of cid
    st = econ.load(conn)
    # spawn_weekly returns trip ids; the rows are in GameState.journeys and
    # their origin is cargo["origin_county"]
    spawned = mt.spawn_weekly(conn, fe._load_state(conn), d_ord // 7 + 50, d_ord, econ=st)
    new_ids = {str(s) for s in (spawned or []) if isinstance(s, str)}
    rows_now = [j for j in mt._journeys(conn)
                if j.get("kind") == "merchant_run"
                and (not new_ids or str(j.get("trip_id")) in new_ids)]
    bad_food_export = [
        tr for tr in rows_now
        if (tr.get("cargo") or {}).get("origin_county") == cid
        and ec.is_food((tr.get("cargo") or {}).get("good", ""))
    ]
    check(
        "4. econ_forbid_export sets 56-day edict and stops merchant food export from county",
        bool(res_forbid.get("ok"))
        and econ.edict_active(st, cid, "forbid_export", d_ord)
        and econ.edict_active(st, cid, "forbid_export", d_ord + 55)
        and not econ.edict_active(st, cid, "forbid_export", d_ord + 56)
        and sponsor_blocked
        and not bad_food_export,
        f"res_forbid={res_forbid}, sponsor_blocked={sponsor_blocked}, bad_food_export={bad_food_export}",
    )

    # ------------------------------------------------------------------
    # 5. `econ_assize` sets 56-day edict, caps bread_batch at base (12d), halves bakery run
    # ------------------------------------------------------------------
    st = econ.load(conn)
    c_rec = econ.county(st, cid)
    c_rec["stock"]["bread_batch"] = 0.0
    c_rec["price"]["bread_batch"] = 2.5
    st["last_day"] = d_ord
    uncapped_bread_d = econ.price_d(st, cid, "bread_batch")
    econ.save(conn, st)

    res_assize = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_assize", "args": {"county_id": cid}},
        by="decree",
    )
    st = econ.load(conn)
    st["last_day"] = d_ord
    capped_bread_d = econ.price_d(st, cid, "bread_batch")

    # Verify bakery output is halved under assize vs without assize
    c_rec = econ.county(st, cid)
    c_rec["industries"] = [{"kind": "bakery", "site_id": "probe_bakery", "level": 1,
                            "master_cid": pid, "worked": 6, "vacant_since": 0}]
    c_rec["stock"]["flour_sack"] = 50.0
    c_rec["stock"]["bread_batch"] = 0.0
    # week_step(conn, st, people, d_ord, d): people = manpower's county records
    from db import manpower as _mp
    _mst = _mp.load_state(conn)
    st_no_assize = copy.deepcopy(st)
    (st_no_assize.get("edicts") or {}).pop(cid, None)
    econ_step.week_step(conn, st_no_assize, _mst.get("counties") or {}, d_ord, d)
    bread_made_normal = float(((econ.county(st_no_assize, cid).get("flow") or {})
                               .get("bread_batch") or [0.0, 0.0])[0])
    econ_step.week_step(conn, st, _mst.get("counties") or {}, d_ord, d)
    # flow is {good: [made, used]} (econ_step week_step)
    bread_made_assize = float(((econ.county(st, cid).get("flow") or {})
                               .get("bread_batch") or [0.0, 0.0])[0])
    check(
        "5. econ_assize sets 56-day edict, caps bread_batch price at 12d, and halves bakery output",
        bool(res_assize.get("ok"))
        and uncapped_bread_d > ec.good_base_d("bread_batch")
        and capped_bread_d == ec.good_base_d("bread_batch")
        and bread_made_normal > 0.0
        and abs(bread_made_assize - round(bread_made_normal * ec.ASSIZE_BAKERY_MULT, 2)) < 1e-5,
        f"uncapped={uncapped_bread_d}, capped={capped_bread_d}, normal={bread_made_normal}, bread_made_assize={bread_made_assize}",
    )

    # ------------------------------------------------------------------
    # 6. `econ_remit` lowers unrest by 3, sets 90-day edict, and skips in-kind render
    #    (while NPC lords' non-remitted counties DO render in-kind into their barns)
    # ------------------------------------------------------------------
    fin_st = fe._load_state(conn)
    fin_st.setdefault("unrest", {})[tid] = 40
    fe._save_state(conn, fin_st)

    res_remit = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_remit", "args": {"county_id": cid}},
        by="decree",
    )
    fin_st = fe._load_state(conn)
    unrest_after = int((fin_st.get("unrest") or {}).get(tid, 0))

    # Prepare a fresh month strike for _run_month: give cid grain, set remit on all player counties,
    # and restock the player's barn (emptied in test #2) so emergency grain buys do not mask remit.
    st = econ.load(conn)
    for pcid in held_counties:
        econ.set_edict(st, pcid, "remit", d_ord + 120)
        econ.give(st, pcid, "grain_sack", 200.0)
    if seat:
        econ.barn_give(st, seat, "grain_sack", 120.0)
    # Pick an NPC Count title with a county and stock it with grain so its barn receives in-kind render
    npc_row = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
        "-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'})"
        "-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) "
        "WHERE NOT ('Player' IN h.roles) "
        "RETURN t.id, h.id, c.id, f.id ORDER BY t.id LIMIT 1",
    )
    npc_tid, npc_hid, npc_cid, npc_fort = npc_row[0] if npc_row else ("", "", "", "")
    if npc_cid and npc_fort:
        econ.give(st, npc_cid, "grain_sack", 400.0)
        st.get("barns", {}).pop(npc_fort, None)

    next_m = datetime.date(d.year + (1 if d.month == 12 else 0),
                           1 if d.month == 12 else d.month + 1, 1)
    next_m_ord = next_m.toordinal()
    player_grain_before_m = float(econ.county(st, cid)["stock"].get("grain_sack", 0.0))
    npc_grain_before_m = float(econ.county(st, npc_cid)["stock"].get("grain_sack", 0.0)) if npc_cid else 0.0

    fe._run_month(conn, next_m, next_m_ord, [], fin_st, econ=st)
    player_grain_after_m = float(econ.county(st, cid)["stock"].get("grain_sack", 0.0))
    npc_grain_after_m = float(econ.county(st, npc_cid)["stock"].get("grain_sack", 0.0)) if npc_cid else 0.0
    npc_barn_pd = econ.barn_food_pd(st, npc_fort) if npc_fort else 0

    check(
        "6a. econ_remit lowers unrest by 3, sets 90-day edict, and skips county in-kind render",
        bool(res_remit.get("ok"))
        and unrest_after == 37
        and econ.edict_active(st, cid, "remit", d_ord + 89)
        and abs(player_grain_after_m - player_grain_before_m) < 1e-5,
        f"res_remit={res_remit}, unrest={unrest_after}, grain={player_grain_before_m}->{player_grain_after_m}",
    )
    check(
        "6b. NPC lords' in-kind render moves food from county store into NPC seat barn",
        bool(npc_fort)
        and npc_grain_after_m < npc_grain_before_m
        and npc_fort in (st.get("barns") or {})
        and npc_barn_pd > 0,
        f"npc_fort={npc_fort}, npc_grain={npc_grain_before_m}->{npc_grain_after_m}, npc_barn_pd={npc_barn_pd}",
    )

    # ------------------------------------------------------------------
    # 7. Wrecks: claim once, return to bound_for port, lapse after 30d, hoard_in_dearth & AI queue
    # ------------------------------------------------------------------
    st = econ.load(conn)
    st.setdefault("wrecks", {})["wreck_claim_1"] = {
        "county": cid,
        "goods": {"grain_sack": 12.0, "wine_cask": 4.0},
        "day": d_ord - 2,
        "owner_title": "",
        "bound_for": "",
        "status": "open",
    }
    st["wrecks"]["wreck_return_1"] = {
        "county": cid,
        "goods": {"wool_sack": 8.0},
        "day": d_ord - 3,
        "owner_title": "",
        "bound_for": "",
        "status": "open",
    }
    st["wrecks"]["wreck_old_1"] = {
        "county": cid,
        "goods": {"iron_bar": 6.0},
        "day": d_ord - 35,
        "owner_title": "",
        "bound_for": "",
        "status": "open",
    }
    econ.save(conn, st)

    found_w = fmat.all_acute_matters(conn, fin_st, title, blobs, d_ord, include_claims=False)
    wreck_keys = [e[0] for e in found_w if str(e[0]).startswith("wreck:")]
    check(
        "7a. Open non-lapsed wrecks on held county raise wreck:{wid} with claim and return motions",
        "wreck:wreck_claim_1" in wreck_keys
        and "wreck:wreck_return_1" in wreck_keys
        and "wreck:wreck_old_1" not in wreck_keys,
        f"wreck_keys={wreck_keys}",
    )

    st = econ.load(conn)
    barn_grain_before = float(econ.barn(st, seat).get("grain_sack", 0.0))
    store_wine_before = float(econ.county(st, cid)["stock"].get("wine_cask", 0.0))
    res_claim1 = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_claim_wreck", "args": {"wreck_id": "wreck_claim_1"}},
        by="decree",
    )
    res_claim2 = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_claim_wreck", "args": {"wreck_id": "wreck_claim_1"}},
        by="decree",
    )
    st = econ.load(conn)
    barn_grain_after = float(econ.barn(st, seat).get("grain_sack", 0.0))
    store_wine_after = float(econ.county(st, cid)["stock"].get("wine_cask", 0.0))
    has_claim_deed = any(dd.get("kind") == "claim_wreck" for dd in deeds.deeds_of(conn, pid, limit=50))
    check(
        "7b. econ_claim_wreck moves food to barn, non-food to store, records claim_wreck, refuses second claim",
        bool(res_claim1.get("ok"))
        and not bool(res_claim2.get("ok"))
        and abs((barn_grain_after - barn_grain_before) - 12.0) < 1e-5
        and abs((store_wine_after - store_wine_before) - 4.0) < 1e-5
        and has_claim_deed,
        f"claim1={res_claim1}, claim2={res_claim2}, barn_grain={barn_grain_before}->{barn_grain_after}, wine={store_wine_before}->{store_wine_after}",
    )

    wool_before = float(econ.county(st, cid)["stock"].get("wool_sack", 0.0))
    res_ret = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_return_wreck", "args": {"wreck_id": "wreck_return_1"}},
        by="decree",
    )
    st = econ.load(conn)
    wool_after = float(econ.county(st, cid)["stock"].get("wool_sack", 0.0))
    has_ret_deed = any(dd.get("kind") == "return_wreck" for dd in deeds.deeds_of(conn, pid, limit=50))
    check(
        "7c. econ_return_wreck restores cargo to store and records return_wreck",
        bool(res_ret.get("ok"))
        and abs((wool_after - wool_before) - 8.0) < 1e-5
        and has_ret_deed,
        f"res_ret={res_ret}, wool={wool_before}->{wool_after}, has_ret_deed={has_ret_deed}",
    )

    # Test month_check: lapses wreck_old_1 (>30d), records hoard_in_dearth when barn > 12w household need
    # and no open_barn in 60d, and flushes queued AI deeds from in-memory apply
    st = econ.load(conn)
    iron_before = float(econ.county(st, cid)["stock"].get("iron_bar", 0.0))
    econ.barn(st, seat)["grain_sack"] = 500.0
    econ.county(st, cid)["band"] = ec.BAND_DEARTH
    econ.county(st, cid)["band_since"] = d_ord - 35
    st["deed_marks"] = {}

    # Also test in-memory AI apply queuing a deed without saving
    if npc_tid and npc_hid and npc_cid and npc_fort:
        econ.barn(st, npc_fort)["grain_sack"] = 200.0
        econ.county(st, npc_cid)["band"] = ec.BAND_DEARTH
        econ.county(st, npc_cid)["band_since"] = d_ord - 35
        ai_apply = econ_edicts.apply(
            conn, fe, npc_hid, npc_tid,
            {"kind": "econ_open_barn", "args": {"county_id": npc_cid}},
            by="ai", econ_st=st, fin_state=fin_st,
        )
    else:
        ai_apply = {"ok": True}

    mc_out = econ_edicts.month_check(conn, st, fin_st, d)
    mc_out_second = econ_edicts.month_check(conn, st, fin_st, d)
    iron_after = float(econ.county(st, cid)["stock"].get("iron_bar", 0.0))
    has_hoard_deed = any(dd.get("kind") == "hoard_in_dearth" for dd in deeds.deeds_of(conn, pid, limit=50))
    npc_has_open_deed = (
        any(dd.get("kind") == "open_granary" for dd in deeds.deeds_of(conn, npc_hid, limit=50))
        if npc_hid else True
    )
    check(
        "7d. month_check lapses >30d wreck, records hoard_in_dearth once per 180d, and flushes AI deed queue",
        abs((iron_after - iron_before) - 6.0) < 1e-5
        and st["wrecks"]["wreck_old_1"]["status"] == "lapsed"
        and any(pid in str(hd) for hd in (mc_out.get("hoard_deeds") or []))
        and not (mc_out_second.get("hoard_deeds") or [])
        and has_hoard_deed
        and bool(ai_apply.get("ok"))
        and npc_has_open_deed,
        f"mc_out={mc_out}, mc_out_second={mc_out_second}, iron={iron_before}->{iron_after}, has_hoard={has_hoard_deed}, npc_open={npc_has_open_deed}",
    )

    # ------------------------------------------------------------------
    # 8. Review fixes F03, F04, F05
    # ------------------------------------------------------------------
    # 8a (F03): Repeated forbid_export / assize / remit refused while active
    # (remit does not lower unrest again), card choices disabled with why_not,
    # and open_barn disabled when barn holds < 25 person-days of food.
    st = econ.load(conn)
    c_rec = econ.county(st, cid)
    c_rec["band"] = ec.BAND_DEARTH
    c_rec["band_since"] = d_ord - 35
    econ.set_edict(st, cid, "forbid_export", d_ord + 30)
    econ.set_edict(st, cid, "assize", d_ord + 30)
    econ.set_edict(st, cid, "remit", d_ord + 30)
    econ.barn(st, seat).clear()
    econ.save(conn, st)

    fin_st = fe._load_state(conn)
    fin_st.setdefault("unrest", {})[tid] = 40
    fe._save_state(conn, fin_st)

    dup_forbid = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_forbid_export", "args": {"county_id": cid}},
        by="decree",
    )
    dup_assize = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_assize", "args": {"county_id": cid}},
        by="decree",
    )
    dup_remit = fsw.apply_decision(
        conn, fe, pid, tid,
        {"kind": "econ_remit", "args": {"county_id": cid}},
        by="decree",
    )
    unrest_after_dup = int((fe._load_state(conn).get("unrest") or {}).get(tid, 0))
    matters.bump_epoch()
    dk_f03 = matters.docket(conn, pid)
    dcard_f03 = next((m for m in dk_f03 if m["id"] == f"fiscal:{tid}:dearth:{cid}"), None)
    ch_map = {c["id"]: c for c in (dcard_f03 or {}).get("choices") or []}
    check(
        "8a. (F03) Active forbid_export/assize/remit refused on re-decree, disabled on card, and open_barn disabled when barn < 25 pd",
        not bool(dup_forbid.get("ok"))
        and "already stands in" in str(dup_forbid.get("reason") or "")
        and not bool(dup_assize.get("ok"))
        and "already stands in" in str(dup_assize.get("reason") or "")
        and not bool(dup_remit.get("ok"))
        and "already stands in" in str(dup_remit.get("reason") or "")
        and unrest_after_dup == 40
        and ch_map.get("econ_forbid_export", {}).get("enabled") is False
        and "already stands in" in str(ch_map.get("econ_forbid_export", {}).get("why_not") or "")
        and ch_map.get("econ_assize", {}).get("enabled") is False
        and ch_map.get("econ_remit", {}).get("enabled") is False
        and ch_map.get("econ_open_barn", {}).get("enabled") is False
        and "no food to spare" in str(ch_map.get("econ_open_barn", {}).get("why_not") or ""),
        f"dup_forbid={dup_forbid}, dup_assize={dup_assize}, dup_remit={dup_remit}, unrest={unrest_after_dup}, ch_map={ch_map}",
    )

    # 8b (F04): econ_buy_grain respects 3-hop bound when hop table is populated,
    # never buys more than seller's surplus above Enough need, and recomputes seller band.
    import math
    ht_all = (mt.hop_table(conn) or {}).get("hops")
    orig_cid_hops = dict((ht_all or {}).get(cid) or {}) if isinstance(ht_all, dict) else None
    far_cid_8b = (
        next((other for other, h in sorted(hops.items()) if h > 3 and other not in (cid, src_cid)), "")
        or next((c for c in sorted(st["counties"]) if c not in (cid, src_cid)), "")
    )
    try:
        if isinstance(ht_all, dict):
            patched_hops = dict(orig_cid_hops or {})
            patched_hops[src_cid] = min(3, max(1, int(patched_hops.get(src_cid) or 1)))
            if far_cid_8b:
                patched_hops[far_cid_8b] = max(4, int(patched_hops.get(far_cid_8b) or 5))
            ht_all[cid] = patched_hops

        st = econ.load(conn)
        for other_cid, oc in st["counties"].items():
            for g in list(oc["stock"]):
                if ec.is_food(g):
                    oc["stock"][g] = 0.0
            oc["band"] = ec.BAND_DEARTH   # emptied of food: nothing to spare
        if far_cid_8b:
            econ.give(st, far_cid_8b, "grain_sack", 5000.0)
            econ.county(st, far_cid_8b)["band"] = ec.BAND_PLENTY
        econ.save(conn, st)

        no_nbr_buy = fsw.apply_decision(
            conn, fe, pid, tid,
            {"kind": "econ_buy_grain", "args": {"county_id": cid}},
            by="decree",
        )

        # Now give src_cid (within 3 hops) Enough threshold + 2 sacks (50 pd surplus)
        st = econ.load(conn)
        if far_cid_8b:
            econ.county(st, far_cid_8b)["stock"]["grain_sack"] = 0.0
            econ.county(st, far_cid_8b)["band"] = ec.BAND_DEARTH
        src_rec = econ.county(st, src_cid)
        for g in list(src_rec["stock"]):
            if ec.is_food(g):
                src_rec["stock"][g] = 0.0
        people_src = int(econ._county_meta(st, src_cid)[0])   # (total, arms, has_sea)
        need_src_pd = ec.weekly_food_need(people_src) * max(1.0, ec.weeks_to_harvest(d))
        enough_pd = float(math.ceil(need_src_pd - 1e-9))
        enough_sacks = math.ceil((enough_pd / 25.0) * 100.0 - 1e-9) / 100.0
        src_rec["stock"]["grain_sack"] = round(enough_sacks + 2.0, 2)
        src_rec["band"] = ec.BAND_PLENTY
        econ.reprice_county(st, src_cid)
        econ.county(st, cid)["stock"]["grain_sack"] = 0.0
        econ.county(st, cid)["band"] = ec.BAND_DEARTH
        econ.save(conn, st)

        capped_buy = fsw.apply_decision(
            conn, fe, pid, tid,
            {"kind": "econ_buy_grain", "args": {"county_id": cid}},
            by="decree",
        )
    finally:
        if isinstance(ht_all, dict) and orig_cid_hops is not None:
            ht_all[cid] = orig_cid_hops

    st = econ.load(conn)
    bought_u = float(econ.county(st, cid)["stock"].get("grain_sack", 0.0))
    src_food_after_pd = econ.food_pd(econ.county(st, src_cid)["stock"])
    src_band_after = econ.band_of(st, src_cid)
    check(
        "8b. (F04) econ_buy_grain refuses >3-hop seller, caps purchase at seller Enough surplus, and recomputes seller band",
        (not far_cid_8b or (not bool(no_nbr_buy.get("ok"))
                            and no_nbr_buy.get("reason") == "No neighbouring county has grain to spare."))
        and bool(capped_buy.get("ok"))
        and 0.0 < bought_u <= 2.0 + 1e-5
        and src_food_after_pd >= need_src_pd - 1e-5
        and src_band_after == ec.BAND_ENOUGH,
        f"no_nbr_buy={no_nbr_buy}, capped_buy={capped_buy}, bought_u={bought_u}, src_pd={src_food_after_pd}/{need_src_pd}, src_band={src_band_after}",
    )

    # 8c (F05): Multi-motion card matches non-first tabled choices in build, _adapt_agenda,
    # _apply_recs, and finance_matters.acute_matter.
    from db import council_recs as cr
    st = econ.load(conn)
    econ.county(st, cid)["band"] = ec.BAND_DEARTH
    econ.county(st, cid)["band_since"] = d_ord - 35
    st.setdefault("wrecks", {})["wreck_f05"] = {
        "county": cid,
        "goods": {"wool_sack": 6.0},
        "day": d_ord - 1,
        "owner_title": "",
        "bound_for": "",
        "status": "open",
    }
    econ.save(conn, st)

    fin_st = fe._load_state(conn)
    fin_st["agenda"] = {tid: []}
    fe._save_state(conn, fin_st)
    matters.bump_epoch()

    # Table non-first choice on dearth via matters.act, and non-first choice on wreck by motion key
    tbl_dearth = matters.act(
        conn, pid, f"fiscal:{tid}:dearth:{cid}", "table",
        {"choice": "econ_buy_grain"},
    )
    tbl_wreck = matters.table(
        conn, tid, "", "econ_return_wreck", {"wreck_id": "wreck_f05"}, d_ord,
    )
    # File a pending council recommendation for the non-first wreck motion (without matter_id)
    rec_key = matters.motion_key("econ_return_wreck", {"wreck_id": "wreck_f05"})
    cr.add(conn, tid, {
        "key": rec_key,
        "matter_id": "",
        "motion": {"kind": "econ_return_wreck", "args": {"wreck_id": "wreck_f05"},
                   "line": "restore the wreck to its merchants"},
        "verdict": "carried",
        "votes": {pid: "for"},
        "sat_abs": d_ord * 1440,
        "delivered": True,
    })
    matters.bump_epoch()

    dk_f05 = matters.docket(conn, pid)
    dcard_f05 = next((m for m in dk_f05 if m["id"] == f"fiscal:{tid}:dearth:{cid}"), None)
    wcard_f05 = next((m for m in dk_f05 if m["id"] == f"fiscal:{tid}:wreck:wreck_f05"), None)
    dup_agenda_cards = [
        m for m in dk_f05
        if m.get("source") == "agenda"
        and (m.get("motion") or {}).get("kind") in ("econ_buy_grain", "econ_return_wreck")
    ]
    acute_f05 = fmat.acute_matter(conn, fe._load_state(conn), title, blobs, d_ord)
    check(
        "8c. (F05) Non-first tabled choices & recs match multi-motion cards and acute_matter returns tabled motion",
        bool(tbl_dearth.get("ok"))
        and bool(tbl_wreck.get("ok"))
        and dcard_f05 is not None
        and dcard_f05.get("tabled") is True
        and (dcard_f05.get("motion") or {}).get("kind") == "econ_buy_grain"
        and wcard_f05 is not None
        and wcard_f05.get("tabled") is True
        and (wcard_f05.get("motion") or {}).get("kind") == "econ_return_wreck"
        and wcard_f05.get("council_rec") is not None
        and not dup_agenda_cards
        and acute_f05 is not None
        and (acute_f05.get("motion") or {}).get("kind") == "econ_buy_grain",
        f"tbl_dearth={tbl_dearth}, tbl_wreck={tbl_wreck}, dcard_mot={(dcard_f05 or {}).get('motion')}, wcard_mot={(wcard_f05 or {}).get('motion')}, wcard_rec={(wcard_f05 or {}).get('council_rec')}, dup={dup_agenda_cards}, acute={acute_f05}",
    )


if __name__ == "__main__":
    sys.exit(main())
