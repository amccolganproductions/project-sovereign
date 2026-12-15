"""Persistent vitals & Energy / Vampire Blood Thirst offline probe.

Two halves:
  HALF 1 — pure maths (synthetic sheets, no DB):
    * level() rounding and monotonic rewound-clock safety
    * rate("energy") base rate, trait/age/condition multipliers (Athletic/Vigorous/
      Strong/Diligent endure longer; Slothful/Lazy/Frail/Wounded/Ill/age:elder
      tire faster), floor/ceil clamps, Bipolar weekly flip
    * band_of() threshold edges across energy, health, stress, piety, thirst
    * bands() / bands_all() silent when rested, compact active-only when weary/parched
    * 30-day Vampire Blood Thirst math (THIRST_FULL_HOURS = 720, THIRST_DANGER_AT = 25,
      decoupled from needs_live)
    * derived_traits(): Exhausted threshold + hysteresis; Lustful 7-day Frustrated
      (never Day 0, never non-Lustful, never child, clears on intimacy);
      NO Hungry / Lonely / Restless / Aimless
    * 7-day day-rhythm check across archetypes
    * challenge._in_good_fettle() + _mod_condition()
  HALF 2 — DB contracts on pristine world copy:
    * SPAN_SUSPEND exported and defaults False
    * read() is None before activate; placeholder rejected
    * activate() on written adult returns True and sets needs_live=true + energy int
    * fill(energy=-40) / spend_energy / set_level(energy=100) + 1h decay check
    * deactivate() banks energy; gap < 240 keeps banked value; gap >= 240 across dawn -> 95
    * schedule_pass(): meal stamp deduplication + 60m rising stride credits energy
    * Vampire 30-day thirst persists across needs_live=false AND deal_bars() never resets it
    * daily_pass(): sleepless stress + vampire thirst=0 health drop (once/day cursor)
    * conditions.apply_deprivation_toll() + baseline daily health recovery
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import challenge  # noqa: E402
from db import conditions  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import needs  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import soul as _soul  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" — {detail}" if detail else ""))


# ===========================================================================
# HALF 1: Pure Maths & Balance Check
# ===========================================================================
def run_half_1_pure_math():
    print("\n--- HALF 1: Pure Maths & Vitals Contracts " + "-" * 32)

    check("NEEDS active set is ('energy',)", needs.NEEDS == ("energy",), f"got {needs.NEEDS}")
    check("VITALS names the 4 mortal vitals",
          needs.VITALS == ("health", "energy", "stress", "piety"), f"got {needs.VITALS}")
    check("SPAN_SUSPEND exported and defaults False",
          hasattr(needs, "SPAN_SUSPEND") and needs.SPAN_SUSPEND is False)

    # 1. level()
    lvl_60 = needs.level(100, 0, 60, 2.5)
    check("level() 100 stored at 0, now 60, rate 2.5 -> 98", lvl_60 == 98, f"got {lvl_60}")
    lvl_rewound = needs.level(80, 120, 60, 2.5)
    check("level() rewound clock (now < at) never refills", lvl_rewound == 80, f"got {lvl_rewound}")

    # 2. rate("energy")
    base = needs.BASE_RATE["energy"]
    plain = {"cid": "plain", "traits": set(), "age": 30, "day_ord": 0}
    check("rate() plain adult equals BASE_RATE['energy']",
          abs(needs.rate("energy", plain) - base) < 1e-6)

    r_ath = needs.rate("energy", {"traits": {"Athletic"}, "age": 30})
    r_vig = needs.rate("energy", {"traits": {"Vigorous"}, "age": 30})
    r_dil = needs.rate("energy", {"traits": {"Diligent"}, "age": 30})
    check("Athletic/Vigorous/Diligent endure noticeably longer",
          r_ath < base and r_vig < base and r_dil < base,
          f"ath={r_ath}, vig={r_vig}, dil={r_dil}, base={base}")

    r_sloth = needs.rate("energy", {"traits": {"Slothful"}, "age": 30})
    r_frail = needs.rate("energy", {"traits": {"Frail"}, "age": 30})
    r_elder = needs.rate("energy", {"traits": set(), "age": 62})
    r_wound = needs.rate("energy", {"traits": {"Wounded"}, "age": 30})
    r_ill = needs.rate("energy", {"traits": {"Ill"}, "age": 30})
    check("Slothful/Frail/elder/Wounded/Ill tire noticeably faster",
          r_sloth > base and r_frail > base and r_elder > base
          and r_wound > base and r_ill > base,
          f"sloth={r_sloth}, frail={r_frail}, elder={r_elder}, wound={r_wound}, ill={r_ill}")

    r_stack = needs.rate("energy", {"traits": {"Frail", "Wounded", "Ill", "Slothful", "Drunk"}, "age": 70})
    check("rate() ceiling clamp holds at RATE_CEIL",
          r_stack <= needs.RATE_CEIL and r_stack >= needs.RATE_FLOOR, f"got {r_stack}")

    # Bipolar weekly flip
    bp_cid = "ch_bipolar_probe"
    for i in range(100):
        cand = f"ch_bipolar_{i}"
        if needs.rate("energy", {"cid": cand, "traits": {"Bipolar"}, "age": 30, "day_ord": 0}) != \
           needs.rate("energy", {"cid": cand, "traits": {"Bipolar"}, "age": 30, "day_ord": 7}):
            bp_cid = cand
            break
    bp0 = needs.rate("energy", {"cid": bp_cid, "traits": {"Bipolar"}, "age": 30, "day_ord": 0})
    bp1 = needs.rate("energy", {"cid": bp_cid, "traits": {"Bipolar"}, "age": 30, "day_ord": 7})
    check("rate() Bipolar flips between x0.7 and x1.4 across two weeks",
          {round(bp0, 4), round(bp1, 4)} == {round(base * 0.7, 4), round(base * 1.4, 4)},
          f"got {bp0}, {bp1}")

    # 3. band_of() & compact bands()
    check("band_of('energy') thresholds",
          needs.band_of("energy", 50) == "rested"
          and needs.band_of("energy", 49) == "tired"
          and needs.band_of("energy", 25) == "tired"
          and needs.band_of("energy", 24) == "exhausted")
    check("band_of('health') thresholds",
          needs.band_of("health", 75) == "hale"
          and needs.band_of("health", 45) == "sound"
          and needs.band_of("health", 20) == "worn"
          and needs.band_of("health", 19) == "frail")
    check("band_of('stress') thresholds",
          needs.band_of("stress", 24) == "at ease"
          and needs.band_of("stress", 25) == "settled"
          and needs.band_of("stress", 40) == "strained"
          and needs.band_of("stress", 70) == "fraying"
          and needs.band_of("stress", 90) == "breaking")
    check("band_of('piety') thresholds",
          needs.band_of("piety", 85) == "zealous"
          and needs.band_of("piety", 65) == "devout"
          and needs.band_of("piety", 45) == "pious"
          and needs.band_of("piety", 25) == "lax"
          and needs.band_of("piety", 10) == "impious")

    check("bands() is [] when rested", needs.bands({"energy": 80}) == [])
    b_low = needs.bands({"energy": 10})
    check("bands() returns 1 active line when exhausted (no 6-line Sims wall)",
          len(b_low) == 1 and bool(b_low[0]), f"got {b_low}")
    b_vamp = needs.bands_all({"energy": 80, "thirst": 15})
    check("bands_all() surfaces vampire thirst line when parched",
          len(b_vamp) == 1 and "blood" in b_vamp[0].lower(), f"got {b_vamp}")

    # 4. 30-day Vampire Blood Thirst (decoupled from needs_live)
    check("THIRST_FULL_HOURS is 720 (30 days) and THIRST_DANGER_AT is 25",
          needs.THIRST_FULL_HOURS == 720 and needs.THIRST_DANGER_AT == 25)
    t0 = 389100 * 1440 + 480
    vrow = {"hidden_traits": ["Vampire"], "need_thirst": 100,
            "need_thirst_at": t0, "needs_live": False}
    t_15d = needs.thirst_level(vrow, "v1", t0 + 15 * 1440)
    t_23d = needs.thirst_level(vrow, "v1", t0 + 23 * 1440)
    t_30d = needs.thirst_level(vrow, "v1", t0 + 30 * 1440)
    check("vampire thirst drains over 30d even with needs_live=False (15d~50, 23d<=25, 30d=0)",
          48 <= t_15d <= 52 and t_23d <= needs.THIRST_DANGER_AT and t_30d == 0,
          f"15d={t_15d}, 23d={t_23d}, 30d={t_30d}")
    mortal_row = {"hidden_traits": [], "need_thirst": 100, "need_thirst_at": t0, "needs_live": True}
    check("mortal thirst_level is None", needs.thirst_level(mortal_row, "m1", t0) is None)

    # 5. derived_traits(): Exhausted + Lustful 7-day Frustrated ONLY
    ex_at = [x["trait"] for x in needs.derived_traits({"energy": 25})]
    ex_below = [x["trait"] for x in needs.derived_traits({"energy": 24})]
    check("derived_traits(): Exhausted below 25 not at 25",
          "Exhausted" not in ex_at and "Exhausted" in ex_below)
    ex_keep = [x["trait"] for x in needs.derived_traits({"energy": 28}, prior={"Exhausted"})]
    ex_clear = [x["trait"] for x in needs.derived_traits({"energy": 30}, prior={"Exhausted"})]
    check("derived_traits(): Exhausted hysteresis holds at 28, clears at 30",
          "Exhausted" in ex_keep and "Exhausted" not in ex_clear)

    lust_adult = {"cid": "l1", "traits": {"Lustful"}, "age": 28, "day_ord": 10}
    plain_adult = {"cid": "p1", "traits": set(), "age": 28, "day_ord": 10}
    lust_child = {"cid": "c1", "traits": {"Lustful"}, "age": 12, "day_ord": 10}
    d0 = needs.derived_traits({"energy": 90}, sheet=lust_adult, last_intimacy_min=0,
                              now_min=t0, anchor_min=t0)
    d6 = needs.derived_traits({"energy": 90}, sheet=lust_adult, last_intimacy_min=0,
                              now_min=t0 + 6 * 1440, anchor_min=t0)
    d7 = needs.derived_traits({"energy": 90}, sheet=lust_adult, last_intimacy_min=0,
                              now_min=t0 + 7 * 1440, anchor_min=t0)
    d7_plain = needs.derived_traits({"energy": 90}, sheet=plain_adult, last_intimacy_min=0,
                                    now_min=t0 + 14 * 1440, anchor_min=t0)
    d7_child = needs.derived_traits({"energy": 90}, sheet=lust_child, last_intimacy_min=0,
                                    now_min=t0 + 14 * 1440, anchor_min=t0)
    d7_sated = needs.derived_traits({"energy": 90}, sheet=lust_adult,
                                    last_intimacy_min=t0 + 6 * 1440,
                                    now_min=t0 + 7 * 1440, anchor_min=t0)
    check("Lustful Frustrated: absent on Day 0 and Day 6, present at Day 7+",
          not d0 and not d6 and [x["trait"] for x in d7] == ["Frustrated"],
          f"d0={d0}, d6={d6}, d7={d7}")
    check("Frustrated never fires for non-Lustful, children, or recently intimate Lustful",
          not d7_plain and not d7_child and not d7_sated,
          f"plain={d7_plain}, child={d7_child}, sated={d7_sated}")
    no_sims = [x["trait"] for x in needs.derived_traits({"energy": 0, "hunger": 0, "social": 0, "ease": 0, "purpose": 0})]
    check("retired Sims cards (Hungry/Lonely/Restless/Aimless) never emit",
          set(no_sims) == {"Exhausted"}, f"got {no_sims}")

    # 6. challenge._in_good_fettle & _mod_condition
    check("challenge._in_good_fettle checks health>=70, stress<=30, energy>=50",
          challenge._in_good_fettle({"energy": 60}, {"health": 80, "stress": 20}) is True
          and challenge._in_good_fettle({"energy": 40}, {"health": 80, "stress": 20}) is False
          and challenge._in_good_fettle({"energy": 80}, {"health": 65, "stress": 20}) is False
          and challenge._in_good_fettle({"energy": 80}, {"health": 80, "stress": 35}) is False)
    m_retired, _ = challenge._mod_condition({"Hungry", "Lonely", "Aimless"}, set(), "persuasion")
    m_kept, _ = challenge._mod_condition({"Exhausted", "Wounded"}, set(), "violence")
    m_starv, _ = challenge._mod_condition({"Starving"}, set(), "persuasion")
    check("challenge._mod_condition ignores retired cards and keeps Exhausted/Wounded/Starving",
          m_retired == 0 and m_kept == -14 and m_starv == -10,
          f"retired={m_retired}, kept={m_kept}, starv={m_starv}")

    # 7. 7-day energy rhythm sanity: 15h waking + 9h sleep keeps plain/Athletic well above Exhausted
    for label, sh, min_floor in (
        ("plain adult", plain, 50),
        ("Athletic", {"cid": "a", "traits": {"Athletic"}, "age": 30, "day_ord": 0}, 60),
        ("Wounded elder", {"cid": "we", "traits": {"Wounded"}, "age": 65, "day_ord": 0}, 15),
    ):
        e = 95.0
        lo = 100
        for h in range(7 * 24):
            ch = (6 + h) % 24
            if ch in (21, 22, 23, 0, 1, 2, 3, 4, 5):
                e = min(100.0, e + 20.0)
            else:
                e = max(0.0, e - needs.rate("energy", sh))
            lo = min(lo, int(round(e)))
        check(f"7-day waking rhythm for {label}: min energy >= {min_floor}",
              lo >= min_floor, f"min={lo}")


# ===========================================================================
# HALF 2: Database Contracts & Passes
# ===========================================================================
def run_half_2_database(conn):
    print("\n--- HALF 2: Database & Passes " + "-" * 45)

    base_t = de.now_abs(conn)
    if not base_t:
        base_t = 389100 * 1440 + 8 * 60

    res = ph.rows(conn, "MATCH (c:Character) RETURN c.id, coalesce(c.is_placeholder, false), c.soul")
    written_adults = []
    placeholder_cid = None
    for cid, is_ph, s_raw in res:
        if is_ph and placeholder_cid is None:
            placeholder_cid = cid
        elif not is_ph and _soul.has_soul({"soul": s_raw}):
            sheet = needs.sheet_for(conn, cid, base_t)
            if not needs._is_child(sheet):
                written_adults.append(cid)

    if placeholder_cid is None:
        placeholder_cid = "ch_probe_placeholder"
        probe_fixtures.create_cypher(
            conn,
            "CREATE (c:Character {id: $id, name: 'Probe Placeholder', "
            "is_placeholder: true, needs_live: false})",
            {"id": placeholder_cid},
        )

    check("found placeholder character", placeholder_cid is not None)
    check("found at least two written adult characters", len(written_adults) >= 2, f"found {len(written_adults)}")
    if len(written_adults) < 2:
        return

    c1, c2 = written_adults[0], written_adults[1]

    # read() is None before activate; placeholder rejected
    conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = false", {"id": c1})
    check("read() is None before activate", needs.read(conn, c1, base_t) is None)
    check("activate() on placeholder returns False", needs.activate(conn, placeholder_cid, base_t) is False)
    check("read stays None on placeholder", needs.read(conn, placeholder_cid, base_t) is None)

    # activate() on written soul -> energy int + needs_live=true
    check("activate() on written soul returns True", needs.activate(conn, c1, base_t) is True)
    r_c1 = needs.read(conn, c1, base_t)
    check("read() returns {'energy': int}",
          isinstance(r_c1, dict) and set(r_c1) == {"energy"} and isinstance(r_c1["energy"], int),
          f"got {r_c1}")

    # fill / spend_energy / 1h decay / set_level
    needs.set_level(conn, c1, base_t, energy=90)
    filled = needs.fill(conn, c1, base_t, energy=-30)
    check("fill(energy=-30) lowers 90 -> 60",
          filled is not None and filled["energy"] == 60, f"got {filled}")
    spent = needs.spend_energy(conn, c1, base_t, 15, why="sparring")
    check("spend_energy(15) lowers 60 -> 45",
          spent is not None and spent["energy"] == 45, f"got {spent}")
    r_plus_60 = needs.read(conn, c1, base_t + 60)
    rate_e = needs.rate("energy", needs.sheet_for(conn, c1, base_t + 60))
    check("read at +60m drops by ~1h energy rate",
          abs((45 - r_plus_60["energy"]) - round(rate_e)) <= 1,
          f"drop={45 - r_plus_60['energy']}, rate={rate_e}")

    # deactivate() banks energy; gap < 240 keeps banked value; gap >= 240 across dawn -> 95
    conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = false, "
                 "c.need_energy = 100, c.need_energy_at = 0", {"id": c2})
    needs.activate(conn, c2, base_t)
    needs.set_level(conn, c2, base_t, energy=80)
    e_t60 = needs.read(conn, c2, base_t + 60)["energy"]
    check("energy drained over 60m", e_t60 < 80, f"got {e_t60}")
    check("deactivate() returns True", needs.deactivate(conn, c2, base_t + 60) is True)
    check("read() is None while deactivated", needs.read(conn, c2, base_t + 120) is None)
    needs.activate(conn, c2, base_t + 120)
    check("activate() with gap < 240 keeps banked energy",
          needs.read(conn, c2, base_t + 120)["energy"] == e_t60)
    needs.deactivate(conn, c2, base_t + 120)
    t_next_morning = ((base_t + 120) // 1440 + 1) * 1440 + 9 * 60
    needs.activate(conn, c2, t_next_morning)
    check("activate() after gap >= 240 spanning dawn restores energy to 95",
          needs.read(conn, c2, t_next_morning)["energy"] == 95)

    # schedule_pass(): meal stamp dedupe + dawn sleep energy credit
    roster = [{"cid": c1, "role_key": None, "age": 30},
              {"cid": c2, "role_key": None, "age": 30}]
    meal_day = (t_next_morning // 1440) + 1
    m_start = meal_day * 1440 + 10 * 60
    needs.activate(conn, c1, m_start)
    needs.activate(conn, c2, m_start)
    conn.execute("MATCH (c:Character) WHERE c.id IN [$a, $b] SET c.last_meal_min = 0",
                 {"a": c1, "b": c2})
    for off in range(5):
        needs.schedule_pass(conn, "fort_probe", roster, time_min=m_start + off, minutes=1)
    lm_val = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.last_meal_min", {"id": c1})[0][0]
    check("schedule_pass: last_meal_min stamped once at meal start",
          lm_val == m_start, f"got {lm_val}, want {m_start}")

    import world_clock
    next_day = meal_day + 1
    dawn_t = next_day * 1440 + world_clock.rising(
        world_clock.split_tick(next_day * 1440)[0]) + 30
    needs.set_level(conn, c1, dawn_t - 60, energy=30)
    needs.schedule_pass(conn, "fort_probe", roster, time_min=dawn_t, minutes=60)
    check("schedule_pass: 60m rising stride credits energy to 100 for sleeping soul",
          needs.read(conn, c1, dawn_t)["energy"] == 100)

    # Vampire 30-day thirst on DB + deal_bars preserves thirst
    old_hid = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.hidden_traits, [])",
                      {"id": c2})[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = ['Vampire']", {"id": c2})
    now_abs = de.now_abs(conn) or (dawn_t + 1440)
    needs.set_thirst(conn, c2, 100, now_abs)
    needs.deactivate(conn, c2, now_abs)
    v_15d = needs.thirst_level(conn, c2, now_abs + 15 * 1440)
    v_23d = needs.thirst_level(conn, c2, now_abs + 23 * 1440)
    check("DB vampire thirst drains while needs_live=false (15d~50, 23d<=25)",
          48 <= v_15d <= 52 and v_23d <= needs.THIRST_DANGER_AT,
          f"15d={v_15d}, 23d={v_23d}")
    needs.activate(conn, c2, now_abs)
    needs.set_thirst(conn, c2, 30, now_abs)
    needs.deal_bars(conn, [c2], now_abs + 60, seed="probe_span")
    check("deal_bars() never resets vampire thirst",
          needs.thirst_level(conn, c2, now_abs + 60) <= 30,
          f"got {needs.thirst_level(conn, c2, now_abs + 60)}")

    # daily_pass(): sleepless stress + vampire thirst=0 health drop (once per day cursor)
    needs.activate(conn, c1, now_abs)
    needs.set_level(conn, c1, now_abs, energy=0)
    needs.set_level(conn, c2, now_abs, energy=100)
    needs.set_thirst(conn, c2, 0, now_abs)
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 10, c.health = 80", {"id": c1})
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = 80", {"id": c2})
    d_ord = int(now_abs) // 1440
    try:
        conn.execute("ALTER TABLE GameState ADD needs_pass_day INT64 DEFAULT 0")
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.needs_pass_day = $d", {"d": d_ord - 1})
    needs._PASS_ORD = None

    def _stat(cid, col):
        return ph.rows(conn, f"MATCH (c:Character {{id: $id}}) RETURN coalesce(c.{col}, 0)",
                       {"id": cid})[0][0]

    needs.daily_pass(conn, d_ord)
    s1_after = _stat(c1, "stress")
    h1_after = _stat(c1, "health")
    h2_after = _stat(c2, "health")
    check("daily_pass(): energy=0 adds stress without hourly hunger health drop",
          s1_after > 10 and h1_after == 80, f"stress={s1_after}, health={h1_after}")
    check("daily_pass(): vampire thirst=0 drops health by THIRST_STARVE_HEALTH",
          h2_after == 80 - needs.THIRST_STARVE_HEALTH, f"health={h2_after}")

    needs.daily_pass(conn, d_ord)
    check("daily_pass(): second call same day charges nothing",
          _stat(c2, "health") == h2_after)
    needs._PASS_ORD = None
    needs.daily_pass(conn, d_ord)
    check("daily_pass(): restart same day charges nothing",
          _stat(c2, "health") == h2_after)
    needs._PASS_ORD = None
    needs.daily_pass(conn, d_ord + 1)
    check("daily_pass(): next midnight charges again",
          _stat(c2, "health") == h2_after - needs.THIRST_STARVE_HEALTH)

    conn.execute("MATCH (g:GameState) SET g.needs_pass_day = 0")
    needs._PASS_ORD = None
    h_un = _stat(c2, "health")
    needs.daily_pass(conn, d_ord + 2)
    stamped = ph.rows(conn, "MATCH (g:GameState) RETURN g.needs_pass_day")[0][0]
    check("daily_pass(): never-stamped world stamps without charging",
          _stat(c2, "health") == h_un and stamped == d_ord + 2)
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": c2, "h": list(old_hid or [])})

    # conditions.apply_deprivation_toll + baseline daily recovery
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = 70, c.temp_traits = '[]'", {"id": c1})
    dep = conditions.apply_deprivation_toll(conn, c1, reason="siege rations gone", now_min=now_abs)
    cards_dep = {t.get("trait") for t in tte.get_active_temp_traits(conn, c1, now_abs)}
    check("conditions.apply_deprivation_toll drops health and mints Starving",
          dep.get("ok") and dep.get("health") == 67 and "Starving" in cards_dep,
          f"dep={dep}, cards={cards_dep}")

    # Clear Starving and verify gentle baseline recovery (+1-2 hp/day)
    tte.remove_temp_trait(conn, c1, "Starving")
    row_c1 = ph.rows(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.name, c.dob, c.gender, coalesce(c.health, 100), "
        "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
        "coalesce(c.physical_traits, []), coalesce(c.temp_traits, '[]'), "
        "coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), c.roles, "
        "coalesce(c.is_placeholder, false)",
        {"id": c1},
    )[0]
    census = [{
        "cid": c1, "name": row_c1[0], "dob": row_c1[1], "gender": row_c1[2],
        "health": int(row_c1[3]), "visible_traits": list(row_c1[4] or []),
        "hidden_traits": list(row_c1[5] or []), "physical_traits": list(row_c1[6] or []),
        "temp_traits": row_c1[7] or "[]", "sick_until": int(row_c1[8] or 0),
        "sick_fate": str(row_c1[9] or ""), "roles": list(row_c1[10] or []),
        "is_placeholder": bool(row_c1[11]), "vampire": False,
    }]
    conditions.daily(conn, d_ord + 3, census, [], {})
    h_rec = _stat(c1, "health")
    check("conditions.daily() baseline recovery heals +1-2 hp/day when healthy & not starving",
          h_rec in (68, 69), f"before=67, after={h_rec}")


def main():
    run_half_1_pure_math()

    work = tempfile.mkdtemp(prefix="needs_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "needs_probe"))
            ph.assert_single_identity()
            run_half_2_database(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("database execution without crash", False, str(e))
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
