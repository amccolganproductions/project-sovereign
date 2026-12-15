"""Playable Tournaments Probe (OI-2615, OI-4677):
T1  options, proclaim, lead-time guard, EventNode, NPC guests.invite vs Player diplomacy invite (zero player errand)
T2  zero-coin-mint/burn conservation across proclaim, wagers, crowning payouts & cancel refund (escrow drains to 0)
T3  open-air lists venue (loc_tourney_<fort>, courtyard, all STRING cols non-null), GameState persistence, cast stash/restore
T4  full hybrid loop (opening -> archery -> joust -> FightStrip blunted melee -> on_melee_ended -> crowning -> aftermath -> done),
    favours, fight.py blunted cap (sev <= 3, 0 kill), fight_law skip vs exposed plot crime, tournament deed + virtues + herald
T5  telegraphed a outrance + court_plots lance conspiracy (pre-tilt clue, warn_accident thwart/expose, unwarned strike/closure)
T6  captive parity, npc_sinks AI tourney (SINKS_OFF + peace + reserves), and N daily passes == 1 N-day jump bit-for-bit parity

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe tournaments_probe
"""
import datetime, json, os, shutil, sys, tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def _world_coin(conn):
    from db import econ, purse as P, strongbox
    cg = int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0)
    tg = int(_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0] or 0)
    bg = sum(int(P.balance(conn, (P.BOX, o))) for o in strongbox.box_owners(conn))
    es = econ.load(conn)
    eg = sum(int((ct or {}).get("folk_d", 0)) + int((ct or {}).get("church_d", 0)) for ct in (es.get("counties") or {}).values())
    return cg + tg + bg + eg


def _boost_chest(conn, cid, amount=20000):
    from db import feasts
    h = feasts.house_of(conn, cid)
    if h["pool"] and h["pool"][0][0] == "title":
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": h["pool"][0][1], "g": int(amount)})
    else:
        conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": cid, "g": int(amount)})


def _pick_cast(conn):
    from db import feasts, guests as G, war_engine as WE
    pid = str(feasts._player_id(conn) or "")
    wt = {t for w in WE.active_wars(conn) for t in (w.get("attacker_title"), w.get("defender_title"))}
    snap = feasts.titles_snapshot(conn)
    rulers = [c for c in sorted(snap) if c != pid and not ({t[0] for t in snap[c]} & wt) and not G._is_dead_or_missing(conn, c) and not G._is_captive(conn, c) and feasts.seat_fort(conn, feasts.house_of(conn, c, snap))]
    npc_host = rulers[0] if rulers else ""
    other_npc = next((c for c in rulers[1:] if c != npc_host), "")
    # Find adult living non-captive NPCs at player's fort
    pfort = feasts.seat_fort(conn, feasts.house_of(conn, pid))
    locals_p = [c for c in sorted(feasts.fort_souls(conn, pfort, exclude=(pid,))) if not G._is_dead_or_missing(conn, c) and not G._is_captive(conn, c) and not G._char_health_and_age(conn, c)[1]]
    return pid, pfort, npc_host, other_npc, locals_p


def run(conn, work, src):
    from db import conditions, diplomacy as DP, econ, feasts, fight as FIGHT, fight_law
    from db import finance_engine as fe, guests as G, npc_sinks, plots as PLOTS, purse as P, tournaments as T

    fe.ensure_schema(conn)
    T.ensure_schema(conn)
    today_ord, today = econ.world_date(conn)
    econ_st = econ.load(conn)
    econ.ensure_seeded(conn, econ_st, today_ord, today)
    econ.save(conn, econ_st)

    pid, pfort, npc_host, other_npc, locals_p = _pick_cast(conn)
    check("setup: player, fort, npc_host, local contenders found", bool(pid and pfort and npc_host and len(locals_p) >= 2), f"pid={pid} host={npc_host} locals={len(locals_p)}")
    if not (pid and pfort and npc_host and len(locals_p) >= 2):
        return

    _boost_chest(conn, pid, 25000)
    _boost_chest(conn, npc_host, 25000)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": pid})
    for c in locals_p[:3]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 2000", {"c": c})
    if other_npc:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 2000", {"c": other_npc})

    # --- T1: options, lead-time guard, NPC proclaim inviting Player (diplomacy, NO guests errand) ---
    opts = T.options(conn, pid)
    check("T1 options returns 3 tiers", opts["ok"] and [t["tier"] for t in opts["tiers"]] == ["local", "grand", "royal"])
    bad_lead = T.proclaim(conn, npc_host, "local", day_ord=today_ord, guest_ids=[pid, other_npc] if other_npc else [pid])
    check("T1 proclaim refuses insufficient lead time", not bad_lead["ok"] and bad_lead["reason"] == "lead_time", str(bad_lead))

    nfort = feasts.seat_fort(conn, feasts.house_of(conn, npc_host))
    lead_n = max(4, int(G.min_lead_days(conn, nfort, [pid] + ([other_npc] if other_npc else [])) or 0) + 1)
    c0 = _world_coin(conn)
    r_npc = T.proclaim(conn, npc_host, "local", day_ord=today_ord + lead_n, guest_ids=[pid] + ([other_npc] if other_npc else []))
    check("T1 NPC proclaim succeeds", r_npc["ok"] and bool(r_npc["tourney_id"]) and bool(r_npc["event_id"]), str(r_npc))
    tid_npc, eid_npc = r_npc["tourney_id"], r_npc["event_id"]
    early_ent = T.enter_lists(conn, pid, tid_npc)
    check("T1 enter_lists refuses future scheduled tournament before day_ord", not early_ent["ok"] and early_ent["reason"] == "not_open_yet", str(early_ent))
    dup_npc = T.proclaim(conn, npc_host, "local", day_ord=today_ord + lead_n, guest_ids=[pid])
    check("T1 duplicate proclaim returns already_scheduled cleanly", not dup_npc["ok"] and dup_npc["reason"] == "already_scheduled" and dup_npc["tourney_id"] == tid_npc)
    check("T2 proclaim conserves total world coin (0 mint/burn)", _world_coin(conn) == c0, f"before={c0} after={_world_coin(conn)}")
    check("T2 escrow holds exact prize_d", T._ebal(conn, tid_npc) == r_npc["prize_d"])

    ev_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.type, e.description, e.detail, e.target_id, e.thread_id", {"id": eid_npc})
    ev_det = json.loads(ev_row[2] or "{}") if ev_row else {}
    check("T1 EventNode created with type=tournament & non-null STRING cols & player in invitees",
          bool(ev_row and ev_row[0] == "tournament" and ev_row[1] and ev_row[3] == "" and ev_row[4] == "" and pid in (ev_det.get("invitees") or [])))
    gst = G.load_state(conn).get("guests") or {}
    p_guest_entries = [g for g in gst.values() if g.get("event_id") == eid_npc and g.get("cid") == pid]
    check("T1 player NEVER receives a guests.py noble_travel errand", len(p_guest_entries) == 0, str(p_guest_entries))
    if other_npc:
        npc_guest_entries = [g for g in gst.values() if g.get("event_id") == eid_npc and g.get("cid") == other_npc]
        check("T1 NPC guest invited via guests.invite", len(npc_guest_entries) >= 1)
    dp_in = [i for i in (DP.load_state(conn).get("instruments") or {}).values() if i.get("kind") == "tourney_invite" and i.get("to_cid") == pid and (i.get("payload") or {}).get("tourney_id") == tid_npc]
    check("T1 player invited via diplomacy tourney_invite card/letter", len(dp_in) >= 1)
    ans = T.answer_invite(conn, pid, tid_npc, True)
    ev_det2 = json.loads((_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": eid_npc}) or ["{}"])[0])
    check("T1 answer_invite records acceptance on EventNode", ans["ok"] and ans["status"] == "accepted" and ev_det2.get("answers", {}).get(pid) == "yes")

    # --- T2: wager conservation, short-coin refusal, cancel refund drains escrow to 0 ---
    bettor, opp = pid, locals_p[0]
    w_bad = T.place_wager(conn, bettor, opp, npc_host, 999999, tid_npc)
    check("T2 short-coin wager refused cleanly", not w_bad["ok"] and w_bad["reason"] == "short_coin")
    w_ok = T.place_wager(conn, bettor, opp, npc_host, 50, tid_npc)
    check("T2 valid wager succeeds & conserves world coin", w_ok["ok"] and _world_coin(conn) == c0 and T._ebal(conn, tid_npc) == r_npc["prize_d"] + 100)
    canc = T.cancel_tourney(conn, tid_npc, why="war_outbreak", day_ord=today_ord)
    check("T2 cancel refunds 100% prize + wagers, escrow=0, world coin exact",
          canc["ok"] and T._ebal(conn, tid_npc) == 0 and _world_coin(conn) == c0 and canc["refunded_d"] == r_npc["prize_d"] + 100,
          f"bal={T._ebal(conn, tid_npc)} ref={canc.get('refunded_d')} coin_diff={_world_coin(conn) - c0}")

    # --- T3 & T4: Full player-hosted hybrid loop, open-air lists, blunted FightStrip melee, deed & herald ---
    tday = today_ord + 3
    p_orig_loc = T._loc_of(conn, pid)
    npc_orig_loc = T._loc_of(conn, locals_p[0])
    c1 = _world_coin(conn)
    r_p = T.proclaim(conn, pid, "local", day_ord=tday, guest_ids=locals_p[:3])
    check("T3 player proclaim succeeds", r_p["ok"] and _world_coin(conn) == c1, str(r_p))
    tid_p = r_p["tourney_id"]

    armed = T.arm_today(conn, tday)
    check("T3 arm_today opens lists ground", tid_p in armed)
    sid, rid = T.lists_struct_id(pfort), T.lists_room_id(pfort)
    lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.footprint, l.visual_buildings, l.visual_roads, l.blob", {"id": sid})
    rrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob", {"id": rid})
    rblob = json.loads(rrow[1] or "{}") if rrow else {}
    sblob = json.loads(lrow[4] or "{}") if lrow else {}
    check("T3 lists Structure & Room valid (courtyard, tourney_lists, non-null STRING cols, no mutable queue in blob)",
          bool(lrow and lrow[0] == "Structure" and lrow[1] == "" and lrow[2] == "" and lrow[3] == "" and sblob.get("tourney_lists")
               and "bracket" not in sblob and "wagers" not in sblob and rrow and rblob.get("room_role") == "tourney_lists"
               and (rblob.get("style") or {}).get("kind") == "courtyard"))

    ent = T.enter_lists(conn, pid, tid_p)
    check("T3 enter_lists places player & cast into lists room", ent["ok"] and T._loc_of(conn, pid) == rid and T._loc_of(conn, locals_p[0]) == rid)
    ctx_lists = T.active_context_for(conn, pid, rid)
    ctx_keep = T.active_context_for(conn, pid, p_orig_loc) if p_orig_loc else None
    check("T3 active_context_for works in lists room & host fort (can_join stays True for entered host)",
          bool(ctx_lists and ctx_lists["kind"] == "tournament" and ctx_lists["tourney_id"] == tid_p and ctx_lists.get("can_join") is True and (not p_orig_loc or ctx_keep)))

    st_p = T.state_for_player(conn, pid)
    check("T4 state_for_player returns WarFieldState + fort_id + folio", st_p["active"] and st_p.get("fort_id") == pfort and st_p["folio"]["tourney_id"] == tid_p and st_p["scene"]["phase"] == "opening_pavilion")
    fav = T.bestow_favour(conn, locals_p[0], pid, tid_p)
    wag = T.place_wager(conn, pid, locals_p[0], pid, 40, tid_p)
    check("T4 favour + wager accepted & coin conserved", fav["ok"] and wag["ok"] and _world_coin(conn) == c1)
    fol_check = wag["folio"]
    check("T4 folio client schema parity (list favours, enriched entrants/wagers/archery/melee/fort_id)",
          isinstance(fol_check.get("favours"), list) and len(fol_check["favours"]) == 1 and fol_check["favours"][0].get("contender_cid") == pid
          and isinstance(fol_check.get("wagers"), list) and fol_check["wagers"][0].get("pick_cid") == pid and bool(fol_check["wagers"][0].get("bettor_name"))
          and any(e.get("cid") == pid and bool(e.get("favour_from_name")) for e in (fol_check.get("entrants") or []))
          and fol_check.get("fort_id") == pfort and isinstance(fol_check.get("archery"), dict) and "status" in fol_check["archery"])

    a1 = T.act(conn, pid, "begin_archery")
    check("T4 opening -> archery", a1["ok"] and a1["scene"]["phase"] == "archery")
    a2 = T.act(conn, pid, "shoot_steady")
    b0 = (a2["folio"]["bracket"][0][0] if (a2["folio"].get("bracket") and a2["folio"]["bracket"][0]) else {})
    check("T4 archery -> joust_rounds with enriched bracket & archery names",
          a2["ok"] and a2["scene"]["phase"] == "joust_rounds" and bool(a2["folio"]["archery"].get("winner_cid"))
          and all(bool(s.get("name")) for s in (a2["folio"]["archery"].get("scores") or []))
          and bool(b0.get("a_cid") and b0.get("a_name") and b0.get("status")))

    # Step through joust bracket until melee
    guard_steps = 0
    cur_ph = a2["scene"]["phase"]
    while cur_ph == "joust_rounds" and guard_steps < 20:
        chips = {c["id"] for c in (T.state_for_player(conn, pid).get("scene") or {}).get("chips") or []}
        move = "tilt_couched" if "tilt_couched" in chips else "run_joust_round"
        ar = T.act(conn, pid, move)
        cur_ph = ar["scene"]["phase"]
        guard_steps += 1
    check("T4 joust bracket advances cleanly to melee without accidental kills",
          cur_ph == "melee" and all(T._alive(conn, c) for c in T._load(conn)["tourneys"][tid_p]["entrants"]), f"ph={cur_ph}")

    # Launch melee (live FightStrip if player in finals, else quick -> on_melee_ended)
    crimes_before = int((_one(conn, "MATCH (k:CaseNode) RETURN count(k)") or [0])[0] or 0)
    am = T.act(conn, pid, "begin_melee")
    check("T4 begin_melee succeeds", am["ok"], str(am))
    if am.get("fight"):
        # Re-entering begin_melee while interactive fight is live must return active fight, NOT fallback-crown!
        am_re = T.act(conn, pid, "begin_melee")
        check("T4 begin_melee re-entry while fight live resumes FightStrip without premature crowning",
              am_re["ok"] and bool(am_re.get("fight")) and not T._load(conn)["tourneys"][tid_p].get("crowned"), str(am_re))
        # Drive interactive FightStrip to yield/KO
        ex_guard = 0
        while FIGHT.current(conn) and ex_guard < 30:
            FIGHT.exchange(conn, "strike", tday * 1440 + 780 + ex_guard)
            ex_guard += 1
    rec_after = T._load(conn)["tourneys"][tid_p]
    crimes_after = int((_one(conn, "MATCH (k:CaseNode) RETURN count(k)") or [0])[0] or 0)
    check("T4 on_melee_ended advances to crowning, settles prizes & wagers, zero crime filed, zero coin drift",
          rec_after["phase"] == "crowning" and rec_after["crowned"] and bool(rec_after["champion_cid"])
          and T._ebal(conn, tid_p) == 0 and _world_coin(conn) == c1 and crimes_after == crimes_before,
          f"ph={rec_after['phase']} bal={T._ebal(conn, tid_p)} dcoin={_world_coin(conn) - c1} dcrime={crimes_after - crimes_before}")
    check("T4 tournament deed minted & EventNode resolved",
          bool(rec_after["deed_id"]) and (_one(conn, "MATCH (d:Deed {id: $id}) RETURN d.kind", {"id": rec_after["deed_id"]}) or [""])[0] == "tournament"
          and (_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": rec_after["event_id"]}) or [""])[0] == "resolved")

    af1 = T.act(conn, pid, "to_aftermath")
    af2 = T.act(conn, pid, "leave_lists")
    check("T4 crowning -> aftermath -> done & cast restored",
          af1["ok"] and af2["ok"] and af2["scene"]["done"]
          and (not p_orig_loc or T._loc_of(conn, pid) == p_orig_loc)
          and (not npc_orig_loc or T._loc_of(conn, locals_p[0]) == npc_orig_loc))

    # --- T4b: Direct blunted fight.py cap & fight_law exposed-plot gate ---
    fa, fb = locals_p[0], locals_p[1]
    T._move_loc(conn, fa, rid); T._move_loc(conn, fb, rid)
    for k in range(4):
        qf = FIGHT.quick(conn, [fa], [fb], kind="duel_yield", room_id=rid, now_min=(tday + 1) * 1440 + 10 * k, aims={fa: "sport", fb: "sport"}, weapons={fa: "sword", fb: "sword"}, meta={"tourney_id": "trn_blunt_test", "tourney_blunted": True, "outrance": False})
    sevs = [conditions.worst_sev(conditions.conditions_of(conn, c)) for c in (fa, fb)]
    check("T4b blunted fight.py never kills & caps wound sev <= 3", T._alive(conn, fa) and T._alive(conn, fb) and max(sevs) <= 3, f"sevs={sevs}")
    ev_law = []
    law_skip = fight_law.record(conn, {"fight_id": "f_skip", "kind": "duel_yield", "room_id": rid, "meta": {"tourney_id": "trn_x", "tourney_blunted": True}, "fighters": {fa: {"side": "a", "weapon": "sword", "dead": False, "wounded_sev": 2}, fb: {"side": "b", "weapon": "sword", "dead": False, "wounded_sev": 1}}, "winner_side": "a", "ended_by": "yield"}, tday * 1440 + 800, ev_law)
    check("T4b fight_law skips unlawful brawl filing for normal tourney bout", law_skip == [] and len(ev_law) == 0)
    law_plot = fight_law.record(conn, {"fight_id": "f_plot", "kind": "duel_yield", "room_id": rid, "meta": {"tourney_id": "trn_x", "plot_id": "p_exp", "plot_exposed": True}, "fighters": {fa: {"side": "a", "weapon": "sword", "dead": False, "wounded_sev": 0}, fb: {"side": "b", "weapon": "sword", "dead": True, "wounded_sev": 4}}, "winner_side": "a", "ended_by": "dead"}, tday * 1440 + 805, [])
    check("T4b fight_law DOES file murder deed when exposed plot kills in tourney", len(law_plot) >= 1, str(law_plot))

    # --- T5: court_plots lance conspiracy (clue -> warn_accident thwart vs unwarned strike) & a outrance ---
    t5_day = today_ord + 12
    plot1 = PLOTS.create_plot(conn, kind="murder", leader_id=npc_host, target_id=pid, aim="kill", court_id=pfort, started_min=today_ord * 1440 + 600) or ""
    r5 = T.proclaim(conn, pid, "local", day_ord=t5_day, guest_ids=locals_p[:3])
    tid5 = r5["tourney_id"]
    T.arm_today(conn, t5_day)
    e5 = T.enter_lists(conn, pid, tid5)
    check("T5 active lethal plot surfaces pre-tilt lance clue", bool(plot1 and any("filed" in s.lower() or "lance" in s.lower() for s in e5["scene"]["narration"])), str(e5["scene"]["narration"]))
    # Advance to joust_rounds and verify inspect_lances removes inspect_lances chip immediately (no stale _load order bug!)
    T.act(conn, pid, "begin_archery"); T.act(conn, pid, "shoot_steady")
    il_res = T.act(conn, pid, "inspect_lances")
    p1_state = (PLOTS.get_plot(conn, plot1) or {}).get("state")
    il_chips = {c["id"] for c in (il_res.get("scene") or {}).get("chips") or []}
    check("T5 inspect_lances exposes conspiracy & immediately drops stale inspect_lances chip",
          il_res["ok"] and p1_state == "exposed" and "inspect_lances" not in il_chips, f"state={p1_state} chips={il_chips}")
    w5 = T.warn_accident(conn, locals_p[0], pid, tid5)
    check("T5 repeated warn_accident after thwart returns safe thwarted=False", w5["ok"] and w5["thwarted"] is False, str(w5))
    ch_o = T.challenge_tilt(conn, pid, locals_p[0], tid5, outrance=True)
    check("T5 challenge_tilt(outrance=True) recorded", ch_o["ok"] and ch_o["outrance"])
    T.cancel_tourney(conn, tid5, why="test_cleanup", day_ord=t5_day)

    # T5c: Distant uninvited AI tournament must NOT leak active=True into player state_for_player!
    d_far = today_ord + 15
    r_far = T.proclaim(conn, npc_host, "local", day_ord=d_far, guest_ids=[other_npc] if other_npc else [])
    if r_far.get("ok"):
        T.arm_today(conn, d_far)
        st_far = T.state_for_player(conn, pid)
        check("T5c distant uninvited AI tournament hidden from player state_for_player", not st_far["active"] and not st_far["live"], str(st_far))
        T.cancel_tourney(conn, r_far["tourney_id"], why="test_cleanup", day_ord=d_far)

    # Unwarned plot strike + closure
    t5b_day = today_ord + 18
    tgt5b = locals_p[1]
    plot2 = PLOTS.create_plot(conn, kind="murder", leader_id=npc_host, target_id=tgt5b, aim="kill", court_id=pfort, started_min=today_ord * 1440 + 610) or ""
    r5b = T.proclaim(conn, pid, "local", day_ord=t5b_day, guest_ids=[locals_p[0], tgt5b, locals_p[2] if len(locals_p) > 2 else npc_host])
    T.auto_settle_due(conn, t5b_day + 1)
    p2_state = (PLOTS.get_plot(conn, plot2) or {}).get("state")
    check("T5 unwarned lance conspiracy strikes & closes plot (succeeded/failed)", p2_state in ("succeeded", "failed"), f"state={p2_state}")

    # --- T6: Captive parity & npc_sinks AI tourney (SINKS_OFF respected) ---
    r_cap = T.proclaim(conn, pid, "local", day_ord=today_ord + 22, guest_ids=locals_p[:2])
    if r_cap.get("ok"): T.arm_today(conn, today_ord + 22)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d", {"c": pid, "d": today_ord + 30})
    st_cap = T.state_for_player(conn, pid)
    check("T6 captive player refused by proclaim & act and gets live=False with captive folio",
          not T.proclaim(conn, pid, "local", day_ord=today_ord + 40)["ok"] and not T.act(conn, pid, "resume")["ok"]
          and not st_cap["active"] and (not r_cap.get("ok") or (st_cap.get("folio") or {}).get("captive") is True))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": pid})
    if r_cap.get("ok"): T.cancel_tourney(conn, r_cap["tourney_id"], why="test_cleanup", day_ord=today_ord + 22)

    fin_s = fe._load_state(conn)
    h_npc = feasts.house_of(conn, npc_host)
    snap_s = feasts.titles_snapshot(conn)
    prev_off = feasts.SINKS_OFF
    try:
        feasts.SINKS_OFF = True
        check("T6 npc_sinks._tournament respects feasts.SINKS_OFF", npc_sinks._tournament(conn, fin_s, today_ord + 25, npc_host, h_npc, 20000, econ_st, snap_s, {}) == 0)
        feasts.SINKS_OFF = False
        did_ai = npc_sinks._tournament(conn, fin_s, today_ord + 25, npc_host, h_npc, 20000, econ_st, snap_s, {})
        ai_logs = [e for e in fin_s.get("npc_ai_log", []) if e.get("what") == "tournament" and e.get("ruler") == npc_host]
        check("T6 npc_sinks._tournament proclaims & logs AI tournament when rich & peaceful", did_ai == 1 and len(ai_logs) >= 1)
    finally:
        feasts.SINKS_OFF = prev_off

    # --- T6b: N daily passes == 1 N-day jump bit-for-bit parity on twin world copies ---
    def _run_parity(tag, daily):
        db2, c2 = ph.open_world(ph.fresh_world(work, src, f"tourney_par_{tag}"))
        try:
            fe.ensure_schema(c2); T.ensure_schema(c2)
            t0, d0 = econ.world_date(c2)
            es2 = econ.load(c2); econ.ensure_seeded(c2, es2, t0, d0); econ.save(c2, es2)
            p2, _, nh2, _, loc2 = _pick_cast(c2)
            _boost_chest(c2, nh2, 20000)
            nf2 = feasts.seat_fort(c2, feasts.house_of(c2, nh2))
            target_d = t0 + max(5, int(G.min_lead_days(c2, nf2, loc2[:3]) or 0) + 1)
            pr = T.proclaim(c2, nh2, "local", day_ord=target_d, guest_ids=loc2[:3])
            tid2 = pr["tourney_id"]
            if daily:
                for dd in range(t0 + 1, target_d + 2):
                    T.arm_today(c2, dd); T.auto_settle_due(c2, dd)
            else:
                T.arm_today(c2, target_d + 1); T.auto_settle_due(c2, target_d + 1)
            rec2 = T._load(c2)["tourneys"][tid2]
            return (rec2["champion_cid"], rec2["runner_up_cid"], (rec2.get("archery") or {}).get("winner_cid"), rec2["deed_id"], T._ebal(c2, tid2), _world_coin(c2))
        finally:
            ph.close_world(db2, c2)

    pa, pb = _run_parity("daily", True), _run_parity("jump", False)
    check("T6b N daily passes == 1 N-day jump bit-for-bit parity (champion, runner_up, archery, deed, coin)", pa == pb and bool(pa[0]) and pa[4] == 0, f"daily={pa} jump={pb}")


def main():
    work = tempfile.mkdtemp(prefix="tournaments_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "tournaments_probe"))
            ph.assert_single_identity()
            run(conn, work, src)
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
