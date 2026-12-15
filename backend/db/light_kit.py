"""The lord's own lights — his tinderbox, his horn lantern, his candles.

The one door for everything the player CARRIES that burns (room lighting
epic, WP-INV). Fittings on the walls are `light_state`'s; this module is the
satchel's half:

    ensure_light_kit(conn, player)       the kit exists (new AND old saves),
                                         burn is settled, the stores restock
    carried_light(conn, player_id)       the ONE lit carried item, or None
    carried_weight(conn, player_id)      its light (candle 1, lantern 2,
                                         torch 3; 0.0 when none) — /api/room
                                         and the sneak dice read this name
    have_flame(conn, player_id, room_id) a lit fitting in the room, or a lit
                                         carried light
    strike(conn, player_id)              one tinderbox strike
    set_carried(conn, player_id, item_id, lit)   light it / put it out

The user's words (2026-09-25): "Tinderbox could be in everyone's inventory,
and maybe it can run out after extended use (I don't want it to be a big
deal, maybe after a couple week's constant usage?) ... portable lights ...
could also go in inventory and expire like a tinderbox (probably quicker
too)" — and "Let's make light free". Hence:

  - THE ITEMS ARE WORTH NOTHING AND CANNOT BE SOLD (`value` 0,
    `blob.unsellable`). The household restocks them free once a day at the
    lord's own seat; a fence that bought them would turn that into a mint
    (review amendment 9). trade_engine refuses the flag.
  - BURNING IS DERIVED, NEVER TICKED: `remaining = burn_left - (tick_now -
    lit_since)`. Nothing on /api/tick owes a cursor for it. It is checked
    lazily wherever the carried light is read; at nothing left a candle is
    gone and a lantern is empty, and the player is told on the ambient
    queue (tick_engine.queue_ambient — the channel every background line
    already rides to the pulse and the walks).
  - THE RESTOCK DAY RIDES THE ITEMS' OWN BLOBS (`stores_day`), derived on
    read like the burn — no new column, no daily pass.
  - ONE LIT CARRIED LIGHT AT A TIME. Lighting anything needs a flame: a lit
    fitting in the room, the light already in your hand, else a strike of
    the tinderbox. Putting a light out is free.

Candles: a lord whose seat is RICH (castle_style's wealth — the fort's name
and where it stands, never its treasury, so it does not move with play)
carries Beeswax Candles (5 h); every other lord Tallow Candles (4 h).

MIRROR: none. Player-facing lines only — nothing here enters a prompt.
"""

import json
import threading
import uuid

import world_clock

# ---------------------------------------------------------------------------
# The items
# ---------------------------------------------------------------------------

TINDERBOX = "Tinderbox"
LANTERN = "Horn Lantern"
TALLOW = "Tallow Candle"
BEESWAX = "Beeswax Candle"

TINDER_STRIKES = 70        # a strike per light: ~2 weeks of constant use
LANTERN_BURN = 600         # ten hours of oil
TALLOW_BURN = 240          # four hours
BEESWAX_BURN = 300         # five hours
CANDLES_KEPT = 3           # the stores top the candles back up to this
TINDER_REPLACE_UNDER = 10  # ...and replace a tinderbox with fewer strikes

BONUS_TINDER = "tinder"
BONUS_LIGHT = "light"

# How much light a carried flame throws (light_state's carried term).
CARRIED_WEIGHTS = {"candle": 1.0, "lantern": 2.0, "torch": 3.0}

# The lines the player reads (not prompt text).
LINE_CANDLE_OUT = "Your candle gutters out."
LINE_LANTERN_OUT = "Your lantern's oil is spent."
LINE_TINDER_SPENT = "Your tinderbox is spent."
LINE_ALREADY = "You already carry a light."
LINE_RESTOCK = "The household stores have seen to your lantern and candles."
LINE_NO_FLAME = "You have nothing to light it with."

# Tinderbox bands (strikes left): the satchel says these, never the number.
_TINDER_WELL = 30
_TINDER_LOW = 10

# Below this many minutes a flame is "not long now" / "the oil is low".
_LOW_CANDLE_MIN = 40
_LOW_OIL_MIN = 120

_LOCK = threading.RLock()


def _tinderbox_blob():
    return {"kind": "tinderbox", "strikes": TINDER_STRIKES,
            "max": TINDER_STRIKES, "unsellable": True}


def _light_blob(light, burn):
    return {"kind": "light", "light": light, "burn_left": int(burn),
            "burn_max": int(burn), "lit_since": None, "unsellable": True}


def _candle_spec(rich):
    return (BEESWAX, BEESWAX_BURN) if rich else (TALLOW, TALLOW_BURN)


# ---------------------------------------------------------------------------
# Small plumbing
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _pid_of(player):
    if isinstance(player, dict):
        return player.get("id")
    return player


def _parse(raw):
    try:
        if isinstance(raw, str) and raw:
            b = json.loads(raw)
            return b if isinstance(b, dict) else {}
        return dict(raw) if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _now(conn):
    """The absolute game minute (world_clock.tick_index)."""
    try:
        return int(world_clock.tick_index(conn))
    except Exception:
        return 0


def _say(lines, events):
    """Hand player-facing lines out: into the caller's `events` list, or —
    when nobody is returning them — onto the ambient queue that the pulse
    and the walks drain."""
    lines = [ln for ln in lines if ln]
    if not lines:
        return
    if events is not None:
        events.extend(lines)
        return
    try:
        import tick_engine
        tick_engine.queue_ambient(lines)
    except Exception as exc:
        print(f"[light_kit] could not queue {lines!r}: {exc}")


def _is_player(conn, pid):
    if not pid:
        return False
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN 'Player' IN c.roles", {"id": pid})
        return bool(row and row[0])
    except Exception:
        return False


def _kit_rows(conn, pid):
    """The player's kit items, sorted by id: [{"id", "name", "blob"}] with
    the blob parsed. Only items whose blob says tinderbox or light."""
    out = []
    try:
        for iid, name, raw in _rows(
                conn,
                "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                "WHERE i.bonus = 'tinder' OR i.bonus = 'light' "
                "RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": pid}):
            b = _parse(raw)
            if b.get("kind") in ("tinderbox", "light"):
                out.append({"id": iid, "name": name or "", "blob": b})
    except Exception:
        return []
    return out


def _save(conn, iid, blob):
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": iid, "b": json.dumps(blob)})


def _create(conn, pid, name, bonus, blob):
    iid = f"item_{uuid.uuid4().hex[:12]}"
    params = {"id": iid, "name": name, "bonus": bonus,
              "b": json.dumps(blob)}
    q = ("CREATE (i:ItemNode {id: $id, name: $name, value: 0, "
         "bonus: $bonus, blob: $b})")
    try:
        conn.execute(q, params)
    except Exception:
        # A world whose ItemNode never grew its lazy `blob` column
        # (post_engine adds it at boot). Add it once and try again.
        try:
            conn.execute("ALTER TABLE ItemNode ADD blob STRING DEFAULT ''")
        except Exception:
            pass
        conn.execute(q, params)
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": iid})
    return iid


def _delete(conn, iid):
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})


# ---------------------------------------------------------------------------
# Where the lord lives, and where he stands
# ---------------------------------------------------------------------------

_PLACE_TYPES = ("Fortification", "Settlement", "Village")


def _live_room(conn, pid, locations=None):
    """The player's room: the live locations dict (main's
    character_locations through tick_engine), else his LOCATED_IN anchor."""
    if locations is None:
        try:
            import tick_engine
            getter = getattr(tick_engine, "_get_locations", None)
            locations = getter() if getter else None
        except Exception:
            locations = None
    room = (locations or {}).get(pid)
    if room:
        return room
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
               {"id": pid})
    return row[0] if row else None


def _fort_above(conn, loc_id, hops=6):
    """The Fortification at or above a location (CONTAINS walked up, since
    LOCATED_IN does not nest), else None."""
    cur = loc_id
    for _ in range(hops):
        if not cur:
            return None
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                   {"id": cur})
        if not row:
            return None
        if row[0] == "Fortification":
            return cur
        if row[0] in _PLACE_TYPES:
            return None
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(l:LocationNode {id: $id}) RETURN p.id "
                        "ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return None


def home_seat(conn, pid):
    """The lord's own seat: the Fortification around his bed, else the one
    in his capital county (move_engine._home_fort's reading)."""
    bed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                     "(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1",
               {"id": pid})
    if bed:
        f = _fort_above(conn, bed[0])
        if f:
            return f
    cap = _one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                     "(:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
    if not cap:
        return None
    f = _one(conn, "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->"
                   "(f:LocationNode) WHERE f.type = 'Fortification' "
                   "RETURN f.id ORDER BY f.id LIMIT 1", {"id": cap[0]})
    return f[0] if f else None


def at_own_seat(conn, pid, locations=None):
    """Does the lord stand INSIDE his own seat — in a room of it, not out on
    the grounds at the gate (the fort node itself)?"""
    try:
        seat = home_seat(conn, pid)
        if not seat:
            return False
        room = _live_room(conn, pid, locations)
        if not room or room == seat:
            return False
        return _fort_above(conn, room) == seat
    except Exception:
        return False


def _seat_is_rich(conn, pid):
    """castle_style's wealth for the lord's seat — 'rich' buys beeswax."""
    try:
        seat = home_seat(conn, pid)
        if not seat:
            return False
        from db.castle_style import castle_style
        return castle_style(conn, seat, None).get("wealth") == "rich"
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Burn (derived) and the words the satchel says
# ---------------------------------------------------------------------------

def _lit(b):
    return b.get("kind") == "light" and b.get("lit_since") is not None


def _remaining(b, now):
    try:
        left = int(b.get("burn_left") or 0)
    except (TypeError, ValueError):
        left = 0
    if b.get("lit_since") is not None:
        try:
            spent = max(0, int(now) - int(b["lit_since"]))
        except (TypeError, ValueError):
            spent = 0
        left -= spent
    return max(0, left)


def _settle(conn, pid, rows, now, events):
    """Every lit carried light that has burnt out by `now`: a candle (or a
    torch) is gone, a lantern is emptied. Returns the rows still held."""
    kept = []
    for r in rows:
        b = r["blob"]
        if _lit(b) and _remaining(b, now) <= 0:
            if b.get("light") == "lantern":
                b["burn_left"] = 0
                b["lit_since"] = None
                _save(conn, r["id"], b)
                _say([LINE_LANTERN_OUT], events)
            else:
                _delete(conn, r["id"])
                _say([LINE_CANDLE_OUT], events)
                continue
        kept.append(r)
    return kept


_HOURS = {1: "an hour", 2: "two hours", 3: "three hours", 4: "four hours",
          5: "five hours", 6: "six hours", 7: "seven hours",
          8: "eight hours", 9: "nine hours", 10: "ten hours"}


def _hours(minutes):
    h = int(round(max(0, minutes) / 60.0))
    return _HOURS[max(1, min(10, h))]


def _noun(b):
    return {"lantern": "lantern", "torch": "torch"}.get(b.get("light"),
                                                        "candle")


def item_state(row, now):
    """What the satchel shows for one kit item — words, never numbers.
    {"kind", "light", "lit", "words", "can_light", "can_snuff"}"""
    b = row["blob"] if "blob" in row else row
    b = b if isinstance(b, dict) else _parse(b)
    if b.get("kind") == "tinderbox":
        s = int(b.get("strikes") or 0)
        words = ("well stocked" if s >= _TINDER_WELL
                 else "running low" if s >= _TINDER_LOW
                 else "nearly spent" if s > 0 else "spent")
        return {"kind": "tinderbox", "light": None, "lit": False,
                "words": words, "can_light": False, "can_snuff": False}
    light = b.get("light") or "candle"
    lit = _lit(b)
    rem = _remaining(b, now)
    full = rem >= int(b.get("burn_max") or rem or 1)
    if light == "lantern":
        if lit:
            words = ("the oil is low" if rem < _LOW_OIL_MIN
                     else f"burns about {_hours(rem)} more")
        elif rem <= 0:
            words = "unlit — the oil is spent"
        elif rem < _LOW_OIL_MIN:
            words = "unlit — the oil is low"
        elif full:
            words = "unlit, full of oil"
        else:
            words = f"unlit, oil for about {_hours(rem)}"
    else:
        if lit:
            words = ("guttering — not long now" if rem < _LOW_CANDLE_MIN
                     else f"burns about {_hours(rem)} more")
        elif full:
            words = "unlit"
        elif rem < _LOW_CANDLE_MIN:
            words = "unlit, a stub"
        else:
            words = f"unlit, good for about {_hours(rem)}"
    return {"kind": "light", "light": light, "lit": lit, "words": words,
            "can_light": (not lit) and rem > 0, "can_snuff": lit}


# ---------------------------------------------------------------------------
# The kit exists; the stores keep it
# ---------------------------------------------------------------------------

def grant_kit(conn, pid, now=None):
    """Mint the whole kit: a tinderbox, a horn lantern, three candles. A
    fresh kit counts as today's stocking (no restock line on day one)."""
    now = _now(conn) if now is None else now
    day = int(now) // 1440
    name, burn = _candle_spec(_seat_is_rich(conn, pid))
    tb = _tinderbox_blob()
    tb["stores_day"] = day
    _create(conn, pid, TINDERBOX, BONUS_TINDER, tb)
    lb = _light_blob("lantern", LANTERN_BURN)
    lb["stores_day"] = day
    _create(conn, pid, LANTERN, BONUS_LIGHT, lb)
    for _ in range(CANDLES_KEPT):
        cb = _light_blob("candle", burn)
        cb["stores_day"] = day
        _create(conn, pid, name, BONUS_LIGHT, cb)
    print(f"[light_kit] granted the light kit to {pid}.")


def restock_if_due(conn, pid, rows, now, events=None, locations=None):
    """Once per game day, while the lord stands inside his own seat: candles
    back up to three, the lantern refilled, a tinderbox under ten strikes
    replaced (a missing lantern or tinderbox is replaced too). One quiet
    line, and only if anything was wanting. The day is stamped on the kit's
    own blobs (`stores_day`)."""
    day = int(now) // 1440
    if any(r["blob"].get("stores_day") == day for r in rows):
        return False
    if not at_own_seat(conn, pid, locations):
        return False
    changed = False
    tinder = [r for r in rows if r["blob"].get("kind") == "tinderbox"]
    lanterns = [r for r in rows if r["blob"].get("kind") == "light"
                and r["blob"].get("light") == "lantern"]
    candles = [r for r in rows if r["blob"].get("kind") == "light"
               and r["blob"].get("light") == "candle"]
    if tinder:
        for r in tinder[:1]:
            if int(r["blob"].get("strikes") or 0) < TINDER_REPLACE_UNDER:
                r["blob"]["strikes"] = TINDER_STRIKES
                r["blob"]["max"] = TINDER_STRIKES
                changed = True
    else:
        tb = _tinderbox_blob()
        tb["stores_day"] = day
        _create(conn, pid, TINDERBOX, BONUS_TINDER, tb)
        changed = True
    if lanterns:
        for r in lanterns[:1]:
            b = r["blob"]
            full = int(b.get("burn_max") or LANTERN_BURN)
            if _remaining(b, now) < full:
                b["burn_left"] = full
                if b.get("lit_since") is not None:
                    b["lit_since"] = int(now)
                changed = True
    else:
        lb = _light_blob("lantern", LANTERN_BURN)
        lb["stores_day"] = day
        _create(conn, pid, LANTERN, BONUS_LIGHT, lb)
        changed = True
    if len(candles) < CANDLES_KEPT:
        name, burn = _candle_spec(_seat_is_rich(conn, pid))
        for _ in range(CANDLES_KEPT - len(candles)):
            cb = _light_blob("candle", burn)
            cb["stores_day"] = day
            _create(conn, pid, name, BONUS_LIGHT, cb)
        changed = True
    for r in rows:
        r["blob"]["stores_day"] = day
        _save(conn, r["id"], r["blob"])
    if changed:
        _say([LINE_RESTOCK], events)
    return changed


def ensure_light_kit(conn, player, events=None, locations=None):
    """Idempotent. The player (only the player) owns the kit — granted once
    to a save that has none of it, new or old — his lit light's burn is
    settled, and the household stores restock it if they are due. Called
    from the satchel read and from every light endpoint."""
    pid = _pid_of(player)
    if not pid or not _is_player(conn, pid):
        return
    with _LOCK:
        rows = _kit_rows(conn, pid)
        now = _now(conn)
        if not rows:
            grant_kit(conn, pid, now)
            return
        rows = _settle(conn, pid, rows, now, events)
        try:
            restock_if_due(conn, pid, rows, now, events, locations)
        except Exception as exc:
            print(f"[light_kit] restock skipped: {exc}")


# ---------------------------------------------------------------------------
# The light in his hand
# ---------------------------------------------------------------------------

def carried_light(conn, player_id, events=None):
    """The ONE lit carried item: {"item_id", "light", "weight", "remaining",
    "name"}, or None. Burn is settled here first — a candle that has burnt
    down is gone, a lantern emptied, and the player told."""
    if not player_id:
        return None
    with _LOCK:
        rows = _kit_rows(conn, player_id)
        if not any(_lit(r["blob"]) for r in rows):
            return None
        now = _now(conn)
        rows = _settle(conn, player_id, rows, now, events)
    lit = [r for r in rows if _lit(r["blob"])]
    if not lit:
        return None
    # One at a time is the rule; should two ever burn, the brighter speaks.
    lit.sort(key=lambda r: (-CARRIED_WEIGHTS.get(r["blob"].get("light"), 1.0),
                            r["id"]))
    r = lit[0]
    light = r["blob"].get("light") or "candle"
    return {"item_id": r["id"], "light": light,
            "weight": CARRIED_WEIGHTS.get(light, 1.0),
            "remaining": _remaining(r["blob"], now), "name": r["name"]}


def carried_weight(conn, player_id):
    """The light the player carries: candle 1.0, lantern 2.0, torch 3.0,
    0.0 when none. Never raises."""
    try:
        cl = carried_light(conn, player_id)
    except Exception as exc:
        print(f"[light_kit] carried_weight skipped: {exc}")
        return 0.0
    return float(cl["weight"]) if cl else 0.0


def carried_state(conn, player_id, events=None):
    """The HUD chip's view of the light in hand: {"item_id", "light",
    "label", "words"} or None."""
    cl = carried_light(conn, player_id, events)
    if not cl:
        return None
    rows = [r for r in _kit_rows(conn, player_id) if r["id"] == cl["item_id"]]
    words = item_state(rows[0], _now(conn))["words"] if rows else ""
    noun = {"lantern": "lantern", "torch": "torch"}.get(cl["light"], "candle")
    return {"item_id": cl["item_id"], "light": cl["light"],
            "label": f"A lit {noun}", "words": words}


def have_flame(conn, player_id, room_id, events=None):
    """Is there a flame to hand: any fitting burning in the room (a kept
    fire counts — a taper is lit at the hearth), or a lit carried light?"""
    if room_id:
        try:
            from db import light_state
            lit = light_state.room_light(conn, room_id).get("lit") or {}
            if any(lit.values()):
                return True
        except Exception as exc:
            print(f"[light_kit] room flame unread: {exc}")
    return carried_light(conn, player_id, events) is not None


def can_strike(conn, player_id):
    """Has the player a tinderbox with a strike left in it?"""
    return any(r["blob"].get("kind") == "tinderbox"
               and int(r["blob"].get("strikes") or 0) > 0
               for r in _kit_rows(conn, player_id))


def strike(conn, player_id, events=None):
    """One strike of the tinderbox. True if a flame was made. The strike
    that empties it says so: "Your tinderbox is spent." (It stays in the
    satchel, spent, until the stores replace it.)"""
    with _LOCK:
        for r in _kit_rows(conn, player_id):
            b = r["blob"]
            if b.get("kind") != "tinderbox":
                continue
            s = int(b.get("strikes") or 0)
            if s <= 0:
                continue
            b["strikes"] = s - 1
            _save(conn, r["id"], b)
            if s - 1 <= 0:
                _say([LINE_TINDER_SPENT], events)
            return True
    return False


def _result(ok, narration, item=None, carried=None, events=None,
            refused=False):
    return {"ok": ok, "refused": refused, "narration": narration,
            "item": item, "carried": carried, "events": list(events or [])}


def set_carried(conn, player_id, item_id, lit, room_id=None, events=None,
                locations=None):
    """Light (needs a flame: have_flame, else a strike) or put out (free,
    and the burn left is banked) one carried light. One lit at a time.
    Returns {"ok", "refused", "narration", "item", "carried", "events"}:
    `item` is the item's satchel state (None if it is gone), `carried` the
    chip state after the act."""
    own = events if events is not None else []
    with _LOCK:
        now = _now(conn)
        rows = _settle(conn, player_id, _kit_rows(conn, player_id), now, own)
        row = next((r for r in rows if r["id"] == item_id), None)
        if not lit and row is None and LINE_CANDLE_OUT in own:
            # "Put it out" on a candle that burnt down in this very call
            # (here, or in the endpoint's ensure_light_kit just before): its
            # gutter line IS the answer, not "no such light" after it (code
            # review C5). One lit at a time, so the candle guttered is his.
            own.remove(LINE_CANDLE_OUT)
            return _result(False, LINE_CANDLE_OUT,
                           carried=carried_state(conn, player_id, own),
                           events=own)
        if not lit and row is not None and LINE_LANTERN_OUT in own \
                and row["blob"].get("light") == "lantern" \
                and not _lit(row["blob"]):
            # ...and a lantern run dry the same way: "spent", not "It is
            # not burning." after it.
            own.remove(LINE_LANTERN_OUT)
            return _result(False, LINE_LANTERN_OUT, item_state(row, now),
                           carried_state(conn, player_id, own), events=own)
        if row is None or row["blob"].get("kind") != "light":
            return _result(False, "You carry no such light.", events=own,
                           refused=True)
        b = row["blob"]
        noun = _noun(b)
        if lit:
            if _lit(b):
                return _result(False, "It is already burning.",
                               item_state(row, now), events=own,
                               refused=True)
            if any(_lit(r["blob"]) for r in rows if r["id"] != item_id):
                return _result(False, LINE_ALREADY, item_state(row, now),
                               events=own, refused=True)
            if _remaining(b, now) <= 0:
                why = ("There is no oil left in it." if noun == "lantern"
                       else "There is nothing left of it to burn.")
                return _result(False, why, item_state(row, now), events=own,
                               refused=True)
            if room_id is None:
                room_id = _live_room(conn, player_id, locations)
            struck = False
            if not have_flame(conn, player_id, room_id, own):
                if not strike(conn, player_id, own):
                    return _result(False, LINE_NO_FLAME, item_state(row, now),
                                   events=own, refused=True)
                struck = True
            b["lit_since"] = int(now)
            _save(conn, item_id, b)
            if struck:
                narration = f"You strike a spark and light your {noun}."
            else:
                narration = f"You light your {noun} from the flame at hand."
        else:
            if not _lit(b):
                return _result(False, "It is not burning.",
                               item_state(row, now), events=own,
                               refused=True)
            b["burn_left"] = _remaining(b, now)
            b["lit_since"] = None
            _save(conn, item_id, b)
            narration = (f"You shutter your {noun} and blow it out."
                         if noun == "lantern"
                         else f"You pinch out your {noun}.")
    # (No light_state cache to drop: its caches hold the room WITHOUT
    # anyone's carried light; the carried term is added per read.)
    return _result(True, narration, item_state(row, now),
                   carried_state(conn, player_id, own), events=own)
