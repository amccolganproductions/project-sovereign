"""hunts_probe.py — Playable Hunts Engine, Camp Venue & Local/Grand Hunt Lifecycle probe (OI-2615, OI-4677).
World-agnostic, zero-LLM, zero SKIP. Scratch lives strictly under SOVEREIGN_PROBE_WORK_DIR.
"""
import datetime, json, os, shutil, sys, tempfile, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path: sys.path.insert(0, BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import (  # noqa: E402
    conditions, deed_catalog, deeds, diplomacy, drama_engine, econ, estate,
    estate_yields as ey, guests, hunts, plots, probe_fixtures as pf,
    probe_harness as ph, purse, wild_verbs as wv, workplace,
)

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 8, 15)
DAY_ORD, DOB_ADULT, DOB_OLD = DAY0.toordinal(), datetime.date(1038, 4, 5), datetime.date(995, 3, 1)

def check(label, cond, detail=""):
    (PASSED if cond else FAILED).append(label)
    print(("PASS " if cond else "FAIL ") + label + (f" — {detail}" if detail and not cond else ""))

_rows = lambda conn, q, p=None: ph.rows(conn, q, p)
_one = lambda conn, q, p=None: r[0] if (r := _rows(conn, q, p)) else None
def _jloads(raw):
    try: d = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {}); return d if isinstance(d, dict) else {}
    except Exception: return {}
def _set_clock(conn, d, minute=600):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})
def _move(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": str(cid)})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": str(cid), "l": str(loc_id)})
def _loc_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)})
    return str(r[0] or "") if r else ""
def _loc(conn, lid, name, ltype, blob=None, parent=None, x=140.0, y=140.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "elevation": 14.0,
                                          "local_x": 50.0, "local_y": 50.0, "width": 12.0, "height": 12.0, "z_level": 0,
                                          "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or "")})
    if parent: conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
def _soul(conn, cid, name, *, roles=None, gold=400, loc_id=None, dob=None, traits=None, phys=None, is_noble=False):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {"id": cid, "name": name, "gender": "Male", "dob": dob or DOB_ADULT, "is_noble": is_noble,
                                       "roles": list(roles or ["Courtier"]), "gold": int(gold), "visible_traits": list(traits or ["Honest"]),
                                       "hidden_traits": [], "physical_traits": list(phys or []), "home_id": str(loc_id or "")})
    if loc_id: _move(conn, cid, loc_id)
def _write_estate(fort_id, features):
    path = estate.layout_path(fort_id); os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh: json.dump({"fort_id": fort_id, "features": features}, fh)
def _coin_pool(conn, title_ids, char_ids, county_ids):
    est = econ.load(conn)
    return (sum(int(purse.balance(conn, (purse.TITLE, t)) or 0) for t in title_ids)
            + sum(int(purse.balance(conn, (purse.CHAR, c)) or 0) for c in char_ids)
            + sum(int(purse.balance(conn, (purse.FOLK, cid), econ_st=est) or 0) for cid in county_ids))
def _assert_no_null_strings(conn, table, id_prefix, cols):
    rows = _rows(conn, f"MATCH (n:{table}) WHERE n.id STARTS WITH $p RETURN n.id, " + ", ".join(f"n.{c}" for c in cols), {"p": id_prefix})
    return bool(rows) and all(val is not None for row in rows for val in row[1:])

def _build_fixture(conn, pid):
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 1200, c.dob = $dob, c.physical_traits = []", {"p": pid, "dob": DOB_ADULT})
    cid_h, tid_h, cid_r, tid_r = "hp_c_home", "hp_t_home", "hp_c_rival", "hp_t_rival"
    fort_h, fort_r = "hp_fort_home", "hp_fort_rival"
    _loc(conn, cid_h, "Oakshire", "County", {"wealth_mult": 1.1}, x=140.0, y=140.0)
    _loc(conn, cid_r, "Wolfmarch", "County", {"wealth_mult": 1.0}, x=152.0, y=140.0)
    _soul(conn, "hp_rival", "Lord Baldwin", roles=["Count"], gold=800, is_noble=True)
    for tid, tnm, cid, holder in ((tid_h, "County of Oakshire", cid_h, pid), (tid_r, "County of Wolfmarch", cid_r, "hp_rival")):
        conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": tid})
        pf.create_full(conn, "TitleNode", {"id": tid, "name": tnm, "tier": "Count", "gold": 4000, "military_strength": 3})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": cid})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": tid})
    for lid, nm, tp, bl, par in (
        (fort_h, "Oakshire Keep", "Fortification", {"kind": "Castle"}, cid_h),
        ("hp_keep_h", "Oakshire Keep Structure", "Structure", {"kind": "Keep"}, fort_h),
        ("hp_hall_h", "Oakshire Hall", "Room", {"room_role": "great_hall"}, "hp_keep_h"),
        (fort_r, "Wolfmarch Keep", "Fortification", {"kind": "Castle"}, cid_r),
        ("hp_keep_r", "Wolfmarch Keep Structure", "Structure", {"kind": "Keep"}, fort_r),
        ("hp_hall_r", "Wolfmarch Hall", "Room", {"room_role": "great_hall"}, "hp_keep_r"),
        ("hp_forest_h", "Oakshire Woods", "Forest", {}, cid_h),
        ("hp_cabin_h", "Oakshire Hunter's Cabin", "Structure", {"kind": "Hunter's Cabin"}, "hp_forest_h"),
        ("hp_cabin_h_rm", "Cabin Hearth", "Room", {"room_role": "cabin"}, "hp_cabin_h"),
        ("hp_forest_r", "Wolfmarch Woods", "Forest", {}, cid_r),
        ("hp_cabin_r", "Wolfmarch Hunter's Cabin", "Structure", {"kind": "Hunter's Cabin"}, "hp_forest_r"),
        ("hp_cabin_r_rm", "Rival Cabin Hearth", "Room", {"room_role": "cabin"}, "hp_cabin_r"),
    ):
        _loc(conn, lid, nm, tp, bl, par)
    _move(conn, "hp_rival", "hp_hall_r")
    _soul(conn, "hp_comp1", "Ser Hugh", roles=["Knight"], loc_id="hp_hall_h", is_noble=True)
    _soul(conn, "hp_comp2", "Lady Alix", roles=["Courtier"], loc_id="hp_hall_h", is_noble=True)
    _soul(conn, "hp_guest_npc", "Ser Ranulf", roles=["Knight"], loc_id="hp_hall_r", is_noble=True)
    _soul(conn, "hp_keeper_r", "Giles Keeper", roles=["Keeper"], loc_id="hp_cabin_r_rm")
    _soul(conn, "hp_guard_r", "Hugh Guard", roles=["Guard"], loc_id="hp_hall_r")
    _soul(conn, "hp_plotter", "Malger", roles=["Courtier"], loc_id="hp_hall_h", traits=["Deceitful", "Schemer"])
    _soul(conn, "hp_frail", "Old Aldwin", roles=["Courtier"], loc_id="hp_hall_h", dob=DOB_OLD, phys=["Frail"])
    workplace.set_workplace(conn, "hp_keeper_r", "hp_cabin_r", role="Keeper")
    _write_estate(fort_h, {"deer_park": {"kind": "deer_park"}})
    _write_estate(fort_r, {"deer_park": {"kind": "deer_park"}})
    est = econ.load(conn); econ.county(est, cid_h); econ.county(est, cid_r); econ.save(conn, est)
    return {"cid_h": cid_h, "tid_h": tid_h, "cid_r": cid_r, "tid_r": tid_r, "fort_h": fort_h, "fort_r": fort_r}

def test_local_hunt_and_camp(conn, pid, fx):
    _set_clock(conn, DAY0, 600); _move(conn, pid, "hp_hall_h"); locs = {pid: "hp_hall_h", "hp_comp1": "hp_hall_h", "hp_comp2": "hp_hall_h"}
    opt = hunts.options(conn, pid, fort_id=fx["fort_h"])
    check("S1a options at own deer_park offers local+grand, no poaching_warn, lists companions",
          opt.get("ok") and "local" in opt["modes"] and "grand" in opt["modes"] and not opt["poaching_warn"]
          and any(c["cid"] == "hp_comp1" for c in opt["companions"]), str(opt))
    barn0 = float((econ.load(conn).get("barns") or {}).get(fx["fort_h"], {}).get("fish_barrel") or 0.0)
    st0 = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"], companion_cids=("hp_comp1", "hp_comp2"), locations=locs)
    bid, rid = st0.get("building_id") or "", st0.get("room_id") or ""
    srow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": bid})
    rrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": rid})
    sb, rb = _jloads(srow[0] if srow else ""), _jloads(rrow[0] if rrow else "")
    check("S1b ensure_hunt_ground mints open-air courtyard hunt_ground & places cast cleanly",
          st0.get("ok") and bid.startswith("loc_hunt_") and sb.get("hunt_ground") is True
          and rb.get("room_role") == "hunt_ground" and (rb.get("style") or {}).get("kind") == "courtyard"
          and _loc_of(conn, pid) == rid and _loc_of(conn, "hp_comp1") == rid, f"bid={bid} sb={sb} rb={rb}")
    sfp = hunts.state_for_player(conn, pid)
    ctx = hunts.active_context_for(conn, pid, rid)
    check("S1c state_for_player & active_context_for return WarField-shaped live hunt",
          sfp.get("active") and sfp.get("live") and sfp.get("kind") == "hunt" and sfp.get("phase") == "muster"
          and ctx is not None and ctx.get("gathering_id") == st0["hunt_id"] and "hp_comp1" in ctx.get("partners", ()), f"sfp={sfp} ctx={ctx}")
    # Camp mingle + slip_away (find both unseen & spotted across pairs/days cleanly)
    mng = hunts.act(conn, pid, "mingle_camp", locations=locs)
    slp1 = hunts.slip_away(conn, pid, "hp_comp2", locations=locs)
    slp_dup = hunts.slip_away(conn, pid, "hp_comp2", locations=locs)
    check("S1d camp mingling + clandestine slip_away works and blocks duplicate pair",
          mng.get("ok") and mng["scene"]["phase"] == "muster" and slp1.get("ok") and bool(slp1.get("narration")) and not slp_dup.get("ok"),
          f"slp1={slp1} dup={slp_dup}")
    # Verify spotted slip_away creates concealment deed + spotter KNOWS_DEED (sweep deterministic day until spotted)
    spotted_hit = bool(slp1.get("spotted") and slp1.get("deed_id"))
    for step_d in range(1, 20):
        if spotted_hit: break
        h_s = hunts.load_state(conn); rec_s = h_s["hunts"][st0["hunt_id"]]; rec_s["slipped"] = []; rec_s["day_ord"] = DAY_ORD + step_d
        hunts.save_state(conn, h_s); _set_clock(conn, datetime.date.fromordinal(DAY_ORD + step_d), 600)
        res_s = hunts.slip_away(conn, pid, "hp_comp2", locations=locs)
        if res_s.get("spotted") and res_s.get("deed_id"):
            kd = _one(conn, "MATCH (c:Character {id: $s})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.kind", {"s": res_s["spotter_cid"], "d": res_s["deed_id"]})
            spotted_hit = bool(kd and kd[0] == "concealment")
    # Restore day & finish full phase loop
    h_s = hunts.load_state(conn); h_s["hunts"][st0["hunt_id"]]["day_ord"] = DAY_ORD; hunts.save_state(conn, h_s); _set_clock(conn, DAY0, 600)
    check("S1e spotted slip_away records concealment deed & spotter KNOWS_DEED gossip seed", spotted_hit)
    a1 = hunts.act(conn, pid, "ride_out", locations=locs)
    a2 = hunts.act(conn, pid, "track_stag", locations=locs)
    a3 = hunts.act(conn, pid, "drive_together", locations=locs)
    a4 = hunts.act(conn, pid, "hold_spears", locations=locs)
    a5 = hunts.act(conn, pid, "return_home", locations=locs)
    barn1 = float((econ.load(conn).get("barns") or {}).get(fx["fort_h"], {}).get("fish_barrel") or 0.0)
    rec_fin = hunts.load_state(conn)["hunts"][st0["hunt_id"]]
    deed_row = _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.kind", {"id": rec_fin.get("deed_id", "")})
    dup_loc = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"], locations=locs)
    check("S1f full phase loop completes, credits barn venison, mints 'hunt' deed, unstashes cast & enforces daily latch",
          all(x.get("ok") for x in (a1, a2, a3, a4, a5)) and a1["scene"]["phase"] == "track" and a2["scene"]["phase"] == "split_or_drive"
          and a3["scene"]["phase"] == "quarry" and a4["scene"]["phase"] == "aftermath" and a5["scene"]["done"] is True
          and barn1 > barn0 and deed_row and deed_row[0] == "hunt"
          and _loc_of(conn, pid) == "hp_hall_h" and _loc_of(conn, "hp_comp1") == "hp_hall_h" and not dup_loc.get("ok"),
          f"barn={barn0}->{barn1} loc={_loc_of(conn, pid)} comp={_loc_of(conn, 'hp_comp1')} deed={deed_row}")
    # Also verify wild Hunter's Cabin local hunt + Kuzu Law #10/#13 (no hunt_state in Structure.blob, no NULL STRING cols)
    _move(conn, pid, "hp_cabin_h_rm"); locs[pid] = "hp_cabin_h_rm"
    cab_h = hunts.start_hunt(conn, pid, mode="local", site_id="hp_cabin_h", locations=locs)
    hunts.act(conn, pid, "call_off", locations=locs)
    cab_blob = _jloads((_one(conn, "MATCH (l:LocationNode {id: 'hp_cabin_h'}) RETURN l.blob") or [""])[0])
    check("S1g Hunter's Cabin local hunt + call_off unstashes, Structure.blob clean, zero NULL LocationNode/ItemNode strings",
          cab_h.get("ok") and _loc_of(conn, pid) == "hp_cabin_h_rm" and "hunt_state" not in cab_blob and "hunts" not in cab_blob
          and _assert_no_null_strings(conn, "LocationNode", "loc_hunt_", ("name", "type", "polygon", "footprint", "blob", "visual_buildings", "visual_roads"))
          and _assert_no_null_strings(conn, "ItemNode", "venison_h_", ("name", "bonus", "blob"))
          and len(deed_catalog.CATALOG) == 167, f"cab_h={cab_h} loc={_loc_of(conn, pid)}")

def test_poaching_guest_and_captive(conn, pid, fx):
    d2 = DAY_ORD + 2; _set_clock(conn, datetime.date.fromordinal(d2), 600)
    _move(conn, pid, "hp_cabin_r_rm"); locs = {pid: "hp_cabin_r_rm", "hp_keeper_r": "hp_cabin_r_rm"}
    opt_p = hunts.options(conn, pid, site_id="hp_cabin_r")
    hp = hunts.start_hunt(conn, pid, mode="local", site_id="hp_cabin_r", locations=locs)
    for act_k in ("ride_out", "track_stag", "drive_together", "hold_spears", "return_home"): hunts.act(conn, pid, act_k, locations=locs)
    pr = hunts.load_state(conn)["hunts"][hp["hunt_id"]].get("poach_result") or {}
    check("S2a uninvited foreign lodge hunt warns poaching & files Epic 4 theft/trespass deed when witnessed",
          opt_p.get("poaching_warn") is True and hp.get("poaching") is True and pr.get("witnessed") is True and pr.get("deed_kind") in ("theft", "trespass"),
          f"opt={opt_p.get('poaching_warn')} pr={pr}")
    # Rival NPC hosts Grand Hunt inviting BOTH an NPC guest and the Player (player must NEVER enter guests.invite!)
    d_gh = d2 + 10
    pool0 = _coin_pool(conn, (fx["tid_r"],), ("hp_rival",), (fx["cid_r"],))
    too_soon = hunts.start_hunt(conn, "hp_rival", mode="grand", fort_id=fx["fort_r"], day_ord=d2, guest_ids=(pid, "hp_comp1"))
    gh = hunts.start_hunt(conn, "hp_rival", mode="grand", fort_id=fx["fort_r"], day_ord=d_gh, guest_ids=(pid, "hp_comp1"))
    pool1 = _coin_pool(conn, (fx["tid_r"],), ("hp_rival",), (fx["cid_r"],))
    ev_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.type, e.state, e.detail", {"id": gh.get("event_id", "")})
    ev_det = _jloads(ev_row[2] if ev_row else "")
    g_cids = {g.get("cid") for g in (guests.load_state(conn).get("guests") or {}).values() if g.get("event_id") == gh.get("event_id")}
    dip_insts = [i for i in (diplomacy.load_state(conn).get("instruments") or {}).values() if i.get("kind") == "grand_hunt_invite" and i.get("to_cid") == pid]
    check("S2b Grand Hunt enforces min_lead_days, conserves coin (host->FOLK), mints EventNode, uses diplomacy (never guests.invite) for Player",
          not too_soon.get("ok") and gh.get("ok") and pool0 == pool1 and gh.get("cost_d") == hunts.GRAND_HUNT_COIN_D
          and ev_row and ev_row[0] == "grand_hunt" and ev_row[1] == "scheduled" and pid in (ev_det.get("invitees") or ())
          and pid not in g_cids and "hp_comp1" in g_cids and bool(dip_insts)
          and _assert_no_null_strings(conn, "EventNode", "ghunt_", ("description", "type", "fort_id", "room_id", "room_name", "subject_id", "target_id", "thread_id", "template_key", "state", "detail")),
          f"pool={pool0}->{pool1} g_cids={g_cids} dip={len(dip_insts)} ev={ev_row}")
    # Arm on d_gh: distant invited Player does NOT teleport across realm; once arrived at fort_r, hunts LAWFULLY & joins!
    _set_clock(conn, datetime.date.fromordinal(d_gh), 600); _move(conn, pid, "hp_hall_h"); locs[pid] = "hp_hall_h"
    armed = hunts.arm_today(conn, d_gh, events=[])
    sfp_far = hunts.state_for_player(conn, pid)
    bad_foreign_gh = hunts.start_hunt(conn, pid, mode="grand", fort_id=fx["fort_r"], day_ord=d_gh + 8)
    _move(conn, pid, "hp_hall_r"); locs[pid] = "hp_hall_r"
    opt_inv = hunts.options(conn, pid, fort_id=fx["fort_r"])
    sfp_g = hunts.state_for_player(conn, pid)
    jres = hunts.act(conn, pid, "join_hunt", locations=locs)
    for act_k in ("ride_out", "track_boar", "drive_together", "hold_spears", "return_home"): hunts.act(conn, pid, act_k, locations=locs)
    ev_after = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": gh["event_id"]})
    check("S2c invited guest blocked when far away + cannot host grand hunt at foreign seat; once arrived joins lawfully & resolves",
          gh["hunt_id"] in armed and not sfp_far.get("active") and not bad_foreign_gh.get("ok")
          and opt_inv.get("poaching_warn") is False and sfp_g.get("active") and sfp_g["chip"]["id"] == "join_hunt"
          and jres.get("ok") and ev_after and ev_after[0] == "resolved" and _loc_of(conn, pid) == "hp_hall_r",
          f"armed={armed} far={sfp_far.get('active')} foreign={bad_foreign_gh.get('ok')} ev_after={ev_after}")
    # Captive parity: gaoled player is cleanly barred everywhere
    try: conn.execute("ALTER TABLE Character ADD gaoled_until_day INT64 DEFAULT 0")
    except Exception: pass
    conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = $d", {"p": pid, "d": d_gh + 5})
    c_opt = hunts.options(conn, pid, fort_id=fx["fort_h"])
    c_st = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"])
    c_sfp = hunts.state_for_player(conn, pid)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = 0", {"p": pid})
    check("S2d captive is cleanly barred from options, start_hunt & state_for_player",
          not c_opt.get("ok") and not c_st.get("ok") and not c_sfp.get("active"), f"c_opt={c_opt} c_st={c_st}")

def test_lethality_and_plots(conn, pid, fx):
    # 1. Normal chase on healthy non-frail hunter NEVER produces sev 4 or kill across 15 deterministic days
    _move(conn, pid, "hp_hall_h")
    max_norm_sev, norm_died = 0, False
    for k in range(15):
        dk = DAY_ORD + 30 + k; _set_clock(conn, datetime.date.fromordinal(dk), 600)
        conn.execute("MATCH (c:Character {id: $p}) SET c.temp_traits = '[]', c.health = 100", {"p": pid})
        r0 = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"])
        for a in ("ride_out", "track_boar", "drive_together", "hold_spears", "return_home"): hunts.act(conn, pid, a)
        for t in conditions.conditions_of(conn, pid):
            if (t.get("cond") or {}).get("kind") == "wound": max_norm_sev = max(max_norm_sev, int(t["cond"].get("sev") or 0))
        if hunts._is_dead(conn, pid): norm_died = True
    # 2. Telegraphed charge_alone (chip has warning note!) CAN inflict sev 4 / fatal on NPC hunter across deterministic seeds
    conn.execute("MATCH (c:Character {id: $p}) SET c.temp_traits = '[]', c.health = 100", {"p": pid})
    note_ok, charge_grave_or_kill, frail_grave_or_kill = False, False, False
    for k in range(25):
        npc_c = f"hp_ch_{k}"; _soul(conn, npc_c, f"Boar Rider {k}", loc_id="hp_hall_h")
        dk = DAY_ORD + 70 + k; _set_clock(conn, datetime.date.fromordinal(dk), 600)
        hunts.start_hunt(conn, npc_c, mode="local", fort_id=fx["fort_h"])
        hunts.act(conn, npc_c, "ride_out"); hunts.act(conn, npc_c, "track_boar")
        qsc = hunts.act(conn, npc_c, "drive_together")["scene"]
        if any(ch["id"] == "charge_alone" and ch.get("note") for ch in qsc["chips"]): note_ok = True
        hunts.act(conn, npc_c, "charge_alone")
        wsevs = [int((t.get("cond") or {}).get("sev") or 0) for t in conditions.conditions_of(conn, npc_c) if (t.get("cond") or {}).get("kind") == "wound"]
        if hunts._is_dead(conn, npc_c) or any(s >= 4 for s in wsevs): charge_grave_or_kill = True; break
    # 3. Frail hunter on normal hold_spears CAN escalate to sev 4 / death
    for k in range(25):
        npc_f = f"hp_fr_{k}"; _soul(conn, npc_f, f"Frail Lord {k}", loc_id="hp_hall_h", dob=DOB_OLD, phys=["Frail"])
        dk = DAY_ORD + 100 + k; _set_clock(conn, datetime.date.fromordinal(dk), 600)
        hunts.start_hunt(conn, npc_f, mode="local", fort_id=fx["fort_h"])
        for a in ("ride_out", "track_boar", "drive_together", "hold_spears"): hunts.act(conn, npc_f, a)
        wsevs = [int((t.get("cond") or {}).get("sev") or 0) for t in conditions.conditions_of(conn, npc_f) if (t.get("cond") or {}).get("kind") == "wound"]
        if hunts._is_dead(conn, npc_f) or any(s >= 4 for s in wsevs): frail_grave_or_kill = True; break
    check("S3a telegraphed lethality: normal chase caps at sev 3 (no kill); charge_alone & frail escalate to sev 4 / kill",
          max_norm_sev <= 3 and not norm_died and note_ok and charge_grave_or_kill and frail_grave_or_kill,
          f"norm_max={max_norm_sev} note={note_ok} chg={charge_grave_or_kill} frail={frail_grave_or_kill}")
    # 4. Active lethal plots.plots_targeting: (a) heeded clue exposes plot; (b) ignored clue strikes & closes plot!
    plots.ensure_schema(conn)
    d_p1 = DAY_ORD + 140; _set_clock(conn, datetime.date.fromordinal(d_p1), 600); _move(conn, pid, "hp_hall_h")
    _soul(conn, "hp_vic1", "Ser Alan", loc_id="hp_hall_h")
    pl1 = plots.create_plot(conn, kind="kill", aim="blade", leader_id="hp_plotter", target_id="hp_vic1", court_id=fx["fort_h"], state="ripe", started_min=d_p1 * 1440, record_deed=False)
    h1 = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"], companion_cids=("hp_vic1",))
    hunts.act(conn, pid, "ride_out")
    sd1 = hunts.act(conn, pid, "track_boar")["scene"]
    ctx1 = hunts.active_context_for(conn, pid, h1["room_id"])
    has_clue = any(ch["id"] == "guard_back" for ch in sd1["chips"]) and bool(ctx1 and ctx1.get("plot_clue"))
    hunts.act(conn, pid, "guard_back"); hunts.act(conn, pid, "hold_spears"); hunts.act(conn, pid, "return_home")
    p1_after = plots.get_plot(conn, pl1)
    # Second plot: ignore clue -> ambush strikes & closes plot
    d_p2 = DAY_ORD + 142; _set_clock(conn, datetime.date.fromordinal(d_p2), 600); _move(conn, pid, "hp_hall_h")
    _soul(conn, "hp_vic2", "Ser Geoffrey", loc_id="hp_hall_h"); _soul(conn, "hp_plotter2", "Ralf", loc_id="hp_hall_h")
    pl2 = plots.create_plot(conn, kind="kill", aim="blade", leader_id="hp_plotter2", target_id="hp_vic2", court_id=fx["fort_h"], state="ripe", started_min=d_p2 * 1440, record_deed=False)
    hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"], companion_cids=("hp_vic2",))
    for a in ("ride_out", "track_boar", "drive_together", "hold_spears", "return_home"): hunts.act(conn, pid, a)
    p2_after = plots.get_plot(conn, pl2)
    v2_w = [int((t.get("cond") or {}).get("sev") or 0) for t in conditions.conditions_of(conn, "hp_vic2") if (t.get("cond") or {}).get("kind") == "wound"]
    check("S3b lethal plot emits pre-beat clue + guard_back exposes plot; unguarded strike kills/wounds & closes plot",
          has_clue and p1_after and p1_after["state"] == "exposed" and not hunts._is_dead(conn, "hp_vic1")
          and p2_after and p2_after["state"] in ("succeeded", "failed")
          and (hunts._is_dead(conn, "hp_vic2") or any(s >= 4 for s in v2_w)),
          f"clue={has_clue} p1={p1_after and p1_after['state']} p2={p2_after and p2_after['state']}")
    # Third plot: verify hunts.warn_accident directly + rich plot_clue dict in active_context_for!
    d_p3 = DAY_ORD + 144; _set_clock(conn, datetime.date.fromordinal(d_p3), 600); _move(conn, pid, "hp_hall_h")
    _soul(conn, "hp_vic3", "Ser Bertram", loc_id="hp_hall_h"); _soul(conn, "hp_plotter3", "Odo", loc_id="hp_hall_h")
    pl3 = plots.create_plot(conn, kind="kill", aim="blade", leader_id="hp_plotter3", target_id="hp_vic3", court_id=fx["fort_h"], state="ripe", started_min=d_p3 * 1440, record_deed=False)
    h3 = hunts.start_hunt(conn, pid, mode="local", fort_id=fx["fort_h"], companion_cids=("hp_vic3",))
    hunts.act(conn, pid, "ride_out"); hunts.act(conn, pid, "track_boar")
    ctx3 = hunts.active_context_for(conn, pid, h3["room_id"])
    pc3 = ctx3.get("plot_clue") if isinstance(ctx3, dict) else None
    w3 = hunts.warn_accident(conn, pid, "hp_vic3", h3["hunt_id"])
    p3_after = plots.get_plot(conn, pl3)
    ctx3_after = hunts.active_context_for(conn, pid, h3["room_id"])
    hunts.act(conn, pid, "drive_together"); hunts.act(conn, pid, "hold_spears"); hunts.act(conn, pid, "return_home")
    check("S3c hunts.warn_accident exposes active hunt plot & active_context_for emits/clears structured plot_clue",
          isinstance(pc3, dict) and pc3.get("target_cid") == "hp_vic3" and bool(pc3.get("detail"))
          and w3.get("ok") and w3.get("thwarted") and p3_after and p3_after["state"] == "exposed"
          and not (ctx3_after or {}).get("plot_clue"),
          f"pc3={pc3} w3={w3} p3={p3_after}")
    # Verify npc_sinks._grand_hunt coin_d / cost_d accounting parity + SINKS_OFF gating
    from db import feasts as _feasts, finance_engine as _fe, npc_sinks as _ns
    d_ns = DAY_ORD + 150; _set_clock(conn, datetime.date.fromordinal(d_ns), 600)
    _fe.ensure_schema(conn); fin_s = _fe._load_state(conn); est_ns = econ.load(conn)
    snap_ns = _feasts.titles_snapshot(conn); h_riv = _feasts.house_of(conn, "hp_rival", snap_ns)
    chest0 = int(h_riv["chest_d"]); pool_ns0 = _coin_pool(conn, (fx["tid_r"],), ("hp_rival",), (fx["cid_r"],))
    prev_off = _feasts.SINKS_OFF
    try:
        _feasts.SINKS_OFF = True
        off_r = _ns._grand_hunt(conn, fin_s, d_ns, "hp_rival", h_riv, 3000, est_ns, snap_ns, {})
        _feasts.SINKS_OFF = False
        on_r = _ns._grand_hunt(conn, fin_s, d_ns, "hp_rival", h_riv, 3000, est_ns, snap_ns, {})
        econ.save(conn, est_ns)
    finally:
        _feasts.SINKS_OFF = prev_off
    gh_logs = [e for e in fin_s.get("npc_ai_log", []) if e.get("what") == "grand_hunt" and e.get("ruler") == "hp_rival"]
    pool_ns1 = _coin_pool(conn, (fx["tid_r"],), ("hp_rival",), (fx["cid_r"],))
    check("S3d npc_sinks._grand_hunt respects SINKS_OFF, logs exact coin_d == GRAND_HUNT_COIN_D, updates chest_d & conserves coin",
          off_r == 0 and on_r == 1 and len(gh_logs) == 1 and gh_logs[0].get("coin_d") == hunts.GRAND_HUNT_COIN_D
          and int(h_riv["chest_d"]) == chest0 - hunts.GRAND_HUNT_COIN_D and pool_ns0 == pool_ns1,
          f"off={off_r} on={on_r} log={gh_logs} chest={chest0}->{h_riv['chest_d']} pool={pool_ns0}->{pool_ns1}")

def test_parity_and_compat(work, src):
    # Exact N daily passes == N-day jump on two fresh identical world copies!
    res_pair = []
    for tag, daily_step in (("daily", True), ("jump", False)):
        dst = ph.fresh_world(work, src, f"hunts_parity_{tag}")
        db, conn = ph.open_world(dst)
        try:
            for mod in (deeds, drama_engine, wv, ey, hunts, plots): mod.configure(conn) if hasattr(mod, "configure") else mod.ensure_schema(conn)
            _set_clock(conn, DAY0, 600)
            pid = str(_one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0])
            fx = _build_fixture(conn, pid)
            gh = hunts.start_hunt(conn, pid, mode="grand", fort_id=fx["fort_h"], day_ord=DAY_ORD + 4, guest_ids=("hp_comp1",))
            evs = []
            if daily_step:
                for d in range(DAY_ORD + 1, DAY_ORD + 7):
                    _set_clock(conn, datetime.date.fromordinal(d), 600)
                    hunts.arm_today(conn, d, events=evs); hunts.auto_settle_due(conn, d, events=evs)
            else:
                _set_clock(conn, datetime.date.fromordinal(DAY_ORD + 6), 600)
                hunts.auto_settle_due(conn, DAY_ORD + 6, events=evs)
            rec = hunts.load_state(conn)["hunts"][gh["hunt_id"]]
            ev_st = (_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": gh["event_id"]}) or [""])[0]
            barn_v = float((econ.load(conn).get("barns") or {}).get(fx["fort_h"], {}).get("fish_barrel") or 0.0)
            d_row = _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.kind, d.minute", {"id": rec.get("deed_id", "")})
            res_pair.append((gh["hunt_id"], rec["quarry"], rec.get("deed_id"), rec.get("echo"), ev_st, barn_v, tuple(d_row) if d_row else ()))
        finally:
            ph.close_world(db, conn)
    check("S4a N daily passes == N-day jump produces bit-for-bit identical hunt outcome, deed, venison & EventNode state",
          res_pair[0] == res_pair[1] and res_pair[0][4] == "resolved" and bool(res_pair[0][2]), f"daily={res_pair[0]} jump={res_pair[1]}")

def test_legacy_compat(conn, pid, fx):
    d_c = DAY_ORD + 160; _set_clock(conn, datetime.date.fromordinal(d_c), 600)
    _move(conn, pid, "hp_cabin_h_rm"); wh = wv.wild_hunt(conn, pid, "hp_cabin_h", day_ord=d_c)
    _move(conn, pid, "hp_hall_h"); ed = ey.estate_act(conn, pid, fx["fort_h"], "deer_park", day_ord=d_c)
    check("S4b legacy wild_verbs.wild_hunt & estate_yields.estate_act('deer_park') contracts preserved",
          wh.get("ok") and wh.get("deed_kind") == "hunt" and ed.get("ok") and ed.get("deed_kind") == "hunt", f"wh={wh} ed={ed}")

def main():
    global DAY0, DAY_ORD, DOB_ADULT, DOB_OLD
    work = tempfile.mkdtemp(prefix="hunts_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src): check("0. source world exists", False, f"missing {src}")
        else:
            dst = ph.fresh_world(work, src, "hunts_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst); ph.assert_single_identity()
            for mod in (deeds, drama_engine, wv, ey, hunts, plots): mod.configure(conn) if hasattr(mod, "configure") else mod.ensure_schema(conn)
            if (grow := _one(conn, "MATCH (g:GameState) RETURN g.current_date")) and grow[0]:
                DAY0 = grow[0].date() if hasattr(grow[0], "date") else grow[0]
                DAY_ORD, DOB_ADULT, DOB_OLD = DAY0.toordinal(), datetime.date(DAY0.year - 28, 4, 5), datetime.date(DAY0.year - 71, 3, 1)
            pid = str((_one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1") or [""])[0])
            check("0. found player character in world", bool(pid))
            if pid:
                fx = _build_fixture(conn, pid)
                test_local_hunt_and_camp(conn, pid, fx)
                test_poaching_guest_and_captive(conn, pid, fx)
                test_lethality_and_plots(conn, pid, fx)
                test_legacy_compat(conn, pid, fx)
            ph.close_world(db, conn); db = conn = None
            test_parity_and_compat(work, src)
    except Exception as exc:
        traceback.print_exc(); check("probe_ran_without_crashing", False, str(exc))
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    return 1 if FAILED else 0

if __name__ == "__main__":
    sys.exit(main())
