"""
Sneak mode — hidden movement, and the senses that defeat it.

A character who sneaks is withheld from rosters until someone earns the
sight of them. Detection is the drama engine's dice: every roll is a keyed
h01 hash — same minute, same pair, same answer — bucketed to 15 game-minutes
so exposure scales with TIME, never with how often the engine happens to
tick. Sight (same room) breaks a sneak outright; hearing (adjacent rooms)
only breeds suspicion, and only where the schedule says nobody should be —
a noise in the kitchen at noon is nothing, a noise in the armoury at
midnight is everything.

State follows the house patterns:
  - Toggled sneaks persist in GameState.sneaks JSON (the poses/journeys
    pattern) — {cid: {"since": abs_min, "room": room_id}}.
  - NPCs on live SECRET drama beats project as sneaking for the beat window
    (pure function, the live_staged_cids pattern) — nothing to clear.
  - Suspicion, movement deltas and the pending caught-challenge live in
    module dicts (the door_locks._door_grants pattern): definitionally
    live-only; catch-up owes nothing (long Waits auto-break sneak instead).
"""
import json
import math

from db import captain
from db.drama_engine import (
    h01, now_abs, date_of_abs, _one, _rows, _row_to_ev, _recent_events,
    mark_event_seen, event_seen, _witness_memory, _set_state,
)

# Beats whose participants move like thieves while the beat is live.
SNEAKY_TEMPLATES = {
    "tryst", "love_letter", "secret_rite", "cook_books",
    "plot_procure", "plot_rehearse", "plot_attempt", "sabotage_beat",
}

# Roles whose word carries a formal challenge (vs a servant's startled gossip).
STERN_ROLES = {"guard", "guard_sergeant", "household_knight", "marshal",
               "porter", "steward"}

SIGHT_BUCKET_MIN = 15          # one sight roll per shared quarter-hour
SUSPICION_HOLD_MIN = 60        # a heard noise sharpens eyes for an hour
LONG_WAIT_BREAK_MIN = 180      # you cannot skulk through half a day

# ---------------------------------------------------------------------------
# Live-only working state (the _door_grants pattern).
# ---------------------------------------------------------------------------
_suspicion = {}        # (listener_cid, sneaker_cid) -> alert-until abs_minute
_last_rooms = {}       # sneaker cid -> room_id at the previous pass
# The player's caught-challenges awaiting the next /api/room, oldest first
# (a list, so two catches in one tick are not lost — Crimes & Punishment C0).
# Read and write it only through the functions below.
_pending = []
_dev_visible = set()   # probe override: cids visible to the player regardless

_expected_cache = {}   # (fort_id, day_key, hour) -> set(room_ids)


# ---------------------------------------------------------------------------
# Store (mirrors pose_store).
# ---------------------------------------------------------------------------

def ensure_column(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_sneak_state"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD sneaks STRING DEFAULT ''")
        print("Added GameState.sneaks column.")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_sneak_state"] = True


def _load(conn):
    res = conn.execute("MATCH (g:GameState) RETURN g.sneaks")
    if res.has_next():
        raw = res.get_next()[0]
        try:
            return json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _save(conn, sneaks):
    conn.execute("MATCH (g:GameState) SET g.sneaks = $s",
                 {"s": json.dumps(sneaks)})


def is_sneaking(conn, cid):
    """Toggled sneak only — beat-driven sneaking is projected, not stored."""
    try:
        return cid in _load(conn)
    except Exception:
        return False


def clear_sneaking(conn, cid, reason="manual"):
    sneaks = _load(conn)
    if cid not in sneaks:
        return False
    del sneaks[cid]
    _save(conn, sneaks)
    _dev_visible.discard(cid)
    return True


def set_sneaking(conn, cid, now_min, observers=(), room_id=None):
    """Slip into a skulk — if the room allows it. Any awake co-present
    observer gets an entry-grade roll to notice the attempt; success is a
    SOFT refusal (no event, no rumor — the moment simply never came).
    `room_id`: the room the sneaker stands in, whose light the dice read
    (None keeps the old hour-only numbers)."""
    sneaks = _load(conn)
    if cid in sneaks:
        return {"sneaking": True, "narration": None}
    hour = (now_min % 1440) // 60
    sneaker_traits = _traits_of(conn, cid)
    beacon = _player_beacon(conn, cid) if observers else False
    for obs in observers:
        state = obs.get("_state") or {"asleep": False, "on_watch": False,
                                      "traits": obs.get("traits", set())}
        p = sight_chance(state, sneaker_traits, hour, entry=True,
                         room_level=room_level_for(conn, room_id, now_min,
                                                   state, obs.get("cid")),
                         sneaker_light=beacon)
        if h01(f"sneakstart|{obs['cid']}|{cid}|{now_min}") < p:
            who = obs.get("shown_name") or obs.get("name") or "someone"
            return {"sneaking": False,
                    "narration": f"{who} is watching — no moment comes to slip away."}
    sneaks[cid] = {"since": int(now_min), "room": None}
    _save(conn, sneaks)
    return {"sneaking": True, "narration": None}


# ---------------------------------------------------------------------------
# Projection: who is sneaking right now (toggles + live secret beats).
# ---------------------------------------------------------------------------

def _beat_sneakers(conn, fort_id):
    """{cid: {"template", "event_id", "room", "partner"}} for cast of live
    secret beats. Pure function of the clock — the live_staged_cids pattern."""
    from datetime import timedelta
    t = now_abs(conn)
    out = {}
    try:
        rows = _recent_events(conn, fort_id, date_of_abs(t) - timedelta(days=1))
    except Exception:
        return out
    for row in rows:
        ev = _row_to_ev(row)
        if ev["type"] != "drama_beat" or ev["state"] != "scheduled":
            continue
        if ev["template_key"] not in SNEAKY_TEMPLATES:
            continue
        if not (ev["abs_minute"] <= t < ev["abs_minute"] + ev["duration_min"]):
            continue
        cast = [c for c in (ev["subject_id"], ev["target_id"]) if c]
        for cid in cast:
            out[cid] = {"template": ev["template_key"], "event_id": ev["id"],
                        "room": ev["room_id"],
                        "partner": next((o for o in cast if o != cid), None)}
    return out


def sneaking_now(conn, fort_id=None):
    """{cid: {"since", "source", "template", "event_id", "partner"}} — the
    union of toggled sneaks and live secret-beat cast."""
    out = {}
    for cid, rec in _load(conn).items():
        out[cid] = {"since": rec.get("since", 0), "source": "toggle",
                    "template": None, "event_id": None, "partner": None}
    if fort_id:
        for cid, rec in _beat_sneakers(conn, fort_id).items():
            out.setdefault(cid, {"since": 0, "source": "beat",
                                 "template": rec["template"],
                                 "event_id": rec["event_id"],
                                 "partner": rec["partner"]})
    return out


def visible_to(conn, observer_cid, sneaker_cid, fort_id=None, sneaks=None):
    """Can this observer perceive this character right now?  True for anyone
    not sneaking. A toggled sneak hides from EVERYONE until it breaks
    (detection breaks it globally — the two-valued spec). A beat sneak is
    visible to their scene partner and to anyone already pinned as knowing
    the driving event."""
    if observer_cid == sneaker_cid:
        return True
    if sneaker_cid in _dev_visible and observer_cid.startswith("player"):
        return True
    if sneaks is None:
        sneaks = sneaking_now(conn, fort_id)
    rec = sneaks.get(sneaker_cid)
    if not rec:
        return True
    if rec["source"] == "toggle":
        return _dev_visible_to(observer_cid, sneaker_cid)
    if rec["partner"] == observer_cid:
        return True
    if rec["event_id"] and event_seen(conn, observer_cid, rec["event_id"]):
        return True
    return _dev_visible_to(observer_cid, sneaker_cid)


def _dev_visible_to(observer_cid, sneaker_cid):
    # Probe/dev override only ever grants the player's sight.
    return sneaker_cid in _dev_visible


def hidden_from(conn, observer_cid, sneaker_cid, fort_id=None, sneaks=None):
    return not visible_to(conn, observer_cid, sneaker_cid, fort_id, sneaks=sneaks)


# ---------------------------------------------------------------------------
# Expected occupancy — the schedule oracle, inverted. A room is "expected"
# at an hour if anyone's INNOCENT schedule targets it (no drama overrides:
# secret staging must not launder its own noise).
# ---------------------------------------------------------------------------

def _is_fort_node(conn, node_id):
    """True when `node_id` is a Fortification/Fort node (df415cf guard: never
    pass a Settlement/Village into castle pool or fort roster loaders)."""
    if not node_id or conn is None:
        return False
    try:
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                   {"id": str(node_id)})
        return bool(row and row[0] in ("Fortification", "Fort"))
    except Exception:
        return False


def _expected_rooms(conn, fort_id, hour, day_key):
    key = (fort_id, day_key, int(hour))
    if key in _expected_cache:
        return _expected_cache[key]
    if not _is_fort_node(conn, fort_id):
        if len(_expected_cache) > 512:
            _expected_cache.clear()
        _expected_cache[key] = None
        return None
    from db.schedule_model import build_castle_pools, castle_room_target
    from db import drama_engine
    rooms = set()
    try:
        pools, chambers = build_castle_pools(conn, fort_id)
        roster = drama_engine._load_roster(conn, fort_id)
        for m in roster:
            r = castle_room_target(m["cid"], m["role_key"], int(hour), day_key,
                                   pools, chambers, m["bed"], overrides=None)
            if r:
                rooms.add(r)
    except Exception:
        rooms = None  # oracle unavailable: treat everything as expected
    if len(_expected_cache) > 512:
        _expected_cache.clear()
    _expected_cache[key] = rooms
    return rooms


def expected_in_room(conn, fort_id, room_id, hour, day_key):
    """Is it unremarkable for someone to be in this room at this hour?
    Fail-open: if the oracle cannot answer, noise is unremarkable."""
    if not fort_id or not room_id:
        return True
    rooms = _expected_rooms(conn, fort_id, hour, day_key)
    if rooms is None:
        return True
    return room_id in rooms


# ---------------------------------------------------------------------------
# The dice.
# ---------------------------------------------------------------------------

# How much a room's LIGHT LEVEL (light_state.room_light) lets an eye catch a
# sneaker, and how much a light in the sneaker's own hand gives them away.
SIGHT_BY_LEVEL = {"bright": 1.0, "lit": 0.95, "dim": 0.75, "dark": 0.35,
                  "pitch": 0.15}
SNEAKER_LIGHT_BEACON = 1.6


def sight_chance(obs_state, sneaker_traits, hour, entry=False,
                 suspicious=False, room_lit=None, room_level=None,
                 sneaker_light=False):
    """Chance an observer spots a sneaker sharing their room — per 15-minute
    bucket, or once at the door-swing (entry).

    `room_level` (room lighting epic): the room's light level from
    light_state.room_light. When given it REPLACES the hour clause below —
    the light is the whole of what the hour ever stood for — and a sneaker
    carrying a lit light (`sneaker_light`) is a beacon. None keeps today's
    numbers exactly.

    `room_lit`: True, False, or None when the caller does not know. The night
    penalty below was a hardcoded `p *= 0.6  # candlelight` with NO CANDLE
    ANYWHERE BEHIND IT — a comment describing a light source the world did not
    model. It is real now: a lit room after dark is barely easier to hide in
    than by day, an unlit one is very much easier, and None keeps the old
    blanket number so no caller is broken by the new argument.
    """
    if obs_state.get("asleep"):
        return 0.0
    p = 0.22 if entry else 0.08
    if obs_state.get("on_watch"):
        p += 0.20
    if suspicious:
        p += 0.15
    if "Drunkard" in obs_state.get("traits", ()):
        p *= 0.6
    if room_level in SIGHT_BY_LEVEL:
        p *= SIGHT_BY_LEVEL[room_level]
        if sneaker_light:
            p *= SNEAKER_LIGHT_BEACON
    elif hour >= 22 or hour < 6:
        # The dateless fallback: the old thief's hour, for a caller that
        # cannot say how light the room is. Every live caller passes
        # `room_level` (room lighting epic, 2026-09-25).
        p *= 0.9 if room_lit is True else (0.35 if room_lit is False else 0.6)
    if {"Schemer", "Craven"} & set(sneaker_traits or ()):
        p *= 0.7  # practiced quiet
    return max(0.02, min(0.9, p))


def room_level_for(conn, room_id, now_min, observer_state=None,
                   observer_cid=None, carried=0.0):
    """The light level the sight dice read: light_state.room_light for the
    room the detection concerns, at `now_min`, with the OBSERVER's own
    presence light (a guard on watch carries a torch) — and, when the
    observer is the PLAYER, the light in his own hand (`carried`, see
    _player_carried). None if it cannot be told — sight_chance then keeps
    its old numbers."""
    if not room_id:
        return None
    try:
        import world_clock
        from db import light_state
        d, m = world_clock.split_tick(now_min)
        occ = None
        if observer_state is not None:
            occ = [{"cid": observer_cid,
                    "awake": not observer_state.get("asleep"),
                    "sneaking": False,
                    "on_watch": bool(observer_state.get("on_watch"))}]
        carried = float(carried or 0.0)
        # A vampire looks as if by a candle only he can see (bugs/triaged/
        # 20261120-113843-vampires-should-get-night-vision): the weight goes
        # on the OBSERVER's side only — never the sneaker's beacon.
        if observer_cid and carried < 1.0:
            from db import vampire as _vamp
            if _vamp.is_vampire_cid(conn, observer_cid):
                carried = 1.0
        return light_state.room_light(conn, room_id, date=d, minute=m,
                                      occupants=occ,
                                      carried=carried)["level"]
    except Exception:
        return None


def _player_carried(conn, cid):
    """The light the PLAYER holds when he is the one LOOKING (code review
    C2): a lantern in his hand lights the room he searches, so he is not
    judged blind in it. 0.0 when he carries none or it cannot be told."""
    try:
        from db import light_kit
        return float(light_kit.carried_weight(conn, cid) or 0.0)
    except Exception:
        return 0.0


def _player_beacon(conn, cid, is_player=None):
    """The sight dice's `sneaker_light` when the PLAYER is the one being
    looked for: a lit light in his own hand gives him away (room lighting,
    WP-INV — db/light_kit.py is the one door for what he carries). False for
    anyone else, and whenever it cannot be told."""
    try:
        if is_player is None:
            is_player = _is_player(conn, cid)
        if not is_player:
            return False
        from db import light_kit
        return light_kit.carried_weight(conn, cid) > 0
    except Exception:
        return False


def hear_chance(obs_state, sneaker_traits):
    """Chance a listener in an ADJACENT room hears a sneaker moving."""
    p = 0.12
    if obs_state.get("on_watch"):
        p *= 1.5
    if obs_state.get("asleep"):
        p *= 0.3  # sleepers half-wake to footsteps
    if {"Schemer", "Craven"} & set(sneaker_traits or ()):
        p *= 0.6
    return max(0.02, min(0.6, p))


TOWN_WATCH_ROLES = frozenset({"watchman", "watch sergeant", "jailer"})


def is_town_watch(member):
    """Town watch / prison staff intentionally excluded from household
    ROLE_SYNONYMS (Knights II B0a / venue_life_probe C1)."""
    roles = (member or {}).get("roles") if isinstance(member, dict) else member
    return any(str(r).strip().lower() in TOWN_WATCH_ROLES for r in (roles or ()))


def _observer_state(member, hour, day_key):
    """Asleep / on-watch / traits, from the same oracle that moves people.
    The player observes as a plain awake body."""
    if member.get("role_key") == "__player__":
        return {"asleep": False, "on_watch": False, "traits": set()}
    from db.schedule_model import castle_activity, family_hour
    try:
        rk = member.get("role_key")
        if rk is None and is_town_watch(member):
            rk = "guard"
        if rk is None:
            _room, act = family_hour(hour, day_key)
        else:
            _room, act = castle_activity(rk, member["cid"],
                                         day_key, hour)
    except Exception:
        act = ""
    return {"asleep": act == "Asleep",
            "on_watch": act == "On watch",
            "traits": member.get("traits") or set()}


def _traits_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN c.visible_traits, c.hidden_traits", {"id": cid})
    if not row:
        return set()
    return set((row[0] or []) + (row[1] or []))


_adj_cache = {}


def clear_cache():
    """Invalidate the adjacency cache. Called when on-demand structure
    materialisation creates new rooms and CONNECTS_TO edges."""
    _adj_cache.clear()


def _adjacent_rooms(conn, room_id):
    """Adjacent rooms connected by doors/stairs (CONNECTS_TO edges).

    Cached in memory: doors do not move, and executing a Kuzu query per room
    visited in BFS turned cross-building navigation into an N+1 query storm.

    Sorted by id (bugs-1129c): Kuzu's RETURN DISTINCT hands the rows back in a
    different order in every process, so every BFS over this list
    (idle_engine._first_step, move_engine.room_path) broke ties between two
    equal-length ways at random - the same walk crossed the Great Hall in one
    session and the Courtyard in the next (hall_overflow_probe 2g flaked on
    it). One fixed order gives one way.
    """
    if not room_id:
        return []
    cached = _adj_cache.get(room_id)
    if cached is not None:
        return cached
    rows = _rows(
        conn,
        "MATCH (a:LocationNode {id: $rid})-[:CONNECTS_TO]-(b:LocationNode) "
        "WHERE b.type = 'Room' RETURN DISTINCT b.id", {"rid": room_id})
    res = sorted(r[0] for r in rows if r[0])
    _adj_cache[room_id] = res
    return res


def _is_suspicious(listener_cid, sneaker_cid, now_min):
    return _suspicion.get((listener_cid, sneaker_cid), -1) > now_min


def _expire_suspicion(now_min):
    stale = [k for k, until in _suspicion.items() if until <= now_min]
    for k in stale:
        del _suspicion[k]


def raise_suspicion(listener_cid, sneaker_cid, now_min,
                    hold_min=SUSPICION_HOLD_MIN):
    """Something is amiss: this soul's eyes are sharp against this sneaker
    for the next hour — the same store a heard noise feeds, read by every
    sight roll. The public door for other engines (room lighting, WP-NPCLIGHT:
    a guard on watch who finds a light put out on his post)."""
    if not listener_cid or not sneaker_cid or listener_cid == sneaker_cid:
        return
    key = (listener_cid, sneaker_cid)
    _suspicion[key] = max(_suspicion.get(key, -1),
                          int(now_min) + int(hold_min))


# ---------------------------------------------------------------------------
# Identification — does this witness know WHO they caught? Until the
# KNOWS_NAME layer ships this is "everyone knows the lord"; once it exists
# the same call answers from the graph. Fail-closed to identified: an
# unnamed catch is the disguise system's prize, never a default.
# ---------------------------------------------------------------------------

def wears_hood(conn, cid):
    """True if `cid` wears a hood, hooded cloak, or cowl with `hood_up` not
    explicitly False (reads outfit_store.load_outfit)."""
    if not cid:
        return False
    try:
        from db import outfit_store
        rec = outfit_store.load_outfit(conn, cid)
        if not rec or not isinstance(rec.get("worn"), dict):
            return False
        if rec.get("hood_up") is False:
            return False
        return bool(outfit_store.hood_state(rec["worn"])[1])
    except Exception:
        return False


def witness_identifies(conn, observer_cid, sneaker_cid, *, room_id=None,
                       now_min=None, room_level=None, sneaker_light=None,
                       ambush_behind=False, brief_glance=False,
                       escorted=False):
    if room_level is None and room_id is not None and now_min is not None:
        room_level = room_level_for(conn, room_id, now_min,
                                    observer_cid=observer_cid)
    beacon = False
    if room_level in ("dark", "pitch") and not escorted:
        beacon = (_player_beacon(conn, sneaker_cid)
                  if sneaker_light is None else bool(sneaker_light))
        if not beacon:
            return False
    if ((room_level == "dim" or (room_level in ("dark", "pitch") and not beacon)
         or ambush_behind) and not escorted):
        if wears_hood(conn, sneaker_cid):
            return False
    try:
        named = _one(conn,
                     "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                     "RETURN r LIMIT 1", {"a": observer_cid, "b": sneaker_cid})
        met = _one(conn,
                   "MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character {id: $b}) "
                   "RETURN r LIMIT 1", {"a": observer_cid, "b": sneaker_cid})
        return bool(named and met)
    except Exception:
        return True  # KNOWS_NAME not born yet: everyone knows the lord


def _with_hood_descriptor(desc, hooded):
    if not hooded or not desc:
        return desc
    low = desc.lower()
    if "hood" in low or "cowl" in low:
        return desc
    for prefix in ("a figure in ", "a half-dressed figure in "):
        if low.startswith(prefix):
            return "a hooded figure in " + desc[len(prefix):]
    if " in " in desc:
        return "a hooded figure in " + desc.split(" in ", 1)[1]
    return "a hooded figure"


def apparent_descriptor(conn, cid):
    """How an unknowing witness would describe this person — from their
    outfit if the wardrobe system has dressed them, else their clothing."""
    hooded = False
    try:
        from db import outfit_store
        rec = outfit_store.get_outfit(conn, cid)
        if rec:
            hooded = bool(rec.get("hood_up"))
            if rec.get("descriptor"):
                return _with_hood_descriptor(rec["descriptor"], hooded)
    except Exception:
        pass
    hooded = hooded or wears_hood(conn, cid)
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.clothing", {"id": cid})
    clothing = (row[0] or "").strip() if row else ""
    if clothing:
        # CUT AT A SEAM, NOT MID-WORD. A bare clothing[:60] announced a soul at
        # the door as "a figure in a simple linen kirtle of undyed grey wool,
        # cinched at the wa" — the page's own line to his lord, chopped in half
        # in front of the player. Take the first clause if there is one, and
        # failing that fall back to the last whole word inside the limit.
        desc = clothing.split(",")[0].strip() or clothing.strip()
        if len(desc) > 60:
            desc = desc[:60].rsplit(" ", 1)[0]
        return _with_hood_descriptor(f"a figure in {desc.rstrip('.,').lower()}", hooded)
    return "a hooded figure"


# ---------------------------------------------------------------------------
# The caught event — mirrors check_caught_lord: mechanical mint, no LLM.
# rumor_t0 stays 0 (state 'occurred' is inert to the advancement engine —
# "a perfect crime stays occurred") until the witness DECIDES to talk.
# ---------------------------------------------------------------------------

def _room_facts(conn, room_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.blob",
               {"id": room_id})
    name, role = "", None
    if row:
        name = row[0] or ""
        try:
            role = json.loads(row[1]).get("room_role") if row[1] else None
        except (TypeError, ValueError):
            role = None
    return name, role


def _is_home_fort(conn, cid, fort_id):
    return bool(_one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $c}) "
        "RETURN r.id LIMIT 1", {"f": fort_id, "c": cid}))


_CAUGHT_KINDS = {
    "sneaking": {
        "template": "caught_sneaking", "prefix": "sneak",
        "j_home": 4, "j_bad": 7,
        "memory": "I caught {a} creeping about the {room} — no honest errand moves like that.",
        "journal_known": "I was caught skulking — seen plainly, and by the wrong eyes.",
        "journal_unknown": "I was caught skulking — but they did not know my face.",
        "feed": "{who} catches you skulking — eyes lock across the {room}.",
    },
    "stealing": {
        "template": "caught_stealing", "prefix": "steal",
        "j_home": 6, "j_bad": 8,
        "memory": "I saw {a} take what was not theirs, there in the {room}, and pocket it quick.",
        "journal_known": "I was seen taking it. That look will not be forgotten.",
        "journal_unknown": "I was seen taking it — though not, I think, recognized.",
        "feed": "{who} sees your hand close over it — there is no unseeing that.",
    },
    "cheating": {
        # Venue gaming S2: loaded dice found out. Reuses caught_stealing's
        # template so gossip and drama rendering require no new grammar.
        "template": "caught_stealing", "prefix": "chea",
        "j_home": 6, "j_bad": 8,
        "memory": "I caught {a} playing with loaded dice in the {room}.",
        "journal_known": "I was caught with loaded dice, and known.",
        "journal_unknown": "I was caught with loaded dice — though not, I think, known.",
        "feed": "{who} sees the dice are loaded.",
    },
    "slaying": {
        # Justice M4: nobody looks away from murder — the caller starts the
        # rumor clock itself and raises the hue; the reaction pass is skipped.
        "template": "caught_slaying", "prefix": "slay",
        "j_home": 10, "j_bad": 10,
        "memory": "I saw {a} do murder in the {room}. I saw it done, and may I never see it again.",
        "journal_known": "I was SEEN. The blood was not yet cooled and their eyes were on me.",
        "journal_unknown": "Someone saw — but not, I think, my face.",
        "feed": "{who} sees the blade go in. A scream begins.",
    },
    "listening": {
        # The Stage M3: an ear at the door, found there. Rides the
        # caught_sneaking template so gossip rendering needs no new work.
        "template": "caught_sneaking", "prefix": "ear",
        "j_home": 5, "j_bad": 8,
        "memory": "I caught {a} with an ear pressed to the {room} door.",
        "journal_known": "I was caught listening at the door — seen plainly, and named.",
        "journal_unknown": "I was caught listening at a door — but they did not know my face.",
        "feed": "{who} finds you with your ear to the wood.",
    },
    "trespass": {
        # Doors epic WP3: walked into a private room the door refused on
        # manners alone ("Go in anyway" / "Slip in"). Milder than being
        # caught at theft. The 2026-09-28 rule ("no court case") was
        # reversed by the user on 2026-10-10 (Crimes & Punishment C4): the
        # catch records a trespass DEED, a crime when someone PRESSES it, the
        # lowest severity in the book, and the hue is never raised for it.
        # catch_sneaker mints no case here (mint_from_caught is for takings);
        # deeds.press does, when a witness or the owner brings it to court.
        # Rides the caught_sneaking template like 'listening' does.
        "template": "caught_sneaking", "prefix": "tres",
        "j_home": 3, "j_bad": 5,
        "memory": "I saw {a} walk into the {room} unbidden — a private room, and no leave asked.",
        "journal_known": "I went into a private room unbidden, and was seen doing it.",
        "journal_unknown": "I went into a private room unbidden — seen, though not, I think, known.",
        "feed": "{who} sees you come into the {room} unbidden.",
    },
    "biting": {
        # Vampires V5: a bite seen. crime_actions.bite is the only caller: it
        # raises the hue as murder does and mints the 'bite' case itself — it
        # knows the victim, which this mint does not. It also sets the event's
        # rumor clock, but NPC-to-NPC gossip is SHUT (drama_engine
        # RUMOR_TOPIC_ODDS, 2026-09-03): the witnesses know, the word door can
        # carry it to the lord, and nobody else learns it by the clock.
        # Its own template key (like caught_slaying, drama_engine has no
        # TEMPLATES entry for it yet; every rumor-path lookup there is .get()).
        "template": "caught_biting", "prefix": "bite",
        "j_home": 9, "j_bad": 10,
        "memory": "I saw {a} at someone's throat in the {room}, drinking their blood.",
        "journal_known": "I was seen at the throat. They know my face.",
        "journal_unknown": "I was seen at the throat — though not, I think, known.",
        "feed": "{who} sees you at the throat.",
    },
}

# The doom book's name for the wrong each catch is (justice M0: typed at the
# mint). A kind absent here is no crime — sneaking, listening. (Trespass is
# typed 'trespass' since C4: pressed, it is the doom book's lowest wrong.)
# "cheating" maps to "theft" for now (the doom book has no cheating crime
# until a later phase; the stake WAS taken).
_CRIME_OF_KIND = {"stealing": "theft", "biting": "bite", "cheating": "theft",
                  "trespass": "trespass"}


def catch_sneaker(conn, fort_id, sneaker_cid, sneaker_name, observer,
                  room_id, now_min, events_out, kind="sneaking",
                  item_id="", victim_id="", locations=None,
                  room_level=None, sneaker_light=None, weapon=None):
    """A sneaker (or a thief) is SEEN: mint the caught event, pin the
    witness, journal the player, break any sneak. The witness's in-the-moment
    answer (look away / challenge / confront) is decided later, at the next
    /api/room, by the witness-reaction pass — so no rumor clock yet."""
    from db.drama_engine import _event_exists
    from db import door_locks

    if not fort_id and room_id:
        try:
            from db import location_chain as _lc_cs
            fort_id = _fort_of_room(conn, room_id) or _lc_cs.place_of_location(conn, room_id) or ""
        except Exception:
            fort_id = ""
    spec = _CAUGHT_KINDS[kind]
    day = date_of_abs(now_min)
    ev_id = f"evw_{spec['prefix']}_{fort_id or ''}_{sneaker_cid}_{int(now_min)}"
    if _event_exists(conn, ev_id):
        return None, None

    # The thief's hour is the DARK (room lighting epic): civil dusk to civil
    # dawn for this date — a winter five o'clock is night, a June ten is not.
    import world_clock
    at_night = world_clock.is_dark_at(now_min)
    room_name, room_role = _room_facts(conn, room_id)
    private_room = room_role in getattr(door_locks, "BARRED_KINDS", set())
    own_castle = _is_home_fort(conn, sneaker_cid, fort_id) if fort_id else False
    juiciness = (spec["j_bad"] if (not own_castle or private_room or at_night)
                 else spec["j_home"])

    identified = witness_identifies(
        conn, observer["cid"], sneaker_cid,
        room_id=room_id, now_min=now_min,
        room_level=room_level, sneaker_light=sneaker_light,
        brief_glance=(kind in ("stealing", "cheating", "biting", "slaying")))
    a_name = sneaker_name if identified else apparent_descriptor(conn, sneaker_cid)

    # Crimes & Punishment C1 (H4): a catch records the deed and who saw it.
    _deed_id = None
    if kind in ("stealing", "cheating", "trespass", "slaying"):
        try:
            from db import deeds
            if kind == "slaying":
                # The catch comes BEFORE the blow (the witness glances
                # pre-kill), so the death deed does not exist yet: record it
                # here under the victim's one death id; the kill gate's own
                # record_death then finds it and adds nothing.
                if victim_id:
                    _deed_id = deeds.record(
                        conn, "murder", sneaker_cid, victim_id=victim_id,
                        place_id=room_id or "", fort_id=fort_id or "",
                        minute=now_min, deed_id=deeds.death_id(victim_id),
                        witnesses=[observer["cid"]] if identified else [])
                    if not identified and _deed_id:
                        deeds.learn(conn, observer["cid"], _deed_id,
                                    "saw_unknown", now_min)
            else:
                _mapped = {"stealing": "theft", "cheating": "cheating", "trespass": "trespass"}[kind]
                # WHO was wronged and WHAT was taken (the live test, 10-11:
                # a theft with no victim had no bot payee and no stake, and
                # with no object the court invented one). The pickpocket and
                # the dice pass a purse_<cid> item; an item's owner is the
                # OWNS_ITEM edge.
                _victim = victim_id or ""
                if not _victim and item_id:
                    if str(item_id).startswith("purse_"):
                        _victim = str(item_id)[len("purse_"):]
                    else:
                        _ow = _one(conn,
                                   "MATCH (o:Character)-[:OWNS_ITEM]->"
                                   "(i:ItemNode {id: $i}) RETURN o.id "
                                   "ORDER BY o.id LIMIT 1", {"i": item_id})
                        _victim = (_ow[0] if _ow else "") or ""
                _deed_id = deeds.record(
                    conn, _mapped, sneaker_cid,
                    victim_id=_victim,
                    place_id=room_id or "",
                    fort_id=fort_id or "",
                    minute=now_min,
                    ref_id=item_id or "",
                    witnesses=[observer["cid"]] if identified else [])
                if not identified and _deed_id:
                    deeds.learn(conn, observer["cid"], _deed_id, "saw_unknown", now_min)
                if _deed_id and kind in ("stealing", "cheating"):
                    # loaded dice leave the same live roster as a caught theft
                    # (the purse_<cid> item is dropped by lay: no real item)
                    try:
                        from db import case_trail
                        _here = [c for c, r in (locations or {}).items() if r == room_id]
                        case_trail.lay(
                            conn, _deed_id,
                            "caught_theft" if kind == "stealing" else "caught_cheat",
                            place=fort_id or "",
                            room=room_id or "", minute=now_min,
                            present=_here or [observer["cid"]],
                            keep=[sneaker_cid, observer["cid"], _victim],
                            items=[item_id] if item_id else [])
                    except Exception as exc:
                        print(f"[sneak_state] trail skipped: {exc}")
        except Exception as exc:
            _deed_id = None
            print(f"[deeds] catch deed skipped: {exc}")

    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_beat',
            fort_id: $fort, room_id: $room, room_name: $room_name,
            subject_id: $subj, target_id: '', thread_id: '',
            template_key: $tmpl, state: 'occurred',
            juiciness: $j, is_public: false, abs_minute: $abs,
            duration_min: 5, created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": ev_id, "descr": "Someone was caught at something furtive.",
         "fort": fort_id or "", "room": room_id, "room_name": room_name,
         "tmpl": spec["template"],
         "subj": sneaker_cid, "j": juiciness, "abs": int(now_min), "day": day,
         "detail": json.dumps({
             "cast": {"a": sneaker_cid, "a_name": a_name, "b": "", "b_name": ""},
             "flags": {"observer": observer["cid"], "at_night": at_night,
                       "private_room": bool(private_room),
                       "own_castle": bool(own_castle),
                       "identified": bool(identified),
                       # justice M0: the wrong is typed at the mint, so a
                       # later court needs no archaeology
                       "crime_kind": _CRIME_OF_KIND.get(kind, ""),
                       "item_id": item_id or ""}})})
    mark_event_seen(conn, observer["cid"], ev_id, now_min, "eyewitness")
    if kind in ("stealing", "cheating"):
        # The doom book (justice M0): a seen taking enters the roll — a
        # case against the thief if the witness knew the face, against
        # nobody (moot, but remembered) if not.
        try:
            from db import justice_engine
            justice_engine.mint_from_caught(
                conn, ev_id, sneaker_cid, observer["cid"], fort_id or "",
                now_min, identified, item_id=item_id, deed_id=_deed_id or "",
                room_id=room_id or "")
        except Exception as exc:
            print(f"[justice] theft case skipped: {exc}")
    _mem_tmpl = spec["memory"]
    _feed_tmpl = spec["feed"]
    if kind == "slaying" and weapon == "bite":
        _mem_tmpl = "I saw {a} at someone's throat in the {room}, draining the life out of them."
        _feed_tmpl = "{who} sees you at the throat — and the life drain away."
    if not observer.get("is_placeholder"):
        ev = {"id": ev_id, "abs_minute": int(now_min), "juiciness": juiciness,
              "subject_id": sneaker_cid if identified else "", "target_id": "",
              "room_id": room_id}
        _witness_memory(conn, ev, observer,
                        _mem_tmpl.format(a=a_name,
                                         room=room_name or "corridors"))

    is_player = _is_player(conn, sneaker_cid)
    # The witness's reaction context — built for ANY sneaker so an NPC catcher
    # can react through the idle engine too. `rival` is precomputed here (with
    # conn) so the reaction understudy needs no DB on the background slot.
    rec = {
        "event_id": ev_id, "observer": observer["cid"],
        "fort": fort_id or "",
        "observer_name": observer.get("name", ""),
        "sneaker": sneaker_cid, "sneaker_name": a_name,
        "room": room_id, "room_name": room_name,
        "minute": int(now_min), "identified": bool(identified),
        "own_castle": bool(own_castle), "private_room": bool(private_room),
        "at_night": at_night, "kind": kind, "is_player": bool(is_player),
        "rival": bool(_one(conn, "MATCH (a:Character {id: $a})-[r:IS_RIVAL]-"
                                 "(b:Character {id: $b}) RETURN r LIMIT 1",
                           {"a": observer["cid"], "b": sneaker_cid})),
        "stern": (observer.get("role_key") in STERN_ROLES
                  or observer.get("role_key") is None),
        "deed_id": _deed_id or "",
    }
    if is_player:
        try:
            import player_api
            player_api._write_player_memory(
                sneaker_cid,
                spec["journal_known"] if identified else spec["journal_unknown"],
                loc_id=room_id, about_id=observer["cid"],
                dedup_key=f"{ev_id}_caught")
        except Exception:
            pass
        _pending.append(rec)  # the player fast-path (surfaced at /api/room)

    clear_sneaking(conn, sneaker_cid, reason="detected")
    who = observer.get("shown_name") or observer.get("name") or "Someone"
    if is_player:
        events_out.insert(0, _feed_tmpl.format(who=who,
                                               room=room_name or "room"))
    return ev_id, rec


def pop_pending_challenge():
    """Pop the oldest waiting caught-challenge (FIFO) for the player.
    Returns the challenge dict, or None when no catch is waiting."""
    if _pending:
        return _pending.pop(0)
    return None


def peek_pending_challenge():
    """Look at the oldest waiting caught-challenge without removing it."""
    if _pending:
        return _pending[0]
    return None


def requeue_pending_challenge(rec):
    """Put a popped challenge back at the FRONT (it was not this caller's)."""
    if rec is not None:
        _pending.insert(0, rec)


def clear_pending_challenges():
    """Drop every waiting challenge (probes; a fresh world)."""
    _pending.clear()


def try_catch_on_entry(conn, fort_id, observer, room_id, now_min, events_out,
                       locations=None, roster=None):
    """An observer ARRIVING in a room gets the door-swing (entry-grade) roll to
    catch each sneaker standing there — the arrival hook NPCs lacked (they only
    ever rolled per-tick while standing). On the first catch: mint it, break the
    sneak, and return (sneaker_cid, rec). Else (None, None). Mirrors the sight
    half of detection_pass, but arrival-grade and a single roll."""
    try:
        sneaks = sneaking_now(conn, fort_id)
        obs_cid = observer.get("cid")
        if not sneaks or obs_cid in sneaks:
            return None, None  # nothing to catch, or a skulker (blind to peers)
        hour = (now_min % 1440) // 60
        day_key = date_of_abs(now_min).isoformat()
        state = _observer_state(observer, hour, day_key)
        if state.get("asleep"):
            return None, None
        locations = locations or {}
        by_cid = {m["cid"]: m for m in (roster or [])}
        fort = fort_id or _fort_of_room(conn, room_id)
        try:
            _wf = captain.watch_factor(conn, fort) if fort else 1.0
        except Exception:
            _wf = 1.0
        if _wf <= 0:
            _wf = 1.0
        for sneaker_cid, _rec in sorted(sneaks.items()):
            if sneaker_cid == obs_cid or locations.get(sneaker_cid) != room_id:
                continue
            sneaker_m = by_cid.get(sneaker_cid)
            sneaker_traits = (sneaker_m or {}).get("traits") \
                or _traits_of(conn, sneaker_cid)
            if sneaker_m and sneaker_m.get("name"):
                sneaker_name = sneaker_m["name"]
            else:
                nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": sneaker_cid})
                sneaker_name = (nrow[0] if nrow else None) or "someone"
            rl = room_level_for(conn, room_id, now_min, state, obs_cid)
            slight = _player_beacon(conn, sneaker_cid)
            p = sight_chance(state, sneaker_traits, hour, entry=True,
                             suspicious=_is_suspicious(obs_cid, sneaker_cid,
                                                       now_min),
                             room_level=rl,
                             sneaker_light=slight)
            p = (max(0.02, min(0.9, p / _wf)) if p > 0 else p)  # a zero stays zero (an observer who cannot see)
            if h01(f"sneakentry|{obs_cid}|{sneaker_cid}|{now_min}|{room_id}") < p:
                _ev, catch_rec = catch_sneaker(
                    conn, fort_id, sneaker_cid, sneaker_name, observer,
                    room_id, now_min, events_out,
                    room_level=rl, sneaker_light=slight)
                if catch_rec:
                    return sneaker_cid, catch_rec
        return None, None
    except Exception as exc:
        print(f"[sneak] entry catch skipped: {exc}")
        return None, None


def theft_witness_check(conn, fort_id, locations, player_id, room_id,
                        item_id, now_min, events_out, kind="stealing"):
    """Taking in company: unless the player is sneaking-hidden, every awake
    bystander gets an entry-grade glance at the taking hand. Returns the
    caught event id (and queues the witness reaction), or None if the hand
    was quicker than every eye."""
    try:
        sneaks = sneaking_now(conn, fort_id)
        if player_id in sneaks:
            return None  # genuinely quiet: that is what the skulk buys
        bystanders = [m for m in glance_roster(conn, locations, room_id)
                      if m["cid"] not in sneaks]
        if not bystanders:
            return None
        hour = (now_min % 1440) // 60
        day_key = date_of_abs(now_min).isoformat()
        traits = _traits_of(conn, player_id)
        pname = _player_member(conn, player_id)["name"]
        beacon = _player_beacon(conn, player_id, is_player=True)
        fort = fort_id or _fort_of_room(conn, room_id)
        try:
            _wf = captain.watch_factor(conn, fort) if fort else 1.0
        except Exception:
            _wf = 1.0
        if _wf <= 0:
            _wf = 1.0
        for obs in sorted(bystanders, key=lambda m: m["cid"]):
            state = _observer_state(obs, hour, day_key)
            rl = room_level_for(conn, room_id, now_min, state, obs["cid"])
            p = sight_chance(state, traits, hour, entry=True,
                             suspicious=_is_suspicious(obs["cid"], player_id, now_min),
                             room_level=rl,
                             sneaker_light=beacon)
            p = (max(0.02, min(0.9, p / _wf)) if p > 0 else p)  # a zero stays zero (an observer who cannot see)
            if h01(f"stealsee|{obs['cid']}|{player_id}|{now_min}|{item_id}") < p:
                ev_id, _rec = catch_sneaker(conn, fort_id, player_id, pname,
                                            obs, room_id, now_min, events_out,
                                            kind=kind, item_id=item_id,
                                            locations=locations,
                                            room_level=rl,
                                            sneaker_light=beacon)
                return ev_id
        return None
    except Exception as exc:
        print(f"[sneak] theft witness check skipped: {exc}")
        return None


def _fort_of_room(conn, room_id):
    """The Fortification at or above a node (Room, Structure, grounds, or
    estate Hamlet) through the one resolver (db/location_chain, non-strict:
    the grounds ARE the fort's jurisdiction — on-foot P3.6)."""
    from db import location_chain
    return location_chain.fort_of_location(conn, room_id)


def trespass_noticed(conn, player, room_id, from_room, now_min, locations,
                     events, sneaking=None, lord_id=None):
    """Who saw the lord walk into a private room he was refused on manners
    alone (doors epic WP3, the user's call 2026-09-28)?

    Observers are the awake souls in the room entered (eyeshot.who_sees —
    the sleepers are already out). Only that room: an adjoining room's
    people see a closed door, not who went through it.

      * Walking in OPENLY is not stealth — any awake occupant sees it.
      * SNEAKING, each observer rolls the player's sneak challenge exactly
        as the ear at the door does (act_engine._act_listen): tier 'hard'
        if anyone is on watch, else 'average'; full_failure = seen,
        partial_failure = a sound that sharpens their eyes for a while.

    Seen = catch_sneaker(kind='trespass'): the caught event, the witness's
    memory and rumor pin, the player's journal, the witness-reaction pass
    at /api/room. No court case. The room's owners are asked first — it is
    their privacy that was broken.

    Returns {"seen", "seen_by", "observer", "event_id"}. `sneaking` is the
    player's skulk as he went in (the caller reads it BEFORE the move: the
    door-swing roll inside move_player may already have caught and cleared
    it — then that catch stands and no second one is minted).

    A SOUL WHO WALKS IN UNBIDDEN (seek-trail, 2026-10-12): `player` may be any
    soul ({"id", "name"}) - an NPC seeker who opens the door nobody answered.
    Everything above holds for her (an NPC does not skulk, so she is seen
    openly by any awake soul inside); the caught deed names the room's owner
    as the one wronged. `lord_id` is the PLAYER as a watcher: when he stands
    in the room entered, he sees her come in - the deed is his to know, and a
    chronicle line goes to `events`. The player's own walk passes neither and
    behaves exactly as before."""
    from db import challenge, eyeshot
    pid = player["id"] if isinstance(player, dict) else player
    pname = (player.get("name") if isinstance(player, dict) else None) \
        or _player_member(conn, pid)["name"]
    out = {"seen": False, "seen_by": None, "observer": None,
           "event_id": None}
    _npc_actor = lord_id is not None or not _is_player(conn, pid)
    _caught_rec = None
    owners = []
    try:
        now_sneaking = is_sneaking(conn, pid)
        if sneaking is None:
            sneaking = now_sneaking
        if sneaking and not now_sneaking:
            # The door-swing (on_player_move) already caught him here.
            rec = peek_pending_challenge() or {}
            if rec.get("sneaker") == pid and rec.get("room") == room_id:
                try:
                    from db import door_locks
                    _shown = door_locks._shown_name(conn, pid,
                                                    rec.get("observer"))
                except Exception:
                    _shown = "someone"
                out.update(seen=True, seen_by=_shown,
                           observer=rec.get("observer"),
                           event_id=rec.get("event_id"))
                print(f"[trespass] {pname} -> {room_id} "
                      f"seen_by={out['seen_by'] or 'someone'} "
                      f"(door-swing, from {from_room})")
                return out

        watchers = eyeshot.who_sees(conn, room_id, pid, locations, now_min,
                                    include_player=False)
        hidden = set(_load(conn))
        members = {m["cid"]: m for m in roster_for_rooms(
            conn, locations, {room_id})}
        name, _role = _room_facts(conn, room_id)
        owners = []
        try:
            from db import door_locks
            _row = door_locks._room_row(conn, room_id)
            owners = [c for c in ((_row or {}).get("blob") or {})
                      .get("owner_cids") or [] if c]
        except Exception:
            owners = []
        watchers = [w for w in watchers if w["cid"] not in hidden
                    and w["cid"] in members]
        watchers.sort(key=lambda w: (w["cid"] not in owners, w["cid"]))
        seen_by = None
        if watchers and not sneaking:
            seen_by = watchers[0]
        elif watchers:
            tier = ("hard" if any(w.get("on_watch") for w in watchers)
                    else "average")
            me = {"id": pid, "name": pname,
                  "visible_traits": list(_traits_of(conn, pid))}
            for w in watchers:
                m = members[w["cid"]]
                them = {"id": w["cid"], "name": m.get("name"),
                        "visible_traits": list(m.get("traits") or ())}
                roll = challenge.roll_challenge(
                    conn, me, them, "sneak", tier,
                    ctx={"now_abs": now_min, "salt": f"tres|{room_id}",
                         "apply": False})
                band = roll.get("band")
                if band == "full_failure":
                    seen_by = w
                    break
                if band == "partial_failure":
                    raise_suspicion(w["cid"], pid, now_min, hold_min=30)
        if seen_by is not None:
            m = members[seen_by["cid"]]
            try:
                from db import door_locks
                shown = door_locks._shown_name(conn, pid, seen_by["cid"])
            except Exception:
                shown = m.get("name") or "Someone"
            observer = dict(m)
            observer["shown_name"] = shown
            ev_id, _rec = catch_sneaker(
                conn, _fort_of_room(conn, room_id), pid, pname, observer,
                room_id, now_min, events, kind="trespass",
                victim_id=(owners[0] if (_npc_actor and owners
                                         and owners[0] != pid) else ""))
            _caught_rec = _rec
            # How he came in, for the witness's own reading of the moment
            # (main.generate_witness_reaction): a man who walks in openly
            # was not creeping.
            if isinstance(_rec, dict):
                _rec["openly"] = not sneaking
            out.update(seen=True, seen_by=shown, observer=seen_by["cid"],
                       event_id=ev_id)
        if lord_id and lord_id != pid and (locations or {}).get(lord_id)                 == room_id:
            # The lord is in the room she walked into: he sees it.
            try:
                from db import deeds as _dd_tr
                _did = (_caught_rec or {}).get("deed_id") if isinstance(
                    _caught_rec, dict) else None
                if not _did:
                    _did = _dd_tr.record(
                        conn, "trespass", pid,
                        victim_id=(owners[0] if owners
                                   and owners[0] != pid else ""),
                        place_id=room_id, minute=int(now_min))
                if _did:
                    _dd_tr.learn(conn, lord_id, _did, "saw", now_min,
                                 queue=False)
                if events is not None:
                    _rn = name or "room"
                    if not _rn.lower().startswith("the "):
                        _rn = "the " + _rn
                    events.append(f"{pname} opens the door of {_rn} and "
                                  f"walks in unbidden.")
            except Exception as _lx:
                print(f"[trespass] the lord's sight skipped: {_lx}")
        print(f"[trespass] {pname} -> {name or room_id} "
              f"seen_by={out['seen_by'] or 'none'} "
              f"({'sneaking' if sneaking else 'openly'}, from {from_room})")
    except Exception as exc:
        print(f"[trespass] notice roll skipped: {exc}")
    return out


def _is_player(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    return bool(row and "Player" in (row[0] or []))


# ---------------------------------------------------------------------------
# The passes.
# ---------------------------------------------------------------------------

def _elapsed_buckets(now_min, minutes):
    start = (now_min - max(1, int(minutes))) // SIGHT_BUCKET_MIN
    end = now_min // SIGHT_BUCKET_MIN
    return list(range(start + 1, end + 1)) or [end]


def _member_from_row(cid, name, roles, vis, hid, is_ph):
    from db.household_generator import role_key_of
    roles = roles or []
    if "Player" in roles:
        return {"cid": cid, "name": name or "the lord", "roles": roles,
                "role_key": "__player__", "traits": set(),
                "is_placeholder": False}
    try:
        key = role_key_of(roles)
    except Exception:
        key = None
    return {"cid": cid, "name": name or "someone", "roles": roles,
            "role_key": key, "traits": set((vis or []) + (hid or [])),
            "is_placeholder": bool(is_ph)}


def _member(conn, cid):
    """Non-fort single-soul roster reader (generalises _player_member; never
    uses drama_engine._load_roster, which drops strangers — df415cf)."""
    row = _one(conn,
               "MATCH (c:Character {id: $id}) "
               "WHERE coalesce(c.is_dead, false) = false "
               "RETURN c.name, c.roles, c.visible_traits, c.hidden_traits, "
               "coalesce(c.is_placeholder, false)", {"id": cid})
    if not row:
        return None
    return _member_from_row(cid, *row)


def _members_in_rooms(conn, locations, room_ids):
    """Batched non-fort roster for living non-player souls in `room_ids`."""
    cids = sorted(c for c, r in (locations or {}).items() if r in room_ids)
    if not cids:
        return []
    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.visible_traits, c.hidden_traits, "
        "coalesce(c.is_placeholder, false) ORDER BY c.id",
        {"ids": cids})
    return [_member_from_row(r[0], r[1], r[2], r[3], r[4], r[5])
            for r in rows if "Player" not in (r[2] or [])]


def _player_member(conn, player_id):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": player_id})
    return {"cid": player_id, "name": row[0] if row else "the lord",
            "role_key": "__player__", "traits": set(), "is_placeholder": False}


def roster_for_rooms(conn, locations, room_ids):
    """Lightweight roster-style members for whoever the locations dict puts
    in the given rooms — works in ANY building, fort or town house, so the
    door-swing rolls don't depend on the fort roster loader. Batched via
    `_members_in_rooms` (no per-soul Kuzu loop on street ticks)."""
    return _members_in_rooms(conn, locations, room_ids)


def glance_roster(conn, locations, room_id):
    """The eyes that glance at a deed in `room_id` (a taking hand, a blade, a bite): the room's
    roster, but in the lord's scoped town street (db/earshot.eye_room, PLAN_EARSHOT P1c review)
    those within SEEN_M of him, the drawn castle's bailey included - never the whole town."""
    try:
        from db import earshot as _ear
        hit = _ear.eye_room(room_id, locations)
    except Exception as exc:
        print(f"[sneak] the street's eyes unread: {exc}")
        hit = None
    if hit is None:
        return roster_for_rooms(conn, locations, {room_id})
    return roster_for_rooms(conn, hit[0], hit[1])


def _lord_street_xz(lord_pose, scene):
    if (isinstance(lord_pose, dict) and lord_pose.get("ref") == scene
            and isinstance(lord_pose.get("x"), (int, float))
            and isinstance(lord_pose.get("z"), (int, float))):
        return (float(lord_pose["x"]), float(lord_pose["z"]))
    return None


def _street_spot_of(cid, scene, spots, lord_pose, player_id):
    if cid == player_id:
        return _lord_street_xz(lord_pose, scene)
    if not spots:
        return None
    pt = spots.get(cid)
    return (float(pt[0]), float(pt[1])) if pt is not None else None


def detection_pass(conn, fort_id, locations, roster, player_id, now_min,
                   minutes, events_out):
    """The per-tick senses: for every live sneaker, everyone sharing their
    room rolls sight per elapsed 15-minute bucket; every listener behind an
    adjoining door rolls hearing when a sneaker has moved. Deterministic
    (h01 keys), idempotent (bucket keys), symmetric (the player may stand
    on either side of every roll)."""
    try:
        sneaks = sneaking_now(conn, fort_id)
        player_sneaking = player_id in sneaks
        if not sneaks:
            _expire_suspicion(now_min)
            return

        hour = (now_min % 1440) // 60
        day_key = date_of_abs(now_min).isoformat()
        buckets = _elapsed_buckets(now_min, minutes)
        by_cid = {m["cid"]: m for m in roster}
        player_m = _player_member(conn, player_id)
        by_cid[player_id] = player_m
        player_room = locations.get(player_id)
        from db import earshot as _ear
        _lord_pose_loaded = False
        _lord_pose = None
        _scene_spots = {}
        _scene_links = {}
        _fort_id_is_fort = _is_fort_node(conn, fort_id)

        for sneaker_cid, rec in sorted(sneaks.items()):
            sneaker_room = locations.get(sneaker_cid)
            if not sneaker_room:
                continue
            sneaker_m = by_cid.get(sneaker_cid)
            sneaker_traits = (sneaker_m or {}).get("traits") or _traits_of(conn, sneaker_cid)
            sneaker_name = (sneaker_m or {}).get("name", "someone")
            beacon = (_player_beacon(conn, sneaker_cid, is_player=True)
                      if sneaker_cid == player_id else False)
            fort = (fort_id if _fort_id_is_fort else None) or _fort_of_room(conn, sneaker_room)
            catch_place = fort or fort_id
            try:
                _wf = captain.watch_factor(conn, fort) if fort else 1.0
            except Exception:
                _wf = 1.0
            if _wf <= 0:
                _wf = 1.0

            # (on-foot P3.6, R-W3 #8) On a street node, an observer counts only
            # within SEEN_M of the sneaker's spot — using earshot.fresh_spots
            # only (NEVER earshot.spot_map, which runs a cold /life inside a
            # tick under pump_gate). A cold map fails closed for this bucket.
            scene = _ear.scene_of(conn, sneaker_room)
            spots = None
            link = None
            sneaker_xz = None
            if scene is not None:
                if not _lord_pose_loaded:
                    from db.pose_store import get_pose
                    _lord_pose = get_pose(conn, player_id) or {}
                    _lord_pose_loaded = True
                if scene not in _scene_spots:
                    _scene_spots[scene] = _ear.fresh_spots(scene, now_min)
                if scene not in _scene_links:
                    import move_engine as _me_det
                    _scene_links[scene] = _me_det.castle_link(scene)
                spots = _scene_spots[scene]
                link = _scene_links[scene]
                sneaker_xz = _street_spot_of(
                    sneaker_cid, scene, spots, _lord_pose, player_id)

            # --- SIGHT: everyone sharing the room, per elapsed bucket -----
            for obs_cid, obs in sorted(by_cid.items()):
                if obs_cid == sneaker_cid or obs_cid == rec.get("partner"):
                    continue
                if scene is not None:
                    if sneaker_xz is None:
                        break
                    obs_loc = locations.get(obs_cid)
                    if not (obs_loc == sneaker_room
                            or _ear.on_scene(obs_loc, scene, link=link)):
                        continue
                    obs_xz = _street_spot_of(
                        obs_cid, scene, spots, _lord_pose, player_id)
                    if obs_xz is None or math.hypot(
                            obs_xz[0] - sneaker_xz[0],
                            obs_xz[1] - sneaker_xz[1]) > _ear.SEEN_M:
                        continue
                elif locations.get(obs_cid) != sneaker_room:
                    continue
                if obs_cid in sneaks and obs_cid != player_id:
                    continue  # fellow skulkers keep each other's counsel
                state = _observer_state(obs, hour, day_key)
                rl = room_level_for(
                    conn, sneaker_room, now_min, state, obs_cid,
                    carried=(_player_carried(conn, obs_cid)
                             if obs_cid == player_id else 0.0))
                p = sight_chance(state, sneaker_traits, hour,
                                 suspicious=_is_suspicious(obs_cid, sneaker_cid, now_min),
                                 room_level=rl,
                                 sneaker_light=beacon)
                p = (max(0.02, min(0.9, p / _wf)) if p > 0 else p)  # a zero stays zero (an observer who cannot see)
                seen = any(h01(f"sneaksee|{obs_cid}|{sneaker_cid}|{b}") < p
                           for b in buckets)
                if not seen:
                    continue
                _on_seen(conn, catch_place, sneaker_cid, sneaker_name, rec, obs,
                         sneaker_room, now_min, events_out, player_id,
                         room_level=rl, sneaker_light=beacon)
                break  # one witness is enough; the sneak is broken

            # --- HEARING: an NPC sneaker who MOVED, heard by the player ---
            last = _last_rooms.get(sneaker_cid)
            if (sneaker_cid != player_id and last is not None
                    and last != sneaker_room and player_room
                    and not player_sneaking
                    and sneaker_room in _adjacent_rooms(conn, player_room)
                    and not expected_in_room(conn, fort, sneaker_room, hour, day_key)):
                p = hear_chance({"asleep": False, "on_watch": False}, sneaker_traits)
                p = (max(0.02, min(0.6, p / _wf)) if p > 0 else p)
                if h01(f"sneakhear|{player_id}|{sneaker_cid}|{now_min}|{sneaker_room}") < p:
                    _suspicion[(player_id, sneaker_cid)] = now_min + SUSPICION_HOLD_MIN
                    events_out.append(
                        "Soft footsteps beyond the wall — someone moving "
                        "where none should be.")
            _last_rooms[sneaker_cid] = sneaker_room

        _expire_suspicion(now_min)
    except Exception as exc:
        print(f"[sneak] detection pass skipped: {exc}")


def _on_seen(conn, fort_id, sneaker_cid, sneaker_name, rec, observer,
             room_id, now_min, events_out, player_id,
             room_level=None, sneaker_light=None):
    """One pair of eyes lands. What happens next depends on who stood where."""
    if sneaker_cid == player_id:
        catch_sneaker(conn, fort_id, sneaker_cid, sneaker_name, observer,
                      room_id, now_min, events_out,
                      room_level=room_level, sneaker_light=sneaker_light)
        return
    if rec["source"] == "beat" and rec["event_id"]:
        # A beat sneaker: the observer learns the DEED (the beat event).
        pinned = mark_event_seen(conn, observer["cid"], rec["event_id"], now_min,
                                 "eyewitness")
        if observer["cid"] == player_id:
            if pinned:
                try:
                    from db import door_locks
                    shown = door_locks._shown_name(conn, player_id, sneaker_cid)
                except Exception:
                    shown = "someone"
                events_out.insert(0, f"You spot {shown} skulking where they "
                                     f"have no business.")
                try:
                    import player_api
                    player_api._write_player_memory(
                        player_id, f"I spotted {shown} skulking — up to "
                                   f"something, and hiding it.",
                        loc_id=room_id, about_id=sneaker_cid,
                        dedup_key=f"{rec['event_id']}_spotted_{sneaker_cid}")
                except Exception:
                    pass
        elif not observer.get("is_placeholder"):
            ev_row = _one(conn,
                          "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key, "
                          "e.subject_id, e.target_id, e.state, e.juiciness, e.abs_minute, "
                          "e.duration_min, e.rumor_t0, e.is_public, e.room_id, "
                          "e.room_name, e.detail, e.created_date, e.type",
                          {"id": rec["event_id"]})
            if ev_row:
                ev = _row_to_ev(ev_row)
                _witness_memory(conn, ev, observer,
                                "I saw it with my own eyes — "
                                + (ev.get("description") or "something furtive."))
    else:
        # A toggled NPC sneaker (dev/testing today; willed NPC sneaks later):
        # being seen simply breaks the skulk.
        clear_sneaking(conn, sneaker_cid, reason="detected")
        if observer["cid"] == player_id:
            events_out.insert(0, "A shape detaches from the shadows — you "
                                 "were not meant to see them.")


def on_player_move(conn, fort_id, locations, roster, player_id,
                   old_room, new_room, now_min, events_out):
    """The door-swing: entry-grade sight rolls both ways, and hearing rolls
    behind every adjoining door — gated on whether footsteps THERE are odd."""
    try:
        hour = (now_min % 1440) // 60
        day_key = date_of_abs(now_min).isoformat()
        fort = (fort_id if _is_fort_node(conn, fort_id) else None) or _fort_of_room(conn, new_room)
        beat_fort = fort or fort_id
        sneaks = sneaking_now(conn, beat_fort)
        by_room = {}
        for m in roster:
            r = locations.get(m["cid"])
            if r:
                by_room.setdefault(r, []).append(m)

        try:
            _wf = captain.watch_factor(conn, fort) if fort else 1.0
        except Exception:
            _wf = 1.0
        if _wf <= 0:
            _wf = 1.0

        # (on-foot P3.6, R-W3 #8) Stepping onto a STREET node: travel runs
        # before the client posts the new pose, so an unpinned pose on the
        # street must NOT read as "nobody sees him" — defer the street rolls
        # to the town tick's detection_pass (its 15-minute bucket key makes
        # the first tick after his pose lands judge him). Never call spot_map.
        from db import earshot as _ear
        scene = _ear.scene_of(conn, new_room)
        if scene is not None:
            from db.pose_store import get_pose
            lord_xz = _lord_street_xz(get_pose(conn, player_id) or {}, scene)
            if lord_xz is None:
                return
            spots = _ear.fresh_spots(scene, now_min)
            if spots is None:
                return
            import move_engine as _me_mv
            link = _me_mv.castle_link(scene)
            here_roster = []
            for m in roster:
                mloc = locations.get(m["cid"])
                if not (mloc == new_room or _ear.on_scene(mloc, scene, link=link)):
                    continue
                pt = spots.get(m["cid"])
                if pt is not None and math.hypot(
                        float(pt[0]) - lord_xz[0],
                        float(pt[1]) - lord_xz[1]) <= _ear.SEEN_M:
                    here_roster.append(m)
        else:
            here_roster = by_room.get(new_room, [])

        # --- The player enters hidden: who notices the door move? ---------
        if player_id in sneaks:
            traits = _traits_of(conn, player_id)
            pname = (_player_member(conn, player_id))["name"]
            beacon = _player_beacon(conn, player_id, is_player=True)
            for obs in sorted(here_roster, key=lambda m: m["cid"]):
                if obs["cid"] in sneaks:
                    continue
                state = _observer_state(obs, hour, day_key)
                rl = room_level_for(conn, new_room, now_min, state, obs["cid"])
                p = sight_chance(state, traits, hour, entry=True,
                                 suspicious=_is_suspicious(obs["cid"], player_id, now_min),
                                 room_level=rl,
                                 sneaker_light=beacon)
                p = (max(0.02, min(0.9, p / _wf)) if p > 0 else p)  # a zero stays zero (an observer who cannot see)
                if h01(f"sneakenter|{obs['cid']}|{player_id}|{now_min}|{new_room}") < p:
                    catch_sneaker(conn, beat_fort, player_id, pname, obs,
                                  new_room, now_min, events_out,
                                  room_level=rl, sneaker_light=beacon)
                    return
            # Still hidden: ears behind the adjoining doors.
            if scene is None and not expected_in_room(conn, fort, new_room, hour, day_key):
                for adj in _adjacent_rooms(conn, new_room):
                    for listener in sorted(by_room.get(adj, []), key=lambda m: m["cid"]):
                        if listener["cid"] in sneaks:
                            continue
                        state = _observer_state(listener, hour, day_key)
                        p = hear_chance(state, traits)
                        p = (max(0.02, min(0.6, p / _wf)) if p > 0 else p)
                        if h01(f"sneakhear|{listener['cid']}|{player_id}|{now_min}|{new_room}") < p:
                            _suspicion[(listener["cid"], player_id)] = \
                                now_min + SUSPICION_HOLD_MIN
                            # The SOUND only (2026-09-23): no canned words
                            # in an unseen mouth.
                            events_out.append(
                                "Beyond a door, someone stirs.")
                            break

        # --- The player enters SEEING: entry roll against hidden sneakers -
        player_m = _player_member(conn, player_id)
        for m in sorted(here_roster, key=lambda m: m["cid"]):
            rec = sneaks.get(m["cid"])
            if not rec:
                continue
            if visible_to(conn, player_id, m["cid"], beat_fort):
                continue
            # The lord looks with his own eyes: no presence light of an
            # NPC's — but by the light in his own hand (code review C2).
            p = sight_chance({"asleep": False, "on_watch": False, "traits": set()},
                             m.get("traits") or set(), hour, entry=True,
                             suspicious=_is_suspicious(player_id, m["cid"], now_min),
                             room_level=room_level_for(
                                 conn, new_room, now_min,
                                 observer_cid=player_id,
                                 carried=_player_carried(conn, player_id)))
            p = (max(0.02, min(0.9, p / _wf)) if p > 0 else p)  # a zero stays zero (an observer who cannot see)
            if h01(f"sneakenter|{player_id}|{m['cid']}|{now_min}|{new_room}") < p:
                _on_seen(conn, beat_fort, m["cid"], m.get("name", "someone"), rec,
                         player_m, new_room, now_min, events_out, player_id)
    except Exception as exc:
        print(f"[sneak] move pass skipped: {exc}")


# ---------------------------------------------------------------------------
# Dev / probe support.
# ---------------------------------------------------------------------------

def dev_set(conn, cid, state, now_min):
    """on | off | detected | seen — the probe's handle on the whole machine.
    'seen' grants sight WITHOUT toggling a sneak: the walk-in probes use it
    to stand in for the entry spot roll on a live secret-beat cast."""
    if state == "on":
        sneaks = _load(conn)
        sneaks[cid] = {"since": int(now_min), "room": None}
        _save(conn, sneaks)
        _dev_visible.discard(cid)
    elif state == "seen":
        _dev_visible.add(cid)
    elif state == "detected":
        sneaks = _load(conn)
        sneaks.setdefault(cid, {"since": int(now_min), "room": None})
        _save(conn, sneaks)
        _dev_visible.add(cid)
    else:
        clear_sneaking(conn, cid)
    return {"cid": cid, "sneaking": is_sneaking(conn, cid),
            "visible_to_player": cid in _dev_visible or not is_sneaking(conn, cid)}
