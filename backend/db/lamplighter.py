"""The household lights the lamps — what the lord SEES of the light schedule.

`light_state` section 3 makes the household's lights a DERIVED schedule:
nothing is ticked, nothing is stored, and a candle is simply lit whenever the
schedule says the house keeps it lit. That is right for the world and silent
for the player — at dusk the room brightens and nobody did it. This module is
the somebody: when the schedule lights or douses the fittings of the room the
PLAYER is standing in, one mechanical line says so, and a servant who finds a
light out that the house wants burning lights it again.

RULES, each one a decision rather than a default:

  - ONLY THE PLAYER'S ROOM, ONLY WHILE HE IS AWAKE, ONLY INDOORS OR IN A
    CASTLE'S OWN OUTDOOR ROOM (a court, the walls). What happens to the lights
    anywhere else is nothing he witnesses. A town street's lamps are the
    client's (`settlementDressing`), not AssetPoints, and never beat.
  - A BEAT IS THE SCHEDULE'S DOING. A fitting counts only when its EFFECTIVE
    state changed across the stride AND its SCHEDULED state changed with it,
    landing on the schedule. A hand's override lapsing on its own (a candle
    burning down, a lamp left lit into the morning) is not a servant's round;
    a lamp the lord lit ten minutes before dusk stays lit through dusk and is
    not counted either.
  - ONE LINE PER DIRECTION PER STRIDE, never one per fitting: "goes round
    lighting the torches", not four lines for four brackets.
  - THE RELIGHT IS A REACTION, AND IT CANNOT BECOME A FIGHT (review amendment
    6): a light snuffed by anyone who is not a servant, while the schedule
    wants it burning, is lit again by an awake household servant in the room
    after ten minutes — never while the lord is sneaking, and never more than
    once in an hour for the same fitting (`relit_at` on the fitting's blob).
  - NO LLM, NO DICE. Everything here is a comparison of two derived states;
    the same world at the same minute always says the same thing.
  - THE BEATS BELONG TO THE TICKS. `tick_engine._schedule_pass` calls
    `on_pass` once per stride of real clock time; the idle pulse buys no
    minutes and never reaches here. A room crossing re-runs the schedule pass
    at a minute that may already have been seen, so a (room, minute) cursor
    keeps any one minute of any one room from beating twice.
  - NAMES OBEY THE FOG. A servant the lord has not met AND been named is
    their descriptor ("A hall servant"), exactly as the room payload shows
    them; a figure he cannot make out in the dark is "someone".

SOULS WHO DECIDE FOR THEMSELVES (WP-NPCLIGHT, 2026-09-26). The user: "About
npcs having the option to decide to turn a light on or off, I think it's
important to add." The schedule is the household's habit; these are single
hands on single fittings, all `set_asset_lit(..., by=cid)`, all mechanical,
evaluated ONLY for the rooms of the lord's own building, ONLY on the ticks
(the same `on_pass`), by diffing who stands where against the last pass —
never a scan of the realm:

  - ARRIVE TO STAY: an awake, unhidden soul who arrives in a room it will
    stay in (not one it is walking through) while the fittings leave the room
    below `dim` lights ONE fitting, the lowest idx first — if it has a flame:
    at home (a household under its own roof), or a flame already in the room.
  - LAST ONE OUT: when the last awake soul leaves a room, or lies down to
    sleep in it, the fittings an NPC's own hand lit there are pinched out —
    never a light the schedule keeps, never an always-lit one (the watch
    light, a watch room, the sanctuary lamp).
  - SNEAKERS: a soul on a live secret beat (sneak_state's projection) in the
    room its beat stages, with nobody else awake there, puts the lights out.
  - THE PRIVATE HOUR: a private moment beginning in a room with nobody else
    awake there puts one light out (`private_moment`, called from the idle
    engine's intimacy and private-release lanes and the proposition scene).
  - THE WATCH: a guard on watch in a watch room finds a fitting snuffed out
    against the schedule and lights it again, and sharpens his eyes against
    whoever is skulking in the keep (sneak_state.raise_suspicion).
  - TEMPERAMENT (traits quoted below from backend/db/traits.json): a miser
    lights only in the pitch dark and pinches out his own light as he goes; a
    fearful soul lying down keeps a light, and a room where a fearful soul or
    a small child sleeps is never darkened by the last one out; the zealous
    keep the chapel lamp.
  - NO FIGHTS: one soul lights (or snuffs) one fitting at most once a game
    hour, and no soul snuffs a light a servant relit within the hour
    (`relit_at`, the relight's own stamp).
  The idle brain's own `light` / `snuff` intents come through `npc_light`.
"""
import json
import re
import threading
import weakref

import world_clock
from db import light_state

# Household roles that tend the lights (household_generator.ROLE_CATALOG
# keys), in the order one is preferred when several are in the room. A guard
# tends the lights only of a WATCH room — the gate passage, the guard room,
# the walls.
SERVANT_ROLES = ("hall_servant", "chambermaid", "page", "handmaid", "porter",
                 "butler", "pantler", "steward", "chamberlain", "cook",
                 "under_cook", "kitchen_boy", "groom",
                 "nursemaid")  # a chambermaid turned nurse, last in the order
WATCH_ROLES = ("guard",)
_GUARD_KEYS = ("guard", "guard_sergeant")   # carry a torch while on watch

RELIGHT_AFTER_MIN = 10      # a light is found out after this long
RELIGHT_COOLDOWN_MIN = 60   # a servant relights one fitting at most hourly

# The lines. Player-facing event text (not a prompt). (named, unnamed)
LINE_LIT_EVENING = ("{name} goes round lighting the {things}.",
                    "Someone comes through and lights the {things}.")
LINE_LIT_MORNING = ("{name} lights the {things} against the dark of the "
                    "morning.",
                    "The {things} are lit against the dark of the morning.")
LINE_OUT_NIGHT = ("{name} puts out the {things} for the night.",
                  "The {things} are put out for the night.")
LINE_OUT_DAWN = ("{name} snuffs the {things}; there is daylight enough now.",
                 "The {things} are snuffed as the daylight comes.")
LINE_RELIGHT = "{name} finds the {thing} out and lights it again."

# What a fitting is called in a line: (stem, singular, plural). First match
# wins; "Candelabrum" has its own stem because it does not contain "candle".
_KIND_NOUNS = (
    (re.compile(r"candelabr", re.I), "candle", "candles"),
    (re.compile(r"rushlight", re.I), "rushlight", "rushlights"),
    (re.compile(r"sconce", re.I), "sconce", "sconces"),
    (re.compile(r"torch", re.I), "torch", "torches"),
    (re.compile(r"lantern", re.I), "lantern", "lanterns"),
    (re.compile(r"lamp", re.I), "lamp", "lamps"),
    (re.compile(r"brazier", re.I), "brazier", "braziers"),
    (re.compile(r"cresset", re.I), "cresset", "cressets"),
    (re.compile(r"candle|taper", re.I), "candle", "candles"),
)


def noun_for(name):
    """(singular, plural) for one fitting's name; ("light", "lights") for a
    name no stem knows."""
    for rx, one, many in _KIND_NOUNS:
        if name and rx.search(name):
            return one, many
    return "light", "lights"


def plural_for(names):
    """The plural for a set of fittings changed together: their kind's
    plural when they are all one kind, "lights" for a mix."""
    kinds = {noun_for(n)[1] for n in names}
    if len(kinds) == 1:
        return kinds.pop()
    return "lights"


def _cap(line):
    return line[:1].upper() + line[1:] if line else line


# ---------------------------------------------------------------------------
# Per-connection state: the (room, minute) cursor.
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
# The souls' own lights are reached from the tick (on_pass) AND from the
# idle pump on a pulse's request thread (npc_light, private_moment), so their
# state has a lock of its own. Never taken while `_LOCK` is held; inside it
# only leaf locks are taken (light_state's cache lock, light_kit's), whose
# holders never call out to another engine. The errand table's lock is NOT
# one of them — its holders go on to take the idle pump's, and the pump
# takes this one — so it is read before this is taken (`_errand_actors`).
_NPC_LOCK = threading.RLock()
# `seen`: the (room, minute) pairs already beaten, newest last — a small
# bounded window, not one pair: two rooms' passes interleaved at one minute
# (a room crossing re-runs the pass) must not let the first room beat again.
# The rest is the souls' own lights (WP-NPCLIGHT): `npc` the last pass's
# snapshot of the lord's building, `hands` who last lit or snuffed which
# fitting, `facts`/`bld` two small read caches, `pending` beats made where
# no event list was at hand.
_STATE = {"ref": None, "id": None, "seen": [], "npc": None, "hands": {},
          "facts": {}, "facts_hour": None, "bld": {}, "room_bld": {},
          "pending": [], "watch_at": None}
_SEEN_MAX = 16


def _bind(conn):
    """Drop everything remembered when a different connection shows up
    (probes open several copies of the same world in one process)."""
    ref = _STATE["ref"]
    same = False
    if ref is not None:
        try:
            same = ref() is conn
        except Exception:
            same = False
    elif _STATE["id"] is not None:
        same = _STATE["id"] == id(conn)
    if same:
        return
    _STATE["seen"] = []
    _clear_npc_state()
    try:
        _STATE["ref"] = weakref.ref(conn)
        _STATE["id"] = None
    except TypeError:
        _STATE["ref"] = None
        _STATE["id"] = id(conn)


def _clear_npc_state():
    _STATE["npc"] = None
    _STATE["hands"] = {}
    _STATE["facts"] = {}
    _STATE["facts_hour"] = None
    _STATE["bld"] = {}
    _STATE["room_bld"] = {}
    _STATE["pending"] = []
    _STATE["watch_at"] = None


def reset():
    """Forget the cursor (probes that re-read one minute)."""
    with _LOCK:
        _STATE["seen"] = []


def npc_reset():
    """Forget everything the souls' own lights remember — the last pass's
    snapshot, the hands, the caches (probes that restage the world)."""
    with _LOCK:
        _clear_npc_state()


def _claim(conn, room_id, tick):
    """True the first time this (room, minute) is seen; False after — for
    as long as it stays in the window of the last _SEEN_MAX pairs."""
    with _LOCK:
        _bind(conn)
        key = (room_id, int(tick))
        seen = _STATE["seen"]
        if key in seen:
            return False
        seen.append(key)
        if len(seen) > _SEEN_MAX:
            del seen[:len(seen) - _SEEN_MAX]
        return True


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _player_id(conn):
    # Read every time, never cached: an heir who takes up the lordship
    # (death & succession) is the Player from that minute on.
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def player_asleep(conn):
    """The lord is asleep while a sleep pastime runs (a night abed through
    /api/end-scene is a clock JUMP and runs no pass at all). A pastime that
    has run its span or been interrupted is over, whatever it was called."""
    try:
        from db import pastime_engine
        blob = pastime_engine.active(conn)
    except Exception:
        return False
    if not blob or blob.get("interrupted"):
        return False
    try:
        if int(blob.get("elapsed") or 0) >= int(blob.get("planned_minutes") or 0):
            return False
    except (TypeError, ValueError):
        pass
    return bool(pastime_engine._SLEEP_RE.search(blob.get("activity") or ""))


# ---------------------------------------------------------------------------
# Who is in the room
# ---------------------------------------------------------------------------

def _people(conn, cids, date, minute):
    """[{cid, name, roles, gender, age, is_noble, role_key, awake, on_watch}]
    for the living souls among `cids`, sorted by cid."""
    if not cids:
        return []
    from db import idle_engine
    from db.household_generator import role_key_of
    hour = (int(minute) % 1440) // 60
    day_key = date.isoformat()
    out = []
    res = conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
        "coalesce(c.is_noble, false), coalesce(c.is_dead, false) "
        "ORDER BY c.id", {"ids": list(cids)})
    while res.has_next():
        cid, name, roles, gender, dob, noble, dead = res.get_next()
        if dead:
            continue
        key = role_key_of(list(roles or []))
        try:
            asleep = idle_engine._is_asleep({"cid": cid, "role_key": key},
                                            hour, day_key)
        except Exception:
            asleep = False
        on_watch = False
        if key in _GUARD_KEYS and not asleep:
            try:
                from db.schedule_model import _on_watch
                on_watch = bool(_on_watch(cid, hour))
            except Exception:
                on_watch = False
        age = None
        try:
            from db.memory_gen import _age_on
            age = _age_on(dob, date)
        except Exception:
            age = None
        out.append({"cid": cid, "name": name or "", "roles": list(roles or []),
                    "gender": gender, "age": age, "is_noble": bool(noble),
                    "role_key": key, "awake": not asleep,
                    "on_watch": on_watch})
    return out


def tender_of(people, cls):
    """The household servant who tends this room's lights, or None: awake,
    of a tending role (a guard only in a watch room), the first by the
    SERVANT_ROLES order and then by cid."""
    order = {k: i for i, k in enumerate(SERVANT_ROLES + WATCH_ROLES)}
    pool = [p for p in people if p["awake"] and (
        p["role_key"] in SERVANT_ROLES
        or (p["role_key"] in WATCH_ROLES and cls == "watch"))]
    if not pool:
        return None
    return min(pool, key=lambda p: (order.get(p["role_key"], 99), p["cid"]))


def _occupants(people):
    return [{"cid": p["cid"], "awake": p["awake"], "sneaking": False,
             "on_watch": p["on_watch"]} for p in people]


def _carried_weight(conn, pid):
    """The light the lord carries (0.0 for none): light_kit.carried_weight,
    the one door /api/room's player_dark_view reads too. Never raises."""
    try:
        from db import light_kit
        return float(light_kit.carried_weight(conn, pid) or 0.0)
    except Exception:
        return 0.0


def _dark_identified(room_id):
    """The souls the lord has heard named in THIS darkness (the silhouette
    rule, design section 6: `main.dark_identified[room_id]`). Empty when the
    running server keeps no such store. A voice he knows identifies too
    (doors WP4): main.dark_identified_in unions the two."""
    try:
        import mainref
        m = mainref.live_main()
        _both = getattr(m, "dark_identified_in", None) if m is not None else None
        if callable(_both):
            return set(_both(room_id) or ())
        store = getattr(m, "dark_identified", None) if m is not None else None
        if isinstance(store, dict):
            return set(store.get(room_id) or ())
    except Exception:
        pass
    return set()


def label_for(conn, player_id, person, *, date=None, dark=False,
              room_id=None):
    """What the lord may call this soul in a beat: "someone" if he cannot
    make them out in the dark (and has not heard them named in it), their
    name if he has both met them and been told it (the room payload's rule),
    else the descriptor the room payload shows."""
    cid = person["cid"]
    if dark and cid not in _dark_identified(room_id):
        return "someone"
    try:
        from db import bulk_reads
        from db import name_knowledge
        fam = bulk_reads.family_set(conn, player_id, [cid])
        met = cid in fam or cid in bulk_reads.met_set(conn, player_id, [cid])
        named = cid in fam or name_knowledge.knows_name(conn, player_id, cid)
    except Exception:
        met = named = False   # a leaked name is the worse mistake
    if met and named and person.get("name"):
        return person["name"]
    from db.name_knowledge import stranger_descriptor
    return stranger_descriptor(person.get("roles"), person.get("gender"),
                               person.get("age"),
                               is_noble=bool(person.get("is_noble")))


def _is_servant_cid(conn, cid):
    """Did a SERVANT's hand make this override? (Then it is theirs to keep.)"""
    try:
        from db.household_generator import role_key_of
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": cid})
        key = role_key_of(list(row[0] or [])) if row else None
    except Exception:
        return False
    return key in SERVANT_ROLES or key in WATCH_ROLES


def _stamp_relit(conn, asset_id, tick):
    row = _one(conn, "MATCH (a:LocationNode {id: $id}) RETURN a.blob",
               {"id": asset_id})
    blob = light_state._blob(row[0]) if row else {}
    blob["relit_at"] = int(tick)
    conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                 {"id": asset_id, "b": json.dumps(blob)})


# ---------------------------------------------------------------------------
# The pass
# ---------------------------------------------------------------------------

def on_pass(conn, locations, events=None, *, minutes=1, player_id=None):
    """One stride of the clock, seen from the lord's room. Appends any beat
    to `events` and returns the lines. Never raises.

    The souls' own hands go FIRST (WP-NPCLIGHT): a guard on watch who finds
    his torch out owns that relight, so the household's generic relight below
    finds it burning and says nothing twice."""
    lines = []
    try:
        lines.extend(_npc_run(conn, locations, player_id))
    except Exception as exc:
        print(f"[lamplighter] the souls' own lights skipped: {exc}")
    try:
        lines.extend(_run(conn, locations, minutes, player_id))
    except Exception as exc:
        print(f"[lamplighter] skipped: {exc}")
    try:
        lines.extend(_flush_pending(conn, locations, player_id))
    except Exception as exc:
        print(f"[lamplighter] pending beats skipped: {exc}")
    if lines and events is not None:
        events.extend(lines)
    return lines


def _run(conn, locations, minutes, player_id):
    pid = player_id or _player_id(conn)
    if not pid or not locations:
        return []
    room = locations.get(pid)
    if not room:
        return []
    d, m = world_clock.read_clock(conn)
    d = world_clock._as_date(d)
    if d is None:
        return []
    m = int(m or 0) % 1440
    now_tick = d.toordinal() * 1440 + m
    if not _claim(conn, room, now_tick):
        return []

    row = _one(conn, "MATCH (r:LocationNode {id: $id}) "
                     "RETURN r.type, r.blob, r.z_level, r.name", {"id": room})
    if not row or row[0] != "Room":
        return []
    meta = light_state._meta_from(row[1], row[2], row[3])
    role, kind, z = meta[0], meta[1], meta[2]
    aperture, outdoor = light_state.room_aperture(role, kind, z)
    if outdoor and role not in light_state.OUTDOOR_ROLES:
        return []                  # a town street or plaza, not a castle's
    fittings = light_state.room_lights(conn, room, outdoor=outdoor)
    lightables = sorted((f for f in fittings
                         if light_state.is_lightable(f[1], outdoor)),
                        key=lambda f: f[0])
    if not lightables:
        return []
    if player_asleep(conn):
        return []

    stride = max(1, int(minutes or 1))
    pd, pm = world_clock.split_tick(now_tick - stride)
    base_prev = light_state._compute_base(meta, fittings, pd, pm)
    base_now = light_state._compute_base(meta, fittings, d, m)
    cls = base_now["cls"]

    went_on, went_out, relight = [], [], []
    for idx, (aid, name, blob) in enumerate(lightables):
        s0 = light_state.scheduled_lit(cls, idx, pd, pm, name, aperture)
        s1 = light_state.scheduled_lit(cls, idx, d, m, name, aperture)
        e0 = bool(base_prev["lit"].get(aid))
        e1 = bool(base_now["lit"].get(aid))
        if e0 != e1 and s0 != s1 and e1 == s1:
            (went_on if e1 else went_out).append(name)
            continue
        if s1 and not e1:
            b = light_state._blob(blob)
            if b.get("lit") is not False or b.get("lit_at") is None:
                continue
            try:
                lit_at = int(b["lit_at"])
            except (TypeError, ValueError):
                continue
            if now_tick - lit_at < RELIGHT_AFTER_MIN:
                continue
            relit_at = b.get("relit_at")
            try:
                if relit_at is not None and \
                        0 <= now_tick - int(relit_at) < RELIGHT_COOLDOWN_MIN:
                    continue
            except (TypeError, ValueError):
                pass
            relight.append((aid, name, b.get("by")))
    if not (went_on or went_out or relight):
        return []

    here = sorted(c for c, loc in locations.items() if loc == room and c != pid)
    people = _people(conn, here, d, m)
    tender = tender_of(people, cls)
    occ = _occupants(people)
    morning = m < 720
    # The lord's own lit light counts for naming as it does for the room
    # payload's darkness (main.player_dark_view reads the same door): a
    # lantern in his hand lets him see who goes round the candles. Read once,
    # only when there is a beat to name, and never fatally.
    carried = _carried_weight(conn, pid)

    lines = []
    if went_on or went_out:
        if tender is not None:
            lv0 = light_state.with_presence(base_prev, occ, carried)["level"]
            lv1 = light_state.with_presence(base_now, occ, carried)["level"]
            best = max(light_state.level_rank(lv0), light_state.level_rank(lv1))
            dark = best <= light_state.level_rank("dark")
            label = label_for(conn, pid, tender, date=d, dark=dark,
                              room_id=room)
        for names, tmpl in ((went_on, LINE_LIT_MORNING if morning
                             else LINE_LIT_EVENING),
                            (went_out, LINE_OUT_DAWN if morning
                             else LINE_OUT_NIGHT)):
            if not names:
                continue
            things = plural_for(names)
            if tender is not None:
                lines.append(_cap(tmpl[0].format(name=label, things=things)))
            else:
                lines.append(tmpl[1].format(things=things))

    if relight and tender is not None:
        try:
            from db import sneak_state
            sneaking = sneak_state.is_sneaking(conn, pid)
        except Exception:
            sneaking = False
        if not sneaking:
            done = []
            for aid, name, by in relight:
                if by and by not in ("player", pid) and _is_servant_cid(conn, by):
                    continue       # a servant's own hand put it out
                if not light_state.set_asset_lit(conn, aid, True,
                                                 by=tender["cid"]):
                    continue
                _stamp_relit(conn, aid, now_tick)
                done.append(name)
            if done:
                # Seen by the flame just lit.
                fittings2 = light_state.room_lights(conn, room, outdoor=outdoor)
                base2 = light_state._compute_base(meta, fittings2, d, m)
                lv = light_state.with_presence(base2, occ, carried)["level"]
                dark = light_state.level_rank(lv) <= light_state.level_rank("dark")
                label = label_for(conn, pid, tender, date=d, dark=dark,
                                  room_id=room)
                seen = []
                for name in done:
                    one = noun_for(name)[0]
                    if one not in seen:
                        seen.append(one)
                for one in seen:
                    lines.append(_cap(LINE_RELIGHT.format(name=label,
                                                          thing=one)))
    if lines:
        print(f"[lamplighter] {room}: {' | '.join(lines)}")
    return lines


# ===========================================================================
# THE SOULS' OWN HANDS (WP-NPCLIGHT, 2026-09-26)
#
# See the module docstring for the rules. Everything below is mechanical, a
# comparison of derived states and of who stands where; nothing rolls dice
# and nothing asks the model.
# ===========================================================================

# Player-facing beats (event text, never a prompt). {name} obeys the fog as
# the household's own lines do: the descriptor for a soul the lord has not met
# and been told, "someone" for a figure he cannot make out in the dark.
LINE_NPC_LIGHTS = "{name} lights the {thing}."
LINE_NPC_PINCHES = "{name} pinches out the {thing}."
LINE_SNEAK_SNUFF = "{name} puts out the {thing}, quietly."
LINE_PRIVATE_OUT = "The {thing} goes out."
LINE_WATCH_RELIGHT = ("{name} finds the {thing} out and relights it, "
                      "looking about.")

NPC_HAND_GAP_MIN = 60      # one soul, one fitting, one verb: at most hourly
SMALL_CHILD_AGE = 8        # under this, no hand on a flame — and a light kept
WATCH_ROUND_MIN = 5        # a guard on watch looks round his post this often

# TEMPERAMENT. Every trait name here is QUOTED from backend/db/traits.json
# (trait-claims-need-a-cited-source):
#   :10  ["Generous", "Greedy"]    :141 "Greedy": "Every coin that passes is
#                                        one coin too many."
#   :18  ["Brave", "Craven"]       :158 "Craven": "Finds urgent business
#                                        elsewhere when steel is drawn."
#   :16  ["Trusting", "Paranoid"]  :154 "Paranoid": "Hears daggers being
#                                        drawn in every corridor."
#   :6   ["Zealous", "Cynical"]    :132 "Zealous": "Burns for the faith;
#                                        doubt is a stranger."
MISER_TRAITS = frozenset({"Greedy"})
FEARFUL_TRAITS = frozenset({"Craven", "Paranoid"})
PIOUS_TRAITS = frozenset({"Zealous"})

_FACTS_MAX = 4000
_HANDS_MAX = 2000


def _is_npc_hand(by, player_id=None):
    """Was this override made by a SOUL's hand (a cid), not the lord's?"""
    return bool(by) and by != "player" and by != player_id


def _always_lit(cls, idx, name):
    """The lights no soul of the house puts out on its own account: a watch
    room's, the sanctuary lamp, and the one light a hall, a passage or a
    nursery keeps through the night (idx 0)."""
    if cls == "watch":
        return True
    if cls == "sacred" and name and light_state._LAMP_RE.search(name):
        return True
    return cls in ("hall", "passage", "nursery") and int(idx or 0) == 0


def _hand_ok(cid, aid, verb, now_tick):
    """NO FIGHTS: one soul lights (or snuffs) one fitting at most hourly."""
    t = _STATE["hands"].get((cid, aid, verb))
    return t is None or not (0 <= int(now_tick) - int(t) < NPC_HAND_GAP_MIN)


def _note_hand(cid, aid, verb, now_tick):
    hands = _STATE["hands"]
    hands[(cid, aid, verb)] = int(now_tick)
    if len(hands) > _HANDS_MAX:
        for k in [k for k, t in hands.items()
                  if int(now_tick) - int(t) >= NPC_HAND_GAP_MIN]:
            hands.pop(k, None)


def _relit_fresh(blob, now_tick):
    """A servant relit this inside the hour (the relight's own `relit_at`
    stamp): no soul's choice undoes that hand."""
    r = (blob or {}).get("relit_at")
    try:
        return r is not None and \
            0 <= int(now_tick) - int(r) < RELIGHT_COOLDOWN_MIN
    except (TypeError, ValueError):
        return False


def _when_now(conn):
    """(date, minute, tick) on the live clock, or (None, None, None)."""
    d, m = world_clock.read_clock(conn)
    d = world_clock._as_date(d)
    if d is None:
        return None, None, None
    m = int(m or 0) % 1440
    return d, m, d.toordinal() * 1440 + m


# ---------------------------------------------------------------------------
# Small read caches
# ---------------------------------------------------------------------------

def _facts(conn, cids, hour_abs):
    """{cid: facts or None} for `cids` — name, roles, gender, dob, is_noble,
    dead, role_key, traits (visible + hidden) and the LOCATED_IN anchors that
    say which roof is home. Read once per game hour per soul."""
    if _STATE["facts_hour"] != hour_abs:
        _STATE["facts"] = {}
        _STATE["facts_hour"] = hour_abs
    cache = _STATE["facts"]
    need = sorted({c for c in cids if c and c not in cache})
    if need:
        if len(cache) + len(need) > _FACTS_MAX:
            cache.clear()
        from db.household_generator import role_key_of
        got = {}
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
            "coalesce(c.is_noble, false), coalesce(c.is_dead, false), "
            "c.visible_traits, c.hidden_traits, l.id ORDER BY c.id",
            {"ids": need})
        while res.has_next():
            (cid, name, roles, gender, dob, noble, dead, vis, hid,
             anchor) = res.get_next()
            f = got.get(cid)
            if f is None:
                roles = list(roles or [])
                try:
                    key = role_key_of(roles)
                except Exception:
                    key = None
                f = got[cid] = {
                    "cid": cid, "name": name or "", "roles": roles,
                    "gender": gender, "dob": dob, "is_noble": bool(noble),
                    "dead": bool(dead), "role_key": key,
                    "traits": frozenset(list(vis or []) + list(hid or [])),
                    "anchors": set()}
            if anchor:
                f["anchors"].add(anchor)
        for c in need:
            cache[c] = got.get(c)
    return {c: cache.get(c) for c in cids}


def _awake_of(f, hour, day_key):
    """The schedule oracle's word, exactly as _people reads it."""
    try:
        from db import idle_engine
        return not idle_engine._is_asleep(
            {"cid": f["cid"], "role_key": f["role_key"]}, hour, day_key)
    except Exception:
        return True


def _on_watch_of(f, hour, awake):
    if not awake or f.get("role_key") not in _GUARD_KEYS:
        return False
    try:
        from db.schedule_model import _on_watch
        return bool(_on_watch(f["cid"], hour))
    except Exception:
        return False


def _age_of(f, date):
    try:
        from db.memory_gen import _age_on
        return _age_on(f.get("dob"), date)
    except Exception:
        return None


def _small_child(f, date):
    age = _age_of(f, date)
    return age is not None and age < SMALL_CHILD_AGE


def _person(f, date):
    """The shape label_for reads."""
    return {"cid": f["cid"], "name": f.get("name") or "",
            "roles": f.get("roles") or [], "gender": f.get("gender"),
            "age": _age_of(f, date), "is_noble": bool(f.get("is_noble"))}


def _building_of(conn, room_id, hour_abs):
    """The building that holds `room_id` — {"id", "fort", "rooms": {rid:
    info}, "home": {anchor ids}, "lightable": {rid}} — or None. Read once a
    game hour (a keep materializes lazily; an hour is soon enough)."""
    if not room_id:
        return None
    bid = _STATE["room_bld"].get(room_id)
    if bid is None:
        row = _one(conn, "MATCH (b:LocationNode)-[:CONTAINS]->"
                         "(r:LocationNode {id: $id}) WHERE r.type = 'Room' "
                         "RETURN b.id ORDER BY b.id LIMIT 1", {"id": room_id})
        if not row:
            return None
        bid = row[0]
        if len(_STATE["room_bld"]) > 512:
            _STATE["room_bld"].clear()
        _STATE["room_bld"][room_id] = bid
    hit = _STATE["bld"].get(bid)
    if hit is not None and hit["hour"] == hour_abs:
        return hit
    rooms = {}
    res = conn.execute(
        "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.blob, r.z_level, r.name "
        "ORDER BY r.id", {"b": bid})
    while res.has_next():
        rid, raw, z, nm = res.get_next()
        meta = light_state._meta_from(raw, z, nm)
        aperture, outdoor = light_state.room_aperture(meta[0], meta[1],
                                                      meta[2])
        rooms[rid] = {"meta": meta, "role": meta[0], "aperture": aperture,
                      "outdoor": outdoor,
                      "cls": light_state.schedule_class(
                          meta[0], meta[1], nm, bedroom=meta[4])}
    lightable = set()
    if rooms:
        res = conn.execute(
            "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
            "WHERE r.id IN $ids AND a.type = 'AssetPoint' "
            "RETURN r.id, a.name", {"ids": list(rooms)})
        while res.has_next():
            rid, nm = res.get_next()
            if light_state.is_lightable(nm, rooms[rid]["outdoor"]):
                lightable.add(rid)
    fort = None
    trow = _one(conn, "MATCH (b:LocationNode {id: $b}) RETURN b.type",
                {"b": bid})
    if trow and trow[0] == "Fortification":
        fort = bid
    else:
        frow = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->"
                          "(b:LocationNode {id: $b}) "
                          "WHERE f.type = 'Fortification' "
                          "RETURN f.id ORDER BY f.id LIMIT 1", {"b": bid})
        fort = frow[0] if frow else None
    # HOME: a household under its own roof. A castle's household is
    # LOCATED_IN the fort's structures (roster.fort_roster); a house's, the
    # house. Either way: the fort tree, or the building and its rooms.
    home = {bid} | set(rooms)
    if fort:
        try:
            from db.roster import fort_tree_ids
            home |= set(fort_tree_ids(conn, fort))
        except Exception:
            home.add(fort)
    out = {"id": bid, "fort": fort, "rooms": rooms, "home": home,
           "lightable": lightable, "hour": hour_abs}
    if len(_STATE["bld"]) > 16:
        _STATE["bld"].clear()
    _STATE["bld"][bid] = out
    return out


def _room_info(conn, room_id, hour_abs):
    """(building or None, room info) for any room, in the lord's building or
    not (the idle executor's soul may stand anywhere)."""
    bld = _building_of(conn, room_id, hour_abs)
    if bld and room_id in bld["rooms"]:
        return bld, bld["rooms"][room_id]
    meta = light_state._room_meta(conn, room_id)
    aperture, outdoor = light_state.room_aperture(meta[0], meta[1], meta[2])
    return bld, {"meta": meta, "role": meta[0], "aperture": aperture,
                 "outdoor": outdoor,
                 "cls": light_state.schedule_class(meta[0], meta[1], meta[3],
                                                   bedroom=meta[4])}


def _room_read(conn, room_id, rinfo, d, m):
    """(base, fits): the room's light without anyone carrying anything, and
    its LIGHTABLE fittings in idx order as {"id", "name", "idx", "blob",
    "lit" (effective), "sched" (the household's schedule)}."""
    fittings = light_state.room_lights(conn, room_id,
                                       outdoor=rinfo["outdoor"])
    base = light_state._compute_base(rinfo["meta"], fittings, d, m)
    lightables = sorted((f for f in fittings
                         if light_state.is_lightable(f[1], rinfo["outdoor"])),
                        key=lambda f: f[0])
    fits = []
    for idx, (aid, name, blob) in enumerate(lightables):
        fits.append({"id": aid, "name": name or "", "idx": idx,
                     "blob": light_state._blob(blob),
                     "lit": bool(base["lit"].get(aid)),
                     "sched": light_state.scheduled_lit(
                         base["cls"], idx, d, m, name, rinfo["aperture"])})
    return base, fits


def _hand(conn, cid, fit, lit, now_tick):
    """One soul's hand on one fitting, if the hour allows it. True if done."""
    verb = "light" if lit else "snuff"
    if not _hand_ok(cid, fit["id"], verb, now_tick):
        return False
    if not light_state.set_asset_lit(conn, fit["id"], lit, by=cid):
        return False
    _note_hand(cid, fit["id"], verb, now_tick)
    return True


def _npc_lit_standing(fit, player_id):
    """A light that burns only because a SOUL's hand lit it: an override by
    a cid, still standing, that the schedule would not keep lit."""
    b = fit["blob"]
    return (fit["lit"] and not fit["sched"] and b.get("lit") is True
            and b.get("lit_at") is not None
            and _is_npc_hand(b.get("by"), player_id))


def _nouns(names):
    """Distinct singular nouns, in order — one line per kind of light."""
    out = []
    for n in names:
        one = noun_for(n)[0]
        if one not in out:
            out.append(one)
    return out


# ---------------------------------------------------------------------------
# One pass over the lord's building
# ---------------------------------------------------------------------------

class _Pass:
    """What one pass knows, with the dearer reads (the sneaks, the lord's
    sleep and his light) taken only if some rule asks."""

    def __init__(self, conn, pid, proom, bld, d, m, now_tick, occ, awake,
                 facts, prev_occ, prev_awake):
        self.conn, self.pid, self.proom, self.bld = conn, pid, proom, bld
        self.d, self.m, self.now_tick = d, m, now_tick
        self.rooms = bld["rooms"]
        self.occ, self.awake, self.facts = occ, awake, facts
        self.prev_occ, self.prev_awake = prev_occ, prev_awake
        hour = m // 60
        self.on_watch = {c for c in occ
                         if facts.get(c)
                         and _on_watch_of(facts[c], hour, awake.get(c))}
        self._sneaks = self._beats = None
        self._p_awake = self._p_sneak = self._carried = None
        self.errand_actors = set()

    def sneaks(self):
        if self._sneaks is None:
            try:
                from db import sneak_state
                self._sneaks = dict(sneak_state.sneaking_now(
                    self.conn, self.bld.get("fort")) or {})
            except Exception:
                self._sneaks = {}
        return self._sneaks

    def beats(self):
        """{cid: {"template", "event_id", "room", "partner"}}: the cast of
        live secret beats (sneak_state's projection), with the room each
        beat stages them in."""
        if self._beats is None:
            self._beats = {}
            if self.bld.get("fort"):
                try:
                    from db import sneak_state
                    self._beats = dict(sneak_state._beat_sneakers(
                        self.conn, self.bld["fort"]) or {})
                except Exception:
                    self._beats = {}
        return self._beats

    def hidden(self, cid):
        return cid in self.sneaks()

    def player_awake(self):
        if self._p_awake is None:
            self._p_awake = not player_asleep(self.conn)
        return self._p_awake

    def player_sneaking(self):
        if self._p_sneak is None:
            try:
                from db import sneak_state
                self._p_sneak = bool(sneak_state.is_sneaking(self.conn,
                                                             self.pid))
            except Exception:
                self._p_sneak = False
        return self._p_sneak

    def carried(self):
        if self._carried is None:
            self._carried = _carried_weight(self.conn, self.pid)
        return self._carried

    def awake_here(self, room):
        """The awake souls in `room` the household can see (not skulking)."""
        return sorted(c for c, r in self.occ.items()
                      if r == room and self.awake.get(c)
                      and not self.hidden(c))

    def player_counts(self, room):
        """The lord in the room, awake and not hiding: somebody is there."""
        return (self.proom == room and self.player_awake()
                and not self.player_sneaking())

    def seen(self, room):
        """Does the lord see what happens in `room`? His own room, awake."""
        return self.proom == room and self.player_awake()

    def occupants(self, room):
        return [{"cid": c, "awake": bool(self.awake.get(c)),
                 "sneaking": self.hidden(c), "on_watch": c in self.on_watch}
                for c, r in sorted(self.occ.items()) if r == room]

    def label(self, room, cid, base):
        """The lord's name for `cid`, by the light of `base`."""
        f = self.facts.get(cid)
        if not f:
            return "someone"
        lv = light_state.with_presence(base, self.occupants(room),
                                       self.carried())["level"]
        dark = light_state.level_rank(lv) <= light_state.level_rank("dark")
        return label_for(self.conn, self.pid, _person(f, self.d),
                         date=self.d, dark=dark, room_id=room)


def _has_flame(P, cid, room, base):
    """A flame to light it with: at home (a household under its own roof),
    or a flame already here — a burning fitting or a kept fire, a light
    somebody carries in, the lord's own lit light."""
    f = P.facts.get(cid)
    if f and (f["anchors"] & (P.bld.get("home") or set())):
        return True
    if any(base["lit"].values()):
        return True
    for o in P.occupants(room):
        if light_state.presence_carries(base, o):
            return True
    return P.proom == room and P.carried() > 0


def _errand_actors():
    """Souls whose feet belong to an errand. Read BEFORE _NPC_LOCK is taken:
    the errand table's own lock is held by code that goes on to take the
    idle pump's, and the pump takes ours."""
    try:
        from db import errand_engine
        return set(errand_engine.active_actor_cids())
    except Exception:
        return set()


def _passing_through(cid, room, errand_actors=()):
    """Is this soul only WALKING THROUGH `room`? On a hunt, a tail, a lead or
    an errand — or walking of her own accord to somewhere else."""
    try:
        from db import idle_engine as ie
        n = ie._notes.get(cid) or {}
    except Exception:
        n = {}
    g = n.get("goto")
    if g:
        return g.get("dest") != room
    if n.get("search") or n.get("follow") or n.get("lead"):
        return True
    return cid in errand_actors


def _npc_run(conn, locations, player_id):
    """The souls' own lights across one pass: who arrived, who left, who lay
    down, and the watch at its post — in the lord's building only."""
    if not locations:
        return []
    pid = player_id or _player_id(conn)
    proom = locations.get(pid) if pid else None
    if not proom:
        return []
    d, m, now_tick = _when_now(conn)
    if d is None:
        return []
    with _LOCK:
        _bind(conn)
    errand_actors = _errand_actors()
    with _NPC_LOCK:
        return _npc_step(conn, locations, pid, proom, d, m, now_tick,
                         errand_actors)


def _npc_step(conn, locations, pid, proom, d, m, now_tick, errand_actors):
    hour_abs = now_tick // 60
    bld = _building_of(conn, proom, hour_abs)
    pinfo = (bld or {}).get("rooms", {}).get(proom)
    if pinfo is None or (pinfo["outdoor"]
                         and pinfo["role"] not in light_state.OUTDOOR_ROLES):
        _STATE["npc"] = None     # a town street, or nowhere: nothing here
        return []
    rooms = bld["rooms"]
    occ = {c: r for c, r in locations.items() if c != pid and r in rooms}
    facts = _facts(conn, list(occ), hour_abs)
    occ = {c: r for c, r in occ.items()
           if facts.get(c) and not facts[c]["dead"]}
    hour, day_key = m // 60, d.isoformat()
    awake = {c: _awake_of(facts[c], hour, day_key) for c in occ}
    prev = _STATE.get("npc")
    _STATE["npc"] = {"bld": bld["id"], "tick": now_tick, "occ": dict(occ),
                     "awake": dict(awake)}
    if not prev or prev["bld"] != bld["id"] or now_tick < prev["tick"]:
        # First sight of this building (or the clock ran back): nobody has
        # ARRIVED anywhere, they were simply there.
        return []
    p_occ, p_awake = prev["occ"], prev["awake"]
    arrived = sorted(c for c, r in occ.items() if p_occ.get(c) != r)
    left = sorted(c for c, r in p_occ.items() if occ.get(c) != r)
    # Lay down to sleep: asleep now, and either just came to this room or
    # was awake in it at the last pass.
    laid = sorted(c for c, r in occ.items() if not awake[c]
                  and (p_occ.get(c) != r or p_awake.get(c)))
    P = _Pass(conn, pid, proom, bld, d, m, now_tick, occ, awake, facts,
              p_occ, p_awake)
    P.errand_actors = errand_actors
    touched = ({occ[c] for c in arrived} | {p_occ[c] for c in left}
               | {occ[c] for c in laid})
    # The watch looks round his post every five minutes (a light is found
    # out ten minutes after it went dark anyway) — not a room read per post
    # on every stride of a long wait.
    # (Elapsed, not a modulo: a long wait's strides are seven or eight
    # minutes wide and would step over a fixed minute for a long while.)
    watch = set()
    last_round = _STATE.get("watch_at")
    if last_round is None \
            or not (0 <= now_tick - last_round < WATCH_ROUND_MIN):
        watch = {occ[c] for c in P.on_watch
                 if rooms[occ[c]]["cls"] == "watch"}
        if watch:
            _STATE["watch_at"] = now_tick
    todo = sorted(r for r in (touched | watch)
                  if r in rooms and r in bld["lightable"])
    lines = []
    for room in todo:
        try:
            lines.extend(_npc_room(P, room, arrived, left, laid))
        except Exception as exc:
            print(f"[lamplighter] the souls' lights in {room} skipped: {exc}")
    if lines:
        print(f"[lamplighter] souls' own hands: {' | '.join(lines)}")
    return lines


def _npc_room(P, room, arrived, left, laid):
    """Every rule, in one room, in a fixed order: the watch first (he is at
    his post), then who went out, who lay down, who skulks, who came in."""
    conn, now = P.conn, P.now_tick
    rinfo = P.rooms[room]
    cls = rinfo["cls"]
    base, fits = _room_read(conn, room, rinfo, P.d, P.m)
    if not fits:
        return []
    lines = []

    def say(tmpl, label, names):
        for one in _nouns(names):
            line = _cap(tmpl.format(name=label, thing=one))
            if line not in lines:
                lines.append(line)

    # --- THE WATCH ----------------------------------------------------------
    if cls == "watch":
        guards = [c for c in sorted(P.on_watch)
                  if P.occ.get(c) == room and not P.hidden(c)]
        if guards:
            g = guards[0]
            done = []
            for f in fits:
                b = f["blob"]
                if f["lit"] or not f["sched"] or b.get("lit") is not False \
                        or b.get("lit_at") is None or b.get("by") == g:
                    continue
                try:
                    lit_at = int(b["lit_at"])
                except (TypeError, ValueError):
                    continue
                if now - lit_at < RELIGHT_AFTER_MIN or _relit_fresh(b, now):
                    continue
                if _hand(conn, g, f, True, now):
                    _stamp_relit(conn, f["id"], now)
                    done.append(f["name"])
            if done:
                _watch_alarm(P, g)
                base, fits = _room_read(conn, room, rinfo, P.d, P.m)
                if P.seen(room):
                    say(LINE_WATCH_RELIGHT, P.label(room, g, base), done)

    # --- A MISER PINCHES OUT HIS OWN LIGHT ON HIS WAY OUT -------------------
    for c in left:
        if P.prev_occ.get(c) != room or not P.prev_awake.get(c):
            continue
        fc = P.facts.get(c)
        if not fc or not (fc["traits"] & MISER_TRAITS):
            continue
        mine = [f for f in fits if _npc_lit_standing(f, P.pid)
                and f["blob"].get("by") == c
                and not _always_lit(cls, f["idx"], f["name"])
                and not _relit_fresh(f["blob"], now)]
        done = [f["name"] for f in mine if _hand(conn, c, f, False, now)]
        if done:
            if P.seen(room):
                say(LINE_NPC_PINCHES, P.label(room, c, base), done)
            base, fits = _room_read(conn, room, rinfo, P.d, P.m)

    # --- A FEARFUL SOUL LYING DOWN KEEPS A LIGHT -----------------------------
    # Lit if the room is below `dim` and she has a flame to hand, whoever else
    # is about. (A small child's light is kept by never being put out: below.)
    for c in laid:
        fc = P.facts.get(c)
        if P.occ.get(c) != room or not fc \
                or not (fc["traits"] & FEARFUL_TRAITS) \
                or _small_child(fc, P.d):
            continue
        if light_state.level_rank(base["level"]) \
                >= light_state.level_rank("dim"):
            break
        target = next((f for f in fits if not f["lit"]), None)
        if target is None or not _has_flame(P, c, room, base):
            continue
        if _hand(conn, c, target, True, now):
            base, fits = _room_read(conn, room, rinfo, P.d, P.m)
            if P.seen(room):
                say(LINE_NPC_LIGHTS, P.label(room, c, base),
                    [target["name"]])
            break

    # --- LAST ONE OUT, OR LYING DOWN ------------------------------------------
    if not P.awake_here(room) and not P.player_counts(room):
        actors = [c for c in left if P.prev_occ.get(c) == room
                  and P.prev_awake.get(c) and not P.hidden(c)]
        actors += [c for c in laid if P.occ.get(c) == room]
        sleepers = [c for c, r in P.occ.items()
                    if r == room and not P.awake.get(c)]
        # Where a fearful soul or a small child sleeps, the light stays.
        keepers = [c for c in sleepers
                   if (P.facts[c]["traits"] & FEARFUL_TRAITS)
                   or _small_child(P.facts[c], P.d)]
        if actors and not keepers:
            actor = actors[0]
            victims = [f for f in fits if _npc_lit_standing(f, P.pid)
                       and not _always_lit(cls, f["idx"], f["name"])
                       and not _relit_fresh(f["blob"], now)]
            done = [f["name"] for f in victims
                    if _hand(conn, actor, f, False, now)]
            if done:
                if P.seen(room):
                    say(LINE_NPC_PINCHES, P.label(room, actor, base), done)
                base, fits = _room_read(conn, room, rinfo, P.d, P.m)

    # --- SNEAKERS -------------------------------------------------------------
    skulkers = sorted(c for c, rec in P.beats().items()
                      if P.occ.get(c) == room and rec.get("room") == room
                      and P.awake.get(c))
    if skulkers and not P.awake_here(room) and not P.player_counts(room):
        actor = skulkers[0]
        done = [f["name"] for f in fits if f["lit"]
                and _hand(conn, actor, f, False, now)]
        if done:
            if P.seen(room):
                label = "someone"
                try:
                    from db import sneak_state
                    if sneak_state.visible_to(conn, P.pid, actor,
                                              P.bld.get("fort")):
                        label = P.label(room, actor, base)
                except Exception:
                    label = "someone"
                say(LINE_SNEAK_SNUFF, label, done)
            base, fits = _room_read(conn, room, rinfo, P.d, P.m)

    # --- ARRIVE TO STAY -------------------------------------------------------
    if not rinfo["outdoor"]:          # out of doors a soul carries its own
        for c in arrived:
            if P.occ.get(c) != room or not P.awake.get(c) or P.hidden(c):
                continue
            fc = P.facts[c]
            if _small_child(fc, P.d) \
                    or _passing_through(c, room, P.errand_actors):
                continue
            target = None
            if cls == "sacred" and (fc["traits"] & PIOUS_TRAITS):
                # The zealous keep the chapel lamp: one put out against the
                # household's own keeping is lit again, whatever the hour.
                target = next((f for f in fits if not f["lit"] and f["sched"]
                               and light_state._LAMP_RE.search(f["name"])),
                              None)
            if target is None:
                # A miser lights only when he must: in the pitch dark.
                floor = "dark" if (fc["traits"] & MISER_TRAITS) else "dim"
                if light_state.level_rank(base["level"]) \
                        >= light_state.level_rank(floor):
                    continue
                target = next((f for f in fits if not f["lit"]), None)
            if target is None or not _has_flame(P, c, room, base):
                continue
            if _hand(conn, c, target, True, now):
                base, fits = _room_read(conn, room, rinfo, P.d, P.m)
                if P.seen(room):
                    say(LINE_NPC_LIGHTS, P.label(room, c, base),
                        [target["name"]])
    return lines


def _watch_alarm(P, guard_cid):
    """Something is amiss: a light was put out on the watch's own post. His
    eyes sharpen against whoever is skulking in the keep this hour
    (sneak_state's suspicion — the same store a heard noise feeds)."""
    try:
        from db import sneak_state
        for sneaker in sorted(P.sneaks()):
            if sneaker != guard_cid:
                sneak_state.raise_suspicion(guard_cid, sneaker, P.now_tick)
    except Exception as exc:
        print(f"[lamplighter] the watch's suspicion skipped: {exc}")


# ---------------------------------------------------------------------------
# The private hour
# ---------------------------------------------------------------------------

def private_moment(conn, room_id, cids, *, locations=None, player_id=None,
                   events=None):
    """A private moment begins in `room_id` for `cids` (the pair abed, or a
    soul alone at her private hour): with nobody else awake there, one light
    goes out. Returns the fitting's id, or None. The beat names nobody; with
    no `events` list at hand it waits for the next pass. Never raises."""
    try:
        with _LOCK:
            _bind(conn)
        with _NPC_LOCK:
            return _private_moment(conn, room_id, cids, locations or {},
                                   player_id, events)
    except Exception as exc:
        print(f"[lamplighter] private moment skipped: {exc}")
        return None


def _private_moment(conn, room_id, cids, locations, player_id, events):
    cids = sorted({c for c in (cids or ()) if c})
    if not room_id or not cids:
        return None
    d, m, now_tick = _when_now(conn)
    if d is None:
        return None
    pid = player_id or _player_id(conn)
    bld, rinfo = _room_info(conn, room_id, now_tick // 60)
    others = sorted(c for c, r in locations.items()
                    if r == room_id and c not in cids and c != pid)
    facts = _facts(conn, others, now_tick // 60)
    hour, day_key = m // 60, d.isoformat()
    fort = (bld or {}).get("fort")
    try:
        from db import sneak_state
        sneaks = set(sneak_state.sneaking_now(conn, fort) or ())
    except Exception:
        sneaks = set()
    for c in others:
        f = facts.get(c)
        if f and not f["dead"] and c not in sneaks \
                and _awake_of(f, hour, day_key):
            return None            # somebody is watching: nothing is private
    here = bool(pid) and locations.get(pid) == room_id
    p_awake = here and not player_asleep(conn)
    if p_awake and pid not in sneaks:
        return None
    base, fits = _room_read(conn, room_id, rinfo, d, m)
    target = next((f for f in fits if f["lit"]
                   and not _always_lit(rinfo["cls"], f["idx"], f["name"])),
                  None)
    if target is None or not _hand(conn, cids[0], target, False, now_tick):
        return None
    if p_awake:
        line = _cap(LINE_PRIVATE_OUT.format(
            thing=noun_for(target["name"])[0]))
        if events is not None:
            events.append(line)
        else:
            _STATE["pending"].append((room_id, line))
    print(f"[lamplighter] a private hour in {room_id}: "
          f"{target['name']} put out")
    return target["id"]


def _flush_pending(conn, locations, player_id):
    """Beats made where no event list was at hand (a scene's close), said on
    the next pass — if the lord still stands where it happened."""
    with _NPC_LOCK:
        pend = list(_STATE.get("pending") or [])
        _STATE["pending"] = []
    if not pend:
        return []
    pid = player_id or _player_id(conn)
    proom = (locations or {}).get(pid) if pid else None
    return [line for room, line in pend if room == proom]


# ---------------------------------------------------------------------------
# The idle brain's own choice: `light` / `snuff`
# ---------------------------------------------------------------------------

def _snuffable(fits, cid, player_id, now_tick):
    """What a soul may put out of her own accord, in the order she would:
    her own light first, then another soul's, then the household's (the last
    lit first) — never a light a servant relit inside the hour. The caller
    has already taken out the always-lit ones."""
    lit = [f for f in fits if f["lit"] and not _relit_fresh(f["blob"],
                                                              now_tick)]
    own = [f for f in lit if f["blob"].get("by") == cid]
    other = [f for f in lit if f not in own
             and _is_npc_hand(f["blob"].get("by"), player_id)]
    rest = sorted((f for f in lit if f not in own and f not in other),
                  key=lambda f: -f["idx"])
    return own + other + rest


def lights_here(conn, cid, room_id, *, traits=None, player_id=None):
    """What one soul standing in `room_id` could do with its lights — DATA
    for the idle brain's ctx and the understudy, never prose. None when the
    room holds nothing to light or snuff:

      {"room", "level", "cls", "unlit": [ids], "snuffable": [ids],
       "needless": [ids], "flame", "can_light", "can_snuff"}

    `needless`: lights a soul's hand lit that the room would do without and
    stay `dim` (what a miser puts out). `can_light`: something to light, the
    room below `dim` (a miser: in the pitch dark), a flame to hand (at home,
    or a flame already in the room), and no small child's hand."""
    if not room_id or not cid:
        return None
    try:
        d, m, now_tick = _when_now(conn)
        if d is None:
            return None
        with _LOCK:
            _bind(conn)
        with _NPC_LOCK:
            bld, rinfo = _room_info(conn, room_id, now_tick // 60)
            base, fits = _room_read(conn, room_id, rinfo, d, m)
            if not fits:
                return None
            cls = rinfo["cls"]
            keep = [f for f in fits
                    if not _always_lit(cls, f["idx"], f["name"])]
            snuff = _snuffable(keep, cid, player_id, now_tick)
            needless = [f["id"] for f in keep
                        if _npc_lit_standing(f, player_id)
                        and base["score"] - light_state.fitting_weight(
                            f["name"]) >= 1.0]
            unlit = [f["id"] for f in fits if not f["lit"]]
            f_me = _facts(conn, [cid], now_tick // 60).get(cid)
            child = bool(f_me) and _small_child(f_me, d)
            floor = "dark" if (set(traits or ()) & MISER_TRAITS) else "dim"
            flame = bool(f_me and bld and (f_me["anchors"] & bld["home"]))
            flame = flame or any(base["lit"].values())
            return {"room": room_id, "level": base["level"], "cls": cls,
                    "unlit": unlit, "snuffable": [f["id"] for f in snuff],
                    "needless": needless, "flame": flame,
                    "can_light": (bool(unlit) and flame and not child
                                  and light_state.level_rank(base["level"])
                                  < light_state.level_rank(floor)),
                    "can_snuff": bool(snuff) and not child}
    except Exception as exc:
        print(f"[lamplighter] lights_here skipped: {exc}")
        return None


def npc_light(conn, cid, room_id, act, *, locations=None, player_id=None,
              events=None, name=None):
    """The idle executor's `light` / `snuff`: the soul's own hand, through
    act_engine's own verb (`_act_light`, unbilled — the pump owns the clock).
    Returns the applied tag ("light:candle", "snuff:torch") or "brood" when
    there is nothing to do it to, no flame, or the hour's hand is spent."""
    if act not in ("light", "snuff") or not room_id or not cid:
        return "brood"
    try:
        with _LOCK:
            _bind(conn)
        with _NPC_LOCK:
            return _npc_light(conn, cid, room_id, act, locations or {},
                              player_id, events, name)
    except Exception as exc:
        print(f"[lamplighter] {cid}'s own {act} skipped: {exc}")
        return "brood"


def _npc_light(conn, cid, room_id, act, locations, player_id, events, name):
    d, m, now_tick = _when_now(conn)
    if d is None:
        return "brood"
    hour_abs = now_tick // 60
    pid = player_id or _player_id(conn)
    bld, rinfo = _room_info(conn, room_id, hour_abs)
    base, fits = _room_read(conn, room_id, rinfo, d, m)
    f_me = _facts(conn, [cid], hour_abs).get(cid)
    if not f_me or f_me["dead"] or _small_child(f_me, d):
        return "brood"
    here = sorted(c for c, r in locations.items()
                  if r == room_id and c != pid)
    facts = dict(_facts(conn, here, hour_abs))
    facts[cid] = f_me
    occ = {c: room_id for c in here if facts.get(c)}
    occ[cid] = room_id
    hour, day_key = m // 60, d.isoformat()
    awake = {c: _awake_of(facts[c], hour, day_key) for c in occ}
    awake[cid] = True                  # she is taking a turn: awake
    P = _Pass(conn, pid, locations.get(pid) if pid else None,
              bld or {"rooms": {room_id: rinfo}, "home": set(),
                      "fort": None},
              d, m, now_tick, occ, awake, facts, {}, {})
    if act == "light":
        target = next((f for f in fits if not f["lit"]), None)
        if target is None or not _has_flame(P, cid, room_id, base):
            return "brood"
    else:
        keep = [f for f in fits
                if not _always_lit(rinfo["cls"], f["idx"], f["name"])]
        choice = _snuffable(keep, cid, pid, now_tick)
        target = choice[0] if choice else None
        if target is None:
            return "brood"
    if not _hand_ok(cid, target["id"], act, now_tick):
        return "brood"
    before = base
    import act_engine
    actor = {"id": cid, "name": name or f_me.get("name") or "Someone",
             "roles": list(f_me.get("roles") or [])}
    res = act_engine._act_light(
        conn, None, actor, act,
        {"id": target["id"], "name": target["name"],
         "blob": json.dumps(target["blob"])},
        in_parley=False, bill=False)
    if not (res or {}).get("ok"):
        return "brood"
    _note_hand(cid, target["id"], act, now_tick)
    one = noun_for(target["name"])[0]
    if events is not None and P.seen(room_id):
        if act == "light":
            after, _fits = _room_read(conn, room_id, rinfo, d, m)
            line = LINE_NPC_LIGHTS.format(name=P.label(room_id, cid, after),
                                          thing=one)
        else:
            line = LINE_NPC_PINCHES.format(
                name=P.label(room_id, cid, before), thing=one)
        events.append(_cap(line))
    return f"{act}:{one}"
