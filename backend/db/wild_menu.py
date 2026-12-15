"""WILD MENU (Living Places epic 2, Open Country phase 6, 2026-10-05): what the
wild offers the lord to DO -- forage, fish, walk, sit by the water -- and what
the satchel can do with what he brings home (eat it).

ONE module owns the answers, as db/venue_menu.py is for an inn's board:

    menu_for_room(conn, pid, room_id, ...)  -> the /api/room `wild_menu` rows, or
                                               None outside a wild place
    plan(conn, pid, name, act, locations)   -> the act decided, NOT yet applied:
                                               {ok False, reason} or the roll, the
                                               haul and the narration
    apply(conn, plan, now_min)              -> the act's effects, after the clock
                                               has been billed: items minted, bars
                                               filled, a shared walk remembered
    eat_item(conn, pid, item_id, now_min)   -> POST /api/inventory/eat: a food item
                                               of the satchel eaten through
                                               needs.eat, scaled by its food value

act_engine._act_wild routes the four verbs here BEFORE the furnishing checks and
bills the minutes through its own `_finish`, the way every other act spends time.

WHERE. The place is the wild Structure the player's room stands in
(open_country.wild_structure_of). It offers an act by the biome of its point or by
its landmark kind (the tables below name biomes and kinds from open_country.BIOMES
and KINDS -- there is no second list of either). Water is the scene's own
(`open_country.scene_payload`'s `water`): Fish and Sit-by-the-water are NEVER
offered where it is null, however the biome is named. The acts are offered only in
an OPEN-AIR room (S6, the look spike: style kind 'courtyard' or room_role 'wild'), at
any level -- a scene's ground, the open ground before a landmark's door, a kiln yard,
the lighthouse's lamp gallery -- and never in a walled room: a lord in a cabin's
hall, the sleeping loft or the mine's gallery is not "out in the wild".

WHEN. Foraging and fishing want daylight (world_clock.is_dark: from civil dusk to
civil dawn, none of either). Walking and sitting do not.

WHAT. The season (travel_model.season_key on the world clock's date) decides what
the ground gives: spring herbs, summer berries, autumn nuts, mushrooms and
berries, winter next to nothing. Fish are fish; the cold makes them harder.

THE DICE. challenge.py's own: a d100 (challenge.d100) keyed on the lord, the place,
the game day, the act and how many times he has already worked THIS ground TODAY
(a picked-over ground is harder; without that the same day's roll would pay the
same haul every hour, forever), against the DC of a tier (challenge.DC_BY_TIER),
plus modifiers: Patient and Diligent (read through challenge._traits, as whole
words -- "Impatient" is not "Patient"), the place's own ease (a shack's nets). The
band is challenge._band: success a good haul, partial success a little, anything
worse nothing -- except one thing: a PARTIAL FAILURE on a forage whose find was
mushrooms brings home one mushroom, and it is BAD (blob.bad). Nothing tells the
lord. Eating it gives a day's Ill (temp_traits_engine, source "forage", which
NO_FATALITY_SOURCES exempts from festering).

THE WORDS. Narration lines (the lord's own text, past tense) and the beat a witness
reads (present tense, a plain fact) are FIXED text in TEXT below: narration may be
fixed. Nothing here is a spoken line, and nothing here is prompt text. The one
memory a shared walk writes goes through memory_gen.write_moment (the one memory
door), in the exact noun-phrase strings the project law fixes.

No LLM, no `random`: every roll is crc32-keyed, so the same lord, place, day, act
and attempt fall the same way.
"""
import json
import re
import uuid

import world_clock
from db import challenge
from db import open_country as oc
from db import trade_catalog as tc
from db import witch_pois as wp

# ---------------------------------------------------------------------------
# THE ONE TABLE of what the wild offers. (key, label, minutes) -- minutes in one
# place; act_engine bills exactly these.
# ---------------------------------------------------------------------------
ACTS = ("forage", "fish", "walk", "sit_water")
MOONLIT_RITE_ACT = "moonlit_rite"
MOONLIT_RITE_KINDS = ("Burial Mound", "Overgrown Ruins", "Swamp Witch's Hut")
MOONLIT_RITE_MINUTES = 60
LABELS = {"forage": "Forage", "fish": "Fish", "walk": "Walk",
          "sit_water": "Sit by the water", "moonlit_rite": "Hold a moonlit rite"}
MINUTES = {"forage": 60, "fish": 90, "walk": 45, "sit_water": 30}
NEEDS_LIGHT = ("forage", "fish")   # no foraging or fishing in full dark
NEEDS_DARK = (MOONLIT_RITE_ACT,)   # offered only after civil dusk

# Where each act is offered: by the biome of the place's point (open_country.BIOMES
# keys) or by the landmark's kind (open_country.KINDS keys). The value is the
# place's EASE on the roll (+ easier, - harder). A kind's own entry wins over its
# biome's, so a Fishing Shack's nets beat the river's plain bank.
FORAGE_BIOMES = {"Forest": 8, "Scrubland": 0, "Hills": -4, "Foothills": -4, "Wetlands": 0}
FORAGE_KINDS = {"Hunter's Cabin": 6, "Ranger's Outpost": 8, "Logging Camp": 0,
                "Charcoal Burner's Kiln": 0, "Shepherd's Hut": -4, "Overgrown Ruins": 4,
                "Swamp Witch's Hut": 10, "Peat Bog": 4, "Burial Mound": 2,
                "Ancient Battlefield": 0, "Cave Entrance": 2}
FISH_BIOMES = {"Riverbank": 0, "Wetlands": 0, "Coastline": -4, "Beach": -4, "Cliffs": -8}
FISH_KINDS = {"Fishing Shack": 15, "Ferry Crossing": 6, "Pearl Diver's Camp": 6, "Watermill": 4}

# What the ground gives by season, and how hard the finding is (challenge tiers).
SEASON_FINDS = {"spring": ("herbs",), "summer": ("berries",),
                "autumn": ("nuts", "mushrooms", "berries"), "winter": ("nuts",)}
FORAGE_TIER = {"spring": "average", "summer": "average", "autumn": "easy",
               "winter": "nigh_impossible"}
FISH_TIER = {"spring": "average", "summer": "average", "autumn": "average",
             "winter": "hard"}
TIERS = {"forage": FORAGE_TIER, "fish": FISH_TIER}
GOOD_COUNT = {"forage": 3, "fish": 2}      # a good haul; a little is always one
WINTER_FORAGE_CAP = 1                      # the best a winter ground gives
DEPLETION_PER_ATTEMPT = 12                 # DC added per earlier try of this ground today
# What the traits add to the roll (challenge._traits whole words).
TRAIT_MODS = {"forage": {"patient": 6, "diligent": 10},
              "fish": {"patient": 12, "diligent": 5},
              "moonlit_rite": {"patient": 6, "diligent": 6, "eccentric": 6}}

# What a walk and a sit give the lord (needs.fill; a bar clamps at 100).
WALK_EASE = 15
SIT_EASE = 10
WALK_SOCIAL = 10          # a walk shared is company: each of the pair, as a toast's
WALK_COMPANY_CAP = 6      # companions who share one walk (social fills)
BAD_ILL_MINUTES = 1440    # a bad mushroom's Ill lasts a day
BAD_SOURCE = "forage"
WALK_MEMORY_IMPORTANCE = 2   # memory_gen's 1-10 scale: its low end
WALK_MEMORY_RESONANCE = 3

# ---------------------------------------------------------------------------
# THE WORDS. Fixed text: narration (the lord's, past tense), the beat a witness
# reads (present tense) and the menu's small UI hints. {what} is a found phrase,
# {who} the actor, {names} the walking company.
# ---------------------------------------------------------------------------
TEXT = {
    "refuse": {
        "not_here": "There is nothing of the kind to be done here.",
        "dark": "It is too dark to see what you are about.",
        "daylight": "The moonlit rite waits until dusk has fallen.",
        "no_lore": "You lack herbal lore or simples for a moonlit rite.",
        "not_you": "Nothing comes of it.",
    },
    # singular phrase, plural phrase ({n}) of what a find is called in a line
    "what": {
        "berries": ("a handful of berries", "{n} handfuls of berries"),
        "nuts": ("a handful of nuts", "{n} handfuls of nuts"),
        "mushrooms": ("a mushroom", "{n} mushrooms"),
        "herbs": ("a bunch of herbs", "{n} bunches of herbs"),
        "fresh_fish": ("a fish", "{n} fish"),
        "wild_simples": ("a bundle of wild simples", "{n} bundles of wild simples"),
        "fen_nightshade": ("a sprig of fen nightshade", "{n} sprigs of fen nightshade"),
        "grave_moss": ("a tuft of grave moss", "{n} tufts of grave moss"),
    },
    "noun": {"berries": "berries", "nuts": "nuts", "mushrooms": "mushrooms",
             "herbs": "herbs", "fresh_fish": "fish",
             "wild_simples": "wild simples", "fen_nightshade": "fen nightshade",
             "grave_moss": "grave moss"},
    "hint": {
        "forage": "In season: {finds}.",
        "forage_winter": "Little grows at this season.",
        "fish": "Fish are in the water.",
        "fish_winter": "The cold has slowed the fish.",
        "walk": "Ease the mind. Company shares it.",
        "sit_water": "Rest a while by the water.",
        "moonlit_rite": "A solitary vigil under the night sky.",
        "moonlit_rite_full": "The moon is full; the vigil runs deep.",
    },
    "forage": {
        "nothing": ("You searched for an hour and found nothing worth taking.",
                    "{who} searches the ground for an hour and finds nothing."),
        "little": ("You searched for an hour and found {what}.",
                   "{who} forages for an hour and finds {what}."),
        "good": ("You spent an hour foraging and came away with {what}.",
                 "{who} forages for an hour and comes away with {what}."),
    },
    "fish": {
        "nothing": ("You fished for an hour and a half and caught nothing.",
                    "{who} fishes for an hour and a half and catches nothing."),
        "little": ("You fished for an hour and a half and caught {what}.",
                   "{who} fishes for an hour and a half and catches {what}."),
        "good": ("You fished for an hour and a half and landed {what}.",
                 "{who} fishes for an hour and a half and lands {what}."),
    },
    "walk": {
        "alone": ("You walked a while and let your thoughts settle.",
                  "{who} walks a while alone."),
        "company": ("You walked a while with {names}.",
                    "{who} walks a while with {names}."),
    },
    "sit_water": ("You sat by the water a while and watched it go by.",
                  "{who} sits by the water a while."),
    "moonlit_rite": {
        "nothing": ("You kept vigil beneath the night sky, but the dark yielded nothing.",
                    "{who} keeps a silent vigil beneath the night sky."),
        "little": ("You kept a quiet moonlit vigil and felt old lore settle in your mind.",
                   "{who} keeps a quiet vigil under the moon."),
        "good": ("You kept a deep moonlit rite beneath the stars, your senses sharpened by the dark.",
                 "{who} keeps a deep moonlit rite beneath the stars."),
    },
    "eat": {"line": "You ate {what}.",
            "bad": "It turned in your belly. Within the hour you were sick.",
            "refuse_owner": "That is not yours to eat.",
            "refuse_food": "That is not food.",
            "refuse_nothing": "There is nothing there to eat."},
    "eat_what": {
        "loaf": "the bread", "cheese_wheel": "the cheese", "salt_fish": "the salt fish",
        "honey_pot": "the honey", "provisions_day": "the provisions",
        "berries": "the berries", "nuts": "the nuts", "mushrooms": "the mushrooms",
        "herbs": "the herbs", "fresh_fish": "the fish",
    },
    # the two memories of a shared walk -- NOUN PHRASES by project law; exactly
    # these strings, never reworded.
    "memory_companion": "a walk with {lord} in {place}",
    "memory_lord": "a walk with {companion} in {place}",
    "memory_rite": "a moonlit rite at {place}",
}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# WHERE: the wild place a room stands in, and what it offers
# ---------------------------------------------------------------------------
def place_of(conn, room_id):
    """The wild place this Room stands in: {sid, name, biome, kind, water, scene,
    blob} or None. `scene` is True for an open-air scene (a point's own, or an
    outdoor landmark) and False for a BUILT or branch landmark's interior."""
    sid = oc.wild_structure_of(conn, room_id)
    if not sid:
        return None
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": sid})
    if row is None:
        return None
    name, raw = row
    blob = oc._blob(raw)
    sp = oc.scene_payload(conn, sid, blob, name)
    if sp is None:
        return None
    return {"sid": sid, "name": name or "", "biome": sp["biome"], "kind": sp["kind"],
            "water": sp.get("water"),
            "scene": bool(blob.get("wild_scene") or blob.get("point_scene")),
            "blob": blob}


def open_air(conn, room_id):
    """Is this an OPEN-AIR room (S6, the look spike): style kind 'courtyard' or room_role
    'wild' -- a scene's ground, a host's open ground, a kiln yard, the lighthouse's lamp
    gallery at the top of its tower? The wild is offered in those, at ANY level, and
    never in a walled room (a cabin's hall, the sleeping loft, the mine's gallery)."""
    row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": room_id})
    if row is None:
        return False
    blob = oc._blob(row[0])
    style = blob.get("style") if isinstance(blob.get("style"), dict) else {}
    return style.get("kind") == "courtyard" or blob.get("room_role") == "wild"


def offered(place, act):
    """(offered?, ease) of one act at a place, by the tables above. Fish and sit
    are never offered where the scene has no water."""
    biome, kind = place["biome"], place["kind"]
    if act == "walk":
        return True, 0
    if act == "sit_water":
        return place.get("water") is not None, 0
    if act == MOONLIT_RITE_ACT:
        return kind in MOONLIT_RITE_KINDS, (6 if kind == "Swamp Witch's Hut" else 4)
    if act == "forage":
        b, k = FORAGE_BIOMES, FORAGE_KINDS
    elif act == "fish":
        if place.get("water") is None:
            return False, 0
        b, k = FISH_BIOMES, FISH_KINDS
    else:
        return False, 0
    if kind in k:
        return True, k[kind]
    if biome in b:
        return True, b[biome]
    if act == "fish" and place.get("water") in ("river", "lake", "fen", "sea"):
        return True, (-4 if place.get("water") == "sea" else 0)
    return False, 0


def season_of(date):
    from db import travel_model
    return travel_model.season_key(date)


def rows_for(place, date, minute, *, rite_eligible=True):
    """The menu rows of a place on a date and minute of day: only the acts the
    place offers, each {key, label, minutes, available, reason, finds, season,
    hint}."""
    season = season_of(date)
    dark = bool(date is not None and world_clock.is_dark(date, minute))
    out = []
    for act in ACTS:
        ok, _ease = offered(place, act)
        if not ok:
            continue
        reason = None
        if act in NEEDS_LIGHT and dark:
            reason = TEXT["refuse"]["dark"]
        finds = []
        if act == "forage":
            finds = list(SEASON_FINDS[season])
            hint = (TEXT["hint"]["forage_winter"] if season == "winter" else
                    TEXT["hint"]["forage"].format(
                        finds=", ".join(TEXT["noun"][g] for g in finds)))
        elif act == "fish":
            finds = ["fresh_fish"]
            hint = TEXT["hint"]["fish_winter" if season == "winter" else "fish"]
        else:
            hint = TEXT["hint"][act]
        out.append({"key": act, "label": LABELS[act], "minutes": MINUTES[act],
                    "available": reason is None, "reason": reason,
                    "finds": finds, "season": season, "hint": hint})
    if dark and offered(place, MOONLIT_RITE_ACT)[0]:
        full_moon = bool(date is not None and world_clock.moon_illum(date) >= 0.85)
        reason = None if rite_eligible else TEXT["refuse"]["no_lore"]
        out.append({"key": MOONLIT_RITE_ACT, "label": LABELS[MOONLIT_RITE_ACT],
                    "minutes": MOONLIT_RITE_MINUTES, "available": reason is None,
                    "reason": reason, "finds": [], "season": season,
                    "hint": TEXT["hint"]["moonlit_rite_full" if full_moon else "moonlit_rite"]})
    return out


def menu_for_room(conn, player_cid, room_id, locations=None):
    """The `wild_menu` of /api/room: [{key, label, minutes, available, reason,
    finds, season, hint}] when the player stands in a wild place, else None.
    Never raises -- a menu that cannot be built is no menu."""
    try:
        place = place_of(conn, room_id)
        if place is None:
            return None
        if not open_air(conn, room_id):
            return None
        date, minute = world_clock.read_clock(conn)
        dark = bool(date is not None and world_clock.is_dark(date, minute))
        rite_ok = True
        if dark and offered(place, MOONLIT_RITE_ACT)[0]:
            rite_ok = wp.can_perform_moonlit_rite(conn, player_cid)
        return rows_for(place, date, minute, rite_eligible=rite_ok) or None
    except Exception as exc:
        print(f"[wild_menu] menu skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# THE DICE (pure)
# ---------------------------------------------------------------------------
def trait_mod(act, actor):
    """What Patient and Diligent add (challenge._traits, whole words)."""
    blob = challenge._traits(actor)
    m = 0
    for word, bonus in TRAIT_MODS.get(act, {}).items():
        if re.search(rf"\b{word}\b", blob):
            m += bonus
    return m


def roll_key(pid, place_id, day_ord, act, attempt):
    """The crc32 key of one try: the lord, the place, the game day, the act and
    how many tries this ground has had today."""
    return f"wild|{act}|{pid}|{place_id}|{int(day_ord)}|{int(attempt)}"


def roll_for(act, season, key, ease=0, tmod=0, attempt=0):
    """Resolve one try: {tier, dc, roll, mod, total, margin, band}. Pure."""
    tier = TIERS[act][season]
    dc = challenge.DC_BY_TIER[tier] + DEPLETION_PER_ATTEMPT * int(attempt)
    roll = challenge.d100(key)
    mod = int(ease) + int(tmod)
    total = roll + mod
    margin = dc - total
    return {"ctype": act, "tier": tier, "dc": dc, "roll": roll, "mod": mod,
            "total": total, "margin": margin, "band": challenge._band(margin)}


def haul(act, season, band, key):
    """What a try brings home: {outcome: nothing|little|good, target, items:
    [{good_key, bad}]}. Pure. A partial failure on a forage whose find was
    mushrooms brings home ONE mushroom, and it is bad."""
    if act == "fish":
        target = "fresh_fish"
    else:
        finds = SEASON_FINDS[season]
        target = finds[int(challenge.h01(f"{key}|target") * len(finds)) % len(finds)]
    items = []
    if band == "success":
        n = GOOD_COUNT[act]
        if act == "forage" and season == "winter":
            n = min(n, WINTER_FORAGE_CAP)
        items = [{"good_key": target, "bad": False} for _ in range(n)]
    elif band == "partial_success":
        items = [{"good_key": target, "bad": False}]
    elif band == "partial_failure" and act == "forage" and target == "mushrooms":
        items = [{"good_key": target, "bad": True}]
    outcome = "nothing" if not items else ("good" if len(items) > 1 else "little")
    return {"outcome": outcome, "target": target, "items": items}


def found_phrase(items):
    """'a handful of berries' / '3 handfuls of berries and a mushroom'."""
    counts = {}
    for it in items:
        counts[it["good_key"]] = counts.get(it["good_key"], 0) + 1
    bits = []
    for gk, n in counts.items():
        one, many = TEXT["what"][gk]
        bits.append(one if n == 1 else many.format(n=n))
    if len(bits) > 1:
        return ", ".join(bits[:-1]) + " and " + bits[-1]
    return bits[0] if bits else ""


# ---------------------------------------------------------------------------
# THE GROUND'S DAY LOG: how many tries today, and whether today's shared walk was
# remembered. On the wild Structure's own blob (`wild_log`); a new day resets it.
# Always read FRESH from the graph, never from a place dict taken before the clock
# was billed: a pass that ran in between may have rewritten the blob.
# ---------------------------------------------------------------------------
def _fresh_blob(conn, sid):
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": sid})
    return oc._blob(row[0]) if row else {}


def _log_for(blob, day_ord):
    log = blob.get("wild_log") if isinstance(blob.get("wild_log"), dict) else {}
    if int(log.get("day", -1)) != int(day_ord):
        log = {"day": int(day_ord)}
    return dict(log)


def log_today(conn, sid, day_ord):
    """The ground's log for a game day (a copy): {day, forage?, fish?, walk_mem?}."""
    return _log_for(_fresh_blob(conn, sid), day_ord)


def _save_log(conn, sid, day_ord, mutate):
    """Re-read the structure's blob, let `mutate(log)` change today's log, write it
    back. Returns the new log."""
    blob = _fresh_blob(conn, sid)
    log = _log_for(blob, day_ord)
    mutate(log)
    blob["wild_log"] = log
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                 {"id": sid, "b": json.dumps(blob)})
    return log


# ---------------------------------------------------------------------------
# THE WALKING COMPANY
# ---------------------------------------------------------------------------
def companions_of(conn, pid, room_id, locations, parley=()):
    """The souls who stand with the lord and walk with him: in his parley or in
    his walking company (tails, leaders, walking holds), in HIS room, alive, no
    babe in arms. Sorted by cid (a stable order), capped at WALK_COMPANY_CAP."""
    ids = set(parley or ())
    try:
        from db import idle_engine
        ids |= set(idle_engine.player_company_cids(pid))
    except Exception as exc:
        print(f"[wild_menu] company read skipped: {exc}")
    ids.discard(pid)
    locs = locations or {}
    ids = {c for c in ids if room_id and locs.get(c) == room_id}
    if not ids:
        return []
    from db import ages, venue_life
    date, _m = world_clock.read_clock(conn)
    out = []
    for cid, name, dob in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.name, c.dob ORDER BY c.id", {"ids": sorted(ids)}):
        if ages.is_infant(venue_life._age_on(dob, date)):
            continue
        out.append({"cid": cid, "name": name or "someone"})
    return out[:WALK_COMPANY_CAP]


# ---------------------------------------------------------------------------
# PLAN: decide the act. Nothing is written here.
# ---------------------------------------------------------------------------
def _refuse(why):
    return {"ok": False, "reason": why}


def _actor_sheet(conn, pid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.visible_traits, []), "
                     "coalesce(c.hidden_traits, [])", {"id": pid})
    return {"id": pid, "visible_traits": list(row[0] or []) if row else [],
            "hidden_traits": list(row[1] or []) if row else []}


def plan(conn, pid, pname, act, locations, parley=()):
    """Decide one wild act. -> {ok: False, reason} when the act is not on this
    place's menu now (not a wild place, not offered here, too dark), else
    {ok: True, act, minutes, place, season, roll, haul, narration, history_line,
    companions}."""
    room = (locations or {}).get(pid)
    place = place_of(conn, room) if room else None
    if place is None or (act not in ACTS and act != MOONLIT_RITE_ACT):
        return _refuse(TEXT["refuse"]["not_here"])
    if not open_air(conn, room):
        return _refuse(TEXT["refuse"]["not_here"])
    date, minute = world_clock.read_clock(conn)
    dark = bool(date is not None and world_clock.is_dark(date, minute))
    if act == MOONLIT_RITE_ACT:
        if not offered(place, act)[0]:
            return _refuse(TEXT["refuse"]["not_here"])
        if not dark:
            return _refuse(TEXT["refuse"]["daylight"])
        if not wp.can_perform_moonlit_rite(conn, pid):
            return _refuse(TEXT["refuse"]["no_lore"])
    else:
        row = next((r for r in rows_for(place, date, minute) if r["key"] == act), None)
        if row is None:
            return _refuse(TEXT["refuse"]["not_here"])
        if not row["available"]:
            return _refuse(row["reason"] or TEXT["refuse"]["not_here"])
    who = pname or "Someone"
    season = season_of(date)
    day_ord = date.toordinal() if date else 0
    minutes = MOONLIT_RITE_MINUTES if act == MOONLIT_RITE_ACT else MINUTES[act]
    out = {"ok": True, "act": act, "minutes": minutes, "place": place,
           "season": season, "day_ord": day_ord, "room": room, "roll": None,
           "haul": None, "companions": []}
    if act in ("forage", "fish"):
        attempt = int(log_today(conn, place["sid"], day_ord).get(act, 0))
        ease = offered(place, act)[1]
        key = roll_key(pid, place["sid"], day_ord, act, attempt)
        r = roll_for(act, season, key, ease=ease,
                     tmod=trait_mod(act, _actor_sheet(conn, pid)), attempt=attempt)
        h = haul(act, season, r["band"], key)
        if act == "forage":
            full_moon = bool(date is not None and world_clock.moon_illum(date) >= 0.85)
            bonus = wp.bonus_forage_items(place, r["band"], key,
                                          wp.actor_forage_profile(conn, pid),
                                          full_moon=full_moon)
            if bonus:
                h["items"] = list(h["items"]) + bonus
                h["outcome"] = "good" if len(h["items"]) > 1 else "little"
        r["attempt"] = attempt
        out["roll"], out["haul"], out["key"] = r, h, key
        sec, third = TEXT[act][h["outcome"]]
        what = found_phrase(h["items"])
        out["narration"] = sec.format(what=what)
        out["history_line"] = "*" + third.format(who=who, what=what) + "*"
    elif act == MOONLIT_RITE_ACT:
        attempt = int(log_today(conn, place["sid"], day_ord).get(act, 0))
        full_moon = bool(date is not None and world_clock.moon_illum(date) >= 0.85)
        key = roll_key(pid, place["sid"], day_ord, act, attempt)
        tier = "easy" if full_moon else "average"
        dc = challenge.DC_BY_TIER[tier] + DEPLETION_PER_ATTEMPT * attempt
        prof = wp.actor_forage_profile(conn, pid)
        ease = offered(place, act)[1] + (12 if full_moon else 0)
        mod = ease + trait_mod(act, _actor_sheet(conn, pid)) + min(10, max(0, prof["learning"] - 6))
        roll = challenge.d100(key)
        total = roll + mod
        margin = dc - total
        band = challenge._band(margin)
        r = {"ctype": act, "tier": tier, "dc": dc, "roll": roll, "mod": mod,
             "total": total, "margin": margin, "band": band, "attempt": attempt}
        outcome = "good" if band == "success" else ("little" if band == "partial_success" else "nothing")
        out["roll"], out["haul"], out["key"] = r, {"outcome": outcome, "target": None, "items": []}, key
        out["full_moon"] = full_moon
        out["witnesses"] = wp.non_witch_witnesses(conn, pid, room, locations, now_min=day_ord * 1440 + int(minute or 0))
        sec, third = TEXT[act][outcome]
        out["narration"] = sec
        out["history_line"] = "*" + third.format(who=who) + "*"
    elif act == "walk":
        comp = companions_of(conn, pid, room, locations, parley)
        out["companions"] = comp
        for c in comp:
            # the name the lord has EARNED, once: the narration, the memory and the wire
            # all read it (the raw name never leaves the plan)
            c["shown"] = _shown(conn, pid, c)
        if comp:
            names = _join_names([c["shown"] for c in comp])
            out["narration"] = TEXT["walk"]["company"][0].format(names=names)
            out["history_line"] = "*" + TEXT["walk"]["company"][1].format(who=who, names=names) + "*"
        else:
            out["narration"] = TEXT["walk"]["alone"][0]
            out["history_line"] = "*" + TEXT["walk"]["alone"][1].format(who=who) + "*"
    else:  # sit_water
        out["narration"] = TEXT["sit_water"][0]
        out["history_line"] = "*" + TEXT["sit_water"][1].format(who=who) + "*"
    out["who"] = who
    out["pid"] = pid
    return out


def _shown(conn, pid, comp):
    try:
        from db import door_locks
        return door_locks._shown_name(conn, pid, comp["cid"])
    except Exception:
        return "someone"


def _shown_of(conn, p, comp):
    """The name the lord has EARNED for one planned companion (plan() stores it as
    `shown`; a plan built without it asks again). Never the raw `name`: a stranger who
    walks beside him is "a woman", on the wire and in his memory alike."""
    return comp.get("shown") or _shown(conn, p["pid"], comp)


def _join_names(names):
    names = [n for n in names if n]
    if len(names) > 1:
        return ", ".join(names[:-1]) + " and " + names[-1]
    return names[0] if names else "your company"


# ---------------------------------------------------------------------------
# APPLY: the act's effects, once the clock has been billed
# ---------------------------------------------------------------------------
def mint_item(conn, pid, good_key, place_id, day_ord, bad=False):
    """One found good, an ItemNode owned by the player, as trade_engine.buy mints a
    bought one (its `blob.good_key` is what every counter and the satchel's Eat
    read). -> the item id.

    THE STARTER KIT FIRST. inventory_api._ensure_starter_kit reads ANY owned item that
    is not a light as "a save from before the kit mark" and then never grants the kit:
    a lord who foraged before he ever opened his satchel would lose his signet, his
    knife, his keys and his map for good. The kit is granted here first (idempotent,
    player only)."""
    try:
        import inventory_api
        if inventory_api._conn is not None:
            inventory_api._ensure_starter_kit(pid)
    except Exception as exc:
        print(f"[wild_menu] starter kit check skipped: {exc}")
    item_id = f"item_{uuid.uuid4().hex[:12]}"
    blob = {"good_key": good_key, "prov": {"found": place_id, "day": int(day_ord)}}
    if bad:
        blob["bad"] = True
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": tc.good_name(good_key), "v": tc.good_price(good_key),
                  "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"p": pid, "i": item_id})
    return item_id


def apply(conn, p, now_min):
    """Apply a plan() result after its minutes are billed: mint what was found,
    fill the bars, remember a shared walk. -> the `wild` payload block the act
    carries to the client."""
    from db import needs
    act, pid, place = p["act"], p["pid"], p["place"]
    wild = {"act": act, "place": place["name"], "season": p["season"],
            "outcome": None, "band": None, "found": [], "companions": [], "needs": {}}
    if act in ("forage", "fish"):
        h, r = p["haul"], p["roll"]
        wild["outcome"], wild["band"] = h["outcome"], r["band"]
        for it in h["items"]:
            iid = mint_item(conn, pid, it["good_key"], place["sid"], p["day_ord"], bad=it["bad"])
            wild["found"].append({"item_id": iid, "good_key": it["good_key"],
                                  "name": tc.good_name(it["good_key"])})
        if act == "forage" and any(it.get("good_key") in wp.WITCH_SIMPLES for it in h["items"]):
            try:
                from db import witch_social as _ws_f
                if not wp.is_witch_character(conn, pid):
                    aw = _ws_f.check_solitary_awakening(conn, pid, room_id=p["room"], now_min=now_min)
                    if aw.get("awakened"):
                        wild["awakened_witch"] = True
            except Exception:
                pass
        # one more try of this ground today (the picked-over ground is harder)
        _save_log(conn, place["sid"], p["day_ord"],
                  lambda log: log.__setitem__(act, int(log.get(act, 0)) + 1))
        print(f"[wild] {act} at {place['name']}: {r['band']} roll {r['roll']}+{r['mod']} vs {r['dc']}"
              f" -> {len(h['items'])} found")
    elif act == MOONLIT_RITE_ACT:
        h, r = p["haul"], p["roll"]
        wild["outcome"], wild["band"] = h["outcome"], r["band"]
        rite = wp.record_moonlit_rite(conn, pid, place, p["day_ord"],
                                      p.get("full_moon", False), r["band"],
                                      witnesses=p.get("witnesses") or (),
                                      room_id=p["room"], now_min=now_min)
        wild["rite"] = rite
        if r["band"] in ("success", "partial_success"):
            try:
                from db import witch_social as _ws_r
                if not wp.is_witch_character(conn, pid):
                    aw = _ws_r.check_solitary_awakening(conn, pid, room_id=p["room"], now_min=now_min)
                    if aw.get("awakened"):
                        wild["awakened_witch"] = True
            except Exception:
                pass
            got = needs.fill(conn, pid, now_min, why="a moonlit rite", ease=8, purpose=10)
            wild["needs"] = _bars(got, "ease", "purpose")
            if not log_today(conn, place["sid"], p["day_ord"]).get("rite_mem"):
                from db import memory_gen
                memory_gen.write_moment(
                    conn, pid,
                    TEXT["memory_rite"].format(place=place["name"]),
                    WALK_MEMORY_IMPORTANCE + 1, now_min, resonance=WALK_MEMORY_RESONANCE + 1)
                _save_log(conn, place["sid"], p["day_ord"], lambda log: log.__setitem__("rite_mem", True))
        _save_log(conn, place["sid"], p["day_ord"],
                  lambda log: log.__setitem__(act, int(log.get(act, 0)) + 1))
        print(f"[wild] {act} at {place['name']}: {r['band']} roll {r['roll']}+{r['mod']} vs {r['dc']}"
              f" (full_moon={p.get('full_moon')}, witnesses={len(rite['witnesses'])})")
    elif act == "walk":
        got = needs.fill(conn, pid, now_min, why="a walk", ease=WALK_EASE,
                         **({"social": WALK_SOCIAL} if p["companions"] else {}))
        wild["needs"] = _bars(got, "ease", "social")
        wild["companions"] = [{"cid": c["cid"], "name": _shown_of(conn, p, c)} for c in p["companions"]]
        for c in p["companions"]:
            needs.fill(conn, c["cid"], now_min, why="a walk", social=WALK_SOCIAL)
        if p["companions"]:
            _remember_walk(conn, p, now_min)
    else:  # sit_water
        got = needs.fill(conn, pid, now_min, why="sat by the water", ease=SIT_EASE)
        wild["needs"] = _bars(got, "ease")
    return wild


def _bars(levels, *keys):
    return {k: levels[k] for k in keys if levels and levels.get(k) is not None}


def _remember_walk(conn, p, now_min):
    """ONE memory each, through the one memory door: the lord's (naming the first
    companion) and each companion's (naming the lord). Once per ground per game day,
    so a lord who paces the same field all afternoon does not flood anyone's
    long-term memory. Returns how many were written."""
    from db import memory_gen
    place = p["place"]
    if log_today(conn, place["sid"], p["day_ord"]).get("walk_mem"):
        return 0
    comp = p["companions"]
    n = 0
    for c in comp:
        mid = memory_gen.write_moment(
            conn, c["cid"],
            TEXT["memory_companion"].format(lord=p["who"], place=place["name"]),
            WALK_MEMORY_IMPORTANCE, now_min, about_id=p["pid"], resonance=WALK_MEMORY_RESONANCE)
        n += 1 if mid else 0
    first = comp[0]
    mid = memory_gen.write_moment(
        conn, p["pid"],
        TEXT["memory_lord"].format(companion=_shown_of(conn, p, first), place=place["name"]),
        WALK_MEMORY_IMPORTANCE, now_min, about_id=first["cid"], resonance=WALK_MEMORY_RESONANCE)
    n += 1 if mid else 0
    _save_log(conn, place["sid"], p["day_ord"], lambda log: log.__setitem__("walk_mem", True))
    return n


# ---------------------------------------------------------------------------
# EAT FROM THE SATCHEL (R6.3)
# ---------------------------------------------------------------------------
def food_of_item(blob_raw):
    """(good_key, hunger value, bad?) of an item's blob, or (None, 0, False) when it
    is no food the satchel can eat."""
    try:
        b = json.loads(blob_raw) if isinstance(blob_raw, str) and blob_raw else (blob_raw or {})
    except (TypeError, ValueError):
        b = {}
    if not isinstance(b, dict):
        return None, 0, False
    gk = b.get("good_key")
    val = tc.food_value(gk) if gk else 0
    return (gk if val else None), val, bool(b.get("bad"))


def eat_item(conn, pid, item_id, now_min):
    """Eat one food item the player OWNS: needs.eat scaled by the good's food value,
    then the item is deleted (the OWNS_ITEM edge, then the node: two directed
    deletes, never an undirected one). A bad mushroom gives a day's Ill (source
    "forage"). -> {ok, refused?, narration, hunger, ate, ill}; a refusal moves
    nothing."""
    out = {"ok": False, "refused": True, "narration": None, "hunger": None,
           "ate": None, "ill": False}
    if not item_id or not pid:
        out["narration"] = TEXT["eat"]["refuse_nothing"]
        return out
    row = _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                     "RETURN i.name, coalesce(i.blob, '')", {"c": pid, "i": item_id})
    if row is None:
        # not on his person: someone else's, or gone
        gone = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": item_id}) is None
        out["narration"] = TEXT["eat"]["refuse_nothing" if gone else "refuse_owner"]
        return out
    name, blob_raw = row
    gk, val, bad = food_of_item(blob_raw)
    if gk is None:
        out["narration"] = TEXT["eat"]["refuse_food"]
        return out
    from db import needs
    levels = needs.eat(conn, pid, int(now_min), hunger=val)
    out["hunger"] = (levels or {}).get("hunger")
    ill = False
    if bad:
        ill = _make_ill(conn, pid, now_min)
    _delete_item(conn, pid, item_id)
    out.update({"ok": True, "refused": False, "ate": {"good_key": gk, "name": name},
                "ill": ill})
    line = TEXT["eat"]["line"].format(what=TEXT["eat_what"].get(gk, "it"))
    out["narration"] = (line + " " + TEXT["eat"]["bad"]) if ill else line
    print(f"[wild] ate {gk} (+{val}) hunger={out['hunger']}" + (" -> Ill (forage)" if ill else ""))
    return out


def _make_ill(conn, pid, now_min):
    """A mild bellyache (sev 1 sickness, source 'forage', hp_cost=0: never
    festers). A real sickness already on him is left as it is -- a bellyache
    must not overwrite a fever or swap its source."""
    from db import conditions as _conditions
    from db import temp_traits_engine as tte
    try:
        active = tte.get_active_temp_traits(conn, pid, int(now_min))
        if any(t.get("trait") in ("Ill", "Feverish") for t in active):
            return False
        return bool(_conditions.add(
            conn, pid, "sickness", 1, int(now_min),
            source=BAD_SOURCE, detail="bad food", hp_cost=0,
        ))
    except Exception as exc:
        print(f"[wild_menu] sickness skipped: {exc}")
        return False


def _delete_item(conn, pid, item_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                 {"c": pid, "i": item_id})
    try:
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": item_id})
    except Exception:
        # an item still lying somewhere (ITEM_AT) cannot be deleted bare: the same
        # directed form trade_engine.sell uses
        conn.execute("MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i",
                     {"i": item_id})
