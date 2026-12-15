"""THE single door to game time.

The world clock advances ONLY when the player moves, speaks, or deliberately
buys time (Wait, sleep, a scripted skip). Nothing in the background may ever
move the game clock. The background world keeps moving instead on the
idle_engine._pulse_tick metronome.

And every minute it costs fires a DISCRETE tick: one clock write of exactly
one minute, one schedule pass over that minute.

Why discrete matters — the bug this module exists to kill:
`tick_engine._schedule_pass(minutes, ...)` takes a minutes argument but runs
ONE pass regardless. It reads the clock once, computes `hour` once, does a
single `_castle_pass`. Meanwhile every NPC movement lane gates on
`if now_min <= last_step_min: continue` (idle_engine `_advance_searches`,
`_advance_follows`, `_advance_leads`) — at most one room-step per game
minute, by design. Batch six minutes into one pass and a searcher takes ONE
step while the lord walks half the keep. Loop instead of batching, and the
world keeps pace with the feet that paid for it.

Two clocks, never mixed. Real seconds belong to presentation — shader time,
camera easing, the reading beat on a speech bubble. Game minutes are integers
and belong to everything else. No gameplay system reads a frame delta; it
subscribes to a tick by being called from a pass.

House rules honoured here:
  * Never `import main` at module scope — `mainref.live_main()` (see
    mainref.py; a bare import under `python main.py` re-executes the module
    and dies on Kuzu's single-writer lock).
  * Stateless: every function takes `conn`. Nothing to reconfigure when the
    player switches worlds.
  * crc32, never hash() — PYTHONHASHSEED randomises str hashing, so hash()
    would make "the same tick index produces the same world" false across
    processes. Same discipline as drama_engine.h01.
"""
import datetime
import functools
import math
import random
import time
import zlib

import mainref
import perf_stats
from db import when as _when

# ---------------------------------------------------------------------------
# Tunables. Drive the feel from here, not from constants buried in callers.
# ---------------------------------------------------------------------------

# Walking. 5 m/min indoors is roughly a tenth of real walking pace: crossing a
# great hall costs several minutes of world time. Outdoors (streets, grounds,
# estates) runs at 40 m/min so crossing a town costs minutes rather than hours.
METRES_PER_MINUTE = 5.0
OUTDOOR_METRES_PER_MINUTE = 40.0
WALK_MINUTES_CAP = 60          # per /api/pose call (preserves today's min(60,...))

# A stair leg is never animated (the far floor is hidden, so the client cuts
# at the stairwell door) and therefore never billed by distance. Charge it.
MINUTES_PER_STAIR_LEG = 1

# A threshold you had to OPEN, unbar or knock at is a real beat: opening,
# passing, drawing it to. An open doorway costs only the metres you walked
# through it — the walk meter already billed those.
MINUTES_PER_WORKED_DOOR = 1

# A crossing consumes the metres you carried up to it, but only ever a little
# of them: a threshold is a beat, not a journey. Without this ceiling a walk
# that had banked a large surplus (minutes_for_distance caps ONE report and
# keeps the rest) settled its whole backlog at the next doorway — measured at
# 870 minutes for a 43-metre stroll.
MINUTES_PER_CROSSING_CAP = 2

# Dialogue. Mirrors main.dialogue_time_cost, which stays as the public name
# (parley_turn.py calls it as m.dialogue_time_cost).
DIALOGUE_WORDS_PER_MINUTE = 60
DIALOGUE_MIN_MINUTES = 1
DIALOGUE_MAX_MINUTES = 4

# Standing and hearing out someone else's conversation. Same rate as your own
# talk: a line costs a minute, which is what makes listening a real choice.
MINUTES_PER_LISTEN = 1

# The stride policy. Player-scale advances fire a real tick per minute.
# Long ones stride, because a fort-bubble pass is roughly 20-90 ms (measured:
# /api/room is 623 ms for 1002 Kuzu queries, ~0.6 ms/query; a pass issues
# 30-150) and 480 discrete ticks would be 10-45 seconds of hitch.
DISCRETE_MAX_MIN = 12          # <= this: one tick per minute
RAPID_MAX_MIN = 180            # <= this: "rapid ticks" for long waits
RAPID_STRIDE_MIN = 5
SLEEP_STRIDE_MIN = 60          # beyond: one pass per game hour (sleep)
MAX_PASSES_PER_CALL = 40       # hard ceiling; the stride widens to respect it

EVENTS_CAP = 12                # events carried out of one advance()

# How long a caller will wait for idle_engine's pump lock before giving up on
# the feet lanes for this tick. None = block (only the deliberate /api/tick).
# A walk must NEVER wait behind a pulse mid-LLM-turn: that is the documented
# multi-minute /api/room freeze (slow_watchdog.py).
PUMP_WAIT = {
    "move": 0.25,
    "walk": 0.25,
    "talk": 1.0,
    "knock": 0.25,
    "act": 0.5,
    "listen": 0.5,
    "travel_short": 0.5,
    "tick": None,
}


# ---------------------------------------------------------------------------
# Reading the clock
# ---------------------------------------------------------------------------

def read_clock(conn):
    """(date, minute-of-day). Defaults to 08:00 on a world that has none."""
    res = conn.execute(
        "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not res.has_next():
        return None, 0
    row = res.get_next()
    g_date, g_time = row[0], row[1]
    g_time = 480 if g_time is None else g_time
    # The transcripts' clock (db/when.py): a line appended after this read is
    # stamped with this minute.
    _when.note_clock(g_date, g_time)
    return g_date, g_time


_MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def format_clock(g_date, g_time):
    """The (date_s, time_s) pair every endpoint hands the client — AS DISPLAYED.

    "2 Jan, 1066" and "03:10 PM", matching what /api/room has always sent. The
    client treats both as opaque text (setClock writes them to the HUD; only
    the TIME is ever parsed, by timeBus.noteClock, which reads 12- and 24-hour
    alike), so the one thing that matters is that every path agrees. It did not:
    a raw `str(date)` here put "1066-01-02" in the HUD for a beat after any turn
    that came through this module.
    """
    g_time = 480 if g_time is None else int(g_time)
    hour, minute = g_time // 60, g_time % 60
    ampm = "AM" if hour < 12 else "PM"
    display_hour = hour % 12 or 12
    date_s = (f"{g_date.day} {_MONTHS[g_date.month]}, {g_date.year}"
              if g_date else "1 Jan, 1066")
    return date_s, f"{display_hour:02d}:{minute:02d} {ampm}"


def tick_index(conn):
    """The monotonic game-minute counter: ordinal*1440 + minute-of-day.

    This IS the clock, so it is persisted, monotonic and campaign-unique for
    free — no new column, no separate counter to drift out of step. It is the
    same number as drama_engine.now_abs; this is the name the clock owns.
    """
    g_date, g_time = read_clock(conn)
    if not g_date:
        return 0
    return g_date.toordinal() * 1440 + g_time


def calendar(conn):
    """(day, hourOfDay, minuteOfHour) — derived on read, never stored."""
    g_date, g_time = read_clock(conn)
    day = g_date.toordinal() if g_date else 0
    return day, (g_time // 60) % 24, g_time % 60


# The OLD fixed night: dark fell at nine and lifted at six. Kept, and still
# the answer for a caller that has no DATE (a bare minute of the day) — so an
# unconverted caller behaves exactly as it always did. Every site that knows
# the date asks the season instead (below).
NIGHT_FROM_HOUR = 21
NIGHT_UNTIL_HOUR = 6

# The old THIEF'S hour: the sneak and deed sites counted night from ten, not
# nine. The dateless fallback of `is_dark_at` — nothing else reads it.
_DARK_FROM_HOUR_FIXED = 22


def is_night(minute_of_day, date=None):
    """Is the household abed, at this minute of the day?

    THERE WAS NO SUCH PREDICATE. The rule was copy-pasted FIFTEEN TIMES at
    TWO DIFFERENT THRESHOLDS — `hour >= 21 or hour < 6` in door_locks,
    tick_engine, schedule_model, presence_seed and post_engine, and
    `hour >= 22 or hour < 6` in sneak_state, deed_engine, crime_actions and
    drama_engine — so a page locking up at nine was working an hour before a
    thief thought the same night had started.

    WHAT THE ROOM-LIGHTING EPIC DECIDED (2026-09-25), which retires the old
    TODO(is-night): the two thresholds were two different questions all
    along, and the season answers both.
      * HOUSEHOLD NIGHT (`household_night`) — the house is abed: from bedtime
        to rising, both following the sun (abed ~20:05 and up at 07:00 at
        midwinter; abed 22:00 and up at 05:00 at midsummer). Sleep, beds,
        doors barred, the valet's hours, the courier's round, the council's
        curfew and the lover-abed check ask this.
      * DARKNESS (`is_dark`) — no daylight: civil dusk to civil dawn. The
        thief's hour, the "at night" juiciness and the light model ask this.
      * Guard WATCH shifts (schedule_model._on_watch, 6-14/14-22/22-6) are
        neither: a shift is a rota, not the dark. Left on the clock face.
    With a date this IS `household_night`. Without one it keeps the old fixed
    21:00-06:00 rule, so a caller that was never converted is unchanged.
    """
    d = _as_date(date)
    if d is not None:
        return household_night(d, minute_of_day)
    h = (int(minute_of_day) // 60) % 24
    return h >= NIGHT_FROM_HOUR or h < NIGHT_UNTIL_HOUR


def is_night_now(conn):
    """Household night on the live clock (the fixed rule on a dateless
    world)."""
    d, m = now(conn)
    return is_night(m, d)


# ---------------------------------------------------------------------------
# The sun and the household clock (room-lighting epic, 2026-09-25)
#
# MIRROR: game/src/core/sun.ts computes the same numbers — change both or
# neither. All times are LOCAL SOLAR minutes of the day (solar noon is 720
# exactly; no equation of time, no time zones). Pure and cheap: every answer
# derives from the date and is cached per date, nothing is stored, nothing
# ticks — which is why no engine on /api/tick needs a cursor for any of it.
# ---------------------------------------------------------------------------

LATITUDE_DEG = 51.5

# The household's day, clamped to the hours a working house could keep.
RISING_MIN, RISING_MAX = 300, 420        # up between 05:00 and 07:00
BEDTIME_MIN, BEDTIME_MAX = 1200, 1320    # abed between 20:00 and 22:00
BEDTIME_AFTER_DUSK = 210                 # three and a half hours of candle

# The new-moon anchor (2000-01-06) and the synodic month.
_NEW_MOON_ORD = datetime.date(2000, 1, 6).toordinal()
_SYNODIC = 29.530588

# A missing or unreadable date reads as 1 March — an equinox-ish day, the same
# fallback the client mirror uses. Never throws.
_FALLBACK_DATE = datetime.date(1066, 3, 1)


def _as_date(d):
    """A datetime.date from a date, a datetime, or an ISO 'YYYY-MM-DD' key.
    None for anything else (None, '', 'day', garbage)."""
    if d is None:
        return None
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    if isinstance(d, str):
        return _date_from_key(d)
    return None


@functools.lru_cache(maxsize=4096)
def _date_from_key(key):
    try:
        return datetime.date.fromisoformat(key[:10])
    except (TypeError, ValueError):
        return None


@functools.lru_cache(maxsize=4096)
def _sun_times_ord(ordinal):
    d = datetime.date.fromordinal(ordinal)
    n = d.timetuple().tm_yday
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + n) / 365.0))
    lat = math.radians(LATITUDE_DEG)

    def half(alt_deg):
        num = math.sin(math.radians(alt_deg)) - math.sin(lat) * math.sin(decl)
        den = math.cos(lat) * math.cos(decl)
        x = max(-1.0, min(1.0, num / den))
        return math.degrees(math.acos(x)) * 4.0     # 15 degrees per hour

    h_sun, h_civ, h_naut = half(-0.833), half(-6.0), half(-12.0)
    # Python's round(): HALF TO EVEN. core/sun.ts rounds the same way, so the
    # two sides agree to the minute (season_probe S1d pins the table).
    return {"sunrise": round(720 - h_sun),
            "sunset": round(720 + h_sun),
            "civil_dawn": round(720 - h_civ),
            "civil_dusk": round(720 + h_civ),
            "naut_dawn": round(720 - h_naut),
            "naut_dusk": round(720 + h_naut)}


def sun_times(date):
    """{sunrise, sunset, civil_dawn, civil_dusk, naut_dawn, naut_dusk} in
    minutes of the day. At 51.5N: midwinter 08:05 / 15:55, civil dusk 16:35;
    midsummer 03:45 / 20:15, civil dusk 21:05; equinox 06:00 / 18:00."""
    d = _as_date(date) or _FALLBACK_DATE
    return dict(_sun_times_ord(d.toordinal()))


def _st(date):
    d = _as_date(date) or _FALLBACK_DATE
    return _sun_times_ord(d.toordinal())


def is_dark(date, minute):
    """No daylight at all: from civil dusk to civil dawn."""
    st = _st(date)
    m = int(minute) % 1440
    return m >= st["civil_dusk"] or m < st["civil_dawn"]


def daylight(date, minute):
    """0..1. Full from sunrise to sunset, a linear ramp through each civil
    twilight, nothing in the dark."""
    st = _st(date)
    m = int(minute) % 1440
    if st["sunrise"] <= m <= st["sunset"]:
        return 1.0
    if st["civil_dawn"] <= m < st["sunrise"]:
        span = max(1, st["sunrise"] - st["civil_dawn"])
        return (m - st["civil_dawn"]) / span
    if st["sunset"] < m < st["civil_dusk"]:
        span = max(1, st["civil_dusk"] - st["sunset"])
        return (st["civil_dusk"] - m) / span
    return 0.0


def rising(date):
    """The minute the household rises: civil dawn, clamped to 05:00-07:00."""
    return max(RISING_MIN, min(RISING_MAX, round(_st(date)["civil_dawn"])))


def bedtime(date):
    """The minute the household goes abed: civil dusk + 3.5 h, clamped to
    20:00-22:00."""
    return max(BEDTIME_MIN, min(BEDTIME_MAX,
                                round(_st(date)["civil_dusk"]
                                      + BEDTIME_AFTER_DUSK)))


def household_night(date, minute):
    """The house is abed: from bedtime to rising."""
    m = int(minute) % 1440
    return m >= bedtime(date) or m < rising(date)


def moon_illum(date):
    """0..1, the lit fraction of the moon (0 new, 1 full)."""
    d = _as_date(date) or _FALLBACK_DATE
    age = (d.toordinal() - _NEW_MOON_ORD) % _SYNODIC
    return (1.0 - math.cos(2.0 * math.pi * age / _SYNODIC)) / 2.0


def now(conn):
    """(date, minute of day) on the live clock. The date is None on a world
    that has no clock."""
    return read_clock(conn)


def is_dark_now(conn):
    d, m = now(conn)
    if d is None:
        return _fixed_dark_hour((int(m) // 60) % 24)
    return is_dark(d, m)


def household_night_now(conn):
    d, m = now(conn)
    return is_night(m, d)


# --- helpers for the converted night sites ----------------------------------
# Most sites hold an ABSOLUTE game minute (tick_index / drama_engine.now_abs)
# or a (day_key, hour) pair; these take exactly that, so no site re-reads the
# clock to learn a date it already has. A value below one whole day is a bare
# minute-of-day (probes pass those) and has no date: the old fixed rules
# answer for it, unchanged.

def _fixed_dark_hour(hour):
    return hour >= _DARK_FROM_HOUR_FIXED or hour < NIGHT_UNTIL_HOUR


def split_tick(tick):
    """(date or None, minute of day) for an absolute game minute."""
    t = int(tick)
    if t < 1440:
        return None, t % 1440
    return datetime.date.fromordinal(t // 1440), t % 1440


def household_night_at(tick):
    """`household_night` for an absolute game minute."""
    d, m = split_tick(tick)
    return is_night(m, d)


def is_dark_at(tick):
    """`is_dark` for an absolute game minute (dateless: the old 22-06)."""
    d, m = split_tick(tick)
    if d is None:
        return _fixed_dark_hour(m // 60)
    return is_dark(d, m)


def format_hm(minute):
    """24-hour 'HH:MM' label for a minute of the day (0..1439)."""
    m = int(minute or 0) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def market_hours(g_date, is_fair=False):
    """Authoritative seasonal daylight market hours (open_min, close_min).

    Opens ~30 min after civil dawn (clamped 07:00..08:30); closes at civil
    dusk capped at 17:30 (or dusk + 15 min capped at 18:00 during a fair) so
    winter squares close with the light rather than holding crowds in the dark.
    """
    st = _st(g_date)
    open_min = min(8 * 60 + 30, max(7 * 60, int(st["civil_dawn"]) + 30))
    if is_fair:
        close_min = min(18 * 60, int(st["civil_dusk"]) + 15)
    else:
        close_min = min(17 * 60 + 30, int(st["civil_dusk"]))
    return open_min, max(open_min + 60, close_min)


def phase_jitter(cid, day_key, tag, lo, hi):
    """Deterministic per-(soul, day, tag) minute jitter in [lo, hi] inclusive.

    ONE shared stagger primitive across town and castle schedules so crowds
    filter in and out smoothly instead of switching in lockstep at :00.
    """
    lo_i, hi_i = int(lo), int(hi)
    if hi_i <= lo_i:
        return lo_i
    span = hi_i - lo_i + 1
    return lo_i + (zlib.crc32(f"{cid}|{day_key}|{tag}".encode()) % span)


def phased_hour(cid, abs_minute, tag="shift", lo=1, hi=14):
    """(hour, day_key) read with a monotonic per-soul lead before each hour
    boundary so souls filter across :46..:59 and converge cleanly by :00."""
    base = int(abs_minute)
    next_h = (base // 60) + 1
    eff = base + phase_jitter(cid, str(next_h), tag, lo, hi)
    d_ord, mod = divmod(eff, 1440)
    day_key = datetime.date.fromordinal(max(1, d_ord)).isoformat()
    return mod // 60, day_key


def household_night_hour(day, hour):
    """Household night for an HOUR-keyed site (the schedule tables): the
    hour counts as night if its half-past is — so a bedtime at 20:05 puts
    the whole of hour 20 abed, and a rising at 05:00 wakes hour 5.
    `day` is a date or an ISO day key; without one, the old 21-06 rule."""
    h = int(hour) % 24
    d = _as_date(day)
    if d is None:
        return h >= NIGHT_FROM_HOUR or h < NIGHT_UNTIL_HOUR
    return household_night(d, h * 60 + 30)


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

def seed_for(system_id, tick):
    """A stable seed for anything a tick handler decides randomly.

    The same tick index must produce the same world every time it runs —
    that is what makes a bug reproducible and lets a session replay from a
    save without diverging. crc32, not hash(): str hashing is salted per
    process, so hash() would silently break exactly the property we want.
    """
    return zlib.crc32(f"{system_id}|{int(tick)}".encode()) & 0x7FFFFFFF


def rng_for(system_id, tick):
    """A seeded Random for one system's decisions on one tick."""
    return random.Random(seed_for(system_id, tick))


# ---------------------------------------------------------------------------
# Costing player actions
# ---------------------------------------------------------------------------

def minutes_for_distance(carry_m, walked_m, metres_per_minute=None):
    """(minutes, new_carry). One minute per `metres_per_minute` metres walked
    (defaults to METRES_PER_MINUTE indoors; OUTDOOR_METRES_PER_MINUTE outdoors).

    CARRY THE REMAINDER — subtract, never zero. Zeroing loses the fraction on
    every hop and the clock drifts measurably over a session. The leftover
    metres ride on the player's pose (GameState.poses[pid]['walk_carry_m']),
    so they survive a save and a reload.

    The cap is a ceiling on what ONE call may charge, not a discard: surplus
    metres stay in the carry and bill on the next step.

    THE ARITHMETIC IS INTEGER MILLIMETRES, deliberately. In float, five
    hundred frames of one centimetre sum to 4.999999999999998 and the
    threshold is missed — the walk is a hair short of a minute forever, and
    the loss compounds every stride of a long session. Millimetres make the
    fine-grained path (500 x 1cm) and the coarse one (1 x 5m) land on exactly
    the same tick, which is the frame-rate independence the clock promises.
    """
    mpm = float(METRES_PER_MINUTE if metres_per_minute is None
                else metres_per_minute)
    quantum_mm = max(1, int(round(mpm * 1000)))
    try:
        carry_mm = int(round(float(carry_m or 0.0) * 1000))
    except (TypeError, ValueError):
        carry_mm = 0
    try:
        walked_mm = max(0, int(round(float(walked_m or 0.0) * 1000)))
    except (TypeError, ValueError):
        walked_mm = 0
    carry_mm = max(0, carry_mm) + walked_mm
    minutes = carry_mm // quantum_mm
    if minutes > WALK_MINUTES_CAP:
        minutes = WALK_MINUTES_CAP
    carry_mm -= minutes * quantum_mm
    return minutes, carry_mm / 1000.0


def minutes_for_distance_preview(carry_m, walked_m, metres_per_minute=None):
    """What would this walk cost? Pure — for the movement UI's cost preview.

    Accounts for the accumulator already being partly filled, which is why it
    cannot just be `walked / 5`.
    """
    return minutes_for_distance(carry_m, walked_m,
                                metres_per_minute=metres_per_minute)[0]


def metres_until_next_tick(carry_m):
    """For a HUD readout: how much further before the world moves again."""
    try:
        carry = float(carry_m or 0.0)
    except (TypeError, ValueError):
        carry = 0.0
    return max(0.0, METRES_PER_MINUTE - (carry % METRES_PER_MINUTE))


def minutes_for_dialogue(*texts):
    """Talk costs what it takes to say: one minute per ~60 words of the
    exchange (the player's line and the reply together), floor 1, cap 4.

    The reply mixes spoken words with inline *stage directions*, and described
    action reads quicker than speech is spoken — 60/min splits the difference.
    A short 'Aye.' is a minute; an oration, three or four.
    """
    words = sum(len((t or "").split()) for t in texts)
    return max(DIALOGUE_MIN_MINUTES,
               min(DIALOGUE_MAX_MINUTES,
                   (words + DIALOGUE_WORDS_PER_MINUTE - 1)
                   // DIALOGUE_WORDS_PER_MINUTE))


# ---------------------------------------------------------------------------
# The stride policy
# ---------------------------------------------------------------------------

def plan_ticks(minutes):
    """How to spend `minutes`: a list of per-pass strides summing to it.

    Contiguous, never sampled — every minute of world time is accounted for
    by exactly one pass, so detection_pass's 15-minute bucket arithmetic and
    pastime pro-rating stay exact.
    """
    m = max(1, int(minutes))
    if m <= DISCRETE_MAX_MIN:
        return [1] * m
    stride = RAPID_STRIDE_MIN if m <= RAPID_MAX_MIN else SLEEP_STRIDE_MIN
    passes = max(1, min(MAX_PASSES_PER_CALL, (m + stride - 1) // stride))
    base, rem = divmod(m, passes)
    return [base + (1 if i < rem else 0) for i in range(passes)]


# ---------------------------------------------------------------------------
# Writing the clock
# ---------------------------------------------------------------------------

def write_clock(conn, minutes):
    """THE clock mutator. Fires NO tick.

    Only these call it directly, and each says why at the call site: the war
    field and ride-and-talk (their own bubbles run their own passes), journey
    arrival (the arrival runs its own pass), and `advance` below.
    """
    minutes = int(minutes)
    g_date, g_time = read_clock(conn)
    if g_date is None:
        return None, None
    total = g_time + minutes
    new_date = g_date + datetime.timedelta(days=total // 1440)
    new_time = total % 1440
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $new_date, "
        "g.current_time = $new_time",
        {"new_date": new_date, "new_time": new_time})
    _when.note_clock(new_date, new_time)
    print(f"[STARF] Advanced time by {minutes}m. "
          f"New DateTime: {new_date} {new_time // 60:02d}:{new_time % 60:02d}")
    return new_date, new_time


def jump_to(conn, new_date, new_time, *, reason, events=None, day_passes=True):
    """A discontinuity, not an advance — sleeping through to morning.

    Nobody walked those hours, so no schedule pass is owed for them; what IS
    owed is every day boundary crossed, or the war ledger, the accounts and
    the doom book sleep through the night with the player.
    """
    events = events if events is not None else []
    t0 = tick_index(conn)
    day0 = t0 // 1440
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": new_date, "t": int(new_time)})
    _when.note_clock(new_date, int(new_time))
    if reason != "span":
        try:
            from db import world_fold as _wf
            _wf.note_sleep()    # the sleep request is the preferred fold moment
        except Exception:
            pass
    print(f"[STARF] Clock jumped ({reason}) to {new_date} "
          f"{int(new_time) // 60:02d}:{int(new_time) % 60:02d}")
    t1 = tick_index(conn)
    day1 = t1 // 1440
    if t1 > t0:
        # Every jump is an unwalked discontinuity (sleep, the Span, a collapse): the hours it
        # skips are the night's or the span's to settle, never the hourly tide's to replay.
        try:
            from db import affect as _aff_jmp
            _aff_jmp.stamp_tide_hour(conn, t1)
        except Exception as exc:
            print(f"[clock] tide cursor stamp skipped: {exc}")
    if day_passes and day1 != day0:
        # Sleep and keep-to-bed stay SYNCHRONOUS (bugs-1121b A): they play behind a loading
        # screen and everything after the jump (the betrayed gate, the household's stand-up, the
        # bedtime painting, the day-30 fold) needs the night done - so wait out any background
        # pass, then run it here.
        _run_day_passes(conn, day0, day1, events, wait=True)
    elif day_passes:
        # A sleep AFTER midnight lands on the same day (A2, reviews N3 + C2): the night the walk
        # past midnight queued must still be done before the betrayed gate, the stand-up and the
        # bedtime painting run. A no-op outside the server (nothing is ever queued there).
        try:
            import tick_engine
            tick_engine.wait_day_passes()
        except Exception as exc:
            print(f"[clock] day-pass wait skipped: {exc}")
    # span_engine._pass_one_day jumps to 00:00 (reason='span') and calls _advance_journeys(1440)
    # itself; every other jump (sleep, inn rest, span wake-up, direct clock jumps) steps active
    # servant errands and castle hand-overs here.
    if reason != "span" or int(new_time) != 0:
        try:
            from db import errand_journey as _ej_jmp
            _ej_jmp.step_clock(conn, t0, t1, events=events)
        except Exception as exc:
            print(f"[clock] errand jump step skipped: {exc}")
    return new_date, int(new_time)


# ---------------------------------------------------------------------------
# The tick loop
# ---------------------------------------------------------------------------

def _run_day_passes(conn, from_day, to_day, events, wait=False):
    """The daily engines, for every midnight crossed.

    These live in tick_engine.post_tick today, which means a player who walks
    and talks his way through midnight leaves them asleep until his next
    deliberate Wait. All are cursor-guarded and replay every missed day, so
    this is a latency fix, not a correctness one — but the single door to
    time is exactly where it belongs.
    """
    import tick_engine
    runner = getattr(tick_engine, "schedule_day_passes", None)
    if runner is None:
        return
    try:
        # One call with the day we LANDED on: every engine in there is
        # cursor-guarded and replays each missed day itself, exactly as
        # post_tick has always relied on. Through the scheduler (bugs-1121b A):
        # in the server a walk, a talk or a fade across midnight queues it for
        # the background worker and returns at once; wait=True runs it here.
        runner(to_day, events, _from_day=from_day, wait=wait)
    except Exception as exc:
        print(f"[clock] day passes skipped: {exc}")


def _snapshot(conn, minutes, ticks, events, deferred, moved=0):
    g_date, g_time = read_clock(conn)
    date_s, time_s = format_clock(g_date, g_time)
    return {"minutes": minutes, "ticks": ticks, "moved": moved,
            "events": events, "date": g_date, "time": g_time,
            "date_s": date_s, "time_s": time_s,
            "lanes_deferred": deferred, "tick_index": tick_index(conn)}


def _council_marks(conn, t0, minutes, n):
    """(fort, marks) for advance's council clock law: the lord's fort and the
    council minutes (council_session.clock_marks) inside (t0, t0 + minutes].
    Read ONCE per advance. Nothing for a single stride (its one heavy pass is
    the council's), during a long skip (tick_engine.post_tick raises LONG_SKIP;
    the sitting closes mechanically there), or with the lord not in a fort."""
    if n <= 1:
        return None, []
    try:
        import tick_engine
        from db import council_session as cs
        if cs.LONG_SKIP.get("on") or tick_engine._get_locations is None:
            return None, []
        fort = tick_engine._player_settlement(tick_engine._get_locations())
        if not fort:
            return None, []
        res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                           {"id": fort})
        if not (res.has_next() and res.get_next()[0] == "Fortification"):
            return None, []
        return fort, cs.clock_marks(conn, fort, t0, t0 + int(minutes))
    except Exception as exc:
        print(f"[clock] council marks skipped: {exc}")
        return None, []


def _council_tick(conn, fort):
    """council_session.on_tick on the minute a stride crossed a council mark."""
    try:
        import tick_engine
        from db import council_session as cs
        cs.on_tick(conn, fort, tick_engine._get_locations())
    except Exception as exc:
        print(f"[clock] council tick skipped: {exc}")


def advance(conn, minutes, *, reason, dispatch_idle=False,
            lanes_timeout_s=0.25, events=None, run_day_passes=True,
            roster=None):
    """Spend `minutes` of world time as discrete ticks, and step the world.

    Each stride is one clock write plus one schedule pass over exactly those
    minutes. For player-scale advances the stride is 1, so the feet lanes get
    the per-minute steps they were written to expect.

    dispatch_idle: whether the LAST tick may hand a job to the single
        background LLM slot. False on every path the player is waiting on —
        a walk must never block on an LLM call (move_engine's contract), and
        during a parley the slot is busy with the parley itself.
    lanes_timeout_s: total budget, spent across ALL ticks, for entering
        idle_engine's pump lock. Out of budget = the feet lanes are skipped
        for this action, never blocked. The lane gate is a comparison, not a
        counter, so the next pulse steps them: a hunt slows for one action,
        it never stalls.

    Returns a snapshot dict (see _snapshot) — never raises for lock reasons.
    """
    import tick_engine
    minutes = max(0, int(minutes))
    events = events if events is not None else []
    if minutes == 0:
        return _snapshot(conn, 0, 0, events, False)

    t_start = time.monotonic()
    strides = plan_ticks(minutes)
    n = len(strides)
    t0 = tick_index(conn)
    day0 = t0 // 1440
    moved = 0
    deferred = False

    # ONE budget for the whole call. A 12-tick walk must not be able to wait
    # 12 x 0.25s behind a pulse — that is three seconds of frozen screen.
    # The budget counts only time spent WAITING for the pump lock (walk-only
    # R3): a stride that got the lock pays nothing for how long the pump then
    # ran. It used to be a wall-clock deadline, which the pump's own runtime
    # burned, so after a stride or two every later stride got 0s and the feet
    # were skipped — a fade froze every walker.
    from db import idle_engine as _ie_budget
    budget_left = (None if lanes_timeout_s is None
                   else max(0.0, float(lanes_timeout_s)))

    council_fort, council_marks = _council_marks(conn, t0, minutes, n)
    roster_cache = {} if (roster is None and n > 1) else None
    batch_tide = (n > 1 and minutes >= 120 and (not dispatch_idle or reason == "tick"))
    if batch_tide:
        from db import affect as _aff_wc
    t_at = t0

    for i, stride in enumerate(strides):
        write_clock(conn, stride)
        last = (i == n - 1)
        t_prev, t_at = t_at, t_at + stride
        if roster_cache is not None and (
                t_prev // 1440 != t_at // 1440
                or (t_prev % 1440) < 360 <= (t_at % 1440)):
            roster_cache.clear()
        # THE COUNCIL CLOCK LAW (bed-council BE, 12-02): a stride after the
        # first (whose heavy pass already ran it) that crosses a call, hour,
        # cutoff or end runs the council's own tick on that minute - before
        # the stride's movement, so the called walk this stride.
        if i > 0 and any(t_prev < mk <= t_at for mk in council_marks):
            _council_tick(conn, council_fort)
        run_tide = True
        if batch_tide and not last:
            _th = _aff_wc.cached_tide_hour(conn)
            if _th is not None and _th > 0:
                run_tide = ((t_at // 60) - _th >= 12
                            or ((t_at + strides[i + 1]) // 60) - _th > 12)
        _ie_budget._gate_wait["s"] = 0.0
        try:
            got, m = tick_engine._schedule_pass(
                stride, events,
                dispatch_idle=(dispatch_idle and last),
                # Drama seeds and advances the whole span in one monotone
                # call; the post round is self-throttled. Doing either N
                # times buys nothing and costs Kuzu reads per tick.
                heavy=(i == 0),
                # Rumours and the narrator speak once per player action.
                # Un-gated, a 4-minute turn would spread 16 rumours and
                # overwrite _recent_chats three times over.
                ambience=last,
                lanes_timeout_s=budget_left,
                roster=roster,
                report_lane_gate=True,
                _roster_cache=roster_cache,
                tide=run_tide)
        except Exception as exc:
            print(f"[clock] pass failed on tick {i + 1}/{n}: {exc}")
            if budget_left is not None:
                budget_left = max(0.0, budget_left
                                  - _ie_budget._gate_wait["s"])
            continue
        if budget_left is not None:
            budget_left = max(0.0, budget_left - _ie_budget._gate_wait["s"])
        moved += m
        deferred = deferred or not got

    t1 = tick_index(conn)
    day1 = t1 // 1440
    if day1 != day0 and run_day_passes:
        _run_day_passes(conn, day0, day1, events)

    # /api/tick (reason='tick') runs _advance_journeys itself right after this return; every other
    # advance (walks, talks, book sittings, idle pulses) steps servant errands and castle holds here.
    if reason != "tick":
        try:
            from db import errand_journey as _ej_adv
            _ej_adv.step_clock(conn, t0, t1, events=events)
        except Exception as exc:
            print(f"[clock] errand advance step skipped: {exc}")

    # The lord's standing muster: reminder, lapse, and the party walking to
    # the courtyard. It lived only in tick_engine.post_tick (/api/tick), which
    # normal play never calls — the pulse and the walks come through here —
    # so the muster sat unassembled (playtest 2026-09-22). Idempotent;
    # post_tick still calling it too is harmless.
    try:
        import travel_api
        travel_api.check_pending_trip(events)
    except Exception as exc:
        print(f"[clock] pending-trip check skipped: {exc}")

    # WORD, NOT TOASTS (2026-09-23): news matured by this stride walks to the
    # lord in a servant's mouth or rides the post (db/word.py). The pulse
    # runs the same pass; only the clock path looks for word due a letter.
    try:
        from db import word as _word
        _word.deliver_pass(conn, events=events, clock=True)
    except Exception as exc:
        print(f"[clock] word pass skipped: {exc}")

    # NOON: AN INN'S KEYS GO HOME (inn & arrival W2a, 2026-11-12). A lease
    # runs to noon; a key still held inside the inn's town goes back to the
    # house quietly (db/keys.expire_due), and the lord is told of his own. A
    # key carried OUT of the town is left for the theft lane, never taken here.
    # GATED (FX-A): expire_due scans every key in the world, so it runs only
    # when a lease can have run out (keys.lease_due: the nearest lease end,
    # memoised, dropped by every key change) - not on every clock minute.
    try:
        from db import keys as _keys_noon
        _now_noon = _now_abs_for_keys(conn)
        _returned = (_keys_noon.expire_due(conn, _now_noon)
                     if _keys_noon.lease_due(_now_noon) else [])
        _pid_noon = None
        if _returned:
            try:
                import move_engine as _me_noon
                _pid_noon = _me_noon.player_id()
            except Exception:
                _pid_noon = None
        for _k in _returned:
            # his own key, told only while he stands in that inn's town (eyes,
            # never a toast from across the county)
            if _pid_noon and _k.get("cid") == _pid_noon and _k.get("structure_id") \
                    and _keys_noon._within(conn, _keys_noon._where_is(conn, _pid_noon),
                                           _keys_noon._anchor_of(conn, _k["structure_id"])):
                events.append(f"(Noon: your night at the inn is up, and the key to "
                              f"{_k.get('room_name') or 'your room'} goes back to the house.)")
    except Exception as exc:
        print(f"[clock] noon key return skipped: {exc}")

    # A SITTING THE LORD HAS LEFT RISES WHEN ITS TIME COMES (main.
    # council_rise_check): the half hour since he excused himself, or the
    # sitting's own end, can only newly arrive when the clock moves - so this is
    # where it is noticed for every walk, talk and wait. After the word pass,
    # whose lock the rising's lapse of the page's summons wants free.
    try:
        _m = mainref.live_main()
        _rise = getattr(_m, "council_rise_check", None) if _m else None
        if callable(_rise):
            _rise()
        # ...and the lord's moot (mode 'court') rises on the same clock.
        _rise_m = getattr(_m, "moot_rise_check", None) if _m else None
        if callable(_rise_m):
            _rise_m()
    except Exception as exc:
        print(f"[clock] council rise check skipped: {exc}")

    _dedup_cap(events)
    perf_stats.note(f"world_clock#{reason}",
                    (time.monotonic() - t_start) * 1000.0,
                    minutes=minutes, ticks=n, moved=moved, deferred=deferred)
    return _snapshot(conn, minutes, n, events, deferred, moved=moved)


def _now_abs_for_keys(conn):
    """The absolute game minute, as the lodging ledger counts it."""
    from db import lodging
    return lodging.now_abs(conn)


def _dedup_cap(events):
    """N ticks narrate up to N times. Keep the first of each line, cap the
    list — every endpoint slices it further, but the drain should not grow
    without bound in between."""
    seen = set()
    out = []
    for line in events:
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
    events[:] = out[:EVENTS_CAP]


# ---------------------------------------------------------------------------
# Compatibility
# ---------------------------------------------------------------------------

def advance_time_compat(conn, minutes):
    """`main.advance_time`'s exact contract, for the alias it keeps.

    Every legacy caller reaching main.advance_time lands here: the clock
    moves and nothing else does. Callers that should also STEP the world use
    `advance` directly; the audit of which is which lives in the commit that
    routed them.
    """
    return write_clock(conn, minutes)


def live_main():
    """The running main module, or None under a headless probe."""
    return mainref.live_main()
