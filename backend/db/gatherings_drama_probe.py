"""gatherings_drama_probe.py — Epic 2 Loop 4 (Gatherings -> Jealousy, Rumour Warfare & Zero-Oracle Inquiries).

Pins:
  P1. Tournament bestow_favour -> public 'favour' deed + spouse sight MemoryNode (zero NULL STRING cols)
      + jealousy_heat spike (deduped, non-omniscient) + burning jealous entrant outrance=True challenge.
  P2. Spotted hunt_slip_away ('concealment') -> jealousy_heat spike (while non-tryst concealment adds 0).
  P3. Burning jealousy rival_heats -> rumours.invent_daily slander tale + 90d cooldown + mint_slander ('slander').
  P4. Filed-lance tournament assassination (fatal murder + survived assault) -> case_trail clues + zero-oracle
      found_slain inquiry (assassin NEVER named on CaseNode, trail, witnesses, or delivered word).
  P5. Covert hunt ambush (fatal murder + survived assault) -> case_trail clues + zero-oracle found_slain inquiry.
  P6. Virtue Axis (existing DEED_VIRTUES kinds only) & Kuzu Law #10 (zero NULL STRING columns on minted nodes).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe gatherings_drama_probe
"""
import datetime, json, os, shutil, sys, tempfile, traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import (  # noqa: E402
    acquaintance, case_trail as ct, conditions, deeds, drama_engine as de, econ, estate,
    feasts, finance_engine as fe, hunts, jealousy_heat as jh, justice_engine as je,
    name_knowledge as nk, plots, probe_fixtures as pf, probe_harness as ph,
    rumours as ru, tournaments as T, virtues, word,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def _rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _set_clock(conn, d_ord, minute=600):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})


def _move(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": loc_id})


def _mint_char(conn, cid, name, gender, dob, loc_id, *, traits=(), roles=("Courtier",), gold=500):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": dob, "is_noble": True,
        "roles": list(roles), "gold": int(gold), "visible_traits": list(traits),
        "hidden_traits": [], "physical_traits": [], "home_id": str(loc_id or ""),
    })
    if loc_id:
        _move(conn, cid, loc_id)


def _marry(conn, a, b, wed_date):
    for x, y in ((a, b), (b, a)):
        conn.execute(
            "MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
            "CREATE (p)-[:MARRIED_TO {matrilineal: false, dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(q)",
            {"x": x, "y": y, "w": wed_date})


def _boost_chest(conn, cid, amount=30000):
    h = feasts.house_of(conn, cid)
    if h["pool"] and h["pool"][0][0] == "title":
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": h["pool"][0][1], "g": int(amount)})
    else:
        conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": cid, "g": int(amount)})


def _write_estate_park(fort_id):
    path = estate.layout_path(fort_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cur = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                cur = json.load(fh) or {}
        except Exception:
            cur = {}
    feats = dict(cur.get("features") or {})
    feats.setdefault("deer_park", {"kind": "deer_park"})
    cur["fort_id"], cur["features"] = fort_id, feats
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cur, fh)


def _assert_zero_oracle(conn, tag, did, case_id, plotter_cid, pid, expected_kind, expected_means):
    d = deeds.get(conn, did) or {}
    kase = je.case_of(conn, case_id) if case_id else None
    tr = ct.trail_of(conn, did)
    clues = ct.slain_clues(conn, case_id) if case_id else {}
    vias = _rows(conn, "MATCH (w:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN w.id, coalesce(k.via, '') ORDER BY w.id",
                 {"d": did})
    bad_wits = [(w, v) for w, v in vias if w != plotter_cid and v not in ("saw_unknown", "told_unknown", "pieced_unknown")]
    kdet_s = json.dumps((kase or {}).get("detail_obj") or {})
    wrows = _rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_found_slain' RETURN e.detail ORDER BY e.id")
    matched_w = [json.loads(r[0] or "{}").get("word") or {} for r in wrows
                 if case_id and case_id in ((json.loads(r[0] or "{}").get("word") or {}).get("case_ids") or [])]
    wtext = " ".join(" ".join(w.get("facts") or []) for w in matched_w)
    check(f"{tag} deed={expected_kind}, inquiry open, accused unnamed, means={expected_means}",
          d.get("kind") == expected_kind and bool(kase) and kase.get("state") == "inquiry"
          and kase.get("crime") == expected_kind and not kase.get("accused_id") and not kase.get("accuser_id")
          and (tr.get("means") or {}).get("kind") == expected_means and clues.get("means") == expected_means
          and je.charge_names_doer(conn, kase) is False,
          f"kind={d.get('kind')} kase={kase} tr={tr} clues={clues}")
    check(f"{tag} Six Truth Oracles: zero eyewitness leak, off-site plotter absent from trail/case/word",
          not bad_wits and plotter_cid not in (tr.get("present") or [])
          and plotter_cid not in kdet_s and plotter_cid not in wtext,
          f"bad_wits={bad_wits} present={tr.get('present')} kdet={kdet_s[:160]} wtext={wtext[:160]}")
    if matched_w:
        # Also verify absent-lord word delivery never leaks plotter on either murder or survived assault
        conn.execute("MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed {id: $d}) DELETE k", {"p": pid, "d": did})
        word._learn_reported_deed(conn, pid, matched_w[-1], int(d.get("minute") or 0) + 5, via="told")
        p_via = deeds.via_of(conn, pid, did)
        check(f"{tag} absent-lord word delivery sets told_unknown (never told) and never teaches plotter name",
              p_via == "told_unknown" and not nk.knows_name(conn, pid, plotter_cid)
              and (expected_kind != "assault" or not (matched_w[-1].get("deed_id") or "")),
              f"p_via={p_via} knows_plotter={nk.knows_name(conn, pid, plotter_cid)} w={matched_w[-1]}")
    if kase:
        clines = " ".join(ct._case_lines(conn, pid, {"id": case_id, "state": kase["state"], "crime": kase["crime"],
                                                     "accused": kase.get("accused_id") or "", "accuser": kase.get("accuser_id") or "",
                                                     "victim": kase.get("victim_id") or "", "minted": int(kase.get("minted_minute") or 0),
                                                     "deed_id": did, "det": kase.get("detail_obj") or {}, "court": "", "county": kase.get("county_id") or ""},
                                         tr, int(d.get("minute") or 0) + 10, deeds.viewer_namer(conn, pid),
                                         {"roles": [], "council_of": ""}, via="told_unknown"))
        want_kw = "coronel" if expected_means == "filed_lance" else "fletching"
        check(f"{tag} case_lines surfaces '{want_kw}' clue without leaking plotter",
              want_kw in clines.lower() and plotter_cid not in clines and f"Lord {plotter_cid}" not in clines
              and deeds.via_of(conn, plotter_cid, did) == "did",
              f"clines={clines} plotter_via={deeds.via_of(conn, plotter_cid, did)}")


def run(conn):
    for mod in (deeds, fe, je, T, hunts, plots):
        (mod.ensure_schema if hasattr(mod, "ensure_schema") else mod.configure)(conn)
    today_ord, today = econ.world_date(conn)
    econ_st = econ.load(conn)
    econ.ensure_seeded(conn, econ_st, today_ord, today)
    econ.save(conn, econ_st)

    pid = str(feasts._player_id(conn) or "")
    pfort = feasts.seat_fort(conn, feasts.house_of(conn, pid))
    room = (_one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
                       "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": pfort}) or [pfort])[0]
    far_fort = (_one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' AND f.id <> $f "
                           "RETURN f.id ORDER BY f.id LIMIT 1", {"f": pfort}) or [""])[0]
    check("0 setup: player, seat fort, room, far fort found", bool(pid and pfort and room and far_fort),
          f"pid={pid} pfort={pfort} room={room} far={far_fort}")
    if not (pid and pfort and room):
        return

    _boost_chest(conn, pid, 40000)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})
    dob_adult = datetime.date(today.year - 28, 5, 10)
    wed_old = today - datetime.timedelta(days=500)
    _write_estate_park(pfort)

    # Clear existing D_OVERRIDE and test cast
    jh.D_OVERRIDE.clear()
    _mint_char(conn, "gd_hus", "Lord Roland", "Male", dob_adult, room, traits=("Wrathful",), roles=("Knight",))
    _mint_char(conn, "gd_wife", "Lady Isolde", "Female", dob_adult, room, traits=("Gregarious",), roles=("Courtier",))
    _mint_char(conn, "gd_riv", "Ser Tristan", "Male", dob_adult, room, traits=("Brave",), roles=("Knight",))
    _mint_char(conn, "gd_calm", "Lady Maud", "Female", dob_adult, room, traits=("Content",), roles=("Courtier",))
    _mint_char(conn, "gd_away", "Ser Gawain", "Male", dob_adult, far_fort or room, traits=("Honest",), roles=("Knight",))
    _mint_char(conn, "gd_by1", "Ser Alan", "Male", dob_adult, room, roles=("Knight",))
    _mint_char(conn, "gd_by2", "Ser Hugo", "Male", dob_adult, room, roles=("Knight",))
    _marry(conn, "gd_hus", "gd_wife", wed_old)
    _marry(conn, "gd_riv", "gd_calm", wed_old)
    conn.execute("MATCH (a:Character {id: 'gd_away'}), (b:Character {id: 'gd_wife'}) CREATE (a)-[:IS_LOVER]->(b)")
    acquaintance.ensure_has_met(conn, "gd_hus", "gd_riv")
    acquaintance.ensure_has_met(conn, "gd_calm", "gd_wife")
    jh.D_OVERRIDE["gd_hus"] = 80
    jh.D_OVERRIDE["gd_calm"] = 20
    jh.D_OVERRIDE["gd_away"] = 60

    # --- P1: Tournament bestow_favour -> favour deed + sight memory + jealousy spike + outrance challenge ---
    tday1 = today_ord + 3
    r1 = T.proclaim(conn, pid, "local", day_ord=tday1, guest_ids=["gd_hus", "gd_riv", "gd_by1"])
    check("P1 setup: tournament proclaimed", bool(r1.get("ok") and r1.get("tourney_id")), str(r1))
    tid1 = r1["tourney_id"]
    _set_clock(conn, tday1, 600)
    T.arm_today(conn, tday1)
    T.enter_lists(conn, pid, tid1)
    st1 = T._load(conn)
    rec1 = st1["tourneys"][tid1]
    for c in ("gd_hus", "gd_riv"):
        if c not in rec1["entrants"]:
            rec1["entrants"].append(c)
    for c in ("gd_wife", "gd_calm"):
        if c not in rec1["spectators"]:
            rec1["spectators"].append(c)
        _move(conn, c, rec1["room_id"])
    T._save(conn, st1)

    fav = T.bestow_favour(conn, "gd_wife", "gd_riv", tid1)
    fav_did = fav.get("deed_id") or ""
    f_deed = deeds.get(conn, fav_did) or {}
    mem_row = _one(conn, "MATCH (c:Character {id: 'gd_hus'})-[:HAS_MEMORY]->(m:MemoryNode) "
                         "WHERE m.id STARTS WITH 'mem_ev_sight_tourney_favour_' "
                         "RETURN m.id, m.subjective_summary, m.memory_type, m.moments, m.deed_id ORDER BY m.id LIMIT 1")
    h_hus = jh.heat(conn, "gd_hus", "gd_wife", today=tday1)
    h_calm = jh.heat(conn, "gd_calm", "gd_riv", today=tday1)
    h_away_before = jh.heat(conn, "gd_away", "gd_wife", today=tday1)
    is_riv = bool(_one(conn, "MATCH (:Character {id: 'gd_hus'})-[:IS_RIVAL]->(:Character {id: 'gd_riv'}) RETURN 1"))
    rec1_after = T._load(conn)["tourneys"][tid1]
    outr_ch = [ch for ch in (rec1_after.get("challenges") or [])
               if ch.get("challenger") == "gd_hus" and ch.get("target") == "gd_riv" and ch.get("outrance")]
    check("P1a bestow_favour mints public 'favour' deed (tournament_favour) & non-NULL sight MemoryNode",
          fav.get("ok") and f_deed.get("kind") == "favour" and "tournament_favour" in (f_deed.get("facts") or [])
          and bool(mem_row) and all(v is not None for v in mem_row) and mem_row[4] == fav_did
          and deeds.via_of(conn, "gd_hus", fav_did) == "saw",
          f"fav={fav} deed={f_deed} mem={mem_row}")
    check("P1b co-present jealous spouse spikes >= RIVAL_HEAT (deduped once), syncs IS_RIVAL & challenges a outrance",
          h_hus["heat"] >= jh.RIVAL_HEAT and "gd_riv" in h_hus["rivals"] and h_hus["raw"] == float(jh.W_TOURNEY_FAVOUR)
          and is_riv and bool(outr_ch) and bool(fav.get("outrance_challenges")),
          f"h_hus={h_hus} is_riv={is_riv} outr={outr_ch}")
    check("P1c calm co-present spouse gets modest heat without outrance; absent lover is NOT omniscient",
          0 < h_calm["heat"] < jh.RIVAL_HEAT and "gd_wife" in h_calm["rivals"]
          and not any(ch.get("challenger") == "gd_calm" for ch in (rec1_after.get("challenges") or []))
          and h_away_before["heat"] == 0,
          f"calm={h_calm} away0={h_away_before}")
    deeds.learn(conn, "gd_away", fav_did, "told", tday1 * 1440 + 700, feel=False, queue=False)
    h_away_after = jh.heat(conn, "gd_away", "gd_wife", today=tday1)
    # Mundane non-tournament favour must NOT create jealousy heat
    mund_did = deeds.record(conn, "favour", "gd_wife", roles={"gd_riv": "receiver"}, minute=tday1 * 1440 + 610,
                            facts=("winter_stores",), crime_key="", deed_id="deed_gd_mundane_favour")
    _mint_char(conn, "gd_mund_sp", "Lord Calm", "Male", dob_adult, room)
    _marry(conn, "gd_mund_sp", "gd_wife", wed_old)
    jh.D_OVERRIDE["gd_mund_sp"] = 90
    deeds.learn(conn, "gd_mund_sp", mund_did, "told", tday1 * 1440 + 620, feel=False, queue=False)
    check("P1d absent lover gets deed-based heat once told; mundane favour (winter_stores) adds 0 heat",
          h_away_after["heat"] > 0 and "gd_riv" in h_away_after["rivals"]
          and jh.heat(conn, "gd_mund_sp", "gd_wife", today=tday1)["heat"] == 0,
          f"away1={h_away_after} mund={jh.heat(conn, 'gd_mund_sp', 'gd_wife', today=tday1)}")
    T.cancel_tourney(conn, tid1, why="probe_done", day_ord=tday1)

    # --- P2: Spotted hunt_slip_away ('concealment') -> jealousy_heat spike ---
    hday = today_ord + 10
    _set_clock(conn, hday, 600)
    _move(conn, pid, room)
    _mint_char(conn, "gd_ha", "Ser Guy", "Male", dob_adult, room, roles=("Knight",))
    _mint_char(conn, "gd_hb", "Lady Yvette", "Female", dob_adult, room, roles=("Courtier",))
    _mint_char(conn, "gd_hsp", "Lady Clara", "Female", dob_adult, room, roles=("Courtier",))
    _marry(conn, "gd_ha", "gd_hsp", wed_old)
    jh.D_OVERRIDE["gd_hsp"] = 75
    _move(conn, "gd_ha", room); _move(conn, "gd_hb", room); _move(conn, "gd_hsp", room)
    locs = {pid: room, "gd_ha": room, "gd_hb": room, "gd_hsp": room}
    sh = hunts.start_hunt(conn, pid, mode="local", fort_id=pfort, companion_cids=("gd_ha", "gd_hb", "gd_hsp"), locations=locs)
    spotted_res = None
    for step in range(30):
        dd = hday + step
        hs = hunts.load_state(conn)
        hs["hunts"][sh["hunt_id"]]["day_ord"] = dd
        hs["hunts"][sh["hunt_id"]]["slipped"] = []
        hunts.save_state(conn, hs)
        _set_clock(conn, dd, 600)
        sr = hunts.slip_away(conn, "gd_ha", "gd_hb", locations=locs)
        if sr.get("spotted") and sr.get("deed_id"):
            spotted_res = (dd, sr)
            break
    check("P2a hunt slip_away spotted by co-present spouse mints concealment (hunt_slip_away)",
          bool(spotted_res) and spotted_res[1].get("spotter_cid") == "gd_hsp", str(spotted_res))
    if spotted_res:
        sday, sr = spotted_res
        h_hsp = jh.heat(conn, "gd_hsp", "gd_ha", today=sday)
        # Non-tryst concealment (e.g. vampire secret) adds 0 jealousy heat
        _mint_char(conn, "gd_vsp", "Lady Vera", "Female", dob_adult, room)
        _marry(conn, "gd_ha", "gd_vsp", wed_old)
        jh.D_OVERRIDE["gd_vsp"] = 90
        vc_did = deeds.record(conn, "concealment", "gd_ha", partner_ids=("gd_hb",), minute=sday * 1440 + 610,
                              facts=("vampire",), origin="play", deed_id="deed_gd_vamp_conceal")
        deeds.learn(conn, "gd_vsp", vc_did, "saw", sday * 1440 + 610, feel=False, queue=False)
        check("P2b spotted hunt_slip_away spikes spouse jealousy >= RIVAL_HEAT; non-tryst concealment adds 0",
              h_hsp["heat"] >= jh.RIVAL_HEAT and "gd_hb" in h_hsp["rivals"]
              and any(e["kind"] == "concealment" for e in h_hsp["evidence"])
              and jh.heat(conn, "gd_vsp", "gd_ha", today=sday)["heat"] == 0,
              f"h_hsp={h_hsp} vsp={jh.heat(conn, 'gd_vsp', 'gd_ha', today=sday)}")
    hunts.act(conn, pid, "call_off", locations=locs)

    # --- P3: Burning rival_heats -> rumours.invent_daily slander tale + 90d cooldown + mint_slander ---
    rday = tday1 + 1
    _set_clock(conn, rday, 600)
    _move(conn, "gd_hus", room); _move(conn, "gd_riv", room); _move(conn, "gd_calm", room)
    conn.execute("MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true AND d.rumour_origin = 'invented' DETACH DELETE d")
    br = jh.burning_rival_heats(conn, ["gd_hus", "gd_calm"], today=rday)
    saved_odds = ru.INVENT_ODDS
    try:
        ru.INVENT_ODDS = 1.0
        minted1 = ru.invent_daily(conn, rday, souls=["gd_hus", "gd_calm"])
        minted2 = ru.invent_daily(conn, rday + 35, souls=["gd_hus", "gd_calm"])
    finally:
        ru.INVENT_ODDS = saved_odds
    rdeed = deeds.get(conn, minted1[0]) if minted1 else {}
    rcast = deeds.cast_of(conn, rdeed) if rdeed else []
    sl_id = ru.mint_slander(conn, minted1[0], minute=rday * 1440 + 800) if minted1 else ""
    sl_deed = deeds.get(conn, sl_id) if sl_id else {}
    check("P3 burning romantic rival (non-Deceitful, neutral opinion) invents slanderous tale via invent_daily, obeys 90d cap & mint_slander",
          "gd_hus" in br and "gd_riv" in br["gd_hus"] and "gd_calm" not in br
          and len(minted1) == 1 and len(minted2) == 0
          and rdeed.get("rumour") is True and rdeed.get("rumour_origin") == "invented"
          and rdeed.get("rumour_by") == "gd_hus" and ("gd_riv", "actor") in rcast
          and deeds.via_of(conn, "gd_hus", minted1[0]) == "did"
          and bool(sl_deed) and sl_deed.get("kind") == "slander" and sl_deed.get("victim_id") == "gd_riv",
          f"br={br} m1={minted1} m2={minted2} rcast={rcast} sl={sl_deed}")

    # --- P4: Filed-lance tournament assassination (fatal + survived) -> zero-oracle inquiry ---
    for fatal_want, tag, vic_id, plot_ldr_id, base_off in (
        (True, "P4a tourney fatal filed-lance", "gd_tv_dead", "gd_tpl_dead", 60),
        (False, "P4b tourney survived filed-lance", "gd_tv_surv", "gd_tpl_surv", 85),
    ):
        _mint_char(conn, vic_id, f"Ser {vic_id}", "Male", dob_adult, room, roles=("Knight",))
        _mint_char(conn, plot_ldr_id, f"Lord {plot_ldr_id}", "Male", dob_adult, far_fort, traits=("Deceitful",), roles=("Courtier",))
        _set_clock(conn, today_ord + base_off, 600)
        pl_id = plots.create_plot(conn, kind="murder", leader_id=plot_ldr_id, target_id=vic_id, aim="kill",
                                  court_id=pfort, started_min=(today_ord + base_off) * 1440 + 500, record_deed=False) or ""
        # Pick deterministic day matching lethal vs survived roll
        chosen_day = today_ord + base_off + 3
        for cand_d in range(today_ord + base_off + 3, today_ord + base_off + 35):
            r_try = T.proclaim(conn, pid, "local", day_ord=cand_d, guest_ids=[vic_id, "gd_by1", "gd_by2"])
            if not r_try.get("ok"):
                continue
            tid_try = r_try["tourney_id"]
            roll = T.h01(f"plot_lance|{tid_try}|{cand_d}|{pl_id}")
            if (roll < 0.65) == fatal_want:
                chosen_day = cand_d
                tid_use = tid_try
                break
            T.cancel_tourney(conn, tid_try, why="roll_skip", day_ord=today_ord + base_off)
        else:
            tid_use = ""
        check(f"{tag} setup found deterministic tourney roll", bool(pl_id and tid_use), f"pl={pl_id} tid={tid_use}")
        if not tid_use:
            continue
        _set_clock(conn, chosen_day, 600)
        T.arm_today(conn, chosen_day)
        T.auto_settle_due(conn, chosen_day + 1)
        rec_u = T._load(conn)["tourneys"][tid_use]
        ambs = rec_u.get("ambush_cases") or []
        amb = ambs[0] if ambs else {}
        expected_k = "murder" if fatal_want else "assault"
        _assert_zero_oracle(conn, tag, amb.get("deed_id") or "", amb.get("case_id") or "", plot_ldr_id, pid, expected_k, "filed_lance")
        if fatal_want:
            check(f"{tag} victim is dead & plot succeeded", not T._alive(conn, vic_id) and (plots.get_plot(conn, pl_id) or {}).get("state") == "succeeded")
        else:
            check(f"{tag} victim survived wounded & plot failed", T._alive(conn, vic_id) and conditions.worst_sev(conditions.conditions_of(conn, vic_id)) >= 3
                  and (plots.get_plot(conn, pl_id) or {}).get("state") == "failed")

    # --- P5: Covert hunt ambush (fatal + survived) -> zero-oracle inquiry ---
    for fatal_want, tag, vic_id, plot_ldr_id, base_off in (
        (True, "P5a hunt fatal ambush", "gd_hv_dead", "gd_hpl_dead", 130),
        (False, "P5b hunt survived ambush", "gd_hv_surv", "gd_hpl_surv", 160),
    ):
        d0 = today_ord + base_off
        _set_clock(conn, d0, 600)
        _move(conn, pid, room); _move(conn, "gd_by1", room); _move(conn, "gd_by2", room)
        _mint_char(conn, vic_id, f"Ser {vic_id}", "Male", dob_adult, room, roles=("Knight",))
        _mint_char(conn, plot_ldr_id, f"Lord {plot_ldr_id}", "Male", dob_adult, far_fort, traits=("Deceitful",), roles=("Courtier",))
        pl_id = plots.create_plot(conn, kind="kill", aim="blade", leader_id=plot_ldr_id, target_id=vic_id,
                                  court_id=pfort, state="ripe", started_min=d0 * 1440, record_deed=False) or ""
        h_id = ""
        for step in range(25):
            dk = d0 + step
            _set_clock(conn, dk, 600)
            _move(conn, pid, room)
            hs0 = hunts.start_hunt(conn, pid, mode="local", fort_id=pfort, companion_cids=(vic_id, "gd_by1", "gd_by2"))
            if not hs0.get("ok"):
                continue
            cand_hid = hs0["hunt_id"]
            roll = hunts._h01("hunt_plot_strike", cand_hid, pl_id, dk)
            if (roll < 0.65) == fatal_want:
                h_id = cand_hid
                break
            hunts.act(conn, pid, "call_off")
        check(f"{tag} setup found deterministic hunt roll", bool(pl_id and h_id), f"pl={pl_id} hid={h_id}")
        if not h_id:
            continue
        for ak in ("ride_out", "track_boar", "drive_together", "hold_spears", "return_home"):
            hunts.act(conn, pid, ak)
        rec_h = hunts.load_state(conn)["hunts"][h_id]
        amb = rec_h.get("ambush_case") or {}
        expected_k = "murder" if fatal_want else "assault"
        _assert_zero_oracle(conn, tag, amb.get("deed_id") or "", amb.get("case_id") or "", plot_ldr_id, pid, expected_k, "unmarked_fletching")
        if fatal_want:
            check(f"{tag} victim is dead & plot succeeded", hunts._is_dead(conn, vic_id) and (plots.get_plot(conn, pl_id) or {}).get("state") == "succeeded")
        else:
            check(f"{tag} victim survived with grave wound & plot failed", not hunts._is_dead(conn, vic_id)
                  and conditions.worst_sev(conditions.conditions_of(conn, vic_id)) >= 4
                  and (plots.get_plot(conn, pl_id) or {}).get("state") == "failed")

    # --- P6: Virtue Axis & Kuzu Law #10 ---
    req_kinds = {"favour", "concealment", "slander", "murder", "assault"}
    null_mems = [r for r in _rows(conn, "MATCH (m:MemoryNode) WHERE m.id STARTS WITH 'mem_ev_sight_tourney_favour_' "
                                        "RETURN m.id, m.subjective_summary, m.memory_type, m.moments, m.deed_id")
                 if any(v is None for v in r)]
    check("P6 Virtue Axis kinds registered & zero NULL STRING columns on favour MemoryNodes",
          req_kinds <= set(virtues.DEED_VIRTUES) and not null_mems, f"null_mems={null_mems}")


def main():
    work = tempfile.mkdtemp(prefix="gatherings_drama_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "gatherings_drama_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst)
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        jh.D_OVERRIDE.clear()
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
