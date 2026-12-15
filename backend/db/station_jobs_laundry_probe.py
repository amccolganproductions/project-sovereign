"""
station_jobs_laundry_probe.py — end-to-end integration probe for Phase C (Working Hands & Room Items).

Run through the runner (pristine world copy, works on ANY world):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe station_jobs_laundry_probe

Sections:
  A. station_jobs: shift progression, death/gaol stall, replacement handover, QUEUE_CAP=24, Span, fort isolation.
  B. All 7 commissions.py shops stall on dead artisan + cancel_stalled deposit refund (coin conserved) + journeyman resume.
  C. Water-station fallback chain (never great_hall) + new-keep castle_plan Wash Tub/Basket + posture parity.
  D. Unified room_items (undress/redress, theft witness, dark vs lit stain_kind) + commoner >=2 spares + lazy is_soiled.
  E. Full Laundry loop: morning collection, 10m wash & chest return, non-oracle memory, jealousy_heat,
     search.search_room basket discovery, officer_missions k="laundry" & DYN_FIND_LAUNDRY, real 10m wash / 2m burn time.
"""
import datetime, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu, dialogue_dynamic_ext as ddx, player_api  # noqa: E402
from db import (  # noqa: E402
    castle_plan as CP, commissions as cm, drama_engine as de, dressing, jealousy_heat as jh,
    justice_engine as je, laundry_engine as le, officer_missions as om, outfit_store, posture,
    probe_fixtures as pf, room_items as RI, search, station_jobs as sj, trade_engine as te,
    wardrobe, world_paths,
)

PASS = FAIL = 0
DAY0 = datetime.date(1066, 7, 10)
DAY_ORD = DAY0.toordinal()
T_MORNING = DAY_ORD * 1440 + 9 * 60   # 09:00 (inside 08:00-16:00 shift)
DOB_ADULT = datetime.date(1038, 4, 5)


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _set_clock(conn, d, minute=540):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})


def _loc(conn, lid, name, ltype, blob=None, parent=None):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype,
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                     {"p": parent, "c": lid})


def _soul(conn, cid, name, *, gender="Female", roles=None, noble=False, room_id=None,
          sleep_room=None, works_at=None, gold=5000, traits=None):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": DOB_ADULT, "is_noble": bool(noble),
        "roles": list(roles or ["Resident"]), "gold": int(gold), "visible_traits": list(traits or []),
        "hidden_traits": [], "physical_traits": [], "physique": json.dumps({"height": 2}),
    })
    for rel, target in (("LOCATED_IN", room_id), ("SLEEPS_AT", sleep_room), ("WORKS_AT", works_at)):
        if target:
            conn.execute(f"MATCH (c:Character {{id: $c}}), (l:LocationNode {{id: $l}}) CREATE (c)-[:{rel}]->(l)",
                         {"c": cid, "l": target})


def section_a(conn):
    print("\nA. station_jobs engine: shift, death/gaol stall, resume, QUEUE_CAP, Span, fort isolation")
    for fid, kid, lid, fn, kn, ln in (
        ("sj_a_fort", "sj_a_keep", "sj_a_lnd", "Oakhaven Keep", "Oakhaven Tower", "Laundry"),
        ("sj_a_fort2", "sj_a_keep2", "sj_a_lnd2", "Far Keep", "Far Tower", "Far Laundry"),
    ):
        _loc(conn, fid, fn, "Fortification")
        _loc(conn, kid, kn, "Structure", parent=fid)
        _loc(conn, lid, ln, "Room", {"room_role": "laundry"}, parent=kid)
    _soul(conn, "sj_a_w1", "Hilda Washer", roles=["Resident", "Laundress"], room_id="sj_a_lnd", sleep_room="sj_a_lnd")
    _soul(conn, "sj_a_w2", "Berta Far", roles=["Resident", "Laundress"], room_id="sj_a_lnd2", sleep_room="sj_a_lnd2")
    completed, orig_cb = [], sj.get_hook("laundry", "on_complete")
    sj.register_hook("laundry", on_complete=lambda c, j, w, t, ev=None: completed.append((j["item_id"], w["cid"])))
    try:
        j1 = sj.enqueue(conn, "sj_a_lnd", "laundry", item_id="sj_itm_1", work_min=10, now_min=T_MORNING)
        locs = {"sj_a_w1": "sj_a_lnd", "sj_a_w2": "sj_a_lnd2"}
        v_off = sj.tick_station(conn, "sj_a_lnd", T_MORNING + 5, locations={"sj_a_w1": "sj_a_keep"})
        v_on = sj.tick_station(conn, "sj_a_lnd", T_MORNING + 11, locations=locs)
        check("A1 live shift advances only when worker is present & on shift",
              j1 is not None and v_off["items"][0]["done_min"] == 0 and v_on["items"][0]["done_min"] == 6,
              f"off={v_off['items']} on={v_on['items']}")
        conn.execute("MATCH (c:Character {id: 'sj_a_w1'}) SET c.gaoled_until_day = $d", {"d": DAY_ORD + 5})
        v_gaol = sj.tick_station(conn, "sj_a_lnd", T_MORNING + 25, locations=locs)
        check("A2 gaoled worker stalls station and freezes done_min",
              v_gaol["stalled"] is True and v_gaol["stall_reason"] == "no_worker"
              and v_gaol["items"][0]["state"] == "stalled" and v_gaol["items"][0]["done_min"] == 6, str(v_gaol))
        conn.execute("MATCH (c:Character {id: 'sj_a_w1'}) SET c.gaoled_until_day = 0, c.is_dead = true")
        _soul(conn, "sj_a_w3", "Edith Replacement", roles=["Resident", "Laundress"], room_id="sj_a_lnd", sleep_room="sj_a_lnd")
        v_res = sj.tick_station(conn, "sj_a_lnd", T_MORNING + 31, locations={"sj_a_w3": "sj_a_lnd"})
        check("A3 replacement laundress resumes stalled job and fires on_complete",
              not v_res["stalled"] and v_res["items"] == [] and completed == [("sj_itm_1", "sj_a_w3")],
              f"res={v_res} done={completed}")
        ok_n = sum(1 for k in range(sj.QUEUE_CAP)
                   if sj.enqueue(conn, "sj_a_lnd", "laundry", item_id=f"sj_cap_{k}", work_min=10, now_min=T_MORNING))
        extra = sj.enqueue(conn, "sj_a_lnd", "laundry", item_id="sj_cap_over", work_min=10, now_min=T_MORNING)
        check("A4 QUEUE_CAP=24 enforced cleanly (25th refused)", ok_n == sj.QUEUE_CAP and extra is None, f"ok_n={ok_n}")
        sj.prune_station(conn, "sj_a_lnd", lambda _j: False)
        sj.enqueue(conn, "sj_a_lnd", "laundry", item_id="sj_iso_1", work_min=10, now_min=T_MORNING)
        sj.enqueue(conn, "sj_a_lnd2", "laundry", item_id="sj_iso_2", work_min=10, now_min=T_MORNING)
        sj.tick_fort_stations(conn, "sj_a_fort", T_MORNING + 15, locations={"sj_a_w3": "sj_a_lnd"})
        v_far = sj.station_view(conn, "sj_a_lnd2", now_min=T_MORNING + 15)
        check("A5 tick_fort_stations touches only active fort (other fort untouched)",
              not sj.station_view(conn, "sj_a_lnd")["items"] and len(v_far["items"]) == 1
              and v_far["items"][0]["done_min"] == 0, str(v_far))
        conn.execute("MATCH (c:Character {id: 'sj_a_w3'}) SET c.is_dead = true")
        sj.enqueue(conn, "sj_a_lnd", "laundry", item_id="sj_span_stall", work_min=10, now_min=T_MORNING)
        sp = sj.daily_span_settle(conn, DAY_ORD + 1, (DAY_ORD + 1) * 1440 + 720)
        check("A6 daily_span_settle settles staffed station and stalls unstaffed station",
              sp["settled"] >= 1 and sp["stalled"] >= 1 and not sj.station_view(conn, "sj_a_lnd2")["items"]
              and sj.station_view(conn, "sj_a_lnd")["stalled"] is True, str(sp))
        sj.prune_station(conn, "sj_a_lnd", lambda _j: False)
    finally:
        sj.register_hook("laundry", on_complete=orig_cb)


def section_b(conn, pid):
    print("\nB. All 7 commissions.py shops stall on dead artisan & refund deposit (coin conserved)")
    _set_clock(conn, DAY0, 540)
    town = _one(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")
    host = town[0] if town else "sj_b_town"
    if not town:
        _loc(conn, host, "Probe Market Town", "Settlement")
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 200000", {"p": pid})
    shop_specs = (
        ("Blacksmith", "Blacksmith", {"g": "longsword"}), ("Smithy", "Blacksmith", {"g": "longsword"}),
        ("Tailor", "Tailor", {"g": "shirt", "fabric": "linen"}), ("Draper", "Draper", {"g": "shirt", "fabric": "linen"}),
        ("Mercer", "Mercer", {"g": "shirt", "fabric": "linen"}),
        ("Jeweler", "Jeweler", {"g": "plain_ring", "fabric": "silver"}), ("Scribe", "Scribe", {"g": "book_grammar"}),
    )
    all_stalled, all_conserved, bad_b = True, True, []
    for idx, (subcat, role, spec) in enumerate(shop_specs):
        sid, mcid = f"loc_sj_b_{idx}", f"sj_b_m_{idx}"
        _loc(conn, sid, f"Probe {subcat}", "Structure", {"charter_subcategory": subcat, "shop": {"till": 5000}}, parent=host)
        _soul(conn, mcid, f"Master {subcat}", gender="Male", roles=["Resident", role], room_id=sid, works_at=sid)
        ord_r = cm.commission(conn, pid, sid, spec)
        if not ord_r.get("ok"):
            all_stalled = False; bad_b.append((subcat, "commission", ord_r)); continue
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": mcid})
        g0 = int(_one(conn, "MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
        t0 = int(te.shop_of(conn, sid)["shop"]["till"])
        ov = next((o for o in te.counter_view(conn, pid, sid).get("orders") or () if o["id"] == ord_r["order_id"]), None)
        if not (ov and ov.get("stalled") is True and ov.get("stall_reason") == "no_worker"):
            all_stalled = False; bad_b.append((subcat, "stall", ov))
        if idx == 0:
            _soul(conn, "sj_b_j0", "Wat Journeyman", gender="Male", roles=["Resident", "Apprentice"], room_id=sid, works_at=sid)
            _set_clock(conn, DAY0 + datetime.timedelta(days=10), 600)
            ov_j = next((o for o in te.counter_view(conn, pid, sid).get("orders") or () if o["id"] == ord_r["order_id"]), None)
            check("B1 living journeyman at shop resumes & completes stalled commission",
                  ov_j is not None and ov_j.get("ready") is True and not ov_j.get("stalled"), str(ov_j))
            _set_clock(conn, DAY0, 540); continue
        if idx == 1:
            c1 = te.shop_of(conn, sid); c1["shop"]["till"] = 2; c1["blob"]["shop"] = c1["shop"]
            te._save_blob(conn, sid, c1["blob"]); t0 = 2
        can = cm.cancel_stalled(conn, ord_r["order_id"], pid)
        g1 = int(_one(conn, "MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
        t1 = int(te.shop_of(conn, sid)["shop"]["till"])
        want = min(int(ord_r["paid"]), t0)
        if not (can.get("ok") and can.get("refunded") == want and g1 == g0 + want and t1 == t0 - want and g1 + t1 == g0 + t0):
            all_conserved = False; bad_b.append((subcat, "refund", can))
    check("B2 all 7 COMMISSION_SHOPS stall visibly when artisan dies", all_stalled, str(bad_b))
    check("B3 cancel_stalled refunds deposit with exact coin conservation (full & short till)", all_conserved, str(bad_b))


def section_c(conn):
    print("\nC. Water-station fallback, castle_plan Wash Tub/Basket, and posture alignment")
    _loc(conn, "sj_c_fort", "Fallback Keep", "Fortification")
    _loc(conn, "sj_c_keep", "Fallback Tower", "Structure", parent="sj_c_fort")
    _loc(conn, "sj_c_hall", "Great Hall", "Room", {"room_role": "great_hall"}, parent="sj_c_keep")
    check("C1 resolve_station_room never picks great_hall", sj.resolve_station_room(conn, "sj_c_fort", "laundry") is None)
    chain_ok = True
    for rid, role in (("sj_c_kit", "kitchen"), ("sj_c_crt", "courtyard"), ("sj_c_well", "well_chamber"),
                      ("sj_c_bath", "bathhouse"), ("sj_c_lnd", "laundry")):
        _loc(conn, rid, role.title(), "Room", {"room_role": role}, parent="sj_c_keep")
        if sj.resolve_station_room(conn, "sj_c_fort", "laundry") != rid:
            chain_ok = False
    check("C2 fallback chain obeys laundry > bathhouse > well_chamber > courtyard > kitchen", chain_ok)
    plan = CP.solve_plan("probe_sj_c_barony", CP.synthetic_manifest(1), {})
    rkinds = {r.get("kind") for r in plan.get("rooms") or ()}
    fnames = {f["name"] for f in CP.furniture_positions(plan)}
    check("C3 new keep without dedicated laundry places Wash Tub & Basket fallback props",
          ("laundry" in rkinds) or ({"Wash Tub", "Basket"} <= fnames), f"kinds={sorted(rkinds)}")
    check("C4 posture.furniture_kind aligns Well Head, Anvil, Quench Tub, Cauldron & laundry Basket",
          all(posture.furniture_kind(n) == "work" for n in ("Well Head", "Anvil", "Quench Tub", "Cauldron", "Laundry Basket"))
          and posture.furniture_kind("Basket", room_name="Laundry") == "work"
          and posture.furniture_kind("Basket", room_name="Bedchamber") is None)


def section_d(conn, pid):
    print("\nD. Unified room_items, theft witness, dark stain masking, commoner spares & lazy is_soiled")
    _loc(conn, "sj_d_fort", "Stone Keep", "Fortification")
    _loc(conn, "sj_d_keep", "Stone Tower", "Structure", parent="sj_d_fort")
    _loc(conn, "sj_d_bed", "Solar Chamber", "Room", {"room_role": "bedroom"}, parent="sj_d_keep")
    _soul(conn, "sj_d_com", "Tom Miller", gender="Male", roles=["Resident", "Servant"], room_id="sj_d_bed", sleep_room="sj_d_bed")
    _soul(conn, "sj_d_wit", "Maud Eyewitness", gender="Female", roles=["Resident", "Servant"], room_id="sj_d_bed", sleep_room="sj_d_bed")
    wardrobe.ensure(conn, "sj_d_com")
    blobs = wardrobe._owned_blobs(conn, "sj_d_com")
    wb = sum(1 for b in blobs.values() if (b.get("values") or {}).get("slot") == "body" and wardrobe.is_washable(b))
    ws = sum(1 for b in blobs.values() if (b.get("values") or {}).get("slot") == "shirt" and wardrobe.is_washable(b))
    raw_before = _one(conn, "MATCH (c:Character {id: 'sj_d_com'}) RETURN c.outfit")[0]
    sample_b = next(b for b in blobs.values() if (b.get("values") or {}).get("slot") == "body" and wardrobe.is_washable(b))
    soiled_hit = any(wardrobe.is_soiled(sample_b, "sj_d_com", "body", DAY_ORD + d) for d in range(20))
    raw_after = _one(conn, "MATCH (c:Character {id: 'sj_d_com'}) RETURN c.outfit")[0]
    check("D1 commoner adult gets >=2 washable body & shirt spares; lazy is_soiled never mutates Character.outfit",
          wb >= 2 and ws >= 2 and soiled_hit and raw_before == raw_after, f"wb={wb} ws={ws} soiled={soiled_hit}")
    st_iid = wardrobe.stain_worn_garment(conn, "sj_d_com", "blood", T_MORNING)
    dressing.undress(conn, "sj_d_com", room_id="sj_d_bed")
    lit_p = RI.items_in_room(conn, "sj_d_bed", viewer_cid="sj_d_wit", lit=True)
    dark_p = RI.items_in_room(conn, "sj_d_bed", viewer_cid="sj_d_wit", lit=False)
    check("D2 undress places clothes on room floor; stain_kind shown in lit room, None in dark",
          bool(st_iid) and len(lit_p) == 1 and lit_p[0]["visual_kind"] == "cloth_bundle"
          and lit_p[0]["stain_kind"] == "blood" and dark_p[0]["stain_kind"] is None, f"lit={lit_p}")
    dressing.redress(conn, "sj_d_com", room_id="sj_d_bed")
    check("D3 redress picks floor pile back up cleanly", RI.items_in_room(conn, "sj_d_bed", viewer_cid="sj_d_com", lit=True) == [])
    _loc(conn, "sj_d_light", "Candle Stand", "AssetPoint", {"lit": True}, parent="sj_d_bed")
    RI.drop_items(conn, "sj_d_com", "sj_d_bed", [st_iid], T_MORNING)
    locs = {pid: "sj_d_bed", "sj_d_wit": "sj_d_bed"}
    for wi in range(5):
        wcid = f"sj_d_wit_{wi}"
        _soul(conn, wcid, f"Watchman {wi}", gender="Male", roles=["Resident", "Guard"], room_id="sj_d_bed", sleep_room="sj_d_bed")
        locs[wcid] = "sj_d_bed"
    pk = RI.pickup_items(conn, pid, "sj_d_bed", [st_iid], DAY_ORD * 1440 + 720, locations=locs, events_out=[])
    new_own = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id, i.blob", {"i": st_iid})
    check("D4 pickup_items theft transfers OWNS_ITEM, stamps taken_from, and catches witness",
          pk.get("ok") and pk.get("stolen") is True and pk.get("seen") is True
          and new_own and new_own[0] == pid and json.loads(new_own[1]).get("taken_from") == "sj_d_com", str(pk))


def section_e(conn, pid):
    print("\nE. Full laundry loop, memory, jealousy, search, inquiry clue & real-time wash/burn")
    _set_clock(conn, DAY0, 540); le.reset_cache(); le.register_hooks()
    _loc(conn, "sj_e_fort", "Washing Keep", "Fortification")
    _loc(conn, "sj_e_keep", "Washing Tower", "Structure", parent="sj_e_fort")
    for rid, name, role in (("sj_e_lnd", "Laundry", "laundry"), ("sj_e_bed", "Lord Bedchamber", "bedroom"),
                            ("sj_e_hall", "Bare Cellar", "cellar"), ("sj_e_kit", "Kitchen", "kitchen")):
        _loc(conn, rid, name, "Room", {"room_role": role}, parent="sj_e_keep")
    _soul(conn, "sj_e_lord", "Godwin Suspect", gender="Male", roles=["Resident", "Knight"], noble=True, room_id="sj_e_bed", sleep_room="sj_e_bed")
    _soul(conn, "sj_e_laund", "Agnes Washer", gender="Female", roles=["Resident", "Laundress"], room_id="sj_e_lnd", sleep_room="sj_e_lnd")
    _soul(conn, "sj_e_wife", "Edith Wife", gender="Female", roles=["Resident", "Laundress"], room_id="sj_e_lnd", sleep_room="sj_e_lnd", traits=["Jealous"])
    _soul(conn, "sj_e_off", "Hugh Reeve", gender="Male", roles=["Resident", "Steward"], room_id="sj_e_hall", sleep_room="sj_e_hall")
    conn.execute("MATCH (a:Character {id: 'sj_e_wife'}), (b:Character {id: 'sj_e_lord'}) CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
    conn.execute("MATCH (a:Character {id: 'sj_e_laund'}), (b:Character {id: 'sj_e_lord'}) CREATE (a)-[:HAS_MET]->(b), (b)-[:HAS_MET]->(a), (a)-[:KNOWS_NAME]->(b)")
    wardrobe.ensure(conn, "sj_e_lord")
    l_blobs = wardrobe._owned_blobs(conn, "sj_e_lord")
    chest_iids = [i for i, b in l_blobs.items() if b.get("kept") == "sj_e_bed" and wardrobe.is_washable(b)]
    blood_iid = chest_iids[0]
    b_bl = dict(l_blobs[blood_iid]); b_bl["stain"] = {"kind": "blood", "at_min": T_MORNING - 30}
    wardrobe._set_blob(conn, blood_iid, b_bl)
    floor_iid = chest_iids[1] if len(chest_iids) > 1 else next(i for i in l_blobs if i != blood_iid)
    f_bl = dict(l_blobs[floor_iid]); f_bl["washed_day"] = 1
    wardrobe._set_blob(conn, floor_iid, f_bl)
    RI.place_item(conn, floor_iid, "sj_e_bed", spot="floor", by_cid="sj_e_lord", now_min=T_MORNING - 20)
    locs = {"sj_e_laund": "sj_e_lnd", "sj_e_lord": "sj_e_bed", "sj_e_off": "sj_e_hall"}
    mc_early = le.morning_collect(conn, "sj_e_fort", DAY_ORD * 1440 + 60, locations=locs)
    mc = le.morning_collect(conn, "sj_e_fort", T_MORNING, locations=locs)
    check("E1 morning_collect skips pre-06:00, then gathers chest bloodstained & soiled floor pile into basket",
          mc_early.get("reason") == "too_early" and not mc_early["collected"]
          and mc.get("ok") and blood_iid in mc["collected"] and floor_iid in mc["collected"], f"early={mc_early} mc={mc}")
    sr_lit, sr_dark = search.search_room(conn, "sj_e_off", "sj_e_lnd", lit=True), search.search_room(conn, "sj_e_off", "sj_e_lnd", lit=False)
    check("E2 search.search_room finds bloodstained basket item in lit room (hidden in dark)",
          any(it["id"] == blood_iid for it in sr_lit.get("items") or ())
          and not any(it["id"] == blood_iid for it in sr_dark.get("items") or ()))
    clues = om._inq_clues(conn, {"id": "m_sj_e"}, DAY_ORD, "", {"kind": "murder"}, ["sj_e_lord"], "sj_e_off", pid)
    l_clue = next((c for c in clues if c.get("k") == "laundry"), None)
    facts = om._inq_facts(conn, {}, [l_clue] if l_clue else [], "sj_e_lord", "sj_e_off")
    reg_lnd = [e for e in ddx.EXT_REGISTRY if e.get("const") == "DYN_FIND_LAUNDRY"]
    check("E3 officer_missions._inq_clues emits circumstantial k='laundry' clue & renders registered DYN_FIND_LAUNDRY",
          l_clue is not None and l_clue.get("direct") is False and "sj_e_lord" in (l_clue.get("c") or ())
          and len(reg_lnd) == 1 and tuple(reg_lnd[0].get("slots") or ()) == ("who",)
          and any("turned up in the wash" in f for f in facts), f"clue={l_clue} facts={facts}")
    sv_after = sj.tick_station(conn, "sj_e_lnd", T_MORNING + 60, locations=locs)
    b_done = wardrobe._blob_of(conn, blood_iid)
    mems = [r[0] for r in _rows(conn, "MATCH (:Character {id: 'sj_e_laund'})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.subjective_summary")]
    check("E4 10m wash clears stain, returns cloak to bedroom chest, & writes non-oracle laundress memory",
          not sv_after["items"] and b_done.get("stain") is None and b_done.get("kept") == "sj_e_bed"
          and "in_station" not in b_done and any("bloodstains" in s and "Godwin" in s for s in mems), f"mems={mems}")
    jr = jh.on_laundry_intimacy_stain(conn, "sj_e_wife", "sj_e_lord", T_MORNING + 70, stain_at_min=T_MORNING)
    heat = jh.heat(conn, "sj_e_wife", "sj_e_lord")
    check("E5 intimacy stain in wash fires partner jealousy_heat without rival oracle",
          jr.get("triggered") is True and bool(heat), f"jr={jr} heat={heat}")
    _player_room = ["sj_e_hall"]
    player_api.configure(conn, get_room=lambda _c: _player_room[0])
    wardrobe.ensure(conn, pid)
    p_blobs = wardrobe._owned_blobs(conn, pid)
    p_st1 = wardrobe.stain_worn_garment(conn, pid, "blood", T_MORNING)
    p_carried = next(i for i in p_blobs if i != p_st1)
    cb = dict(p_blobs[p_carried]); cb["kept"], cb["carrier"], cb["stain"] = outfit_store.CARRIED, pid, {"kind": "intimacy", "at_min": T_MORNING}
    wardrobe._set_blob(conn, p_carried, cb)
    p_burn = next(i for i in p_blobs if i not in (p_st1, p_carried))
    pb = dict(p_blobs[p_burn]); pb["kept"], pb["carrier"] = outfit_store.CARRIED, pid
    wardrobe._set_blob(conn, p_burn, pb)
    ref_w = player_api.post_wardrobe_wash(player_api.WardrobeWashBody())
    ref_b = player_api.post_wardrobe_burn(player_api.WardrobeBurnBody(item_id=p_burn))
    _player_room[0] = "sj_e_kit"
    t0 = int(de.now_abs(conn))
    ok_w = player_api.post_wardrobe_wash(player_api.WardrobeWashBody())
    t1 = int(de.now_abs(conn))
    ok_b = player_api.post_wardrobe_burn(player_api.WardrobeBurnBody(item_id=p_burn))
    t2 = int(de.now_abs(conn))
    check("E6 /api/wardrobe/wash & /burn gate stations, wash worn+carried, and advance 10m/item & 2m",
          not ref_w.get("ok") and not ref_b.get("ok") and ok_w.get("ok") and len(ok_w.get("washed") or ()) >= 2
          and (t1 - t0) == 10 * len(ok_w["washed"]) and ok_b.get("ok") and (t2 - t1) == 2,
          f"ok_w={ok_w} dt_w={t1 - t0} ok_b={ok_b} dt_b={t2 - t1}")


def section_f(conn, pid):
    print("\nF. Review regressions: Blockers #1-#4 & Important #1-#3")
    from db import errand_journey as ej
    # Blocker #1: full QUEUE_CAP basket refuses drop_in_laundry without stripping worn or setting in_station
    sj.prune_station(conn, "sj_e_lnd", lambda _j: False)
    for k in range(sj.QUEUE_CAP):
        sj.enqueue(conn, "sj_e_lnd", "laundry", item_id=f"sj_f_fill_{k}", work_min=10, now_min=T_MORNING)
    worn_lord = wardrobe.worn_item_ids(conn, "sj_e_lord")
    w0 = worn_lord[0]
    full_drop = le.drop_in_laundry(conn, "sj_e_lord", "sj_e_lnd", [w0], T_MORNING)
    b_w0 = wardrobe._blob_of(conn, w0)
    check("F1 (Blocker #1) full basket refuses drop_in_laundry without stripping worn or mutating in_station",
          not full_drop.get("ok") and "full" in (full_drop.get("reason") or "").lower()
          and w0 in wardrobe.worn_item_ids(conn, "sj_e_lord") and "in_station" not in (b_w0 or {}),
          f"drop={full_drop} blob={b_w0}")
    sj.prune_station(conn, "sj_e_lnd", lambda _j: False)

    # Blocker #2: equipping an in_station garment cancels its job; burn/wash refuse chest-kept; on_complete guards worn
    le.drop_in_laundry(conn, "sj_e_lord", "sj_e_lnd", [w0], T_MORNING)
    rec_l = outfit_store.load_outfit(conn, "sj_e_lord") or {}
    val_w0 = (wardrobe._blob_of(conn, w0) or {}).get("values") or {}
    slot_w0 = val_w0.get("slot") or "body"
    outfit_store.wear(conn, "sj_e_lord", {**(rec_l.get("worn") or {}), slot_w0: {**val_w0, "item_id": w0}})
    _, ghost_job = sj.find_job(conn, item_id=w0)
    oc_guard = le.on_complete(conn, {"item_id": w0, "owner_cid": "sj_e_lord", "station_id": "sj_e_lnd"},
                              {"cid": "sj_e_laund"}, T_MORNING + 20)
    chest_only = next((i for i, b in wardrobe._owned_blobs(conn, "sj_e_lord").items()
                       if b.get("kept") == "sj_e_bed"), None)
    burn_chest = wardrobe.burn_garment(conn, "sj_e_lord", chest_only, now_min=T_MORNING) if chest_only else {"ok": False}
    check("F2 (Blocker #2) wearing in_station cancels job; on_complete guards worn; burn refuses chest-kept",
          ghost_job is None and not oc_guard.get("ok") and not burn_chest.get("ok")
          and burn_chest.get("reason") == "not_carried",
          f"ghost={ghost_job} oc={oc_guard} burn={burn_chest}")

    # Blocker #3: morning_collect never self-washes player & never sweeps clean active undressed floor outfit.last
    _loc(conn, "sj_f_nofort", "Dry Keep", "Fortification")
    _loc(conn, "sj_f_nokeep", "Dry Tower", "Structure", parent="sj_f_nofort")
    _loc(conn, "sj_f_nobed", "Dry Chamber", "Room", {"room_role": "bedroom"}, parent="sj_f_nokeep")
    p_st_f = wardrobe.stain_worn_garment(conn, pid, "blood", T_MORNING)
    le.reset_cache()
    mc_dry = le.morning_collect(conn, "sj_f_nofort", T_MORNING, locations={pid: "sj_f_nobed"})
    dressing.undress(conn, "sj_e_lord", room_id="sj_e_bed")
    for iid_u in (i["item_id"] for i in ((outfit_store.load_outfit(conn, "sj_e_lord") or {}).get("last") or {}).values()):
        bu = wardrobe._blob_of(conn, iid_u) or {}
        bu.pop("stain", None); bu["washed_day"] = DAY_ORD
        wardrobe._set_blob(conn, iid_u, bu)
    le.reset_cache()
    mc_clean = le.morning_collect(conn, "sj_e_fort", T_MORNING + 1440, locations={"sj_e_laund": "sj_e_lnd", "sj_e_lord": "sj_e_bed"})
    last_ids = {i["item_id"] for i in ((outfit_store.load_outfit(conn, "sj_e_lord") or {}).get("last") or {}).values()}
    check("F3 (Blocker #3) morning_collect never self-washes player & never sweeps clean undressed outfit.last",
          p_st_f not in (mc_dry.get("self_washed") or ()) and bool(wardrobe.worn_stains(conn, pid))
          and not (last_ids & set(mc_clean.get("collected") or ())),
          f"dry={mc_dry} clean={mc_clean}")
    wardrobe.wash_garments(conn, pid, now_min=T_MORNING)

    # Important #1: newly enqueued laundry item gets zero retroactive work from before enqueued_min
    sj.prune_station(conn, "sj_e_lnd", lambda _j: False)
    sj.enqueue(conn, "sj_e_lnd", "laundry", item_id="sj_f_a", work_min=10, now_min=T_MORNING)
    sj.enqueue(conn, "sj_e_lnd", "laundry", item_id="sj_f_b", work_min=10, now_min=T_MORNING + 120)
    sv_noretro = sj.tick_station(conn, "sj_e_lnd", T_MORNING + 122)
    rem_b = next((it for it in sv_noretro.get("items") or () if it.get("item_id") == "sj_f_b"), None)
    check("F4 (Important #1) newly enqueued item gets only 2m work after enqueued_min (zero retroactive work)",
          rem_b is not None and rem_b.get("done_min") == 2, str(sv_noretro))
    sj.prune_station(conn, "sj_e_lnd", lambda _j: False)

    # Important #2 & #3 + Blocker #4: stalled key_copy needs full work_min, legacy active order refuses cancel_stalled,
    # and errand_journey breaks stalled spin-lock cleanly
    town = _one(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")[0]
    _loc(conn, "loc_sj_f_sm", "F Smithy", "Structure", {"charter_subcategory": "Blacksmith", "shop": {"till": 5000}}, parent=town)
    _soul(conn, "sj_f_sm1", "Bram Smith", gender="Male", roles=["Resident", "Blacksmith"], room_id="loc_sj_f_sm", works_at="loc_sj_f_sm")
    _set_clock(conn, DAY0, 540)
    ord_leg = cm.commission(conn, pid, "loc_sj_f_sm", {"g": "longsword"})
    sj.cancel_job(conn, "loc_sj_f_sm", comm_id=ord_leg["order_id"])   # simulate legacy pre-Phase-C order (no queue row)
    can_leg = cm.cancel_stalled(conn, ord_leg["order_id"], pid, now_min=T_MORNING)
    # Re-enqueue as stalled key_copy past due_min, revive worker, confirm settle does NOT instant-complete at +1m
    kc_id = "comm_sj_f_kc"
    kc_det = {"kind": cm.KEY_COPY, "shop_sid": "loc_sj_f_sm", "price": 20, "paid": 10,
              "due_day": DAY_ORD, "due_min": T_MORNING + 60, "ordered_day": DAY_ORD, "maker": "sj_f_sm1", "phrase": "key copy"}
    pf.create_full(conn, "EventNode", {
        "id": kc_id, "description": "key copy", "type": "commission", "fort_id": "", "room_id": "loc_sj_f_sm",
        "room_name": "F Smithy", "subject_id": pid, "target_id": "sj_f_sm1", "thread_id": "",
        "template_key": "commission", "state": "ordered", "juiciness": 0, "is_public": False,
        "abs_minute": T_MORNING + 60, "duration_min": 0, "created_date": DAY0, "rumor_t0": -1, "detail": json.dumps(kc_det),
    })
    sj.enqueue(conn, "loc_sj_f_sm", "commission", owner_cid=pid, work_min=60, now_min=T_MORNING,
               meta={"comm_id": kc_id, "shop_id": "loc_sj_f_sm", "shop_kind": "Blacksmith", "kind": cm.KEY_COPY, "due_min": T_MORNING + 60})
    conn.execute("MATCH (c:Character {id: 'sj_f_sm1'}) SET c.gaoled_until_day = $d", {"d": DAY_ORD + 5})
    sj.tick_station(conn, "loc_sj_f_sm", T_MORNING + 120)   # stalled past due_min
    # Blocker #4: servant errand at gaoled-artisan stalled shop increments waits (shut=True) and returns home after cap
    _soul(conn, "sj_f_srv", "Ned Groom", gender="Male", roles=["Resident", "Groom"], room_id="sj_e_hall", sleep_room="sj_e_hall")
    er = {"owner": pid, "shop_sid": "loc_sj_f_sm", "order_id": kc_id, "town": town,
          "origin_fort": "sj_e_fort", "coin": 10, "waits": 0, "leg": "out"}
    j_row = {"char_id": "sj_f_srv", "errand": er}
    w1 = ej._at_the_shop(conn, dict(j_row), er, now_abs=T_MORNING + 121)
    waits_after_1 = int(er.get("waits") or 0)
    er["waits"] = ej.MAX_SHUT_WAITS
    w_cap = ej._at_the_shop(conn, dict(j_row), er, now_abs=T_MORNING + 1440)
    # Now release smith from gaol and advance only 5m -> key_copy MUST NOT complete yet (5/60 done)
    conn.execute("MATCH (c:Character {id: 'sj_f_sm1'}) SET c.gaoled_until_day = 0")
    cm.settle(conn, te.shop_of(conn, "loc_sj_f_sm", lord_cid=pid), pid, now_min=T_MORNING + 125)
    st_kc = _one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.state", {"i": kc_id})[0]
    check("F5 (Important #2/#3 + Blocker #4) legacy cancel refused; stalled key_copy needs full work; errand breaks spin-lock",
          (not can_leg.get("ok")) and st_kc == "ordered" and waits_after_1 == 1
          and w1 is not None and er.get("note") == "stalled" and w_cap is not None and w_cap.get("errand", {}).get("leg") == "back",
          f"can_leg={can_leg} st_kc={st_kc} w1_waits={waits_after_1} note={er.get('note')}")


def main():
    print("=== station jobs & laundry integration probe (Phase C) ===")
    db_file = world_paths.db_file()
    db, conn = kuzu.Database(db_file), None
    try:
        conn = kuzu.Connection(db)
        sj.configure(conn); je.configure(conn); le.register_hooks()
        prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        pid = prow[0] if prow else ""
        check("found player character in world", bool(pid))
        section_a(conn); section_b(conn, pid); section_c(conn); section_d(conn, pid); section_e(conn, pid); section_f(conn, pid)
    finally:
        if conn is not None: conn.close()
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
