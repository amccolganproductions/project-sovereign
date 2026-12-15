"""Milestone 1 probe: vitals, endeavours, Span overhaul + vampire wake, current_thread.
World-agnostic, NO_LLM, runs on a pristine world copy."""
import datetime as _dt, os, shutil, sys, tempfile
from unittest.mock import patch

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import player_needs as pn
from db import (conditions, current_thread as ct, drama_engine as de, econ,
                endeavours, finance_engine as fe, finance_works as fw,
                justice_engine as je, needs, probe_harness as ph, soul as _soul,
                span_engine as se, span_pursuits as sp, span_tables as st,
                temp_traits_engine as tte)

PASSED, FAILED = [], []

def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail and not cond else ""))

def _one(conn, q, p=None):
    r = ph.rows(conn, q, p or {})
    return r[0] if r else None

def _total_coin(conn, est):
    cg = int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0)
    return cg + sum(int((cty or {}).get("folk_d") or 0) for cty in (est.get("counties") or {}).values())

def _find_cast(conn, now_min):
    pid = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    adults, castle_c, town_c, hamlet_c = [], None, None, None
    for cid, is_ph, s_raw, roles, home in ph.rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, coalesce(c.is_placeholder, false), c.soul, c.roles, coalesce(c.home_id, '') ORDER BY c.id"):
        if cid == pid:
            continue
        rset = set(roles or ())
        if (len(adults) < 2 or not castle_c) and not is_ph and _soul.has_soul({"soul": s_raw}):
            if not needs._is_child(needs.sheet_for(conn, cid, now_min)):
                adults.append(cid)
                if not castle_c and "Household" in rset:
                    castle_c = cid
        if home and (not town_c or not hamlet_c):
            _, sett, fort, efort = ct._place_chain(conn, home)
            if not hamlet_c and sett and sett["type"] == "Hamlet" and efort:
                hamlet_c = cid
            if not town_c and sett and sett["type"] in ("Settlement", "Village") and not fort and "Household" not in rset:
                town_c = cid
        if len(adults) >= 2 and castle_c and town_c and hamlet_c:
            break
    return pid, adults, castle_c, town_c, hamlet_c

def test_vitals(conn, pid, a, b, now_min):
    needs.activate_player(conn, pid, now_min)
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = [], c.temp_traits = '[]', "
                 "c.health = 82, c.stress = 18, c.piety = 64, c.excommunicated = false", {"id": pid})
    p = pn.payload(conn)
    check("mortal payload has exact 4 vitals, no Sims bars, forced=None",
          isinstance(p, dict) and set(p["levels"]) == {"health", "energy", "stress", "piety"}
          and p["forced"] is None and needs.player_body_check(conn, pid, now_min) == ([], None), f"p={p}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = ['Vampire'], c.needs_live = false", {"id": a})
    needs.set_thirst(conn, a, 100, now_min)
    t15, t30 = needs.thirst_level(conn, a, now_min + 360 * 60), needs.thirst_level(conn, a, now_min + 720 * 60)
    check("vampire 30d thirst drains decoupled from needs_live",
          needs.THIRST_FULL_HOURS == 720 and needs.THIRST_DANGER_AT == 25 and t15 == 50 and t30 == 0, f"t15={t15}, t30={t30}")
    needs.activate(conn, a, now_min); needs.set_thirst(conn, a, 32, now_min); needs.set_level(conn, a, now_min, energy=15)
    needs.deal_bars(conn, [a], now_min + 1440, "probe_seed")
    check("deal_bars restores energy without resetting vampire thirst",
          (needs.read(conn, a, now_min + 1440) or {}).get("energy", 0) >= 50 and needs.thirst_level(conn, a, now_min + 1440) < 32)
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = [], c.hidden_traits = [], "
                 "c.temp_traits = '[]', c.last_intimacy_min = 0, c.need_love_at = $t", {"id": b, "t": now_min})
    no_l = [x["trait"] for x in tte.get_active_temp_traits(conn, b, now_min + 10 * 1440)]
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = ['Lustful']", {"id": b})
    d0 = [x["trait"] for x in tte.get_active_temp_traits(conn, b, now_min)]
    d7 = [x["trait"] for x in tte.get_active_temp_traits(conn, b, now_min + 7 * 1440)]
    check("Frustrated is Lustful-only after 7d (never Day 0, never non-Lustful)",
          "Frustrated" not in no_l and "Frustrated" not in d0 and "Frustrated" in d7, f"no_l={no_l}, d0={d0}, d7={d7}")
    d_ord = (now_min + 7 * 1440) // 1440
    sp._resolve_baby_beat(conn, {"id": "spn_i", "pid": pid, "lord_id": pid, "start_day": d_ord, "days": 7,
                                 "done": 7, "beat_log": [], "headlines": []},
                          b, "be_intimate", 0, 7, a, st.PURSUITS["be_intimate"], pid)
    after_i = [x["trait"] for x in tte.get_active_temp_traits(conn, b, d_ord * 1440 + 600)]
    check("Span intimacy stamps last_intimacy_min and clears Frustrated",
          int(_one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.last_intimacy_min, 0)", {"id": b})[0] or 0) > 0
          and "Frustrated" not in after_i, f"after={after_i}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.drink_cups = 0, c.last_drink_min = 0, c.temp_traits = '[]'", {"id": pid})
    k1, k2 = needs.drink(conn, pid, now_min, cups=2), needs.drink(conn, pid, now_min + 30, cups=2)
    check("drink() rolling 3h drink_cups -> Tipsy then Drunk",
          k1["cups"] == 2 and k1["trait"] == "Tipsy" and k2["cups"] == 4 and k2["trait"] == "Drunk", f"k1={k1}, k2={k2}")

def test_endeavours(conn, a, b, now_min):
    d_ord, wk = now_min // 1440, endeavours.week_of(now_min // 1440)
    fs = fe._load_state(conn)
    fs.pop("effort_wk", None); fs.pop("effort_wk_week", None); fs["endeavour_week"] = wk - 1
    conn.__dict__.pop("_sov_effort_state", None)
    est0 = econ.load_state(conn)
    for co, cty in (est0.get("counties") or {}).items():
        cty["folk_d"] = max(int(cty.get("folk_d") or 0), econ.folk_reserve(est0, co) + 5000)
    econ.save_state(conn, est0); tot0 = _total_coin(conn, est0)
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 45, c.piety = 40", {"id": a})
    r1 = endeavours.apply_live_unit(conn, a, "work_craft", day_ord=d_ord, now_min=now_min, finance_state=fs)
    r2 = endeavours.apply_live_unit(conn, a, "devotion", day_ord=d_ord, now_min=now_min, finance_state=fs)
    r3 = endeavours.apply_live_unit(conn, a, "play_social", companion_cid=b, day_ord=d_ord, now_min=now_min, finance_state=fs, units=4)
    rc = endeavours.apply_live_unit(conn, a, "work_craft", day_ord=d_ord, now_min=now_min, finance_state=fs)
    r_nc = endeavours.apply_live_unit(conn, b, "work_craft", day_ord=d_ord, now_min=now_min, finance_state=fs, allow_coin=False)
    tot1 = _total_coin(conn, econ.load_state(conn))
    check("apply_live_unit applies comfort/piety/coin/social, caps 6u/wk, allow_coin=False, conserves coin 1:1",
          r1["ok"] and r2["applied"].get("piety", 0) > 0 and r2["applied"].get("stress", 0) < 0
          and r3["remaining"] == 0 and rc["capped"] is True and rc["units"] == 0 and "coin_d" not in r_nc["applied"]
          and endeavours.resolve_pastime_kind("walk in the forest") == "play_pastime" and tot1 == tot0,
          f"r2={r2}, r3={r3}, rc={rc}, r_nc={r_nc}, coin={tot0}->{tot1}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.piety = 0, c.stress = 50", {"id": b})
    ga0 = int(_one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": a})[0] or 0)
    est_w = econ.load_state(conn); tw0 = _total_coin(conn, est_w)
    rw = endeavours.weekly_offscreen_pass(conn, fs, est_w, d_ord, wk)
    tw1 = _total_coin(conn, est_w)
    ga1 = int(_one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": a})[0] or 0)
    pb1 = int(_one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.piety, -1)", {"id": b})[0])
    rdup = endeavours.weekly_offscreen_pass(conn, fs, est_w, d_ord, wk)
    check("weekly_offscreen_pass conserves coin 1:1, skips live-capped soul, keeps piety=0, idempotent",
          rw.get("souls", 0) > 0 and tw1 == tw0 and ga1 == ga0 and pb1 <= 4 and rdup.get("skipped") is True,
          f"rw={rw}, coin={tw0}->{tw1}, gold={ga0}->{ga1}, pb1={pb1}, dup={rdup}")

def test_span(conn, pid, now_min):
    d_ord = now_min // 1440
    fr = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"p": pid})
    fort_id = (ct._place_chain(conn, fr[0])[2] or {}).get("id", "") if fr else ""
    co_id = je.county_of(conn, fort_id) if fort_id else endeavours._county_of_char(conn, pid)
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', c.health = 65, c.stress = 40", {"id": pid})
    conditions.add(conn, pid, "Wounded", 2, now_min, source="probe")
    span_obj = {"id": "spn_t", "pid": pid, "lord_id": pid, "fort_id": fort_id, "league": [pid],
                "start_day": d_ord, "start_min": now_min % 1440, "days": 7, "done": 7, "slots": [],
                "npc_picks": {}, "edge_totals": {}, "skill_gains": {}, "beat_log": [], "petitions": [],
                "flirt_triumphs": [], "home_deeds_count": 0, "home_deed_lines": [], "wakes": {}, "headlines": []}
    def _run_ok(pur):
        fn = lambda m, r: st.BAND_SUCCESS
        with patch.object(st, "band_of", fn), patch.object(sp, "band_of", fn):
            return sp.resolve_beat(conn, span_obj, pid, 0, 7, pursuit=pur)
    rr = _run_ok("rest")
    bed_m = sum(int((c.get("cond") or {}).get("bed_min") or 0) for c in conditions.conditions_of(conn, pid))
    check("Span rest wires conditions.note_bed", (rr.get("effects") or {}).get("bed_min", 0) > 0 and bed_m > 0, f"bed={bed_m}")
    if co_id:
        blob = fw._county_blob(conn, co_id); w = fw.works_of(blob)
        w["active"] = {"key": "fishpond", "title_id": "", "started_day": d_ord, "weeks_done": 0, "months_left": 2}
        fw._save_works(conn, co_id, w, blob)
        _run_ok("oversee_works")
        wd = int((fw.works_of(fw._county_blob(conn, co_id)).get("active") or {}).get("weeks_done") or 0)
        check("Span oversee_works normal success advances weeks_done +1", wd == 1, f"wd={wd}")
    tb = _total_coin(conn, econ.load_state(conn))
    rwt = _run_ok("work_trade")
    ta = _total_coin(conn, econ.load_state(conn))
    check("Span work_trade in tables and conserves coin 1:1",
          "work_trade" in st.LORD_PURSUITS and "work_trade" in st.NPC_PURSUITS
          and (rwt.get("effects") or {}).get("earned_pence", 0) > 0 and ta == tb, f"eff={rwt.get('effects')}, coin={tb}->{ta}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = ['Vampire']", {"id": pid})
    needs.set_thirst(conn, pid, 100, now_min)
    i7, i30 = se.intent(conn, pid, days=7), se.intent(conn, pid, days=30)
    check("Span intent vampire_safe_days=22: silent at 7d, warns at 30d",
          i7["vampire_safe_days"] == 22 and i7["vampire_thirst_warning"] is None
          and i30["vampire_safe_days"] == 22 and bool(i30["vampire_thirst_warning"]), f"i7={i7}, i30={i30}")
    needs.set_thirst(conn, pid, 28, now_min)
    wk_ev = se._check_wakes_after_day(conn, pid, span_obj, d_ord + 1, lord_gone=False, landing_min=now_min + 1440)
    check("Vampire Span danger wake-up triggers mandatory kind='vampire_thirst'",
          isinstance(wk_ev, dict) and wk_ev.get("kind") == "vampire_thirst" and wk_ev.get("may_carry_on") is False, f"wk={wk_ev}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = []", {"id": pid})

def test_current_thread(conn, castle_c, town_c, hamlet_c, now_min):
    d_ord = now_min // 1440; mid, eve = d_ord * 1440 + 660, d_ord * 1440 + 1200
    target = town_c or hamlet_c or castle_c
    fs = fe._load_state(conn); fs.setdefault("soul_goals", {})[target] = ["horse", 480, 120, "", 0, 0, 0, 0]; fe._save_state(conn, fs)
    tt = ct.build_thread(conn, target, mid, health=42, energy=20, stress=72, piety=82)
    txt = ct.render_thread(tt); low = txt.lower()
    check("town/hamlet current_thread <=320c, zero castle leak, surfaces goal & vitals",
          0 < len(txt) <= 320 and not any(w in low for w in ("great hall", "solar", "breaking fast"))
          and ("saving for" in low or "horse" in low) and "health poorly" in low and "body spent" in low
          and "fraying" in low and "devout" in low, f"len={len(txt)} txt={txt!r}")
    est = econ.load_state(conn)
    sid = (_one(conn, "MATCH (l:LocationNode {type: 'Settlement'}) RETURN l.id ORDER BY l.id LIMIT 1") or [""])[0]
    est.setdefault("merchant_stays", {})[target] = {"dst_sid": sid, "home_sid": sid, "inn_sid": "", "good": "wool_cloth",
                                                    "depart_day": d_ord + 2, "run": {"cargo": {}}}
    econ.save_state(conn, est)
    tm = ct.build_thread(conn, target, eve, roles=["Visiting", "Merchant"])
    check("current_thread surfaces off-hours merchant_stay <=320c",
          tm["kind"] == "merchant" and "off market hours" in tm["text"].lower()
          and "wool cloth" in tm["text"].lower() and len(tm["text"]) <= 320, f"tm={tm}")
    if castle_c:
        with patch("db.outings.status_now", return_value=("away", {"fort": "", "town_name": "York", "dest_kind": "tavern"})):
            to = ct.build_thread(conn, castle_c, mid, fort_id="dummy_fort")
        check("current_thread surfaces outings.status_now with zero castle leak",
              to["kind"] == "outing" and "half-day" in to["text"].lower()
              and "great hall" not in to["text"].lower() and len(to["text"]) <= 320, f"to={to}")
        # #6: office-less noble afternoon schedule never emits "Riding out" on foot,
        # and an outdoor Fortification bailey node falls through _castle() to _sched().
        from db import schedule_model as _sm_p
        _fort_r = _one(conn, "MATCH (f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 1")
        _fort_id = _fort_r[0] if _fort_r else None
        _aft = d_ord * 1440 + 16 * 60 + 15
        if castle_c:
            _prev_h = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id, c.roles, coalesce(c.is_noble, false)", {"c": castle_c})
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true, c.roles = ['Noble']"
                         + (", c.home_id = $f" if _fort_id else ""),
                         {"c": castle_c, **({"f": _fort_id} if _fort_id else {})})
            try:
                _saw_air = _saw_riding = False
                for _k in range(30):
                    _d_k = de.date_of_abs((d_ord + _k) * 1440)
                    with _sm_p.clock_at(_d_k, 16 * 60 + 15):
                        _res_s = _sm_p.resolve_schedule(conn, castle_c, roles=["Noble"])
                    _act_s = (_res_s or {}).get("activity") or ""
                    if _act_s == "Riding out":
                        _saw_riding = True
                    if _act_s == "Taking the air":
                        _saw_air = True
                check("office-less noble afternoon never emits 'Riding out' and uses 'Taking the air'",
                      not _saw_riding and _saw_air, f"riding={_saw_riding} air={_saw_air}")
                if _fort_id:
                    _tb = ct.build_thread(conn, castle_c, _aft, live_loc=_fort_id, fort_id=_fort_id, roles=["Noble"])
                    check("outdoor Fortification bailey noble uses schedule instead of _castle() Great Hall",
                          _tb["kind"] != "castle" and "great hall" not in _tb["text"].lower()
                          and _tb.get("duty_label") in ("Taking the air", "At their letters")
                          and len(_tb["text"]) <= 320, f"tb={_tb}")
            finally:
                if _prev_h:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h, c.roles = $r, c.is_noble = $nb",
                                 {"c": castle_c, "h": _prev_h[0] or "", "r": _prev_h[1] or [], "nb": bool(_prev_h[2])})


def main():
    work = tempfile.mkdtemp(prefix="vitals_end_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "vitals_endeavours_probe"))
        ph.assert_single_identity()
        now_min = int(de.now_abs(conn) or (_dt.date(1066, 10, 14).toordinal() * 1440 + 600))
        pid, adults, castle_c, town_c, hamlet_c = _find_cast(conn, now_min)
        check("world-agnostic cast found", bool(pid) and len(adults) >= 2, f"pid={pid}, n={len(adults)}")
        if pid and len(adults) >= 2:
            test_vitals(conn, pid, adults[0], adults[1], now_min)
            test_endeavours(conn, adults[0], adults[1], now_min)
            test_span(conn, pid, now_min)
            test_current_thread(conn, castle_c, town_c, hamlet_c, now_min)
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0 if not FAILED else 1)


if __name__ == "__main__":
    main()
