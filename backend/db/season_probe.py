"""Room lighting epic — the seasonal clock and the light model (S1-S12).

Headless (NO_LLM), deterministic. The sun and the household's day are pure
functions of the date; the schedule and the override lifetimes are checked on
synthetic fittings; the levels, the cache and the three spot-checked night
sites (door locks, the family's sleep, the valet's duty) against a world COPY.

Run through the runner (it hands every probe a pristine copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe season_probe
"""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import world_clock as wc  # noqa: E402
from db import light_state as ls  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def hm(m):
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


MIDWINTER = dt.date(1066, 12, 21)
MIDSUMMER = dt.date(1066, 6, 21)
EQUINOX = dt.date(1066, 3, 20)


def tick(date, minute):
    return date.toordinal() * 1440 + minute


try:
    # --- S1: the sun, within ten minutes of the design's numbers ------------
    WANT = {
        MIDWINTER: {"sunrise": 8 * 60 + 5, "sunset": 15 * 60 + 55,
                    "civil_dusk": 16 * 60 + 35},
        MIDSUMMER: {"sunrise": 3 * 60 + 45, "sunset": 20 * 60 + 15,
                    "civil_dusk": 21 * 60 + 5},
        EQUINOX: {"sunrise": 6 * 60, "sunset": 18 * 60,
                  "civil_dusk": 18 * 60 + 35},
    }
    for date, want in WANT.items():
        st = wc.sun_times(date)
        for k, v in want.items():
            check(f"S1 {date} {k} {hm(st[k])} is within 10 min of {hm(v)}",
                  abs(st[k] - v) <= 10, f"got {st[k]}")
        check(f"S1b {date} the twilights nest (naut < civil < sun)",
              st["naut_dawn"] < st["civil_dawn"] < st["sunrise"]
              < st["sunset"] < st["civil_dusk"] < st["naut_dusk"], str(st))
    # S1d: THE MIRROR'S TABLE. game/src/core/sun.ts carries the same check
    # table; these exact values (±1 min) keep the two from drifting silently.
    MIRROR = {
        MIDWINTER: ("06:42", "07:25", "08:05", "15:55", "16:35", "17:18",
                    "07:00", "20:05", 0.17),
        EQUINOX: ("04:46", "05:25", "05:59", "18:01", "18:35", "19:14",
                  "05:25", "22:00", 1.00),
        MIDSUMMER: ("01:38", "02:53", "03:41", "20:19", "21:07", "22:22",
                    "05:00", "22:00", 0.75),
    }

    def _m(s):
        return int(s[:2]) * 60 + int(s[3:])

    for date, row in MIRROR.items():
        st = wc.sun_times(date)
        got = (st["naut_dawn"], st["civil_dawn"], st["sunrise"], st["sunset"],
               st["civil_dusk"], st["naut_dusk"], wc.rising(date),
               wc.bedtime(date))
        want = tuple(_m(x) for x in row[:8])
        check(f"S1d {date} matches the client mirror's table to the minute",
              all(abs(g - w) <= 1 for g, w in zip(got, want))
              and all(isinstance(g, int) for g in got),
              f"got {[hm(g) for g in got]}")
        check(f"S1d {date} moon {row[8]:.2f}",
              abs(wc.moon_illum(date) - row[8]) < 0.005,
              f"got {wc.moon_illum(date):.3f}")
    check("S1c a missing date reads as 1 March and never throws",
          wc.sun_times(None) == wc.sun_times(dt.date(1066, 3, 1))
          and wc.sun_times("not-a-date") == wc.sun_times(None))

    # --- S2: rising and bedtime, and their clamps --------------------------
    check("S2 midwinter: up at 07:00 (civil dawn is later — clamped)",
          wc.rising(MIDWINTER) == 420, hm(wc.rising(MIDWINTER)))
    check("S2b midsummer: up at 05:00 (civil dawn is ~02:53 — clamped)",
          wc.rising(MIDSUMMER) == 300, hm(wc.rising(MIDSUMMER)))
    check("S2c midsummer: abed at 22:00 (clamped)",
          wc.bedtime(MIDSUMMER) == 1320, hm(wc.bedtime(MIDSUMMER)))
    check("S2d midwinter: abed about 20:05 (civil dusk + 3.5 h)",
          abs(wc.bedtime(MIDWINTER) - (20 * 60 + 5)) <= 10,
          hm(wc.bedtime(MIDWINTER)))
    rs, bs = set(), set()
    d = dt.date(1066, 1, 1)
    while d.year == 1066:
        rs.add(wc.rising(d))
        bs.add(wc.bedtime(d))
        d += dt.timedelta(days=1)
    check("S2e every day of the year rises 05:00-07:00 and beds 20:00-22:00",
          min(rs) >= 300 and max(rs) <= 420 and min(bs) >= 1200
          and max(bs) <= 1320,
          f"rising {min(rs)}..{max(rs)} bedtime {min(bs)}..{max(bs)}")

    # --- S3: household night and darkness are different questions ----------
    check("S3 a winter five o'clock is DARK but the house is up",
          wc.is_dark(MIDWINTER, 17 * 60)
          and not wc.household_night(MIDWINTER, 17 * 60))
    check("S3b a summer four o'clock is LIGHT but the house is abed",
          not wc.is_dark(MIDSUMMER, 4 * 60)
          and wc.household_night(MIDSUMMER, 4 * 60))
    check("S3c a summer half-nine is dark and the house is still up",
          wc.is_dark(MIDSUMMER, 21 * 60 + 30)
          and not wc.household_night(MIDSUMMER, 21 * 60 + 30))
    check("S3d a winter half-eight at night, the house is abed",
          wc.household_night(MIDWINTER, 20 * 60 + 30))
    check("S3e daylight: full at noon, none at midnight, a ramp at twilight",
          wc.daylight(MIDWINTER, 720) == 1.0
          and wc.daylight(MIDWINTER, 0) == 0.0
          and 0.0 < wc.daylight(MIDWINTER, 7 * 60 + 45) < 1.0)
    check("S3f is_night WITHOUT a date keeps the old fixed 21-06",
          wc.is_night(21 * 60) and not wc.is_night(20 * 60 + 59)
          and wc.is_night(5 * 60 + 59) and not wc.is_night(6 * 60))
    check("S3g is_night WITH a date is household night",
          wc.is_night(20 * 60 + 30, MIDWINTER)
          and not wc.is_night(20 * 60 + 30, MIDSUMMER))
    check("S3h the hour-keyed test reads the half-past",
          wc.household_night_hour(MIDWINTER, 20)
          and not wc.household_night_hour(MIDSUMMER, 21)
          and wc.household_night_hour(MIDSUMMER, 22)
          and wc.household_night_hour("day", 21)
          and not wc.household_night_hour("probe-day", 20))

    # --- S4: the moon ------------------------------------------------------
    new = wc.moon_illum(dt.date(2000, 1, 6))
    full = wc.moon_illum(dt.date(2000, 1, 21))
    check("S4 the anchor new moon is dark and a fortnight on is full",
          new < 0.01 and full > 0.97, f"new={new:.3f} full={full:.3f}")
    vals = [wc.moon_illum(dt.date(1066, 1, 1) + dt.timedelta(days=i))
            for i in range(60)]
    check("S4b always within 0..1, and it waxes and wanes within a month",
          all(0.0 <= v <= 1.0 for v in vals)
          and max(vals[:30]) > 0.95 and min(vals[:30]) < 0.05)

    # --- S5: the schedule classes (pure) -----------------------------------
    W = MIDWINTER
    check("S5 a hall keeps its idx-0 light all night",
          ls.scheduled_lit("hall", 0, W, 2 * 60)
          and ls.scheduled_lit("hall", 0, W, 23 * 60))
    check("S5b ...but its other lights go out at bedtime",
          ls.scheduled_lit("hall", 1, W, 19 * 60)
          and not ls.scheduled_lit("hall", 1, W, 23 * 60))
    check("S5c chambers are lit in the evening and dark at bedtime",
          ls.scheduled_lit("chamber", 0, W, 19 * 60)
          and not ls.scheduled_lit("chamber", 0, W, 20 * 60 + 30))
    check("S5d ...and on a winter morning before sunrise",
          ls.scheduled_lit("chamber", 0, W, 7 * 60 + 10)
          and not ls.scheduled_lit("chamber", 0, W, 6 * 60 + 30))
    check("S5e a sanctuary lamp is ALWAYS lit",
          all(ls.scheduled_lit("sacred", 3, W, m, "Sanctuary Lamp")
              for m in (0, 6 * 60, 12 * 60, 18 * 60, 23 * 60)))
    check("S5f ...an altar candle is not",
          not ls.scheduled_lit("sacred", 0, W, 12 * 60, "Candle Stand"))
    check("S5g stores are never lit",
          not any(ls.scheduled_lit("none", 0, W, m, "Candle Stand", 0.0)
                  for m in range(0, 1440, 30)))
    check("S5h the watch burns whenever it is dark",
          ls.scheduled_lit("watch", 2, W, 23 * 60)
          and ls.scheduled_lit("watch", 2, W, 17 * 60)
          and not ls.scheduled_lit("watch", 2, W, 12 * 60))
    check("S5i a windowless passage is lit at noon while the house is up",
          ls.scheduled_lit("passage", 1, W, 12 * 60, "Wall Sconce", 0.3)
          and not ls.scheduled_lit("passage", 1, W, 23 * 60, "Wall Sconce", 0.3)
          and not ls.scheduled_lit("passage", 1, W, 12 * 60, "Wall Sconce", 0.6))
    check("S5j the nursery keeps a night light",
          ls.scheduled_lit("nursery", 0, W, 3 * 60)
          and not ls.scheduled_lit("nursery", 1, W, 3 * 60))
    check("S5k the classes by role and kind",
          ls.schedule_class("great_hall") == "hall"
          and ls.schedule_class("solar") == "chamber"
          and ls.schedule_class("chapel") == "sacred"
          and ls.schedule_class("pantry") == "none"
          and ls.schedule_class("battlements") == "watch"
          and ls.schedule_class("stairs") == "passage"
          and ls.schedule_class(None, "bedroom") == "chamber"
          and ls.schedule_class(None, "storage") == "none"
          and ls.schedule_class("great_chamber") == "common"
          and ls.schedule_class("great_chamber", bedroom=True) == "chamber"
          and ls.schedule_class("mystery_room") == "common")
    check("S5l aperture: courts are open sky, cellars are shut, stairs dim",
          ls.room_aperture("courtyard") == (1.0, True)
          and ls.room_aperture("battlements") == (1.0, True)
          and ls.room_aperture("solar", None, -1) == (0.0, False)
          and ls.room_aperture("gaol") == (0.0, False)
          and ls.room_aperture("stairs") == (0.3, False)
          and ls.room_aperture("solar") == (0.6, False))
    # The town's two classes (WP-TOWNLIGHTS). MIRROR: game/tools/sky_check.mjs
    # asserts the same table against core/sun.ts — change both or neither.
    S = MIDSUMMER
    check("S5m an alehouse (late) keeps its light to half past eleven in "
          "winter, past bedtime, and is out at a quarter to midnight",
          ls.late_close(W) == 23 * 60 + 30
          and ls.scheduled_lit("late", 0, W, 17 * 60)
          and ls.scheduled_lit("late", 0, W, 22 * 60)
          and not ls.scheduled_lit("common", 0, W, 22 * 60)
          and ls.scheduled_lit("late", 0, W, 23 * 60 + 29)
          and not ls.scheduled_lit("late", 0, W, 23 * 60 + 45)
          and not ls.scheduled_lit("late", 0, W, 3 * 60)
          and not ls.scheduled_lit("late", 0, W, 12 * 60))
    check("S5n ...a midsummer bedtime of 22:00 keeps it to 00:30 (past "
          "midnight), and a winter morning before sunrise is common's",
          ls.late_close(S) == 22 * 60 + 150
          and ls.scheduled_lit("late", 0, S, 23 * 60 + 50)
          and ls.scheduled_lit("late", 0, S, 15)
          and not ls.scheduled_lit("late", 0, S, 45)
          and ls.scheduled_lit("late", 0, W, 7 * 60 + 10)
          and not ls.scheduled_lit("late", 0, W, 6 * 60 + 30))
    check("S5o a bakehouse (early) glows from two hours before rising until "
          "dawn, never in the evening; the summer's short night never",
          ls.scheduled_lit("early", 0, W, 5 * 60)
          and ls.scheduled_lit("early", 0, W, 7 * 60 + 10)
          and not ls.scheduled_lit("early", 0, W, 4 * 60 + 59)
          and not ls.scheduled_lit("early", 0, W, 12 * 60)
          and not ls.scheduled_lit("early", 0, W, 18 * 60)
          and not any(ls.scheduled_lit("early", 0, S, m)
                      for m in range(0, 1440, 15)))
    check("S5p the town's classes are classes, and no room is given one",
          "late" in ls.SCHEDULE_CLASSES and "early" in ls.SCHEDULE_CLASSES
          and ls.schedule_class("tavern") == "common"
          and ls.schedule_class(None, None, "Bakehouse") == "common")
    lamp_t = tick(W, 22 * 60)
    close_end = ls._override_end("late", 0, "Lantern", 1.0, False, lamp_t,
                                 lamp_t + 200)
    check("S5q ...and a hand's snuff on a late light lapses at the close "
          "(the close is one of the schedule's event minutes)",
          close_end == tick(W, 23 * 60 + 30)
          and (23 * 60 + 30) in ls._event_minutes(W),
          f"override ends {hm(close_end % 1440)}")

    # --- S6: override lifetimes (pure) -------------------------------------
    def eff(name, blob, cls, idx, date, minute, aperture=0.6):
        return ls.effective_lit(name, blob, cls, idx, date=date,
                                minute=minute, aperture=aperture)

    snuff = {"lit": False, "lit_at": tick(W, 18 * 60), "by": "player"}
    check("S6 a snuffed hall candle stays out through the evening",
          not eff("Candle Stand", snuff, "hall", 1, W, 19 * 60 + 30)
          and ls.scheduled_lit("hall", 1, W, 19 * 60 + 30))
    nxt = W + dt.timedelta(days=1)
    check("S6b ...until bedtime, then the schedule has it again "
          "(lit on the winter morning)",
          eff("Candle Stand", snuff, "hall", 1, nxt, 7 * 60 + 10))
    cellar = {"lit": True, "lit_at": tick(W, 10 * 60), "by": "player"}
    check("S6c a hand's candle in a cellar burns 6 h ...",
          eff("Candle Stand", cellar, "none", 0, W, 15 * 60 + 59, 0.0))
    check("S6d ...and then it is gone",
          not eff("Candle Stand", cellar, "none", 0, W, 16 * 60 + 1, 0.0))
    check("S6e a legacy `lit` with no `lit_at` is ignored (the schedule)",
          eff("Candle Stand", {"lit": False}, "chamber", 0, W, 19 * 60)
          and not eff("Candle Stand", {"lit": True}, "chamber", 0, W, 12 * 60))
    late = {"lit": True, "lit_at": tick(W, wc.bedtime(W) - 1), "by": "player"}
    check("S6f a candle lit a minute before bedtime does not die at bedtime",
          eff("Candle Stand", late, "chamber", 0, W, wc.bedtime(W) + 30))
    check("S6g ...it burns down six hours on",
          not eff("Candle Stand", late, "chamber", 0, nxt,
                  (wc.bedtime(W) - 1 + 360 + 5) - 1440))
    # A store with a window: its schedule never lights anything, so only the
    # morning can end a lamp a hand lit there at night (12 h would run to
    # 11:00; daylight reaches 0.5 near 07:45 at midwinter).
    lamp = {"lit": True, "lit_at": tick(W, 23 * 60), "by": "player"}
    st_n = wc.sun_times(nxt)
    half = st_n["civil_dawn"] + (st_n["sunrise"] - st_n["civil_dawn"]) // 2
    check("S6h a lamp lit at night by hand still burns before the morning",
          eff("Hanging Lamp", lamp, "none", 0, nxt, half - 10))
    check("S6i ...but not through the sunny day (daylight ends it, "
          "long before its oil would)",
          not eff("Hanging Lamp", lamp, "none", 0, nxt, half + 10)
          and not eff("Hanging Lamp", lamp, "none", 0, nxt, 9 * 60))
    check("S6i2 ...in a room with no window the morning changes nothing",
          eff("Hanging Lamp", lamp, "none", 0, nxt, 9 * 60, 0.0))
    sanct = {"lit": False, "lit_at": tick(W, 12 * 60), "by": "player"}
    check("S6j a snuffed sanctuary lamp stays out (its schedule never "
          "changes) for a day ...",
          not eff("Sanctuary Lamp", sanct, "sacred", 0, nxt, 12 * 60))
    check("S6k ...and an override older than two days has expired",
          eff("Sanctuary Lamp", sanct, "sacred", 0,
              W + dt.timedelta(days=2), 12 * 60 + 1))
    check("S6l a kept fire cannot be snuffed by any blob",
          eff("Hearth", {"lit": False, "lit_at": tick(W, 60)}, "hall", 0, W, 90))

    # --- S7-S12: a real world copy ----------------------------------------
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    from db import schema  # noqa: E402
    schema.ensure_migrations(conn)

    def rows(q, p=None):
        res = conn.execute(q, p or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out

    def set_clock(date, minute):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = $t", {"d": date, "t": int(minute)})

    saved = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    saved = saved[0] if saved else None

    import json as _json
    rooms = {}
    for rid, raw, z, nm, aname in rows(
            "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
            "WHERE r.type = 'Room' AND a.type = 'AssetPoint' "
            "RETURN r.id, r.blob, r.z_level, r.name, a.name ORDER BY r.id"):
        rooms.setdefault(rid, {"meta": ls._meta_from(raw, z, nm),
                               "assets": []})["assets"].append(aname or "")

    def find(pred):
        for rid in sorted(rooms):
            if pred(rooms[rid]):
                return rid
        return None

    def cls_of(r):
        role, kind, _z, nm, bed = r["meta"]
        return ls.schedule_class(role, kind, nm, bedroom=bed)

    def out_of(r):
        return ls.room_aperture(*r["meta"][:3])[1]

    chamber = find(lambda r: cls_of(r) == "chamber" and not out_of(r)
                   and ls.room_aperture(*r["meta"][:3])[0] >= 0.5
                   and any(ls.is_lightable(a) for a in r["assets"])
                   and not any(ls.is_kept_fire(a) for a in r["assets"]))
    outdoor_fire = find(lambda r: out_of(r) and cls_of(r) == "watch"
                        and any(ls.is_lightable(a, True) for a in r["assets"]))
    below = find(lambda r: ls.room_aperture(*r["meta"][:3])[0] == 0.0
                 and not any(ls.is_lightable(a) or ls.is_kept_fire(a)
                             for a in r["assets"]))

    # --- S7: levels from real rooms -----------------------------------------
    if not chamber:
        check("S7 a windowed chamber with a candle and no fire exists", False,
              "none in this world — cannot exercise the levels")
    else:
        print(f"  [chamber] {rooms[chamber]['meta'][3]}")
        noon = ls.room_light(conn, chamber, date=MIDSUMMER, minute=12 * 60)
        check("S7 a chamber at a summer noon is lit by its window",
              ls.at_least(noon["level"], "lit") and noon["fixtures"] == 0.0,
              str({k: noon[k] for k in ("level", "score", "fixtures")}))
        eve = ls.room_light(conn, chamber, date=W, minute=18 * 60)
        check("S7b ...on a winter evening its candle is burning (dim+)",
              ls.at_least(eve["level"], "dim") and eve["fixtures"] > 0
              and eve["daylight"] == 0.0,
              str({k: eve[k] for k in ("level", "score", "fixtures")}))
        late_l = ls.room_light(conn, chamber, date=W, minute=23 * 60)
        check("S7c ...and after bedtime it is dark (the moon only)",
              not ls.at_least(late_l["level"], "dim")
              and late_l["fixtures"] == 0.0 and late_l["moon"] > 0,
              str({k: late_l[k] for k in ("level", "score", "moon")}))
        watchman = ls.room_light(conn, chamber, date=W, minute=23 * 60,
                                 occupants=[{"cid": "g", "awake": True,
                                             "on_watch": True}])
        sleeper = ls.room_light(conn, chamber, date=W, minute=23 * 60,
                                occupants=[{"cid": "s", "awake": False}])
        stayer = ls.room_light(conn, chamber, date=W, minute=23 * 60,
                               occupants=[{"cid": "a", "awake": True}])
        check("S7d a guard on watch brings a torch; a sleeper, and a soul "
              "who stays in a chamber, bring nothing",
              watchman["carried"] == 3.0 and sleeper["carried"] == 0.0
              and stayer["carried"] == 0.0
              and ls.at_least(watchman["level"], "dim"))
        check("S7e the terms add up to the score",
              abs(eve["daylight"] + eve["moon"] + eve["fixtures"]
                  + eve["carried"] - eve["score"]) < 1e-9)
    if outdoor_fire:
        print(f"  [outdoor] {rooms[outdoor_fire]['meta'][3]}")
        wall = ls.room_light(conn, outdoor_fire, date=W, minute=23 * 60)
        check("S7f the walls' braziers burn through a winter night",
              wall["outdoor"] and wall["fixtures"] > 0
              and ls.at_least(wall["level"], "lit"),
              str({k: wall[k] for k in ("level", "score", "fixtures")}))
        wall_day = ls.room_light(conn, outdoor_fire, date=W, minute=12 * 60)
        check("S7g ...and are out by day (it is bright anyway)",
              wall_day["fixtures"] == 0.0 and wall_day["level"] == "bright")
        walker = ls.room_light(conn, outdoor_fire, date=W, minute=23 * 60,
                               occupants=[{"cid": "w", "awake": True}])
        check("S7h out of doors an awake soul carries a candle at night",
              walker["carried"] == 1.5)
    else:
        check("S7f a watch post out of doors with a brazier exists", False, "none found")
    if below:
        print(f"  [windowless] {rooms[below]['meta'][3]}")
        dark_noon = ls.room_light(conn, below, date=MIDSUMMER, minute=12 * 60)
        check("S7i a windowless store is pitch at a summer noon",
              dark_noon["level"] == "pitch" and dark_noon["daylight"] == 0.0)
    else:
        check("S7i a windowless room with no light exists", False, "none found")

    # --- S8: building_lights ------------------------------------------------
    if chamber:
        bl_rows = rows("MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode "
                       "{id: $id}) RETURN b.id ORDER BY b.id", {"id": chamber})
        if bl_rows:
            bl = ls.building_lights(conn, bl_rows[0][0], date=W,
                                    minute=18 * 60)
            one = ls.room_light(conn, chamber, date=W, minute=18 * 60)
            check("S8 building_lights agrees with room_light for the room",
                  chamber in bl["rooms"]
                  and bl["rooms"][chamber]["level"] == one["level"]
                  and all(bl["fittings"].get(a) == v
                          for a, v in one["lit"].items()),
                  str(bl["rooms"].get(chamber)))
        else:
            check("S8 the chamber sits in a building", False)

    # --- S9: set_asset_lit, and the cache that must forget ------------------
    if chamber:
        set_clock(W, 18 * 60)
        before = ls.room_light(conn, chamber)
        cands = sorted(a for a, on in before["lit"].items() if on)
        check("S9 at 18:00 in winter the chamber's candle burns", bool(cands))
        if cands:
            gen0 = ls.cache_generation()
            ok = ls.set_asset_lit(conn, cands[0], False, by="player")
            after = ls.room_light(conn, chamber)
            check("S9b set_asset_lit writes and the cache forgets at once",
                  ok and after["lit"].get(cands[0]) is False
                  and ls.cache_generation() != gen0)
            blob = rows("MATCH (a:LocationNode {id: $id}) RETURN a.blob",
                        {"id": cands[0]})[0][0]
            b = _json.loads(blob)
            check("S9c the override carries lit, lit_at and by",
                  b.get("lit") is False and b.get("by") == "player"
                  and b.get("lit_at") == tick(W, 18 * 60), str(b))
            set_clock(W, 18 * 60 + 5)
            check("S9d an exact-minute cache: five minutes on, still out",
                  ls.room_light(conn, chamber)["lit"].get(cands[0]) is False)
            set_clock(nxt, 7 * 60 + 10)
            check("S9e after bedtime the schedule has it back: lit on the "
                  "winter morning",
                  ls.room_light(conn, chamber)["lit"].get(cands[0]) is True)
    # A different connection is a different world: the caches clear.
    conn2 = kuzu.Connection(db)
    g1 = ls.cache_generation()
    if chamber:
        ls.room_light(conn2, chamber, date=W, minute=12 * 60)
    check("S9f a new conn clears every light cache", ls.cache_generation() != g1)
    for i in range(ls._CACHE_MAX + 50):
        ls._cache_put(ls._ROOM_CACHE, ("probe", i), {"x": i})
    check("S9g the room cache is a bounded LRU",
          len(ls._ROOM_CACHE) <= ls._CACHE_MAX
          and ("probe", 0) not in ls._ROOM_CACHE
          and ("probe", ls._CACHE_MAX + 49) in ls._ROOM_CACHE)
    ls.clear_caches()
    conn2.close()

    # --- S10: door locks answer by season -----------------------------------
    from db import door_locks
    check("S10 doors: a winter half-eight at night is sleep hours",
          door_locks._sleep_hours(tick(W, 20 * 60 + 30)))
    check("S10b ...a summer half-eight is not",
          not door_locks._sleep_hours(tick(MIDSUMMER, 20 * 60 + 30)))
    check("S10c ...a summer half-ten is",
          door_locks._sleep_hours(tick(MIDSUMMER, 22 * 60 + 30)))
    check("S10d ...a winter half-six morning is still abed, a summer one "
          "is up",
          door_locks._sleep_hours(tick(W, 6 * 60 + 30))
          and not door_locks._sleep_hours(tick(MIDSUMMER, 6 * 60 + 30)))
    check("S10e ...a bare minute-of-day keeps the old 21-06",
          door_locks._sleep_hours(21 * 60)
          and not door_locks._sleep_hours(20 * 60 + 30))

    # --- S11: the family's sleep --------------------------------------------
    from db import schedule_model as sm
    check("S11 the family is abed at a winter 20:00, up at a summer 20:00",
          sm.family_hour(20, W.isoformat())[1] == "Asleep"
          and sm.family_hour(20, MIDSUMMER.isoformat())[1] != "Asleep")
    check("S11b a summer 21:00 is the 20:00 evening entry, not a bed",
          sm.family_hour(21, MIDSUMMER.isoformat())
          == sm.family_hour(20, MIDSUMMER.isoformat()))
    check("S11c abed at a summer 22:00, and at a winter 06:00; up at a "
          "summer 05:00",
          sm.family_hour(22, MIDSUMMER.isoformat())[1] == "Asleep"
          and sm.family_hour(6, W.isoformat())[1] == "Asleep"
          and sm.family_hour(5, MIDSUMMER.isoformat())[1] != "Asleep")
    check("S11d no date keeps the old rule",
          sm.family_hour(21)[1] == "Asleep" and sm.family_hour(20)[1] != "Asleep")
    for role in ("cook", "page", "porter", "jester", "hall_servant"):
        a20 = sm.castle_activity(role, "probe-cid", MIDSUMMER.isoformat(), 20)
        a21 = sm.castle_activity(role, "probe-cid", MIDSUMMER.isoformat(), 21)
        check(f"S11e {role}: a summer 21:00 reads the 20:00 entry",
              a21 == a20 and a21[1] != "Asleep", f"{a20} vs {a21}")
        w20 = sm.castle_activity(role, "probe-cid", W.isoformat(), 20)
        check(f"S11f {role}: abed at a winter 20:00 — nobody in a lit hall "
              f"after bedtime", w20 == ("@bed", "Asleep"), str(w20))
    dawn_watch = [c for c in (f"g{i}" for i in range(24))
                  if sm._watch_shift(c) == 0]
    check("S11g the guard's watch is a SHIFT, not the dark: the dawn watch "
          "stands from 06:00 even on a winter morning the house sleeps",
          bool(dawn_watch)
          and all(sm.castle_activity("guard", c, W.isoformat(), 6)[1]
                  == "On watch" for c in dawn_watch)
          and sm.family_hour(6, W.isoformat())[1] == "Asleep")

    # --- S12: the valet's duty ----------------------------------------------
    from db import valet_engine as ve
    check("S12 the page: off at a winter 06:30, on at 07:30",
          not ve.duty_hour_at(tick(W, 6 * 60 + 30))
          and ve.duty_hour_at(tick(W, 7 * 60 + 30)))
    check("S12b ...off at a winter 20:30",
          not ve.duty_hour_at(tick(W, 20 * 60 + 30)))
    check("S12c ...on at a summer 05:30 and 21:30, off at 22:30",
          ve.duty_hour_at(tick(MIDSUMMER, 5 * 60 + 30))
          and ve.duty_hour_at(tick(MIDSUMMER, 21 * 60 + 30))
          and not ve.duty_hour_at(tick(MIDSUMMER, 22 * 60 + 30)))
    check("S12d leave runs to the NEXT day's rising",
          ve._next_morning(tick(W, 21 * 60))
          == tick(W + dt.timedelta(days=1), wc.rising(W + dt.timedelta(days=1)))
          and ve._next_morning(tick(MIDSUMMER, 12 * 60))
          == tick(MIDSUMMER + dt.timedelta(days=1), 300))
    from db import needs
    check("S12e a night's sleep is credited at the date's rising, not 06:00",
          not needs._dawn_in_gap(tick(W, 5 * 60), tick(W, 6 * 60 + 59))
          and needs._dawn_in_gap(tick(W, 6 * 60 + 59), tick(W, 7 * 60 + 1))
          and needs._dawn_in_gap(tick(MIDSUMMER, 4 * 60 + 59),
                                 tick(MIDSUMMER, 5 * 60 + 1)))
    # (code review A5) the castle pass hands the shadow its OWN date; the
    # live clock's is only the fallback for a caller with none.
    _seen_days = []
    _dh = ve.duty_hour
    ve.duty_hour = lambda day, hour: (_seen_days.append(day), False)[1]
    try:
        ve.shadow_overrides(conn, "probe-fort-s12", 21, False, {}, {}, set(),
                            set(), set(), day=MIDSUMMER.isoformat())
    finally:
        ve.duty_hour = _dh
    check("S12f the valet shadow judges duty on the pass's own date",
          _seen_days == [MIDSUMMER.isoformat()], str(_seen_days))

    # --- S13: the courier knows the household by the DATE -------------------
    # (code review A1) the round's `day_key` is a day ORDINAL; the schedule
    # oracle must be handed the ISO date, or `_abed` falls back to 21-06 and
    # a summer 21:00 sends the letter to an empty bedchamber.
    from db import post_engine as pe
    _got = []
    _crt, _bcp = sm.castle_room_target, sm.build_castle_pools
    sm.castle_room_target = lambda *a, **k: (_got.append(a[3]), "probe-room")[1]
    sm.build_castle_pools = lambda conn_, fid: ({"great_hall": ["gh"]}, [])
    try:
        _t = tick(MIDSUMMER, 21 * 60)
        pe._locate_in_fort(conn, "probe-fort-s13", "probe-recipient", 21,
                           str(_t // 1440), now=_t)
    finally:
        sm.castle_room_target, sm.build_castle_pools = _crt, _bcp
    check("S13 the courier's schedule oracle is handed the ISO date",
          _got == [MIDSUMMER.isoformat()], str(_got))

    if saved:
        set_clock(saved[0], saved[1])
    conn.close()
    db.close()
except Exception as exc:  # sign the failing path (run_probes reads the line)
    import traceback
    traceback.print_exc()
    check("season_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
