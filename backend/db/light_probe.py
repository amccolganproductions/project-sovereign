"""Track C — night, light, and what a soul can see (L1-L19), plus the room
lighting epic's fittings, levels and sneak dice (L20-L25; the season, the
schedule and override lifetimes live in season_probe.py).

Headless (NO_LLM). Everything here is deterministic: the clock is forced, a
candle's state is written and read, and the perception ladder is asked which
rung it landed on.

Run on a world COPY (the active world is locked while the game runs):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 light_probe.py -World <world>
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import world_clock  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import posture  # noqa: E402
from db import sneak_state  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# --- L1-L4: the predicate that did not exist --------------------------------
check("L1 midnight is night", world_clock.is_night(0))
check("L2 noon is not", not world_clock.is_night(12 * 60))
check("L3 nine at night is night", world_clock.is_night(21 * 60))
check("L4 eight in the evening is not yet",
      not world_clock.is_night(20 * 60 + 59))

# --- L5-L8: what counts as a light -----------------------------------------
check("L5 a candle stand is lightable", ls.is_lightable("Candle Stand"))
check("L6 a wall sconce is lightable", ls.is_lightable("Wall Sconce"))
check("L7 a hearth is a KEPT fire, not a light",
      ls.is_kept_fire("Hearth") and not ls.is_lightable("Hearth"))
check("L8 a chest is neither",
      not ls.is_lightable("Oak Chest") and not ls.is_kept_fire("Oak Chest"))

# --- L9-L10: default state --------------------------------------------------
check("L9 an untouched candle burns by night",
      ls.asset_lit("Candle Stand", None, night=True))
check("L10 and is dark by day",
      not ls.asset_lit("Candle Stand", None, night=False))
check("L10b a kept fire burns whatever the hour",
      ls.asset_lit("Hearth", None, night=False))

# --- L11: a candle stand is a thing you LIGHT, not stand beside -------------
check("L11 furniture_kind('Candle Stand') is 'light'",
      posture.furniture_kind("Candle Stand") == "light",
      f"got {posture.furniture_kind('Candle Stand')!r}")
check("L11b 'Counting Table' is still work",
      posture.furniture_kind("Counting Table") == "work")

# --- L15-L16: a real room goes dark and comes back --------------------------
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"

lit_room = None
for (rid, rname) in rows(
        "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name LIMIT 400"):
    lights = [x for x in ls.room_lights(conn, rid) if ls.is_lightable(x[1])]
    if lights and not any(ls.is_kept_fire(x[1])
                          for x in ls.room_lights(conn, rid)):
        lit_room = (rid, rname, lights)
        break

if not lit_room:
    check("L15 a room with a candle and no hearth exists", False,
          "none found in this world — cannot exercise room_is_lit")
else:
    rid, rname, lights = lit_room
    print(f"  [room] {rname} with {len(lights)} light(s)")
    check("L15 by day a room is lit whatever its candles do",
          ls.room_is_lit(conn, rid, night=False))
    for aid, _n, _b in lights:
        ls.set_asset_lit(conn, aid, False)
    check("L16 every candle snuffed, and the room is dark at night",
          not ls.room_is_lit(conn, rid, night=True))
    ls.set_asset_lit(conn, lights[0][0], True)
    check("L17 one candle lit, and it is not",
          ls.room_is_lit(conn, rid, night=True))

    # --- L18: the perception ladder drops a rung in the dark ---------------
    line = ls.describe_light(conn, rid, night=True)
    check("L18a a lit room says so to a soul",
          bool(line) and "lit" in line, f"got {line!r}")
    for aid, _n, _b in lights:
        ls.set_asset_lit(conn, aid, False)
    line = ls.describe_light(conn, rid, night=True)
    check("L18b a dark one says THAT, and says it is memory not sight",
          bool(line) and "memory" in line, f"got {line!r}")
    check("L18c and says nothing at all by day",
          ls.describe_light(conn, rid, night=False) is None)

    # The ladder itself. Two souls in one room: by day the seeker SEES the
    # other; at night in an unlit room they must fall back to belief.
    ie._LIGHT_CACHE.clear()
    seeker, target = "seeker-x", "target-y"
    locations = {seeker: rid, target: rid}
    day_min = 12 * 60
    night_min = 23 * 60
    got_day = ie._believe_room(conn, fort, seeker, rid, target, locations,
                               {}, day_min)
    check("L18d by day the seeker SEES them", got_day[1] == "sight",
          f"got {got_day}")
    ie._LIGHT_CACHE.clear()
    got_night = ie._believe_room(conn, fort, seeker, rid, target, locations,
                                 {}, night_min)
    check("L18e in the unlit dark the seeker does NOT see them",
          got_night[1] != "sight", f"got {got_night}")
    ie._LIGHT_CACHE.clear()
    # ROOM LIGHTING (2026-09-25) changed what this check can assume: a hand's
    # override now has a LIFETIME (the schedule takes back over at its next
    # change, a flame burns down). The old check lit the candle at the live
    # clock's afternoon and judged 23:00 — by then dusk has handed the candle
    # back to the schedule and bedtime has doused it, correctly. So the
    # candle is lit AT the minute it is judged, which is what the check means.
    _g = rows("MATCH (g:GameState) RETURN g.current_time")
    _saved_time = _g[0][0] if _g else None
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": night_min})
    ls.set_asset_lit(conn, lights[0][0], True)
    got_relit = ie._believe_room(conn, fort, seeker, rid, target, locations,
                                 {}, night_min)
    check("L18f light one candle and sight comes back",
          got_relit[1] == "sight", f"got {got_relit}")
    if _saved_time is not None:
        conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                     {"t": _saved_time})
        ls.clear_caches()

# --- L19: the sneak dice stop lying about candlelight -----------------------
obs = {"traits": ()}
p_lit = sneak_state.sight_chance(obs, (), 23, room_lit=True)
p_dark = sneak_state.sight_chance(obs, (), 23, room_lit=False)
p_unknown = sneak_state.sight_chance(obs, (), 23)
check("L19 hiding is easier in a dark room than a lit one", p_dark < p_lit,
      f"lit={p_lit:.3f} dark={p_dark:.3f}")
check("L19b and an unknown room keeps the old blanket number",
      p_dark < p_unknown < p_lit,
      f"unknown={p_unknown:.3f}")

# --- L20-L27: room lighting epic (2026-09-25) --------------------------------
# The new fittings the furnisher is adding. "Candelabrum" does NOT contain
# "candle", which is exactly why it needs its own stem.
NEW_FITTINGS = ("Candelabrum", "Rushlight Holder", "Torch Bracket",
                "Wall Sconce", "Hanging Lamp", "Sanctuary Lamp", "Cresset",
                "Lantern")
for nm in NEW_FITTINGS:
    check(f"L20 {nm!r} is lightable and never a kept fire",
          ls.is_lightable(nm) and not ls.is_kept_fire(nm))
    check(f"L20b furniture_kind({nm!r}) is 'light'",
          posture.furniture_kind(nm) == "light",
          f"got {posture.furniture_kind(nm)!r}")
    check(f"L20c {nm!r} throws some light", ls.fitting_weight(nm) > 0)
check("L21 an indoor brazier is a KEPT fire (today's rule, the default)",
      ls.is_kept_fire("Brazier") and not ls.is_lightable("Brazier"))
check("L21b an OUTDOOR brazier is a light to be lit and doused",
      ls.is_lightable("Brazier", outdoor=True)
      and not ls.is_kept_fire("Brazier", outdoor=True))
check("L21c a hearth out of doors is still kept",
      ls.is_kept_fire("Hearth", outdoor=True))
check("L22 weights: the sanctuary lamp is not a plain lamp",
      ls.fitting_weight("Sanctuary Lamp") == 0.6
      and ls.fitting_weight("Hanging Lamp") == 1.5)
check("L22b weights: a candelabrum outshines a candle stand",
      ls.fitting_weight("Candelabrum") == 3.0
      and ls.fitting_weight("Candle Stand") == 1.5
      and ls.fitting_weight("Oak Chest") == 0.0)
check("L23 the level ladder: pitch < dark < dim < lit < bright",
      [ls.level_of(s) for s in (0.0, 0.5, 1.5, 4.0, 7.0)]
      == ["pitch", "dark", "dim", "lit", "bright"])
check("L23b at_least reads the ladder",
      ls.at_least("lit", "dim") and not ls.at_least("dark", "dim")
      and not ls.at_least("nonsense", "pitch"))

# The sneak dice read a LEVEL now: it replaces the hour clause, None keeps
# the old numbers exactly, a light in the sneaker's hand is a beacon.
p_old = sneak_state.sight_chance(obs, (), 23)
p_none = sneak_state.sight_chance(obs, (), 23, room_level=None)
check("L24 room_level=None keeps today's numbers exactly", p_old == p_none)
p_bright = sneak_state.sight_chance(obs, (), 23, room_level="bright")
p_pitch = sneak_state.sight_chance(obs, (), 23, room_level="pitch")
check("L24b a bright room beats a pitch one, even at the old small hours",
      p_bright > p_pitch, f"bright={p_bright:.3f} pitch={p_pitch:.3f}")
p_day_dark = sneak_state.sight_chance(obs, (), 12, room_level="dark")
p_day_none = sneak_state.sight_chance(obs, (), 12)
check("L24c the level replaces the hour: a dark room at noon hides you",
      p_day_dark < p_day_none,
      f"dark@noon={p_day_dark:.3f} old@noon={p_day_none:.3f}")
p_beacon = sneak_state.sight_chance(obs, (), 23, room_level="dim",
                                    sneaker_light=True)
p_dim = sneak_state.sight_chance(obs, (), 23, room_level="dim")
check("L24d a flame in the sneaker's own hand gives them away",
      p_beacon > p_dim, f"beacon={p_beacon:.3f} dim={p_dim:.3f}")

# The two prompt lines a soul has always heard are kept word for word.
check("L25 the old two strings survive unchanged",
      ls.describe_light(conn, lit_room[0] if lit_room else None, night=True)
      in (ls._LINE_NIGHT_LIT, ls._LINE_FULL_DARK))
check("L25b the level-aware reading says nothing for a lit room by day",
      ls.describe_light(conn, None, level="lit",
                        date=__import__("datetime").date(1066, 6, 21),
                        minute=12 * 60) is None)
check("L25c ...and speaks for a pitch room at night",
      ls.describe_light(conn, None, level="pitch",
                        date=__import__("datetime").date(1066, 12, 21),
                        minute=23 * 60) == ls._LINE_FULL_DARK)

# --- L27: WHAT a soul carries is the ONE rule the room is scored with --------
# (WP-WIRE: the /api/room roster's `carries_light` reads presence_carries, and
# room_light's presence term is presence_carries weighed.)
_dark_hall = {"dark": True, "outdoor": False, "cls": "hall"}
_dark_passage = {"dark": True, "outdoor": False, "cls": "passage"}
_dark_court = {"dark": True, "outdoor": True, "cls": "common"}
_dark_chamber = {"dark": True, "outdoor": False, "cls": "chamber"}
_day_hall = {"dark": False, "outdoor": False, "cls": "hall"}
_awake = {"cid": "x", "awake": True, "sneaking": False, "on_watch": False}
_guard = dict(_awake, on_watch=True)
for base, occ, want, why in (
        (_dark_hall, _awake, "candle", "an awake soul in a dark hall"),
        (_dark_passage, _awake, "candle", "...in a dark passage"),
        (_dark_court, _awake, "candle", "...out of doors after dark"),
        (_dark_chamber, _awake, None, "...but not one who stays in a chamber"),
        (_dark_chamber, _guard, "torch", "a guard on watch, anywhere"),
        (_day_hall, _guard, None, "nobody carries a light by day"),
        (_dark_hall, dict(_awake, awake=False), None, "a sleeper carries none"),
        (_dark_hall, dict(_awake, sneaking=True), None, "a sneak carries none")):
    got = ls.presence_carries(base, occ)
    check(f"L27 presence_carries: {why}", got == want, f"got {got!r}")
    check(f"L27b presence_light weighs the same answer ({why})",
          ls.presence_light(base, occ) == ls.PRESENCE_WEIGHTS.get(want, 0.0))
check("L27c the room's presence term is the carried light's weight",
      ls.with_presence({"score": 0.1, "level": "pitch", "lit": {}, "dark": True,
                        "outdoor": False, "cls": "hall"},
                       [_awake])["carried"] == 1.5)

# --- L28: a hand on a fitting that is not there says so ----------------------
_gen = ls.cache_generation()
check("L28 set_asset_lit on a missing fitting returns False",
      ls.set_asset_lit(conn, "no_such_fitting_light_probe", True) is False)
check("L28b ...and drops no cache for it", ls.cache_generation() == _gen)

# --- L29: a guard on watch looks round his dark post by his own torch -------
# (code review A3) `_can_see_in` asked `_own_light` without the seeker's
# roster entry or the hour, so `on_watch` was never true and a guard in a
# dark chamber-class post was blind. The room's BASE light is seeded into the
# rung's own cache (a pitch chamber), so only the seeker's flame is judged.
import datetime as _dt  # noqa: E402
from db import schedule_model as _sm  # noqa: E402
_guard_cid = "probe-guard-l27"
_mw = _dt.date(1066, 12, 21)
_hr = next(h for h in range(24)
           if _sm._on_watch(_guard_cid, h) and world_clock.is_dark(_mw, h * 60 + 30))
_now = _mw.toordinal() * 1440 + _hr * 60 + 30
_room = "probe-room-l27"


def _seed_pitch():
    ie._LIGHT_CACHE.clear()
    ie._LIGHT_CACHE["__gen__"] = ls.cache_generation()
    ie._LIGHT_CACHE[(_room, _now // 5)] = {
        "score": 0.0, "level": "pitch", "fixtures": 0.0, "daylight": 0.0,
        "moon": 0.0, "carried": 0.0, "cls": "chamber", "aperture": 0.6,
        "outdoor": False, "dark": True, "lit": {}}


_seed_pitch()
check("L29 a guard on watch sees in a pitch post by his own torch",
      ie._can_see_in(conn, _room, _now, _guard_cid,
                     {"cid": _guard_cid, "role_key": "guard"}),
      f"hour {_hr}")
_seed_pitch()
check("L29b without his roster entry he is judged off watch (the old blind)",
      not ie._can_see_in(conn, _room, _now, _guard_cid))
_seed_pitch()
check("L29c a chambermaid in the same pitch chamber carries nothing",
      not ie._can_see_in(conn, _room, _now, "probe-maid-l27",
                         {"cid": "probe-maid-l27", "role_key": "chambermaid"}))
ie._LIGHT_CACHE.clear()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
