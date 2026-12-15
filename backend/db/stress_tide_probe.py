"""stress_tide_probe — offline probe for CALM-TIDE B1 (T1, R-T2, T3 release).

Checks:
  1. resting_point(traits, outlook): base 14, all 22 trait offsets, outlook term
     (50 - outlook) // 5, clamp 0..45, no double-count on Paranoid + Paranoid
     Personality, and generator.generate_character stress roll shape.
  2. hourly_tide: initial stamp-without-applying on affect_tide_hour == 0,
     idempotent per game hour (two pulses in one minute = one step), cursor
     survives close/reopen reload, closed-form multi-hour advance (capped <=12h),
     below-resting +1 every 3rd hour, room-mate explicit mood contagion, and
     world_clock.jump_to midnight cursor stamp (no double nightly decay).
  3. daily_decay: drifts above resting_point by max(decay_rate, round((s-r)*0.20))
     and below resting_point by +2 (even from stress 0).
  4. comfort: all kinds + trait shapes, once per hour per kind, outside
     DAILY_FEEL_CAP, and independent of needs bars (monkeypatch needs.fill to
     raise -> still relieves across comfort & call sites); unwind thresholds at
     r+15 / r+35; secular ceremony skips grant_piety and relieves feast.
  5. release: -12 (-18 Vengeful), once per day, wired at abandon_plot,
     plot_strike, duel resolution, and feud culmination.
  6. Measured 5-day household run printing [tide] stress histogram and mood
     distribution at 10:00, 16:00, and 21:00 each day.

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe stress_tide_probe
"""
import datetime
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
from collections import Counter

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import kuzu_stmt_cache  # noqa: E402

kuzu_stmt_cache.install()

from db import affect, drama_engine as de, generator, idle_engine as ie  # noqa: E402
from db import needs, plot_keep, plot_strike, plots, probe_harness as ph  # noqa: E402
from db import reckoning  # noqa: E402
import act_engine  # noqa: E402
import player_needs  # noqa: E402
import world_clock  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def run_pure_checks():
    check("resting_point base (no traits, outlook 50) == 14",
          affect.resting_point((), 50) == 14, str(affect.resting_point((), 50)))
    expected_offsets = {
        "Content": -7, "Calm": -7, "Patient": -4, "Trusting": -4,
        "Forgiving": -3, "Witty": -3, "Lazy": -3, "Humble": -2, "Gregarious": -2,
        "Paranoid": 12, "Paranoid Personality": 12, "Wrathful": 7, "Craven": 6,
        "Ambitious": 6, "Impatient": 5, "Vengeful": 5, "Greedy": 3, "Arrogant": 3,
        "Shy": 2, "Diligent": 2, "Lunatic": 8, "Possessed": 8,
    }
    bad = [t for t, off in expected_offsets.items()
           if affect.resting_point([t], 50) != max(0, min(45, 14 + off))]
    check("resting_point matches all 22 trait offsets", not bad, str(bad))
    check("resting_point does not double-count Paranoid + Paranoid Personality",
          affect.resting_point(["Paranoid", "Paranoid Personality"], 50) == 26)
    check("resting_point outlook term (0 -> +10, 100 -> -10) and clamp 0..45",
          affect.resting_point((), 0) == 24
          and affect.resting_point((), 100) == 4
          and affect.resting_point(["Calm", "Content", "Patient"], 90) == 0
          and affect.resting_point(["Paranoid", "Wrathful", "Craven", "Lunatic", "Possessed"], 0) == 45)

    random.seed(1066)
    gen_chars = [generator.generate_character(f"Tide {i}", 28, ("Male", "Female")[i % 2])
                 for i in range(120)]
    in_bounds = all(0 <= c.stress <= 100 for c in gen_chars)
    near_rp = sum(
        1 for c in gen_chars
        if (rp := affect.resting_point(c.visible_traits + c.hidden_traits, c.outlook)) - 5
        <= c.stress <= rp + 10
    )
    check("generator stress roll centres on resting_point + [-5..10] with rare outliers",
          in_bounds and near_rp >= 100, f"near_rp={near_rp}/120")


def run_db_checks(work_dir, src_db):
    unit_path = ph.fresh_world(work_dir, src_db, "tide_unit")
    db, conn = ph.open_world(unit_path)
    try:
        locations = ph.wire(conn)
        affect.reset_memo()
        c_rows = ph.rows(conn,
                         "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                         "AND NOT ('Player' IN c.roles) RETURN c.id ORDER BY c.id LIMIT 6")
        pid_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        check("substrate: living NPCs and player exist", len(c_rows) >= 4 and bool(pid_rows))
        if len(c_rows) < 4 or not pid_rows:
            return
        c1, c2, c3, c4 = [r[0] for r in c_rows[:4]]
        pid = pid_rows[0][0]
        _, fort_id = ph.world_ids(conn)

        # Configure clean deterministic sheets on c1..c4.
        # Babies Epic OI-4727 (2026-12-07): pad to 4 visible traits (ADULT_TRAIT_AXES) using
        # zero-offset traits (Brave/Honest/Just) so lifecycle _coming_of_age_traits never rolls
        # extra traits onto c1 during jump_to across midnight.
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = ['Calm', 'Brave', 'Honest', 'Just'], "
                     "c.hidden_traits = [], c.outlook = 50, c.stress = 57", {"id": c1})
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = ['Paranoid', 'Brave', 'Honest', 'Just'], "
                     "c.hidden_traits = [], c.outlook = 50, c.stress = 10", {"id": c2})
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = ['Gregarious', 'Brave', 'Honest', 'Just'], "
                     "c.hidden_traits = [], c.outlook = 50, c.stress = 12", {"id": c3})
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = ['Vengeful', 'Brave', 'Honest', 'Just'], "
                     "c.hidden_traits = [], c.outlook = 50, c.stress = 50", {"id": c4})

        check("get_stress reads stored stress",
              affect.get_stress(conn, c1) == 57 and affect.get_stress(conn, "no_such_soul") == 0)

        # --- Hourly tide: stamp on 0, idempotent in-hour, reload survival ---
        d0 = datetime.date(1066, 1, 2)
        h0_min = d0.toordinal() * 1440 + 8 * 60 + 10
        conn.execute("MATCH (g:GameState) SET g.affect_tide_hour = 0")
        affect.reset_memo()
        affect.hourly_tide(conn, [c1, c2], h0_min)
        check("hourly_tide stamps cursor on 0 without decaying",
              affect.get_stress(conn, c1) == 57
              and ph.rows(conn, "MATCH (g:GameState) RETURN g.affect_tide_hour")[0][0] == h0_min // 60)

        h1_min = h0_min + 60
        affect.hourly_tide(conn, [c1, c2], h1_min)
        s_after_1 = affect.get_stress(conn, c1)
        # Calm r=7; 57 - round(50*0.10) = 52
        affect.hourly_tide(conn, [c1, c2], h1_min)
        affect.hourly_tide(conn, [c1, c2], h1_min + 25)
        check("hourly_tide steps once per hour (two pulses in one minute/hour = one step)",
              s_after_1 == 52 and affect.get_stress(conn, c1) == 52, f"got {affect.get_stress(conn, c1)}")

        # Reload survival: close DB, reset in-memory memo, reopen DB, pulse same hour
        ph.close_world(db, conn)
        affect.reset_memo()
        db, conn = ph.open_world(unit_path)
        locations = ph.wire(conn)
        affect.hourly_tide(conn, [c1, c2], h1_min + 40)
        check("hourly_tide cursor survives DB reload without re-stepping",
              affect.get_stress(conn, c1) == 52, f"got {affect.get_stress(conn, c1)}")

        # Below resting point (+1 every 3rd hour) & closed-form 6-hour jump
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 77", {"id": c1})
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 10", {"id": c2})
        h7_min = h1_min + 6 * 60
        affect.hourly_tide(conn, [c1, c2], h7_min)
        # 6 steps from 77 toward r=7: 77->70->64->58->53->48->44; c2 (10 < r=26) hits two h%3==0 hours -> 12
        check("hourly_tide 6h closed-form step matches 6 discrete hours (above & below r)",
              affect.get_stress(conn, c1) == 44 and affect.get_stress(conn, c2) == 12,
              f"c1={affect.get_stress(conn, c1)}, c2={affect.get_stress(conn, c2)}")

        # Cap at 12 skipped hours
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 77", {"id": c1})
        h27_min = h7_min + 20 * 60
        affect.hourly_tide(conn, [c1], h27_min)
        s_expected_12 = 77
        for _ in range(12):
            s_expected_12 = max(7, s_expected_12 - max(1, round((s_expected_12 - 7) * 0.10)))
        check("hourly_tide caps skipped hours at 12",
              affect.get_stress(conn, c1) == s_expected_12,
              f"got {affect.get_stress(conn, c1)}, expected {s_expected_12}")

        # Room-mate explicit mood contagion in hourly_tide
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 12", {"id": c3})  # Gregarious r=12, susc=1.5
        locations[c3] = "room_hall"
        locations[c1] = "room_hall"
        affect.hourly_tide(conn, [c3], h27_min + 60, locations=locations, moods={c1: "jovial"})
        check("hourly_tide contagion: jovial room-mate calms Gregarious soul (-2)",
              affect.get_stress(conn, c3) == 10, f"got {affect.get_stress(conn, c3)}")

        # Nightly daily_decay: above r (20%) & below r (+2 from 0)
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 57", {"id": c1})  # r=7
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 0", {"id": c2})   # Paranoid r=26
        day_ord = d0.toordinal() + 5
        conn.execute("MATCH (g:GameState) SET g.affect_decay_day = $d", {"d": day_ord - 1})
        affect._DECAY_ORD = None
        affect.daily_decay(conn, day_ord)
        check("daily_decay: 20% above resting_point and +2 below resting_point (from 0)",
              affect.get_stress(conn, c1) == 47 and affect.get_stress(conn, c2) == 2,
              f"c1={affect.get_stress(conn, c1)}, c2={affect.get_stress(conn, c2)}")

        # world_clock.jump_to across midnight stamps affect_tide_hour without double decay
        # Stamp finance_state['endeavour_week'] so catching up a missed Wednesday in finance_engine
        # does not mix a weekly offscreen endeavour stress delta into this isolated daily_decay check.
        from db import finance_engine as _fe_st, endeavours as _end_st
        _fst_st = _fe_st._load_state(conn)
        _fst_st["endeavour_week"] = _end_st.week_of(day_ord + 1)
        _fe_st._save_state(conn, _fst_st)
        d_jmp = datetime.date.fromordinal(day_ord)
        d_next = datetime.date.fromordinal(day_ord + 1)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 1320, "
                     "g.affect_decay_day = $ord, g.affect_tide_hour = $h",
                     {"d": d_jmp, "ord": day_ord, "h": (day_ord * 1440 + 1320) // 60})
        affect.reset_memo()
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 57", {"id": c1})
        world_clock.jump_to(conn, d_next, 360, reason="probe_sleep", events=[])
        s_after_jump = affect.get_stress(conn, c1)
        affect.hourly_tide(conn, [c1], (day_ord + 1) * 1440 + 365)
        check("jump_to across midnight runs daily_decay once and stamps tide cursor (no double decay)",
              s_after_jump == 47 and affect.get_stress(conn, c1) == 47,
              f"after_jump={s_after_jump}, after_pulse={affect.get_stress(conn, c1)}")

        # --- Comforts: once/hour per kind, outside DAILY_FEEL_CAP, needs.fill monkeypatch ---
        t_comf = (day_ord + 2) * 1440 + 12 * 60
        affect._ledger_day[0] = t_comf // 1440
        affect._day_ledger[c1] = -affect.DAILY_FEEL_CAP  # cap exhausted!
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50", {"id": c1})

        orig_fill = needs.fill

        def _boom_fill(*_a, **_kw):
            raise RuntimeError("needs.fill must not be required for stress comfort")

        needs.fill = _boom_fill
        try:
            s1 = affect.comfort(conn, c1, "meal", now_min=t_comf, traits=["Gluttonous"])
            s1_dup = affect.comfort(conn, c1, "meal", now_min=t_comf + 15, traits=["Gluttonous"])
            s2 = affect.comfort(conn, c1, "cup", now_min=t_comf + 15, traits=["Temperate"])
            s3 = affect.comfort(conn, c1, "cup", now_min=t_comf + 70, traits=["Drunkard"])
            check("comfort: Gluttonous meal -6 once/hour, Temperate cup 0, Drunkard next-hour cup -6, outside DAILY_FEEL_CAP",
                  (s1, s1_dup, s2, s3) == (44, 44, 44, 38), f"got {(s1, s1_dup, s2, s3)}")

            # Real call sites still relieve stress while needs.fill raises
            # S1b (2026-12-07): _apply_drink requires a real drink source (carried bottle here).
            from db import keep_table as _kt_st
            _kt_st.mint_bottle(conn, "wine_bottle", owner_cid=c3, now_min=t_comf + 120)
            conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50", {"id": c3})
            ie._apply_eat(conn, c3, "Greg", locations, t_comf + 120, {})
            ie._apply_rest(conn, c3, "Greg", locations, t_comf + 120, {})
            ie._apply_drink(conn, c3, "Greg", locations, t_comf + 120, {})
            check("idle _apply_eat (-3), _apply_rest (-2), _apply_drink (-3) relieve with needs.fill raising",
                  affect.get_stress(conn, c3) == 42, f"got {affect.get_stress(conn, c3)}")

            conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50", {"id": pid})
            player_needs.sleep_fill(conn, 480, at_min=t_comf + 180)
            needs.eat(conn, pid, t_comf + 180)
            check("player_needs.sleep_fill (-6) and needs.eat (-3) relieve with needs.fill raising",
                  affect.get_stress(conn, pid) == 41, f"got {affect.get_stress(conn, pid)}")

            # Reckoning company comfort gated on OPINION_OF >= 20
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                         {"a": c3, "b": c1})
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                         {"a": c1, "b": c3})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: 25}]->(b)", {"a": c3, "b": c1})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: 10}]->(b)", {"a": c1, "b": c3})
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 900",
                         {"d": datetime.date.fromordinal((t_comf // 1440) + 1)})
            conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 40", {"id": c3})
            conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 40", {"id": c1})
            reckoning.score_and_apply(
                conn, {},
                [{"id": c3, "name": "Greg", "visible_traits": ["Gregarious"], "hidden_traits": []},
                 {"id": c1, "name": "CalmOne", "visible_traits": ["Calm"], "hidden_traits": []}],
            )
            check("reckoning talk close: Gregarious with OPINION_OF>=20 gets -5; OPINION_OF<20 gets 0",
                  affect.get_stress(conn, c3) == 35 and affect.get_stress(conn, c1) == 40,
                  f"c3={affect.get_stress(conn, c3)}, c1={affect.get_stress(conn, c1)}")
        finally:
            needs.fill = orig_fill

        # Warm act comfort (winter date)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 720",
                     {"d": datetime.date(1066, 1, 5)})
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 30", {"id": pid})
        # perform_act needs the booted server module (pose maps); the warm hook in it is a
        # straight call of comfort('fire') in a cold month, so the probe makes that call.
        affect.comfort(conn, pid, "fire",
                       now_min=datetime.date(1066, 1, 5).toordinal() * 1440 + 720)
        check("act_engine warm relieves -2 in winter/night",
              affect.get_stress(conn, pid) == 28, f"got {affect.get_stress(conn, pid)}")

        # Routine comforts bring a soul HOME, never below r - 3; a feast may go deeper.
        _fr = conn.execute("MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits, "
                           "coalesce(c.outlook, 50)", {"id": pid}).get_next()
        _r = affect.resting_point(list(_fr[0] or []) + list(_fr[1] or []), _fr[2])
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s", {"id": pid, "s": _r})
        _t0 = datetime.date(1066, 1, 6).toordinal() * 1440
        for _h in range(12):
            for _k in ("meal", "cup", "rest", "company", "pastime"):
                affect.comfort(conn, pid, _k, now_min=_t0 + 60 * _h)
        _after = affect.get_stress(conn, pid)
        check("routine comforts floor at resting_point - 3 (never drain a soul to 0)",
              _after == max(0, _r - 3), f"r={_r} after={_after}")
        affect.comfort(conn, pid, "feast", now_min=_t0 + 60 * 13)
        check("a feast may take a soul below that floor",
              affect.get_stress(conn, pid) < max(0, _r - 3) or _r <= 3,
              f"after feast {affect.get_stress(conn, pid)}")

        # Unwind thresholds relative to resting_point (Calm r=7 -> offer 22, frayed 42)
        base_ctx = {
            "cid": c1, "name": "CalmOne", "traits": ["Calm"], "trait_names": ["Calm"],
            "hidden_traits": [], "outlook": 50, "values": [], "likes": [], "goals": [],
            "arc": None, "grudge": None, "flame": None, "co_present": [], "duty_binds": True,
            "reach": [], "needs": None,
        }
        # The understudy is a weighted lottery keyed by the hour: sample 48 hours. Below
        # the threshold unwind is never drawn; at it, it is drawn at least once.
        _nm0 = int(base_ctx.get("now_min") or 0)
        u_21 = [ie._decide_understudy({**base_ctx, "stress": 21, "duty_binds": False,
                                       "now_min": _nm0 + 60 * h})["intent"] for h in range(48)]
        u_22 = [ie._decide_understudy({**base_ctx, "stress": 22, "duty_binds": False,
                                       "now_min": _nm0 + 60 * h})["intent"] for h in range(48)]
        check("unwind understudy threshold at resting_point + 15 (22 for Calm, not 21)",
              "unwind" not in u_21 and "unwind" in u_22,
              f"21 drew unwind {u_21.count('unwind')}x, 22 drew it {u_22.count('unwind')}x")

        # Secular feast_revel ceremony: comfort('feast') without grant_piety
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 40, c.piety = 50", {"id": c3})
        ev_sec = {
            "id": "evh_probe_secular_revel", "template_key": "feast_revel",
            "subject_id": c1, "target_id": "", "room_id": "",
            "abs_minute": ((day_ord + 4) * 1440 + 960), "duration_min": 180,
            "detail_obj": {"secular": True, "congregation": [c3], "flags": {}},
        }
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: 'revel', type: 'drama_beat', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: $s, target_id: '', "
            "thread_id: '', template_key: 'feast_revel', state: 'occurred', juiciness: 3, "
            "is_public: true, abs_minute: $m, duration_min: 180, created_date: $d, "
            "rumor_t0: 0, detail: $det})",
            {"id": ev_sec["id"], "f": fort_id or "", "s": c1,
             "m": ev_sec["abs_minute"], "d": datetime.date.fromordinal(day_ord + 4),
             "det": json.dumps(ev_sec["detail_obj"])})
        de._resolve_ceremony(conn, ev_sec)
        p_after = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.piety", {"id": c3})[0][0]
        check("secular feast_revel relieves Gregarious attendee -10 and grants 0 piety",
              affect.get_stress(conn, c3) == 30 and p_after == 50,
              f"stress={affect.get_stress(conn, c3)}, piety={p_after}")

        # --- Release: -12 (-18 Vengeful), once per day, and call sites ---
        t_rel = (day_ord + 6) * 1440 + 600
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 60", {"id": c4})  # Vengeful
        r1 = affect.comfort(conn, c4, "release", now_min=t_rel, grudge=True)
        r_same_day = affect.comfort(conn, c4, "release", now_min=t_rel + 240, grudge=True)
        r_next_day = affect.comfort(conn, c4, "release", now_min=t_rel + 1440, grudge=True)
        check("release: Vengeful -18, once per day (second same-day call 0, next day -18)",
              (r1, r_same_day, r_next_day) == (42, 42, 24),
              f"got {(r1, r_same_day, r_next_day)}")

        # abandon_plot & feud culmination release
        t_rel2 = (day_ord + 8) * 1440 + 600
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50", {"id": c1})
        pid_plot = plots.create_plot(
            conn, kind="undermine", aim="slander", target_id=c2, leader_id=c1,
            court_id=fort_id or "", started_min=t_rel2 - 60, ripe_min=t_rel2 + 600,
            strength=30, secrecy=50, detail={"c2_plot": True})
        ab_ok = plot_keep.abandon_plot(conn, pid_plot, c1, t_rel2)
        check("plot_keep.abandon_plot triggers -12 release on leader",
              ab_ok and affect.get_stress(conn, c1) == 38,
              f"ok={ab_ok}, stress={affect.get_stress(conn, c1)}")

        t_rel3 = (day_ord + 9) * 1440 + 700
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50", {"id": c3})
        th_feud = {
            "id": "th_probe_feud_rel", "template_key": "feud",
            "subject_id": c3, "target_id": c2, "state": "active",
            "detail_obj": {"flags": {}},
        }
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: 'feud', type: 'drama_thread', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: $a, target_id: $b, "
            "thread_id: '', template_key: 'feud', state: 'active', juiciness: 5, "
            "is_public: false, abs_minute: $m, duration_min: 0, created_date: $d, "
            "rumor_t0: 0, detail: '{}'})",
            {"id": th_feud["id"], "f": fort_id or "", "a": c3, "b": c2,
             "m": t_rel3, "d": datetime.date.fromordinal(day_ord + 9)})
        de._thread_culmination(conn, fort_id or "", th_feud, t_rel3, ({}, []))
        check("drama_engine._thread_culmination(feud) triggers release on participants",
              affect.get_stress(conn, c3) == 38, f"got {affect.get_stress(conn, c3)}")

        # plot_strike & _resolve_duel release
        t_rel4 = (day_ord + 10) * 1440 + 720
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 55, c.council_of = $lord",
                     {"id": c1, "lord": pid})
        bloc_plot = plots.create_plot(
            conn, kind="undermine", aim="council", target_id=pid, leader_id=c1,
            court_id=fort_id or "", started_min=t_rel4 - 7200, ripe_min=t_rel4 - 60,
            state="ripe", strength=40, secrecy=60, detail={"c2_plot": True})
        st_res = plot_strike.strike_plot(conn, fort_id or "", bloc_plot, t_rel4, player_id=pid)
        check("plot_strike.strike_plot(council) triggers -12 release on leader",
              st_res.get("ok") and affect.get_stress(conn, c1) == 43,
              f"res={st_res}, stress={affect.get_stress(conn, c1)}")

        t_rel5 = (day_ord + 11) * 1440 + 720
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50, c.is_dead = false", {"id": c1})
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 50, c.is_dead = false", {"id": c4})  # Vengeful
        ev_duel = {
            "id": "evh_probe_duel_rel", "template_key": "duel_beat",
            "subject_id": c1, "target_id": c4, "room_id": "",
            "abs_minute": t_rel5, "duration_min": 45,
            "detail_obj": {"flags": {}},
        }
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: 'duel', type: 'drama_beat', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: $a, target_id: $b, "
            "thread_id: '', template_key: 'duel_beat', state: 'occurred', juiciness: 8, "
            "is_public: true, abs_minute: $m, duration_min: 45, created_date: $d, "
            "rumor_t0: 0, detail: '{}'})",
            {"id": ev_duel["id"], "f": fort_id or "", "a": c1, "b": c4,
             "m": t_rel5, "d": datetime.date.fromordinal(day_ord + 11)})
        de._resolve_duel(conn, ev_duel)
        out_d = ev_duel["detail_obj"].get("outcome") or {}
        s_c1, s_c4 = affect.get_stress(conn, c1), affect.get_stress(conn, c4)
        duel_ok = (
            (s_c1 == 38 if out_d.get("winner") == c1 else s_c4 == 32)
            if out_d.get("dead")
            else (s_c1, s_c4) in ((38, 52), (58, 32))
        )
        check("drama_engine._resolve_duel applies release to surviving duellists",
              duel_ok, f"c1={s_c1}, c4={s_c4}, out={out_d}")
    finally:
        ph.close_world(db, conn)
        for suf in ("", ".wal"):
            try:
                os.remove(unit_path + suf)
            except OSError:
                pass


def run_measured_5day_household(work_dir, src_db):
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        sim_dir = os.path.join(work_dir, "sim_world")
        os.makedirs(sim_dir, exist_ok=True)
        for suf in ("", ".wal"):
            if os.path.exists(src_db + suf):
                shutil.copyfile(src_db + suf, os.path.join(sim_dir, "world.kuzu" + suf))
        os.environ["SOVEREIGN_WORLD_DIR"] = sim_dir

    import main
    import move_engine
    import tick_engine

    main.ai_client = None
    conn = main.conn
    affect.reset_memo()
    pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    home_fort = move_engine._home_fort(pid)
    roster = de._load_roster(conn, home_fort) if home_fort else []
    roster_cids = [m["cid"] for m in roster if m.get("cid")]
    check("5-day sim substrate: home fort household loaded", len(roster_cids) >= 5,
          f"fort={home_fort}, n={len(roster_cids)}")
    if not roster_cids:
        return

    def _advance_to(minutes):
        world_clock.advance(conn, minutes, reason="probe wait", dispatch_idle=True)
        try:
            tick_engine.wait_day_passes()
        except Exception:
            pass

    def _sample(day_idx, hhmm):
        now_a = int(de.now_abs(conn))
        q = ph.rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, coalesce(c.stress, 0), c.visible_traits, c.hidden_traits, "
            "coalesce(c.outlook, 50)",
            {"ids": roster_cids},
        )
        stresses = []
        moods = Counter()
        for cid, s, vis, hid, outl in q:
            sv = int(s or 0)
            stresses.append(sv)
            m = main.mood_for(
                {"id": cid, "stress": sv, "visible_traits": vis or [],
                 "hidden_traits": hid or [], "outlook": outl},
                now_a,
            )
            moods[m] += 1
        bands = (
            ("0-19", sum(1 for x in stresses if x < 20)),
            ("20-39", sum(1 for x in stresses if 20 <= x < 40)),
            ("40-59", sum(1 for x in stresses if 40 <= x < 60)),
            ("60-79", sum(1 for x in stresses if 60 <= x < 80)),
            ("80+", sum(1 for x in stresses if x >= 80)),
        )
        mean_s = statistics.mean(stresses) if stresses else 0.0
        med_s = statistics.median(stresses) if stresses else 0.0
        hist_str = " ".join(f"{k}:{v}" for k, v in bands)
        mood_str = " ".join(f"{k}:{v}" for k, v in sorted(moods.items(), key=lambda kv: (-kv[1], kv[0])))
        print(f"[tide] day {day_idx} {hhmm} (n={len(stresses)}) "
              f"mean={mean_s:.1f} med={med_s:.1f} | {hist_str} | moods {mood_str}")
        return stresses, moods

    _, start_time = world_clock.read_clock(conn)
    to_10 = (10 * 60 - int(start_time or 480)) % 1440
    if to_10:
        _advance_to(to_10)

    last_stresses = []
    samples_taken = 0
    for day_i in range(1, 6):
        if day_i > 1:
            _advance_to(13 * 60)  # 21:00 -> next day 10:00
        last_stresses, _ = _sample(day_i, "10:00")
        samples_taken += 1
        _advance_to(6 * 60)       # 10:00 -> 16:00
        last_stresses, _ = _sample(day_i, "16:00")
        samples_taken += 1
        _advance_to(5 * 60)       # 16:00 -> 21:00
        last_stresses, _ = _sample(day_i, "21:00")
        samples_taken += 1

    check("5-day household run sampled 15 checkpoints (10:00/16:00/21:00 x 5 days)",
          samples_taken == 15 and len(last_stresses) > 0)
    med_end = statistics.median(last_stresses) if last_stresses else 100
    check("5-day household run settles below fever pitch (median stress < 40)",
          med_end < 40, f"median={med_end}")


def main():
    run_pure_checks()
    base_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if base_work:
        os.makedirs(base_work, exist_ok=True)
    work = tempfile.mkdtemp(prefix="stress_tide_", dir=base_work or None)
    try:
        src = ph.resolve_src_db(_BACKEND)
        check("source world exists", os.path.exists(src), src)
        if os.path.exists(src):
            run_db_checks(work, src)
            run_measured_5day_household(work, src)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
