"""church_session_probe.py - Physical Church Court (OI-3322(4)) probe.
Run: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe church_session_probe"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import moot_prompts as mp  # noqa: E402
import parley_session as ps  # noqa: E402
from db import church_court as cc, church_session as cs, clergy_gen  # noqa: E402
from db import death_engine, deeds, justice_engine as je, probe_fixtures  # noqa: E402
from db import religion_mechanics as rm, world_paths  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out

_one = lambda conn, q, p=None: (_rows(conn, q, p) or [None])[0]

def _soul(conn, cid, gold=400, piety=40):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g})", {"id": cid, "g": int(gold)})
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = ['Resident'], c.piety = $p, c.excommunicated = false", {"id": cid, "p": int(piety)})

def _clear(conn, county):
    conn.execute("MATCH (k:CaseNode) WHERE k.court = 'church' AND k.county_id = $c DELETE k", {"c": county})

def _sunday(conn, ahead=40):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = (row[0].toordinal() if row and row[0] else 389000) + ahead
    return next(d + k for k in range(7) if cc.is_church_day(d + k))

def _ensure_church_room(conn, county):
    seat = cc.seat_of(conn, county)
    if not seat or not seat.get("settlement_id"): return None
    struct = seat.get("structure_id") or ""
    if not struct:
        struct, sub = f"probe_cs_church_{county}", ("Cathedral" if seat.get("kind") == "City" else "Church")
        conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": struct})
        conn.execute(
            "CREATE (b:LocationNode {id: $id, name: 'St Jude Church', type: 'Building', x: 0.0, y: 0.0, "
            "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 20.0, height: 20.0, z_level: 0, "
            "polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: '', title: ''})",
            {"id": struct, "b": json.dumps({"charter_subcategory": sub})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)",
                     {"s": seat["settlement_id"], "b": struct})
    r = _one(conn, "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"s": struct})
    if r: return r[0]
    rid = f"probe_cs_nave_{county}"
    conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": rid})
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'Church Nave', type: 'Room', x: 0.0, y: 0.0, elevation: 0.0, "
        "local_x: 0.0, local_y: 0.0, width: 15.0, height: 15.0, z_level: 0, polygon: '', footprint: '', "
        "blob: $b, visual_buildings: '', visual_roads: '', title: ''})",
        {"id": rid, "b": json.dumps({"room_role": "sanctuary"})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)", {"s": struct, "r": rid})
    return rid

def _mkcase(conn, tag, crime, accused, county, minute, accuser="", detail=None):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{tag}"})
    return je.mint_case(conn, tag, crime, accused, accuser_id=accuser, county_id=county,
                        minted_minute=int(minute), court="church", state="accused", detail=detail or {})

def main():
    print("=== church session probe (OI-3322(4)) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn); deeds.configure(conn); death_engine.ensure_schema(conn)
        rm.ensure_schema(conn); clergy_gen.ensure_church_clergy(conn)
        pid = (_one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0]
        counties = [c for (c,) in _rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'County' RETURN l.id ORDER BY l.id") if cc.head_of(conn, c)]
        check("world has player and forum county", bool(pid and counties), f"{pid} {counties[:2]}")
        if not (pid and counties): return
        county, other = counties[0], (counties[1] if len(counties) > 1 else counties[0])
        room, other_room = _ensure_church_room(conn, county), _ensure_church_room(conn, other)
        sun, sun_mid = _sunday(conn), _sunday(conn) * 1440 + 11 * 60
        _clear(conn, county); _clear(conn, other)
        for s in ("probe_cs_kin", "probe_cs_acc", "probe_cs_far"): _soul(conn, s, gold=500, piety=40)
        conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: 'probe_cs_kin'}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"p": pid})

        print("\nA. on_pressed sealed church_summons")
        k_self = _mkcase(conn, "cs_a1", "adultery", pid, county, (sun - 2) * 1440, accuser="probe_cs_acc")
        s1, s1_dup = cs.on_pressed(conn, k_self, day=sun), cs.on_pressed(conn, k_self, day=sun)
        k_kin = _mkcase(conn, "cs_a2", "fornication", "probe_cs_kin", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        s2 = cs.on_pressed(conn, k_kin, day=sun)
        k_far = _mkcase(conn, "cs_a3", "fornication", "probe_cs_far", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        s3 = cs.on_pressed(conn, k_far, day=sun)
        check("player & kin get sealed summons once; unrelated NPC gets none",
              bool(s1 and s1["letter"]) and s1_dup is None and bool(s2 and s2["letter"]) and s3 is None, f"{s1} {s1_dup} {s2} {s3}")
        from db import calendar_view as cv, post_engine as pe
        seat0 = cc.seat_of(conn, county) or {}
        trow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": seat0.get("settlement_id") or ""}) if seat0.get("settlement_id") else None
        tname = (trow[0] if trow else "") or ""
        lbl0 = cs.seat_place_label(conn, seat0)
        lt1 = pe.load_letter(conn, s1["letter"]) if s1 and s1.get("letter") else {}
        check("regression: church summons letter and seat_place_label include town name",
              bool(tname) and tname in lbl0 and tname in (lt1.get("body") or ""),
              f"town={tname!r} lbl={lbl0!r} body={(lt1.get('body') or '')!r}")
        import datetime as _dt
        p_seat = cv._seat(conn, pid)
        use_county = p_seat["county_id"] if (p_seat.get("county_id") and cc.head_of(conn, p_seat["county_id"])) else county
        p_cseat = cc.seat_of(conn, use_county) or {}
        ptrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": p_cseat.get("settlement_id") or ""}) if p_cseat.get("settlement_id") else None
        ptname = (ptrow[0] if ptrow else "") or ""
        sun_iso = _dt.date.fromordinal(sun).isoformat()
        _orig_seat = cv._seat
        if use_county != p_seat.get("county_id"):
            cv._seat = lambda _c, _p: {"fort_id": p_seat.get("fort_id") or "", "fort_name": p_seat.get("fort_name") or "", "county_id": use_county}
        try:
            mv = cv.month_view(conn, pid, sun_iso, 1)
            dv = cv.day_view(conn, pid, sun_iso)
        finally:
            cv._seat = _orig_seat
        me = next((e for e in mv["days"][0]["entries"] if e.get("kind") == "church_court"), None)
        de_row = next((r for r in dv["rows"] if r.get("kind") == "church_court"), None)
        check("regression: calendar month_view and day_view church_court include town name",
              bool(ptname and me and de_row)
              and ptname in (me.get("title") or "") and ptname in (me.get("place") or "")
              and ptname in (de_row.get("title") or "") and ptname in (de_row.get("place") or ""),
              f"town={ptname!r} me={me} de={de_row}")

        print("\nB. Sunday CHURCH_HELD_KEY + Monday auto-doom + N passes == N-day jump")
        def _stage_b():
            _clear(conn, county)
            conn.execute("MATCH (c:Character {id: 'probe_cs_kin'}) SET c.gold = 500, c.piety = 40")
            cid = _mkcase(conn, "cs_b1", "adultery", "probe_cs_kin", county, (sun - 3) * 1440, accuser="probe_cs_acc")
            st = je._load_state(conn); st["day"] = sun - 4; st.pop(cs.CHURCH_HELD_KEY, None); je._save_state(conn, st)
            return cid
        kb = _stage_b()
        for d in range(sun - 3, sun + 1): je.daily_pass(conn, d, [])
        mid_case, st_mid = je.case_of(conn, kb), je._load_state(conn)
        check("player-stake Sunday case is HELD on Sunday",
              mid_case["state"] == "accused" and kb in (st_mid.get(cs.CHURCH_HELD_KEY) or {}).get(str(sun), []), f"{mid_case['state']} {st_mid.get(cs.CHURCH_HELD_KEY)}")
        je.daily_pass(conn, sun + 1, [])
        w_doom = (je.case_of(conn, kb)["detail_obj"].get("doom") or {})
        check("unattended held case auto-dooms on Monday as of Sunday",
              je.case_of(conn, kb)["state"] == "settled" and w_doom.get("day") == sun and not (je._load_state(conn).get(cs.CHURCH_HELD_KEY) or {}), str(w_doom))
        kb = _stage_b(); je.daily_pass(conn, sun + 1, [])
        j_doom = (je.case_of(conn, kb)["detail_obj"].get("doom") or {})
        check("N daily passes == one N-day jump for held church case",
              (w_doom.get("kind"), w_doom.get("day"), w_doom.get("paid"), w_doom.get("owed"))
              == (j_doom.get("kind"), j_doom.get("day"), j_doom.get("paid"), j_doom.get("owed")), f"walk={w_doom} jump={j_doom}")

        print("\nC. offer_for, guest/captive parity & Wave 2 annulment hook")
        _clear(conn, county); _clear(conn, other)
        _mkcase(conn, "cs_c1", "adultery", "probe_cs_kin", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        off = cs.offer_for(conn, room, pid, now_min=sun_mid)
        req = {"kind", "case_id", "title", "court_room_id", "chair_id", "chair_name", "accused_id", "accused_name", "role", "can_convene", "active"}
        check("offer_for returns exact contract on Sunday in Church seat",
              bool(off) and req.issubset(off) and off["kind"] == "church_court" and off["role"] == "intercessor" and off["can_convene"] and not off["active"], str(off))
        check("offer_for is None on Monday", cs.offer_for(conn, room, pid, now_min=(sun + 1) * 1440 + 660) is None)
        _mkcase(conn, "cs_c_guest", "fornication", "probe_cs_far", other, (sun - 2) * 1440, accuser="probe_cs_acc")
        goff = cs.offer_for(conn, other_room, pid, now_min=sun_mid)
        check("guest parity: visiting another county church sees Sunday sitting", bool(goff) and goff["can_convene"] and goff["role"] == "onlooker", str(goff))
        conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = $d", {"p": pid, "d": sun + 5})
        check("captive player barred from voluntary attendance",
              cs.offer_for(conn, room, pid, now_min=sun_mid) is None and not cs.convene(conn, pid, room_id=room, locations={pid: room}, now_min=sun_mid)["ok"])
        k_cap = _mkcase(conn, "cs_c_cap", "adultery", pid, county, (sun - 2) * 1440, accuser="probe_cs_acc")
        cap_off = cs.offer_for(conn, room, pid, now_min=sun_mid)
        check("captive player allowed when summoned as accused", bool(cap_off) and cap_off["case_id"] == k_cap and cap_off["role"] == "accused", str(cap_off))
        conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = 0", {"p": pid})
        k_ann = _mkcase(conn, "cs_c_ann", "adultery", "probe_cs_kin", county, (sun - 2) * 1440, detail={"case_kind": "annulment"})
        check("Wave 2 annulment hook: case_kind & granted/refused legal dooms",
              cs.case_kind_of(je.case_of(conn, k_ann)) == "annulment" and cc.legal_dooms_for(conn, k_ann, attended=True) == ("granted", "refused"))

        print("\nD. convene, dual-control doom, intercession, attended excommunication & echo")
        _clear(conn, county); ps.set_formal(False)
        k1 = _mkcase(conn, "cs_d1", "adultery", "probe_cs_kin", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        k2 = _mkcase(conn, "cs_d2", "adultery", pid, county, (sun - 2) * 1440, accuser="probe_cs_acc")
        conv = cs.convene(conn, pid, case_id=k1, room_id=room, locations={pid: room}, now_min=sun_mid)
        check("convene opens MODE_COURT and returns exact contract keys",
              conv.get("ok") and ps.formal_is_court() and conv["case_id"] == k1
              and {"session", "docket", "cast", "chair_id", "chair_name", "role"}.issubset(conv), str(conv))
        scols = [r[1] for r in _rows(conn, "CALL TABLE_INFO('EventNode') RETURN *") if r[2] == "STRING"]
        erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN " + ", ".join(f"e.{c}" for c in scols), {"id": conv.get("ev_id") or ""})
        check("sitting EventNode has zero NULL STRING columns", erow is not None and all(v is not None for v in erow), str(conv))
        head_id = conv.get("chair_id") or cc.head_of(conn, county)
        p0, _, _, _ = cc._odds(conn, je.case_of(conn, k1), head_id, clear_bonus=0.0)
        p1, _, _, _ = cc._odds(conn, je.case_of(conn, k1), head_id, clear_bonus=0.25)
        check("positive intercession shifts clearing odds upward", p1 >= p0, f"{p0} -> {p1}")
        d1 = cs.doom(conn, pid, k1, llm_choice="public_penance", intercession=0.2, now_min=sun_mid, locations={pid: room})
        check("valid llm_choice executes public_penance, emits echo & advances docket",
              d1.get("ok") and d1["kind"] == "public_penance" and d1["source"] == "llm"
              and bool(d1.get("echo_ev")) and not d1["risen"] and d1["next_case_id"] == k2, str(d1))
        d2 = cs.doom(conn, pid, k2, llm_choice="excommunicate", now_min=sun_mid, locations={pid: room})
        ex_flag = (_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.excommunicated, false)", {"p": pid}) or [False])[0]
        check("attended player risks real excommunication and sitting rises cleanly",
              d2.get("ok") and d2["kind"] == "excommunicate" and ex_flag and d2["risen"] and not ps.formal_is_court(), str(d2))
        conn.execute("MATCH (c:Character {id: $p}) SET c.excommunicated = false, c.excommunicated_day = 0", {"p": pid})
        k3 = _mkcase(conn, "cs_d3", "fornication", "probe_cs_far", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        d3 = cs.doom(conn, pid, k3, llm_choice="burn_the_realm", now_min=sun_mid, locations={pid: room})
        check("invalid llm_choice falls back cleanly to deterministic rules",
              d3.get("ok") and d3["source"] == "rules" and je.case_of(conn, k3)["state"] == "settled", str(d3))
        pj = mp.church_court_directive("church_judge", hall="St Jude", crime_word="adultery", accuser="Aldred", accused="Edith")
        pa = mp.church_court_directive("church_judge", hall="St Jude", crime_word="", accuser="Aldred", accused="Edith", case_kind="annulment")
        check("moot_prompts church directives render cleanly without example quotes",
              "church court" in pj and "petition of annulment" in pa and '"' not in pj and '"' not in pa)
        # Regression pins (Wave 1 verifier): sacrilege apostasy heard under enforce policy + heresy_fine purse conservation + phrase
        from db import faith_policy as fp, purse
        k_sac = _mkcase(conn, "cs_reg_sac", "apostasy", head_id, county, (sun - 2) * 1440, accuser="probe_cs_acc", detail={"sacrilege": True, "reason": "seal_breach"})
        tid_c = fp.title_of_county(conn, county)
        fp_st0 = fp.load(conn)
        if tid_c:
            fp_st = dict(fp_st0); fp_st.setdefault("counties", {})[tid_c] = {"policy": "enforce", "old_faith": "rel_norse"}
            fp.save_keys(conn, fp_st)
        sac_in_docket = any(c["id"] == k_sac for c in cs.docket(conn, county, before_minute=cc.sitting_minute(sun), pid=pid))
        if tid_c: fp.save_keys(conn, fp_st0)
        check("regression: sacrilege apostasy case stays on church docket even under enforce policy", sac_in_docket)
        conn.execute("MATCH (c:Character {id: 'probe_cs_far'}) SET c.gold = 300, c.is_noble = false")
        k_hf = _mkcase(conn, "cs_reg_hf", "heresy", "probe_cs_far", county, (sun - 2) * 1440, accuser="probe_cs_acc")
        f0, h0 = purse.balance(conn, (purse.CHAR, "probe_cs_far")), purse.balance(conn, (purse.CHAR, head_id))
        d_hf = cs.doom(conn, pid, k_hf, llm_choice="heresy_fine", now_min=sun_mid, locations={pid: room})
        f1, h1 = purse.balance(conn, (purse.CHAR, "probe_cs_far")), purse.balance(conn, (purse.CHAR, head_id))
        check("regression: heresy_fine conserves coin via purse.transfer and doom exposes phrase",
              d_hf.get("ok") and d_hf["kind"] == "heresy_fine" and bool(d_hf.get("phrase")) and f0 - f1 > 0 and (f0 - f1) == (h1 - h0),
              f"d_hf={d_hf} delta={(f0 - f1, h1 - h0)}")
        _clear(conn, county); _clear(conn, other)
    finally:
        ps.set_formal(False); del conn; db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)

if __name__ == "__main__":
    main()
