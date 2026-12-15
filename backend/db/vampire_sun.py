"""vampire_sun.py — the sun on a vampire (vampires epic V1).

A vampire OUTDOORS in DAYLIGHT takes the `Sun-sick` illness temp trait. It
lasts SUN_SICK_MIN past the last hour it was caught in the sun, so it is
refreshed while the exposure goes on and wears off a few hours after the soul
is back indoors or the sun is down.

Two rules live here, and both read world_clock's sun (pure on the date):

  * `sun_up(date, minute)` — the sun is UP (full daylight, sunrise to
    sunset). This is what sickens.
  * `sun_in_hour(day_key, hour)` — ANY daylight touches this hour, civil
    twilight included. The castle schedule (schedule_model.castle_room_target,
    R13) keeps a vampire indoors by this wider test, so a soul who follows its
    schedule is never caught out.

OUTDOORS is the open sky as deed_menu.ground_of reads it (mirrored here so
this module leans on nothing under edit): any node that is not a Room or a
Structure (a street, the fort's grounds, the road), a camp or the riding
column, or an open-air room (light_state.room_aperture: a courtyard, the
battlements, a garden). A soul in a travelling party is on the road.

WHO IS CHECKED. NPCs only where the live world has put them — the castle pass
and the grounds' street life write `locations` (main.character_locations);
an unobserved soul is not simulated and so is not sun-struck. The PLAYER
always: their live position, else their LOCATED_IN edge. The player's temp
traits never tick in tick_temp_traits (it skips the Player), but every reader
filters by `until_min`, so an applied Sun-sick simply reads as over once its
time is up.

`sun_check` is called on every clock stride (tick_engine._schedule_pass) and
does its work once per game hour (a module cursor; `force=True` for probes).
"""
import datetime as _dt
import json

import world_clock

SUN_SICK = "Sun-sick"
SUN_SICK_MIN = 240            # four hours past the last hour in the sun
SUN_SICK_SOURCE = "sun"
SUNBURN_HP_PER_HOUR = 2
SUNBURN_DEATH_CAUSE = "burned by the sun"

# Cloud cover / precipitation / thick fog that shield a vampire from direct sun.
SUN_BLOCKED_SKIES = frozenset({"overcast", "rain", "snow"})
SUN_COVER_CUTOFF = 0.70
SUN_FOG_CUTOFF = 0.60

# ORCHESTRATOR TEXT — the temp card's ailment detail for Sun-sick (it rides
# the card as temp_traits_engine renders `detail`). Minimal factual
# placeholder; the orchestrator writes the real line.
SUN_SICK_DETAIL = "flushed and faint after the daylight"
# ORCHESTRATOR TEXT — the second-person card for the trait itself, for
# soul.TEMP_TRAIT_DESCRIPTIONS_YOU (soul.py is not this builder's; until it is
# wired there the card falls back to the bare name). Placeholder.
SUN_SICK_DESC_YOU = ("Sun-sick (The daylight has sickened you: your skin "
                     "stings and burns, your head swims, and you ache for "
                     "the dark.)")

_LAST_HOUR = {"h": None}


# ---------------------------------------------------------------------------
# the sun
# ---------------------------------------------------------------------------

def _date_of(day_key):
    """A date for world_clock, from a date, a datetime or an ISO day key.
    Anything else (a probe's "day") is None — world_clock's fallback date."""
    if isinstance(day_key, _dt.datetime):
        return day_key.date()
    if isinstance(day_key, _dt.date):
        return day_key
    if isinstance(day_key, str):
        try:
            return _dt.date.fromisoformat(day_key.split("T")[0])
        except ValueError:
            return None
    return None


def sun_up(date, minute):
    """Full daylight at this minute of this date: the sun is up."""
    return world_clock.daylight(_date_of(date), int(minute) % 1440) >= 1.0


def sky_sheltered(conn, node_id, now_min=None):
    """True when cloud cover, precipitation, or thick fog shields `node_id` from
    direct sunlight (`db/weather.py:weather_at`). Falls back to False (clear) on
    missing `node_id`, unseeded weather, or any read failure."""
    if conn is None or not node_id:
        return False
    try:
        from db import weather as _weather
        minute = None if now_min is None else int(now_min) % 1440
        w = _weather.weather_at(conn, node_id=node_id, minute=minute)
        if not isinstance(w, dict):
            return False
        sky = str(w.get("sky") or "clear").lower()
        if sky in SUN_BLOCKED_SKIES:
            return True
        if float(w.get("cover") or 0.0) >= SUN_COVER_CUTOFF:
            return True
        if float(w.get("fog") or 0.0) >= SUN_FOG_CUTOFF:
            return True
    except Exception as exc:
        print(f"[sun] weather check skipped ({node_id}): {exc}")
    return False


def sun_in_hour(day_key, hour):
    """Does any daylight (civil twilight included) touch this hour? Daylight
    is continuous and non-zero from civil dawn to civil dusk, so the hour's
    two ends answer for the whole of it. Pure."""
    d = _date_of(day_key)
    h = int(hour) % 24
    return (world_clock.daylight(d, h * 60) > 0.0
            or world_clock.daylight(d, h * 60 + 59) > 0.0)


# ---------------------------------------------------------------------------
# the open sky
# ---------------------------------------------------------------------------

_OPEN_SKY_CACHE = {}
_OPEN_SKY_MAX = 8192


def _open_sky_cache_for(conn):
    d = getattr(conn, "__dict__", None)
    if isinstance(d, dict):
        c = d.get("_sov_open_sky")
        if c is None:
            c = {}
            d["_sov_open_sky"] = c
        return c
    return _OPEN_SKY_CACHE


def clear_open_sky_cache(conn=None):
    _OPEN_SKY_CACHE.clear()
    if conn is not None:
        d = getattr(conn, "__dict__", None)
        if isinstance(d, dict):
            d.pop("_sov_open_sky", None)


def open_sky(conn, node_id):
    """True when a body at this LocationNode stands under the open sky
    (mirrors deed_menu.ground_of's `outdoors`). Cached per Connection instance
    since LocationNode type/room_role/z_level are static after creation."""
    if not node_id:
        return False
    cache = _open_sky_cache_for(conn)
    key = str(node_id) if cache is not _OPEN_SKY_CACHE else (id(conn), str(node_id))
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob, l.z_level",
            {"id": node_id})
        if not res.has_next():
            return False
        typ, blob, z = res.get_next()
    except Exception:
        return False
    if typ == "Structure":
        ans = False
    elif typ != "Room":
        ans = True
    else:
        try:
            b = json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
        except (TypeError, ValueError):
            b = {}
        if not isinstance(b, dict):
            b = {}
        role = b.get("room_role") or None
        if role in ("column", "camp"):
            ans = True
        else:
            try:
                from db import light_state
                style = b.get("style") if isinstance(b.get("style"), dict) else {}
                ans = bool(light_state.room_aperture(
                    role, style.get("kind") or None, z if z is not None else 0)[1])
            except Exception:
                return False
    if len(cache) >= _OPEN_SKY_MAX:
        cache.clear()
    cache[key] = ans
    return ans


def sky_status(conn, room_id, now_min):
    """Sky exposure summary for a vampire's HUD sky plaque (authoritative
    backend weather + aperture, independent of client VFX toggles)."""
    now_i = int(now_min or 0)
    day = _dt.date.fromordinal(max(1, now_i // 1440))
    is_open = bool(open_sky(conn, room_id))
    is_sun = bool(sun_up(day, now_i % 1440))
    is_sheltered = bool(sky_sheltered(conn, room_id, now_i)) if (conn is not None and room_id) else False
    return {
        "open_sky": is_open,
        "sun_up": is_sun,
        "sky_sheltered": is_sheltered,
        "exposed": bool(is_open and is_sun and not is_sheltered),
    }


# ---------------------------------------------------------------------------
# the check
# ---------------------------------------------------------------------------

def due(now_min):
    """Has this game hour not been checked yet? (The stride-level caller
    asks before it pays for anything.)"""
    return _LAST_HOUR["h"] != int(now_min) // 60


def _live_locations():
    import sys
    m = sys.modules.get("main") or sys.modules.get("__main__")
    locs = getattr(m, "character_locations", None) if m else None
    return locs if isinstance(locs, dict) else {}


def _located_in(conn, cid):
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        return res.get_next()[0] if res.has_next() else None
    except Exception:
        return None


def sun_check(conn, now_min, locations=None, travelling=None, force=False):
    """Sicken every vampire caught under the open sky while the sun is up.

    now_min: the ABSOLUTE game minute (ordinal * 1440 + minute of day).
    locations: {cid: node id} — the live positions (default: main's
      character_locations). NPCs are judged only from here.
    travelling: cids riding in a journey party (on the road, outdoors).
    force: skip the once-an-hour cursor (probes).

    Returns the list of cids made (or kept) Sun-sick this call."""
    now_min = int(now_min)
    hour_abs = now_min // 60
    if not force and _LAST_HOUR["h"] == hour_abs:
        return []
    _LAST_HOUR["h"] = hour_abs
    day = _dt.date.fromordinal(max(1, now_min // 1440))
    if not sun_up(day, now_min % 1440):
        return []
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE 'Vampire' IN c.hidden_traits "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, 'Player' IN c.roles ORDER BY c.id")
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[sun] check skipped: {exc}")
        return []
    _PULSE_ROWS["hour"], _PULSE_ROWS["rows"] = hour_abs, list(rows)
    return _strike(conn, rows, now_min, locations, travelling,
                   force_burn=bool(force))


def _apply_sunburn(conn, cid, name, now_min, locations=None,
                   hp_loss=SUNBURN_HP_PER_HOUR):
    """Deal slow direct-sunburn HP damage; route lethal 0 HP through death_engine."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 100), "
            "coalesce(c.is_dead, false)", {"id": cid})
        if not res.has_next():
            return
        cur_hp, is_dead = res.get_next()
        if is_dead:
            return
        new_hp = max(0, int(cur_hp if cur_hp is not None else 100) - int(hp_loss))
        conn.execute("MATCH (c:Character {id: $id}) SET c.health = $h",
                     {"id": cid, "h": new_hp})
        if new_hp <= 0:
            from db import death_engine as _de_sun
            _de_sun.kill(conn, cid, SUNBURN_DEATH_CAUSE,
                         at_minute=int(now_min), locations=locations)
            print(f"[sun] {name or cid[:8]} perished ({SUNBURN_DEATH_CAUSE})")
    except Exception as exc:
        print(f"[sun] sunburn skipped for {cid}: {exc}")


def _strike(conn, rows, now_min, locations, travelling, min_gap=0,
            force_burn=False):
    """The per-vampire test (sun_check's and pulse_check's one body): under
    the open sky (or on the road) -> Sun-sick + slow -2 HP/hr sunburn."""
    if not rows:
        return []
    if locations is None:
        locations = _live_locations()
    travelling = set(travelling or ())
    from db import temp_traits_engine as _tte
    struck = []
    sheltered_cache = {}
    for cid, name, is_player in rows:
        if min_gap and now_min - _STRUCK_AT.get(cid, -10**9) < min_gap:
            continue
        node = locations.get(cid)
        if node is None and is_player:
            node = _located_in(conn, cid)
        if node is None and cid not in travelling:
            continue   # unobserved: not simulated, not sun-struck
        if cid not in travelling and not open_sky(conn, node):
            continue
        if node:
            sheltered = sheltered_cache.get(node)
            if sheltered is None:
                sheltered = sky_sheltered(conn, node, now_min)
                sheltered_cache[node] = sheltered
            if sheltered:
                continue
        if _tte.add_temp_trait(conn, cid, SUN_SICK, SUN_SICK_MIN, now_min,
                               source=SUN_SICK_SOURCE, detail=SUN_SICK_DETAIL):
            struck.append(cid)
            _STRUCK_AT[cid] = now_min
            last_b = _BURNED_AT.get(cid, -10**9)
            if force_burn or now_min < last_b or (now_min - last_b) >= 60:
                _apply_sunburn(conn, cid, name, now_min, locations=locations)
                _BURNED_AT[cid] = now_min
            print(f"[sun] {name or cid[:8]} is sun-sick "
                  f"({'on the road' if cid in travelling else node})")
    return struck


# THE PULSE (live run of 2026-09-29: a vampire outdoors 15:00-15:45 escaped
# the once-an-hour check, which looks only at the landing minute). The idle
# pump calls pulse_check on every tick and pulse; it re-reads the vampire
# list at most once a game hour (sun_check refreshes it too), pays nothing
# when the sun is down or there are no vampires, reads only the live
# locations, and re-strikes a soul at most every PULSE_GAP_MIN game minutes.
PULSE_GAP_MIN = 15
_PULSE_ROWS = {"hour": None, "rows": None}
_STRUCK_AT = {}
_BURNED_AT = {}


def reset_cursors():
    """Clear per-session sun/burn throttle caches on world switch or reload."""
    _LAST_HOUR["h"] = None
    _PULSE_ROWS["hour"] = None
    _PULSE_ROWS["rows"] = None
    _STRUCK_AT.clear()
    _BURNED_AT.clear()


def pulse_check(conn, now_min, locations=None, travelling=None):
    """Between the hourly checks: any vampire the live world has out under
    the sun NOW is Sun-sick. The hourly sun_check stays as it is. Returns the
    cids struck this call."""
    now_min = int(now_min)
    day = _dt.date.fromordinal(max(1, now_min // 1440))
    if not sun_up(day, now_min % 1440):
        return []
    hour_abs = now_min // 60
    if _PULSE_ROWS["hour"] != hour_abs or _PULSE_ROWS["rows"] is None:
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE 'Vampire' IN c.hidden_traits "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, 'Player' IN c.roles ORDER BY c.id")
            rows = []
            while res.has_next():
                rows.append(res.get_next())
        except Exception as exc:
            print(f"[sun] pulse check skipped: {exc}")
            return []
        _PULSE_ROWS["hour"], _PULSE_ROWS["rows"] = hour_abs, rows
    rows = _PULSE_ROWS["rows"]
    if not rows:
        return []
    if travelling is None:
        try:
            import tick_engine as _te
            from db.journey_runtime import travelling_cids
            travelling = travelling_cids(_te._load_journeys())
        except Exception:
            travelling = set()
    return _strike(conn, rows, now_min, locations, travelling,
                   min_gap=PULSE_GAP_MIN)
