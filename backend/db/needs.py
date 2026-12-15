"""Persistent body vitals (Energy + Vampire Blood Thirst), drink intoxication,
and safe compatibility shims after retiring the five hourly Sims bars
(hunger, social, ease, love, purpose).

Vitals architecture (Milestone 1 — ONE SYSTEM RULE):
  * Health -> Character.health + db/conditions.py (wounds, illness, recovery,
              deprivation toll).
  * Stress -> Character.stress + db/affect.py (Calm-Tide resting point,
              hourly tide, comforts, daily decay, breaking point).
  * Piety  -> Character.piety + db/religion.py / religion_mechanics.py.
  * Energy -> Character.need_energy / need_energy_at (lazy arithmetic here:
              natural waking-day rhythm + strenuous exertion drain, cleanly
              restored by sleep and Span mornings; NO forced collapse popup).
  * Blood Thirst (vampires only) -> Character.need_thirst / need_thirst_at
              (30-day = 720-hour lazy arc, decoupled from needs_live so a
              vampire skipping weeks in a Span tracks thirst honestly and
              wakes at THIRST_DANGER_AT = 25).

Hidden couplings preserved:
  1. SPAN_SUSPEND module flag (read by 13 non-needs engines during Span steps).
  2. Character.needs_live (read by death_engine -> bodies.lay_target for
     indoor corpse laying, and by idle_engine league bookkeeping).
  3. drink() rolling 3-hour drink_cups / last_drink_min tally -> Tipsy/Drunk
     + affect.comfort("cup").
  4. Legacy Character.need_* columns remain untouched in schema.py for
     existing-save compatibility (Kuzu Laws #4 and #10).
"""

import datetime as _dt
import json
import re

# Active lazy mortal bar(s) and retired Sims bars (kept for introspection).
NEEDS = ("energy",)
RETIRED_NEEDS = ("hunger", "social", "ease", "love", "purpose")
VITALS = ("health", "energy", "stress", "piety")
VAMPIRE_NEEDS = ("thirst",)

# Energy: ~2.5 pts/hr across a ~16h waking day (~40 pts spent by bedtime from
# 95-100 -> ~55-60, comfortable; an all-nighter or strenuous day dips below 50
# tired and below 25 exhausted).
BASE_RATE = {"energy": 2.5}

# Per-vital bands, HIGH TO LOW.
BANDS = {
    "energy": (("rested", 50), ("tired", 25), ("exhausted", 0)),
}

# Temp-trait cards derived from vitals.
# Hungry / Lonely / Restless / Aimless are retired.
# Frustrated is now Lustful-only after >= FRUSTRATED_DAYS without intimacy.
NEED_TRAITS = {
    "energy": ("Exhausted", 25),
}
TRAIT_HYSTERESIS = 5
FRUSTRATED_DAYS = 7
FRUSTRATED_MIN = FRUSTRATED_DAYS * 1440
_WORLD_START_MIN = _dt.date(1066, 1, 1).toordinal() * 1440

# Concise prompt lines for energy (silent when rested — no 6-line Sims wall).
BAND_WORDS = {
    "energy": {
        "rested": "",
        "tired": "You are growing weary; your limbs feel heavy and rest "
                 "would serve you well.",
        "exhausted": "You are spent to the bone; your eyes are heavy and "
                     "your body cries out for bed.",
    },
}

MET_WORDS = {
    "energy": "You are rested.",
}

# Kept for pre-merge callers (idle_engine forced/urgency loops); hunger=-1
# ensures hunger never triggers forced eating.
LEAGUE_FORCE = {"energy": 25, "hunger": -1}
URGENCY_BUMPS = ((35, 2), (20, 4))

# Per-soul energy drain multipliers (age, build, traits, active conditions).
RATE_MODS = {
    # Endure longer
    "Athletic": {"energy": 0.75},
    "Vigorous": {"energy": 0.75},
    "Strong": {"energy": 0.85},
    "Diligent": {"energy": 0.85},
    # Tire noticeably faster
    "Slothful": {"energy": 1.25},
    "Lazy": {"energy": 1.25},
    "Frail": {"energy": 1.35},
    "Clubfooted": {"energy": 1.15},
    "Hunchbacked": {"energy": 1.15},
    "Lunatic": {"energy": 1.2},
    "Possessed": {"energy": 1.25},
    "Witty": {},
    # Active temp traits / conditions
    "Pregnant": {"energy": 1.2},
    "Pregnant (Showing)": {"energy": 1.3},
    "Ill": {"energy": 1.5},
    "Wounded": {"energy": 1.5},
    "Feverish": {"energy": 1.5},
    "Convalescing": {"energy": 1.3},
    "Drunk": {"energy": 1.25},
    "Sun-sick": {"energy": 1.5},
    "Drained": {"energy": 1.4},
    # Age bands
    "age:child": {"energy": 1.2},
    "age:elder": {"energy": 1.35},
}

# Compat export for idle_engine._fill_mod.
FILL_MODS = {
    "Zealous": {"prayer_ease": 2.0},
    "Drunkard": {"drink_ease": 2.0},
}

RATE_FLOOR = 0.2
RATE_CEIL = 8.0

# Meal / sleep timing constants kept for schedule, town & venue callers.
MEAL_HOURS = (10, 17)
TOWN_MEAL_HOURS = (12, 17)
TOWN_BOARD_HOURS = (11, 12, 13)
TOWN_MEAL_GAP_MIN = 180
_MEAL_RE = re.compile(r"dining|supper|at table|breaking their fast", re.I)
_TOWN_MEAL_RE = re.compile(
    r"dining|supper|at table|breaking their fast|dinner at the market|"
    r"at a cookshop", re.I)
_MEAL_SOCIAL = 10
_MEAL_EASE = 5
_MEAL_GLUTTON_EASE = 15
_SLEEP_PER_HOUR = 20
_SLEEP_EASE = 10
_FULL_NIGHT_HOURS = 9
HARD_NIGHT_ENERGY_SHARE = 0.5
HARD_NIGHT_EASE = -8
COMPANY_DINNER_HUNGER = 90


def _cols():
    """RETURN fragment for the active lazy bar (energy) and its anchor."""
    return "coalesce(c.need_energy, 70), coalesce(c.need_energy_at, 0)"


def _one(conn, query, params=None):
    try:
        res = conn.execute(query, params or {})
        return res.get_next() if res.has_next() else None
    except Exception as e:
        print(f"[needs] read skipped: {e}")
        return None


def _clamp(v, lo=0, hi=100):
    return max(lo, min(hi, v))


def _day_key(now_min):
    from db import drama_engine as de
    return de.date_of_abs(int(now_min)).isoformat()


def _ensure_temp_schema(conn):
    try:
        from db import temp_traits_engine as _tte
        _tte.ensure_temp_traits_schema(conn)
    except Exception as e:
        print(f"[needs] temp_traits schema skipped: {e}")


# ---------------------------------------------------------------------------
# Sheet & arithmetic
# ---------------------------------------------------------------------------
def sheet_for(conn, cid, now_min):
    """{"cid", "traits", "age", "apparent_age", "day_ord"} — one query, zero cycle."""
    sheet = {"cid": cid, "traits": set(), "age": None, "apparent_age": None,
             "day_ord": int(now_min) // 1440}
    _ensure_temp_schema(conn)
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.visible_traits, "
               "c.hidden_traits, c.physical_traits, c.temp_traits, c.dob, c.physique",
               {"id": cid})
    if not row:
        return sheet
    vis, hid, phys, temp_raw, dob, phys_json = row
    traits = set(vis or []) | set(hid or []) | set(phys or [])
    if temp_raw:
        try:
            for item in json.loads(temp_raw) or []:
                if isinstance(item, dict) and \
                        int(item.get("until_min", 0) or 0) > int(now_min):
                    name = item.get("trait")
                    if name:
                        traits.add(name)
        except (ValueError, TypeError):
            pass
    sheet["traits"] = traits
    if dob:
        try:
            from db import drama_engine as de
            today = de.date_of_abs(int(now_min))
            true_age = today.year - dob.year - (
                (today.month, today.day) < (dob.month, dob.day))
            sheet["age"] = true_age
            if is_vampire_traits(hid):
                from db import vampire as _vamp_age
                sheet["apparent_age"] = _vamp_age.apparent_age(phys_json, true_age)
            else:
                sheet["apparent_age"] = true_age
        except Exception:
            sheet["age"] = None
    return sheet


def _age_key(age):
    if age is None:
        return None
    if age < 13:
        return "age:child"
    if age < 18:
        return "age:teen"
    if age >= 55:
        return "age:elder"
    return None


def _is_child(sheet):
    try:
        from db.ages import ROMANCE_MIN
    except Exception:
        ROMANCE_MIN = 16
    age = (sheet or {}).get("age")
    return age is None or age < ROMANCE_MIN


def rate(k, sheet, hunger_level=None):
    """Points per hour `k` falls (active for energy; safe default otherwise)."""
    if k != "energy":
        return BASE_RATE.get(k, 1.0)
    per_hour = BASE_RATE["energy"]
    traits = (sheet or {}).get("traits") or ()
    for name in traits:
        per_hour *= RATE_MODS.get(name, {}).get("energy", 1.0)
    _age = (sheet or {}).get("apparent_age")
    if _age is None:
        _age = (sheet or {}).get("age")
    akey = _age_key(_age)
    if akey:
        per_hour *= RATE_MODS.get(akey, {}).get("energy", 1.0)
    if "Bipolar" in traits:
        try:
            from db.drama_engine import h01
            week = int((sheet or {}).get("day_ord", 0)) // 7
            up = h01(f"bipolar:{(sheet or {}).get('cid')}:{week}") < 0.5
            per_hour *= 0.7 if up else 1.4
        except Exception:
            pass
    return max(RATE_FLOOR, min(RATE_CEIL, per_hour))


def level(stored, at_min, now_min, per_hour):
    """Lazy arithmetic: stored minus elapsed hours * rate (monotonic)."""
    elapsed = max(0, int(now_min) - int(at_min or 0))
    return int(_clamp(round(float(stored or 0) - float(per_hour) * elapsed / 60.0)))


def band_of(k, lvl):
    """Short band name for any vital or thirst."""
    if lvl is None:
        return ""
    if k == "thirst":
        return thirst_band(lvl) or ""
    if k == "health":
        if lvl >= 75:
            return "hale"
        if lvl >= 45:
            return "sound"
        if lvl >= 20:
            return "worn"
        return "frail"
    if k == "stress":
        if lvl < 25:
            return "at ease"
        if lvl < 40:
            return "settled"
        if lvl < 70:
            return "strained"
        if lvl < 90:
            return "fraying"
        return "breaking"
    if k == "piety":
        if lvl >= 81:
            return "zealous"
        if lvl >= 61:
            return "devout"
        if lvl >= 41:
            return "pious"
        if lvl >= 21:
            return "lax"
        return "impious"
    for band, floor in BANDS.get(k, ()):
        if lvl >= floor:
            return band
    return BANDS.get(k, (("", 0),))[-1][0]


# ---------------------------------------------------------------------------
# Reading, writing & comfort routing
# ---------------------------------------------------------------------------
def _comfort(conn, cid, kind, now_min, traits=None):
    try:
        from db import affect as _aff
        _aff.comfort(conn, cid, kind, now_min=now_min, traits=traits)
    except Exception as e:
        print(f"[affect] {kind} comfort skipped: {e}")


def read(conn, cid, now_min, sheet=None):
    """{"energy": int} for a live soul, or None when needs_live is false."""
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN "
               "coalesce(c.needs_live, false), " + _cols(), {"id": cid})
    if not row or not row[0]:
        return None
    if sheet is None:
        sheet = sheet_for(conn, cid, now_min)
    return {"energy": level(row[1], row[2], now_min, rate("energy", sheet))}


def _write(conn, cid, pairs, now_min):
    if not pairs or "energy" not in pairs:
        return bool(pairs)
    try:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.need_energy = $v, "
            "c.need_energy_at = $at",
            {"id": cid, "v": int(_clamp(round(float(pairs["energy"])))),
             "at": int(now_min)})
        return True
    except Exception as e:
        print(f"[needs] write skipped: {e}")
        return False


def fill(conn, cid, now_min, why="", tag="needs", **deltas):
    """Move energy (signed) and route legacy ease/social/love fills cleanly
    to affect.comfort / last_intimacy_min. Untouched retired bars are no-ops."""
    now_i = int(now_min)
    # Route legacy comfort / intimacy callers cleanly even for non-live souls.
    if (deltas.get("social") or 0) > 0:
        _comfort(conn, cid, "company", now_i)
    if (deltas.get("ease") or 0) > 0:
        _comfort(conn, cid, "pastime", now_i)
    if (deltas.get("love") or 0) >= 25:
        try:
            _ensure_temp_schema(conn)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.last_intimacy_min = $t",
                {"id": cid, "t": now_i})
        except Exception as e:
            print(f"[needs] intimacy stamp skipped: {e}")

    levels = read(conn, cid, now_i)
    if levels is None:
        return None
    ed = deltas.get("energy")
    if ed:
        old = levels["energy"]
        new = int(_clamp(round(old + float(ed))))
        levels["energy"] = new
        _write(conn, cid, {"energy": new}, now_i)
        if new != old:
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                       {"id": cid})
            name = (row[0] if row else None) or cid[:8]
            print(f"[{tag}] {name} energy {old} -> {new} ({why})")
    return levels


def spend_energy(conn, cid, now_min, amount, why="strenuous exertion"):
    """Spend energy on a strenuous act (clamped >= 0)."""
    amt = abs(float(amount or 0))
    if amt <= 0:
        return read(conn, cid, now_min)
    return fill(conn, cid, now_min, why=why, energy=-amt)


def set_level(conn, cid, now_min, **values):
    """Absolute set plus re-anchor for energy (retired keys ignored safely)."""
    val = values.get("energy")
    if val is None:
        return True
    return _write(conn, cid, {"energy": int(_clamp(round(float(val))))}, now_min)


def _safe_fill(conn, cid, now_min, **kw):
    try:
        return fill(conn, cid, now_min, **kw)
    except Exception as e:
        print(f"[needs] fill skipped: {e}")
        return None


def rest(conn, cid, now_min, hours=1, bed=True):
    """Rest helper: comfort + energy credit (clamped 0..100)."""
    hrs = max(0, int(hours or 0))
    if hrs <= 0:
        return read(conn, cid, now_min)
    now_i = int(now_min)
    _comfort(conn, cid, "night" if (bed and hrs >= 4) else "rest", now_i)
    return _safe_fill(conn, cid, now_i, why="rest", energy=12 * hrs)


def sleep_fill(conn, cid, span_minutes, at_min=None, bed=True):
    """Compat sleep helper on needs.py (12 energy/hour + night/rest comfort)."""
    hours = max(0, int(span_minutes or 0) // 60)
    if hours <= 0 or not cid:
        return 0
    if at_min is None:
        from db import drama_engine as de
        at_min = de.now_abs(conn)
    rest(conn, cid, int(at_min), hours=hours, bed=bed)
    return 12 * hours


# ---------------------------------------------------------------------------
# THIRST — vampire's 30-day blood bar (decoupled from needs_live)
# ---------------------------------------------------------------------------
THIRST_FULL_HOURS = 720                 # 30 days full -> empty
THIRST_HOURS = THIRST_FULL_HOURS        # legacy alias
THIRST_RATE = 100.0 / THIRST_FULL_HOURS
BLOOD_MAD_THIRST_MULT = 3.0             # Week-1 fledgling 3x burn (10.0 pts/day)
THIRST_DANGER_AT = 25                   # Span wake-up danger line
THIRST_FORCE = 10                       # live forced-feed threshold
THIRST_STARVE_HEALTH = 3

THIRST_BANDS = (("sated", 50), ("thirsting", 25),
                ("parched", 10), ("ravenous", 0))
THIRST_URGENCY_BUMPS = ((25, 4),)
THIRST_STRONG_BANDS = ("parched", "ravenous")

THIRST_BAND_WORDS = {
    "sated": "",
    "thirsting": "A faint thirst for blood has begun to stir in you; it can "
                 "wait for a better hour.",
    "parched": "You have gone too long without blood: the pulse in every "
               "throat near you is loud, and it is hard to think past it.",
    "ravenous": "You are starving for blood: the thirst is close to "
                "mastering you, and your caution is slipping.",
}


def is_vampire_traits(hidden_traits):
    try:
        from db import vampire as _vampire
        return bool(_vampire.is_vampire(hidden_traits))
    except (ImportError, AttributeError):
        pass
    try:
        return "Vampire" in (hidden_traits or [])
    except TypeError:
        return False


def thirst_band(lvl):
    if lvl is None:
        return None
    for band, floor in THIRST_BANDS:
        if lvl >= floor:
            return band
    return THIRST_BANDS[-1][0]


def thirst_words(lvl):
    band = thirst_band(lvl)
    if band is None:
        return None
    return THIRST_BAND_WORDS.get(band, "")


def _blood_mad_until(physique):
    if not physique:
        return 0
    sheet = physique
    if isinstance(sheet, str):
        try:
            sheet = json.loads(sheet)
        except (ValueError, TypeError):
            return 0
    if not isinstance(sheet, dict):
        return 0
    val = sheet.get("blood_mad_until")
    if val is None:
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def _thirst_row(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits, "
                     "coalesce(c.need_thirst, 100), "
                     "coalesce(c.need_thirst_at, 0), "
                     "coalesce(c.needs_live, false), "
                     "coalesce(c.physique, '')", {"id": cid})
    if not row:
        return None
    return {"hidden_traits": row[0], "need_thirst": row[1],
            "need_thirst_at": row[2], "needs_live": row[3],
            "physique": row[4]}


def thirst_level(conn_or_row, cid, now_min):
    """Vampire blood thirst 0..100, or None for a mortal.

    Decoupled from needs_live: once anchored (need_thirst_at > 0), drains
    honestly over THIRST_FULL_HOURS (720h = 30 days) even across Spans or
    off-league stretches, at BLOOD_MAD_THIRST_MULT (3x) during Week-1
    blood-madness (`blood_mad_until`). An anchor of 0 reads stored value flat.
    """
    row = conn_or_row if isinstance(conn_or_row, dict) else _thirst_row(conn_or_row, cid)
    if not row or not is_vampire_traits(row.get("hidden_traits")):
        return None
    stored = row.get("need_thirst")
    stored = 100 if stored is None else stored
    at = int(row.get("need_thirst_at") or 0)
    if at <= 0:
        return int(_clamp(round(float(stored))))
    now_i = int(now_min)
    elapsed = max(0, now_i - at)
    until = _blood_mad_until(row.get("physique"))
    mad_min = max(0, min(now_i, until) - at) if until > at else 0
    spent = THIRST_RATE * (mad_min * BLOOD_MAD_THIRST_MULT + (elapsed - mad_min)) / 60.0
    return int(_clamp(round(float(stored) - spent)))


def _write_thirst(conn, cid, value, now_min):
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.need_thirst = $v, "
                     "c.need_thirst_at = $at",
                     {"id": cid, "v": int(_clamp(round(float(value)))),
                      "at": int(now_min)})
        return True
    except Exception as e:
        print(f"[needs] thirst write skipped: {e}")
        return False


def set_thirst(conn, cid, value, now_min):
    if value is None:
        return False
    return _write_thirst(conn, cid, value, now_min)


FEED_HEAL_DRAIN = 10
FEED_HEAL_KILL = 20


def feed(conn, cid, delta, now_min, kind="drain"):
    now_min = int(now_min)
    row = _thirst_row(conn, cid)
    old = thirst_level(row, cid, now_min) if row else None
    if old is None:
        return None
    delta_f = float(delta or 0)
    new = int(_clamp(round(old + delta_f)))
    _write_thirst(conn, cid, new, now_min)
    if delta_f > 0:
        heal = FEED_HEAL_KILL if str(kind or "").lower() == "kill" else FEED_HEAL_DRAIN
        try:
            hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                              "coalesce(c.health, 100), coalesce(c.is_dead, false)",
                        {"id": cid})
            if hrow and not hrow[1]:
                cur_h = int(hrow[0] if hrow[0] is not None else 100)
                if cur_h < 100:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.health = $h",
                                 {"id": cid, "h": min(100, cur_h + heal)})
        except Exception as e:
            print(f"[needs] feed heal skipped: {e}")
    if new != old:
        name_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                        {"id": cid})
        name = (name_row[0] if name_row else None) or cid[:8]
        print(f"[needs] {name} thirst {old} -> {new} (fed {delta_f:+g})")
    return new


def _anchor_thirst(conn, cid, now_min, reanchor=False):
    """Start a never-anchored vampire's thirst clock without erasing elapsed
    time on an already-running clock."""
    row = _thirst_row(conn, cid)
    if not row or not is_vampire_traits(row.get("hidden_traits")):
        return
    if int(row.get("need_thirst_at") or 0) > 0:
        return
    stored = row.get("need_thirst")
    _write_thirst(conn, cid, 100 if stored is None else stored, now_min)


def _bank_thirst(conn, cid, now_min):
    """Persist current vampire thirst level at now_min (clock keeps running)."""
    row = _thirst_row(conn, cid)
    if not row:
        return
    at = int(row.get("need_thirst_at") or 0)
    if at <= 0 or int(now_min) < at:
        return
    lvl = thirst_level(row, cid, now_min)
    if lvl is not None:
        _write_thirst(conn, cid, lvl, now_min)


def _thirst_daily(conn, now_min):
    rows = []
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.need_thirst_at, 0) > 0 "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.hidden_traits, coalesce(c.need_thirst, 100), "
            "coalesce(c.need_thirst_at, 0), coalesce(c.physique, '') ORDER BY c.id")
        while res.has_next():
            rows.append(res.get_next())
    except Exception as e:
        print(f"[needs] thirst pass skipped: {e}")
        return 0
    n = 0
    for cid, hid, val, at, phys in rows:
        try:
            lvl = thirst_level({"hidden_traits": hid, "need_thirst": val,
                                "need_thirst_at": at, "physique": phys},
                               cid, now_min)
            if lvl == 0:
                _health_drop(conn, cid, THIRST_STARVE_HEALTH,
                             now_min=now_min, fatal_cause="starved of blood")
                n += 1
        except Exception as e:
            print(f"[needs] thirst pass skipped for {cid[:8]}: {e}")
    return n


# ---------------------------------------------------------------------------
# Activation & deactivation (preserves Character.needs_live scope truth)
# ---------------------------------------------------------------------------
def _meal_instants(from_min, to_min, hours=None):
    out = []
    if to_min <= from_min:
        return out
    first_day = int(from_min) // 1440
    last_day = int(to_min) // 1440
    for day in range(first_day, last_day + 1):
        for mh in (MEAL_HOURS if hours is None else hours):
            t = day * 1440 + mh * 60
            if from_min < t <= to_min:
                out.append(t)
    return out


def _rising_tick(day):
    import world_clock
    try:
        date = world_clock.split_tick(day * 1440)[0]
    except (ValueError, OverflowError):
        date = None
    if date is None:
        return day * 1440 + 360
    return day * 1440 + world_clock.rising(date)


def _dawn_in_gap(from_min, to_min):
    if to_min <= from_min:
        return False
    for day in range(int(from_min) // 1440, int(to_min) // 1440 + 1):
        t = _rising_tick(day)
        if from_min < t <= to_min:
            return True
    return False


def _anchor_intimacy_clock(conn, cid, now_min):
    """Stamp legacy need_love_at once on activation if unset and no intimacy
    recorded yet, giving Lustful souls an honest 7-day baseline."""
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) RETURN "
                   "coalesce(c.last_intimacy_min, 0), coalesce(c.need_love_at, 0)",
                   {"id": cid})
        if row and int(row[0] or 0) <= 0 and int(row[1] or 0) <= 0:
            conn.execute("MATCH (c:Character {id: $id}) SET c.need_love_at = $t",
                         {"id": cid, "t": int(now_min)})
    except Exception:
        pass


def activate(conn, cid, now_min):
    """Switch energy & league scope (needs_live) on for a written soul."""
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN "
               "coalesce(c.is_placeholder, false), c.soul, "
               "coalesce(c.needs_live, false), " + _cols(), {"id": cid})
    if not row or row[0]:
        return False
    try:
        from db import soul as _soul
        if not _soul.has_soul({"soul": row[1]}):
            return False
    except Exception as e:
        print(f"[needs] activate skipped: {e}")
        return False
    if row[2]:
        _anchor_intimacy_clock(conn, cid, now_min)
        _anchor_thirst(conn, cid, now_min, reanchor=False)
        return True

    now_min = int(now_min)
    hour = (now_min // 60) % 24
    stored_e, at_e = row[3], int(row[4] or 0)
    if at_e == 0:
        energy = max(55, min(95, int(round(100 - BASE_RATE["energy"] * max(0, hour - 6)))))
    else:
        energy = int(_clamp(70 if stored_e is None else stored_e))
        if (now_min - at_e) >= 240 and _dawn_in_gap(at_e, now_min):
            energy = 95

    if not _write(conn, cid, {"energy": energy}, now_min):
        return False
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true",
                     {"id": cid})
    except Exception as e:
        print(f"[needs] activate skipped: {e}")
        return False
    _anchor_intimacy_clock(conn, cid, now_min)
    _anchor_thirst(conn, cid, now_min, reanchor=False)
    return True


PLAYER_START = {"energy": 90}


def activate_player(conn, cid, now_min):
    """Switch the player's energy & needs_live on. Idempotent."""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "coalesce(c.needs_live, false)", {"id": cid})
    if not row:
        return False
    if row[0]:
        _anchor_intimacy_clock(conn, cid, now_min)
        _anchor_thirst(conn, cid, now_min, reanchor=False)
        return True
    now_min = int(now_min)
    if not _write(conn, cid, dict(PLAYER_START), now_min):
        return False
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true, "
                     "c.last_meal_min = $t", {"id": cid, "t": now_min})
    except Exception as e:
        print(f"[needs] player activate skipped: {e}")
        return False
    _anchor_intimacy_clock(conn, cid, now_min)
    _anchor_thirst(conn, cid, now_min, reanchor=False)
    return True


def deactivate(conn, cid, now_min):
    """Bank energy at now_min and clear needs_live (vampire thirst keeps running)."""
    levels = read(conn, cid, now_min)
    if levels is None:
        return False
    _write(conn, cid, {"energy": levels["energy"]}, now_min)
    _bank_thirst(conn, cid, now_min)
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = false",
                     {"id": cid})
        return True
    except Exception as e:
        print(f"[needs] deactivate skipped: {e}")
        return False


def bank_all_live(conn, now_min):
    """Compat shim: deactivate every live non-player soul."""
    n = 0
    for cid in live_ids(conn):
        if deactivate(conn, cid, now_min):
            n += 1
    return n


# ---------------------------------------------------------------------------
# The cup & the bite (Tipsy / Drunk / Withdrawal + Calm-Tide comfort)
# ---------------------------------------------------------------------------
DRINK_EASE_PER_CUP = 12
DRINK_WINDOW_MIN = 180
DRINK_TRAIT_MIN = 360
DRINK_STEPS = (2, 4)
DRINK_STEPS_DRUNKARD = (3, 6)
EAT_HUNGER = 40
EAT_ENERGY = 5


def drink(conn, cid, now_min, cups=1, source="player_drink"):
    """Count cups in a rolling 3-hour window, apply cup comfort, mint Tipsy/Drunk."""
    cups = max(1, int(cups or 1))
    now_min = int(now_min)
    try:
        from db import temp_traits_engine as _tte
        _tte.ensure_temp_traits_schema(conn)
    except Exception as e:
        print(f"[needs] drink schema skipped: {e}")
        return {"cups": 0, "trait": None}

    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "coalesce(c.last_drink_min, 0), coalesce(c.drink_cups, 0)",
               {"id": cid})
    if not row:
        return {"cups": 0, "trait": None}
    last, prior = int(row[0] or 0), int(row[1] or 0)
    if last <= 0 or (now_min - last) > DRINK_WINDOW_MIN:
        prior = 0
    total = prior + cups

    sheet = sheet_for(conn, cid, now_min)
    _comfort(conn, cid, "cup", now_min, traits=sheet.get("traits"))
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.drink_cups = $n, "
                     "c.last_drink_min = $t",
                     {"id": cid, "n": int(total), "t": now_min})
    except Exception as e:
        print(f"[needs] drink tally skipped: {e}")

    tipsy_at, drunk_at = (DRINK_STEPS_DRUNKARD
                          if "Drunkard" in (sheet.get("traits") or ())
                          else DRINK_STEPS)
    minted = None
    try:
        from db import temp_traits_engine as _tte2
        showing = {t.get("trait") for t
                   in (_tte2.get_active_temp_traits(conn, cid, now_min) or [])}
        if total >= drunk_at:
            if "Tipsy" in showing:
                _tte2.remove_temp_trait(conn, cid, "Tipsy")
            _tte2.add_temp_trait(conn, cid, "Drunk",
                                 duration_minutes=DRINK_TRAIT_MIN,
                                 now_min=now_min, source=source)
            minted = "Drunk"
        elif total >= tipsy_at and "Drunk" not in showing:
            _tte2.add_temp_trait(conn, cid, "Tipsy",
                                 duration_minutes=DRINK_TRAIT_MIN,
                                 now_min=now_min, source=source)
            minted = "Tipsy"
    except Exception as e:
        print(f"[needs] drink card skipped: {e}")
    print(f"[needs] {cups} cup(s): {total} in the window"
          + (f" -> {minted}" if minted else ""))
    return {"cups": total, "trait": minted}


def _vampire_cids(conn, cids):
    ids = sorted({c for c in (cids or ()) if c})
    if not ids or conn is None:
        return set()
    out = set()
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND 'Vampire' IN coalesce(c.hidden_traits, []) RETURN c.id",
            {"ids": ids})
        while res.has_next():
            out.add(res.get_next()[0])
    except Exception:
        pass
    return out


def eat(conn, cid, now_min, hunger=EAT_HUNGER):
    """A meal or bite: Calm-Tide meal comfort + small energy lift + meal stamp.
    Awakened vampires are exempt from mortal food."""
    now_min = int(now_min)
    if cid in _vampire_cids(conn, [cid]):
        return read(conn, cid, now_min)
    _comfort(conn, cid, "meal", now_min)
    levels = _safe_fill(conn, cid, now_min, why="a bite taken", energy=EAT_ENERGY)
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = $t",
                     {"id": cid, "t": now_min})
    except Exception as e:
        print(f"[needs] meal stamp skipped: {e}")
    return levels


# Forced collapse/faint retired (kept constants + no-op shim for compat).
BODY_REARM = 20
COLLAPSE_SLEEP_HOURS = 6
COLLAPSE_MINUTES = COLLAPSE_SLEEP_HOURS * 60
FAINT_REST_MINUTES = 60
FAINT_HEALTH_COST = 5


def player_body_check(conn, cid, now_min):
    """Retired: no forced collapse or faint popups."""
    return [], None


# ---------------------------------------------------------------------------
# Prompt words & derived condition cards
# ---------------------------------------------------------------------------
def bands(levels, sheet=None):
    """Active energy / vampire-thirst prompt lines only (silent when fine)."""
    out = []
    if not levels:
        return out
    elvl = levels.get("energy")
    if elvl is not None and elvl < BANDS["energy"][0][1]:
        w = BAND_WORDS["energy"].get(band_of("energy", elvl), "")
        if w:
            out.append(w)
    tlvl = levels.get("thirst")
    if tlvl is not None:
        tw = thirst_words(tlvl)
        if tw:
            out.append(tw)
    return out


def bands_all(levels, sheet=None):
    """Same compact active-only energy / thirst lines (no 6-line Sims wall)."""
    return bands(levels, sheet=sheet)


def lustful_frustrated(traits, age, last_intimacy_min, now_min, *, anchor_min=0):
    """True ONLY for adult Lustful souls >= 7 days since last intimacy.

    When last_intimacy_min is 0 (unset), uses anchor_min (stamped in legacy
    need_love_at on first activation). If neither is set yet, returns False so
    a fresh save (e.g. Oct 1066) never fires Frustrated on Day 0.
    """
    tset = set(traits or ())
    if "Lustful" not in tset:
        return False
    if _is_child({"age": age}):
        return False
    now_i = int(now_min or 0)
    if now_i <= 0:
        return False
    last_i = int(last_intimacy_min or 0)
    if last_i > 0:
        return (now_i - last_i) >= FRUSTRATED_MIN
    ref = int(anchor_min or 0)
    if ref <= 0:
        return False
    return (now_i - ref) >= FRUSTRATED_MIN


def derived_traits(levels, prior=(), *, sheet=None, last_intimacy_min=0,
                   now_min=0, anchor_min=0):
    """Derived condition cards: Exhausted (low energy) and Lustful 7-day Frustrated."""
    prior = set(prior or ())
    out = []
    elvl = (levels or {}).get("energy")
    if elvl is not None:
        name, thresh = NEED_TRAITS["energy"]
        limit = thresh + TRAIT_HYSTERESIS if name in prior else thresh
        if elvl < limit:
            out.append({"trait": name, "until_min": None, "source": "needs",
                        "severity": 1.0, "detail": ""})
    if sheet and now_min and lustful_frustrated(
            sheet.get("traits"), sheet.get("age"), last_intimacy_min, now_min,
            anchor_min=anchor_min):
        out.append({"trait": "Frustrated", "until_min": None, "source": "needs",
                    "severity": 1.0, "detail": ""})
    return out


# ---------------------------------------------------------------------------
# Schedule, town & daily passes
# ---------------------------------------------------------------------------
def _activity_of(member, hour, day_key):
    try:
        from db.schedule_model import castle_activity, family_hour
        if member.get("role_key"):
            _room, act = castle_activity(member["role_key"], member["cid"],
                                         day_key, hour)
        else:
            _room, act = family_hour(hour, day_key)
        return act or ""
    except Exception:
        return ""


def _live_map(conn, cids):
    out = {}
    if not cids:
        return out
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids AND "
            "coalesce(c.needs_live, false) = true "
            "RETURN c.id, coalesce(c.last_meal_min, 0)",
            {"ids": list(cids)})
        while res.has_next():
            cid, last_meal = res.get_next()
            out[cid] = int(last_meal or 0)
    except Exception as e:
        print(f"[needs] roster read skipped: {e}")
    return out


def _banked_map(conn, cids):
    out = {}
    if not cids:
        return out
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids AND "
            "coalesce(c.needs_live, false) = false AND "
            "coalesce(c.need_energy_at, 0) > 0 "
            "RETURN c.id, coalesce(c.last_meal_min, 0)",
            {"ids": list(cids)})
        while res.has_next():
            cid, last_meal = res.get_next()
            out[cid] = int(last_meal or 0)
    except Exception as e:
        print(f"[needs] banked read skipped: {e}")
    return out


def credit_banked(conn, cid, at_min, *, hunger=None, **deltas):
    """Compat shim for banked souls (energy update + comfort routing)."""
    at_i = int(at_min)
    if (deltas.get("social") or 0) > 0:
        _comfort(conn, cid, "company", at_i)
    if (deltas.get("ease") or 0) > 0:
        _comfort(conn, cid, "pastime", at_i)
    ed = deltas.get("energy")
    if not ed:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN " + _cols(), {"id": cid})
    if not row:
        return False
    old = 70 if row[0] is None else row[0]
    return _write(conn, cid, {"energy": int(_clamp(round(float(old) + float(ed))))}, at_i)


def credit_kin_meals(*args, **kwargs):
    """Compat no-op alias (outings owns half-day kin meal credits)."""
    return 0


def _place_food_state(conn, place_id, day_ord=None) -> str:
    """Live food tier for a fort/settlement: 'full' | 'short' | 'starving'."""
    if conn is None or not place_id: return "full"
    try:
        from db import conditions as _c
        siege = _c.besieged_at_safe(conn, place_id, day_ord)
        if siege:
            if siege.get("larder_empty") or int(siege.get("days_left") or 0) <= 0: return "starving"
            tier = str(siege.get("ration_tier") or "full")
            return "starving" if tier == "scraping" else ("short" if tier == "half" else "full")
    except Exception: pass
    try:
        from db import econ as _econ, econ_catalog as _ec, finance_engine as _fe, war_engine as _we
        has_shortfall = int(((_fe._load_state(conn) or {}).get("barn_shortfall") or {}).get(place_id) or 0) > 0
        cty = _we._county_of(conn, place_id)
        econ_st = _econ.load(conn) if (has_shortfall or cty) else {}
        if has_shortfall and _econ.barn_food_pd(econ_st, place_id) > 0:
            has_shortfall = False
        band = _econ.band_of(econ_st, cty) if cty else _ec.BAND_ENOUGH
        if band == _ec.BAND_FAMINE and (has_shortfall or _econ.barn_food_pd(econ_st, place_id) <= 0): return "starving"
        if has_shortfall: return "short"
    except Exception: pass
    return "full"


def schedule_pass(conn, fort_id, roster, time_min, minutes):
    """Castle tick pass: food-gated meal comforts + dawn sleep energy credit."""
    time_min = int(time_min)
    minutes = int(minutes or 0)
    roster = list(roster or [])
    if not roster:
        return
    roster_cids = [m.get("cid") for m in roster if m.get("cid")]
    live = _live_map(conn, roster_cids)
    vamps = _vampire_cids(conn, roster_cids)
    hour = (time_min // 60) % 24
    hour_start = (time_min // 60) * 60
    day_key = _day_key(time_min)
    dawn = minutes > 0 and _dawn_in_gap(time_min - minutes, time_min)
    try:
        from db import outings as _outings_n
        _away = (_outings_n.away_cids(conn, fort_id, _dt.date.fromordinal(time_min // 1440),
                                      time_min % 1440) if time_min >= 1440 else set())
    except Exception:
        _away = set()

    food_state = _place_food_state(conn, fort_id, (time_min // 1440) if time_min >= 1440 else None)
    night_key = _day_key((int(time_min) // 1440) * 1440 - 60) if dawn else None
    slept = 0
    for member in roster:
        cid = member.get("cid")
        if not cid:
            continue
        is_vamp = cid in vamps
        act = _activity_of(member, hour, day_key)
        at_board = bool(act and _MEAL_RE.search(act))
        eating_now = (at_board or (cid in live and hour in MEAL_HOURS and act != "Asleep")) \
            and cid not in _away and not is_vamp
        if food_state == "full":
            if at_board and cid not in _away and not is_vamp:
                _comfort(conn, cid, "meal", time_min)
            if cid in live and eating_now and live[cid] < hour_start:
                _safe_fill(conn, cid, time_min, why="a meal at the board", energy=EAT_ENERGY)
                _stamp_meal(conn, cid, time_min)
        elif food_state == "short" and eating_now:
            rkey = (cid, hour_start)
            if rkey not in _RATION_STRESSED and (cid not in live or live[cid] < hour_start):
                if len(_RATION_STRESSED) > 4096:
                    _RATION_STRESSED.clear()
                _RATION_STRESSED.add(rkey)
                if not SPAN_SUSPEND:
                    try:
                        from db import affect as _aff_r
                        _aff_r.feel(conn, cid, stress=2, now_min=time_min,
                                    tag="ration", why="short rations")
                    except Exception as e:
                        print(f"[needs] short-ration stress skipped: {e}")
            if cid in live and live[cid] < hour_start:
                _safe_fill(conn, cid, time_min, why="short rations", energy=2)
                _stamp_meal(conn, cid, time_min)
        if dawn and _activity_of(member, 23, night_key) == "Asleep":
            _comfort(conn, cid, "night", time_min)
            if cid in live:
                fill(conn, cid, time_min, why="a night's sleep",
                     energy=_SLEEP_PER_HOUR * _FULL_NIGHT_HOURS)
                slept += 1
    if slept:
        print(f"[needs] {fort_id or 'fort'}: {slept} slept the night")


_NIGHT_DONE = {}
_MEAL_REFUSED = set()
_NO_HOUSE = {}
_RATION_STRESSED = set()


def reset_memo():
    global _PASS_ORD
    _NIGHT_DONE.clear()
    _MEAL_REFUSED.clear()
    _NO_HOUSE.clear()
    _RATION_STRESSED.clear()
    _PASS_ORD = None


def _dawn_day(from_min, to_min):
    if to_min <= from_min:
        return None
    got = None
    for day in range(int(from_min) // 1440, int(to_min) // 1440 + 1):
        if from_min < _rising_tick(day) <= to_min:
            got = day
    return got


def next_town_meal(now_min):
    now_min = int(now_min)
    base_hour = now_min // 60
    today = now_min // 1440
    for k in range(0, 25):
        absm = (base_hour + k) * 60
        h = (absm % 1440) // 60
        if h in TOWN_MEAL_HOURS:
            return {"name": None, "meal": "dinner" if h < 14 else "supper",
                    "hour": h, "room_name": None,
                    "minutes_away": max(0, absm - now_min),
                    "tomorrow": (absm // 1440) != today, "now": k == 0}
    return None


def _date_of(abs_min):
    from db import drama_engine as de
    return de.date_of_abs(int(abs_min))


def _player_cid(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def live_ids(conn):
    out = []
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.needs_live, false) = true "
            "RETURN c.id, c.roles ORDER BY c.id")
        while res.has_next():
            cid, roles = res.get_next()
            if "Player" not in (roles or []):
                out.append(cid)
    except Exception as e:
        print(f"[needs] live roster read skipped: {e}")
    return out


def _in_place(conn, sid, cid, locations, memo):
    from db.schedule_model import _outdoor_root
    loc = (locations or {}).get(cid)
    if not loc:
        row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"id": cid})
        loc = row[0] if row else None
        if loc:
            try:
                from db.schedule_model import _journey_of
                if _journey_of(conn, cid) is not None:
                    return False
            except Exception:
                pass
    if not loc:
        return False
    return _outdoor_root(conn, loc, memo) == sid


def _live_here(conn, sid, locations=None):
    out = {}
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.needs_live, false) = true "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, coalesce(c.last_meal_min, 0), c.roles "
            "ORDER BY c.id")
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as e:
        print(f"[needs] town roster read skipped: {e}")
        return out
    memo = {}
    for cid, name, last_meal, roles in rows:
        if "Player" in (roles or []):
            continue
        if _in_place(conn, sid, cid, locations, memo):
            out[cid] = (name or cid[:8], int(last_meal or 0))
    return out


def trip_company(conn, sid):
    try:
        from db.journey_runtime import last_trip_company, company_at_liberty
        from db.schedule_model import _outdoor_root
        to, cids = last_trip_company(conn)
        if not to or not cids:
            return set(), set()
        if to != sid and _outdoor_root(conn, to) != sid:
            return set(), set()
        return set(cids), set(company_at_liberty(conn, sorted(cids)))
    except Exception as e:
        print(f"[needs] town company unread: {e}")
        return set(), set()


def _stamp_meal(conn, cid, t):
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = $t",
                     {"id": cid, "t": int(t)})
    except Exception as e:
        print(f"[needs] meal stamp skipped: {e}")


def town_pass(conn, settlement_id, time_min, minutes, *, lord_cid=None,
              locations=None):
    """Town tick pass: dawn sleep energy & comfort (no hourly hunger churn)."""
    time_min = int(time_min)
    minutes = int(minutes or 0)
    dawn_day = _dawn_day(time_min - minutes, time_min) if minutes > 0 else None
    if dawn_day is None:
        return
    live = _live_here(conn, settlement_id, locations)
    if not live:
        return
    slept, hard = town_night_pass(
        conn, settlement_id, sorted(live), dawn_day * 1440 - 30,
        time_min, locations=locations)
    if slept or hard:
        print(f"[needs] {settlement_id}: {slept} slept, {hard} hard night")


def town_night_pass(conn, settlement_id, cids, bed_check_min, credit_at_min, *,
                    locations=None, sleep_start_min=None):
    """Credit one night's energy & comfort in a town, once per date per soul."""
    from db import lodging
    from db import schedule_model as _sm
    from db.schedule_model import _outdoor_root
    credit_at_min = int(credit_at_min)
    done = _NIGHT_DONE.setdefault((settlement_id, credit_at_min // 1440), set())
    if len(_NIGHT_DONE) > 64:
        for k in sorted(_NIGHT_DONE)[:-16]:
            _NIGHT_DONE.pop(k, None)
    todo = [c for c in dict.fromkeys(cids or ()) if c and c not in done]
    if not todo:
        return 0, 0
    mine, free = trip_company(conn, settlement_id)
    memo = {}
    evening = (credit_at_min // 1440) * 1440 - 30
    full_credit = _SLEEP_PER_HOUR * _FULL_NIGHT_HOURS
    slept = hard = 0
    for cid in todo:
        if cid in mine:
            booked = None
            try:
                bk = lodging.booked_room_of(conn, cid, int(bed_check_min))
                if bk and _outdoor_root(conn, bk[0], memo) == settlement_id:
                    booked = bk
            except Exception as e:
                print(f"[needs] booking unread for {cid[:8]}: {e}")
            own_bed = False
            if not booked:
                row = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                                 "(b:LocationNode) RETURN b.id ORDER BY b.id "
                                 "LIMIT 1", {"id": cid})
                own_bed = bool(row and _outdoor_root(conn, row[0], memo)
                               == settlement_id)
            full = (booked is not None or own_bed) and cid in free
        else:
            try:
                with _sm.clock_at(_date_of(evening), evening % 1440):
                    act = (_sm.resolve_schedule(conn, cid) or {}).get(
                        "activity") or ""
            except Exception as e:
                print(f"[needs] {cid[:8]}'s evening unread: {e}")
                act = ""
            if act != "Asleep":
                continue
            full = True
        energy = full_credit if full else int(round(full_credit * HARD_NIGHT_ENERGY_SHARE))
        why = "a night's sleep" if full else "a hard night on a bench"
        _comfort(conn, cid, "night" if full else "rest", credit_at_min)
        done.add(cid)
        if sleep_start_min is not None:
            before = read(conn, cid, int(sleep_start_min))
            if before is None:
                continue
            set_level(conn, cid, credit_at_min,
                      energy=_clamp(before["energy"] + energy))
        else:
            if _safe_fill(conn, cid, credit_at_min, why=why, energy=energy) is None:
                continue
        if full:
            slept += 1
        else:
            hard += 1
    return slept, hard


def _health_drop(conn, cid, amount, *, now_min=None, fatal_cause=None):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "coalesce(c.health, 60), coalesce(c.is_dead, false)",
               {"id": cid})
    if not row or row[1]:
        return
    new_h = max(0, int(row[0]) - int(amount))
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.health = $h",
                     {"id": cid, "h": new_h})
    except Exception as e:
        print(f"[needs] health drop skipped: {e}")
        return
    if new_h <= 0 and fatal_cause:
        try:
            from db import death_engine as _de_hd
            _de_hd.kill(conn, cid, fatal_cause,
                        at_minute=int(now_min) if now_min is not None else None)
        except Exception as e:
            print(f"[needs] fatal health kill skipped for {cid}: {e}")


_PASS_ORD = None
# Process-local flag set/cleared ONLY by span_engine around Span steps.
# Imported by 13 engines across backend/db/.
SPAN_SUSPEND = False


def _stored_pass_day(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.needs_pass_day")
        if res.has_next():
            return int(res.get_next()[0] or 0)
    except Exception:
        pass
    return None


def daily_pass(conn, day_ord, events=None):
    """Midnight pass (once per calendar day via GameState.needs_pass_day):
    severe sleeplessness adds stress, and empty vampire blood thirst drains health.
    No hourly hunger health drop (real starvation uses conditions.apply_deprivation_toll).
    """
    global _PASS_ORD
    if day_ord is not None:
        if _PASS_ORD == day_ord:
            return
        _PASS_ORD = day_ord
        stored = _stored_pass_day(conn)
        if stored is not None:
            if stored >= day_ord:
                return
            try:
                conn.execute("MATCH (g:GameState) SET g.needs_pass_day = $d",
                             {"d": int(day_ord)})
            except Exception as e:
                print(f"[needs] daily pass cursor not saved: {e}")
            if stored == 0:
                return

    if SPAN_SUSPEND:
        return

    try:
        from db import drama_engine as de
        from db import affect
        now_min = de.now_abs(conn)
    except Exception as e:
        print(f"[needs] daily pass skipped: {e}")
        return

    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.needs_live, false) = true "
            "AND coalesce(c.is_dead, false) = false RETURN c.id")
        cids = []
        while res.has_next():
            cids.append(res.get_next()[0])
    except Exception as e:
        print(f"[needs] daily pass skipped: {e}")
        return

    worn = 0
    for cid in cids:
        try:
            levels = read(conn, cid, now_min)
            if not levels:
                continue
            energy = levels.get("energy")
            if energy == 0:
                affect.feel(conn, cid, stress=6, now_min=now_min,
                            why="spent for want of sleep", tag="needs")
                worn += 1
            elif energy is not None and energy < 25:
                affect.feel(conn, cid, stress=3, now_min=now_min,
                            why="worn thin for want of sleep", tag="needs")
                worn += 1
        except Exception as e:
            print(f"[needs] daily pass skipped for {cid[:8]}: {e}")

    if worn:
        print(f"[needs] day {day_ord}: {worn} worn thin for want of sleep")

    parched = _thirst_daily(conn, now_min)
    if parched:
        print(f"[needs] day {day_ord}: {parched} vampire(s) went without blood")


def deal_bars(conn, cids, landing_min, seed):
    """At the end of a Span day/wake, set energy cleanly for the landing hour.
    NEVER resets vampire blood thirst (vampires must hunt in live play)."""
    if not cids:
        return 0
    from db import drama_engine as de
    landing_min = int(landing_min)
    hour = (landing_min // 60) % 24
    if 6 <= hour <= 10:
        e_lo, e_hi = 85, 96
    elif 11 <= hour <= 17:
        e_lo, e_hi = 72, 86
    elif 18 <= hour <= 20:
        e_lo, e_hi = 62, 76
    else:
        e_lo, e_hi = 50, 64

    live = _live_map(conn, list(dict.fromkeys(cids)))
    dealt = 0
    for cid in sorted(live):
        r = de.h01(f"deal_bars|{seed}|{cid}|energy|{landing_min}")
        energy = int(_clamp(round(e_lo + r * (e_hi - e_lo))))
        if _write(conn, cid, {"energy": energy}, landing_min):
            dealt += 1
    return dealt
