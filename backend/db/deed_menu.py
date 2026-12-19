"""The DeedMenu — ONE source for what a speaker may do this turn (Epic A).

docs/deed_channel_contract.md is the law this file builds against. The menu
is built once per turn, per speaker, and it feeds BOTH sides of the fence:

  * `menu_prompt_lines(menu)`  the id-bearing lines the prompt shows
  * `turn_schema(menu, formal)` the json_schema grammar llama.cpp samples under

so the prompt and the grammar can never disagree about what exists. A target
in an NPC's `acts` is an id taken from this menu, never a word.

Sources (all read-only — building a menu never mutates the world):

  people    all_chars minus the speaker; the player masked exactly as the
            prompt masks him today (name_knowledge.perceived_player ->
            "the one before you"), a background scene's per-viewer label maps
            (npc_scene F3) for everyone else
  members   the conversation's own member set (the player always party to
            his own parley)
  stations  act_engine.affordances_for, fanned into posture.slots_for's
            slot-qualified ids (`<asset>:<slot>`, the ids pose_book books and
            the client's SpotManager claims), with the verbs the furnishing
            serves and whether the place is free on pose_book right now;
            plus THE GROUND (GROUND_STATION_ID, always last): the open
            ground outdoors, the bare floor indoors when no seat is free
  doors    the adjoining rooms of affordances_for, keyed by door_state's
            door_key, with door_locks.door_status's perceptual state
  places    main._destinations_for (WHERE YOUR FEET CAN TAKE YOU)
  offer_to_me  a pending reach aimed at this speaker (composer M4's reach)
  pose      idle_engine.pose_of — a held joint pose
  garments  db/dressing.menu_garments — every garment the speaker can put
            on NOW (worn, carried, in the chest of the room they stand in,
            packed with their page who stands here), read-only: an unminted
            wardrobe is reached virtually (clothes-values phase 2)

Keys beyond the contract's list, all internal (never shown): `names` maps
each person id to the TRUE name (the executor's payload, which the client
resolves `emote_at` and contacts by), `player_ids`, `room_id`, `speaker_id`;
and each door carries its adjoining `room_id` (the door lane's executor
takes the room, not the key).

ALIASES. The real ids are long (a slot-qualified station is 40+ characters,
a door key ~90) and every one is paid for twice: in prompt tokens where it
is listed, and in output tokens each time an act copies it. So the model
never sees them. Each id gets a short alias -- stations `s1..`, doors
`d1..`, places `p1..`, people `c1..`, the player always `c0`, garments
`g1..` (by item id) -- and the
prompt (`id_tag`) and the grammar (`turn_schema`) speak ONLY aliases.
`menu["alias"]` = {alias: real}, `menu["alias_of"]` = {real: alias}. The
executor (dialogue_actions.execute_structured) maps every alias back through
`real_id` FIRST and then runs on the real ids exactly as before, so every
result dict and every consumer downstream still carries REAL ids. A real id
handed back (the json_object fallback, an old habit) passes through
`real_id` unchanged and still resolves.

Stations are numbered in the SAME order the cached stations line prints
them (label, then id), so `s3` is byte-stable for a scene -- it rides the
cached prefix. Doors, places and people are numbered by their real id.
Aliases are per menu (per turn, per speaker): nothing outside the turn may
hold one.
"""
import re

from db import posture

# The pose verbs a furnishing serves, by posture.furniture_kind. A kind that
# is not here (a table, a light) offers no posture — it is not a station.
# MIRROR: act_engine._VERBS_BY_KIND, plus the contract's kneel.
_VERBS_BY_KIND = {"seat": ["sit"], "rest": ["sit", "lie"], "warm": ["warm"],
                  "gaze": ["gaze"], "work": ["work"], "kneel": ["kneel"]}

POSE_VERBS = ("sit", "lie", "kneel", "warm", "gaze", "work")
# A kneel's `do` (its manner). MIRROR: db/pose_book.KNEEL_MANNERS.
KNEEL_DOS = ("pray", "homage")
DOOR_DOS = ("open", "close", "bolt", "unbolt", "lock", "unlock")
# Every door opens and shuts for anyone who tries (door_locks decides at the
# act); the bar and the key are offered per door, by the door law — a bar
# only from its inside (door_locks.bar_side), a lock only to its key-holders.
DOOR_BASE_DOS = ("open", "close")
STRIKE_DOS = ("punch", "slap", "shove", "kick")
# THE TENDER HAND'S HOW (user, 2026-10-06): a `touch` act's `do` = how her hand
# finds them. MIRROR: contact_engine.TENDER_TOUCH_VERBS (the server lands all
# four for the player already). caress is ROMANTIC
# (contact_engine.ROMANTIC_TOUCHES): barred with a minor party, so a barred
# target's variant is touch_dos(barred=True) - touch and peck only.
# STROKE IS FOLDED INTO CARESS (user, 2026-10-07): the two were mechanically
# identical (same love and stress, same minor fence, same line) and differed
# only in an arm animation and a verb word. It is no longer OFFERED; both
# parsers still ACCEPT `stroke` and read it as `caress` (the legacy sets in
# contact_engine keep it).
TOUCH_DOS = ("touch", "peck", "caress")
# MIRROR: contact_engine.HANDSHAKE_WHATS. `lie_together` (the child deed)
# is offered in the grammar ONLY while handshake.lie_together_open says so
# for the speaker's bind (an intimate one; under fade, any) — offer_whats;
# `lie_with` is its legacy alias, accepted by the executor and never offered.
OFFER_WHATS = ("hug", "embrace", "kiss", "dance", "arm", "hold_hands",
               "lie_beside", "be_intimate", "lie_together",
               "offer_neck", "ask_drink")
# CONSENSUAL FEEDING (vampires R6): never in the plain `offer` variant's
# enum — each rides a variant of its own over exactly the people the one
# gate (handshake.feeding_open) opens it to (`feed_offers`).
FEEDING_WHATS = ("offer_neck", "ask_drink")
# THE BITE (vampires V6): a vampire speaker's `bite` act, `do` = what it
# takes. Never a kill from an act (dialogue_actions._BITE_ACT_KINDS).
BITE_DOS = ("drain", "turn")
# WITCHCRAFT PARLEY ACTS (W2B): structured craft offers/commissions, initiation
# asks, and mutual coven invites — gated strictly by self-knowledge & KNOWS_DEED.
WITCH_CRAFT_OFFERS = ("herbal_remedy", "sleep_draught", "moon_tea", "ward_charm",
                      "slow_poison", "hex_poppet", "loose_tongue_cordial")
_WITCH_ACTOR_DEEDS = ("witch_craft", "witch_initiation", "witch_patronage",
                      "witch_hex", "witch_coven")
_WITCH_PARTNER_DEEDS = ("witch_initiation", "witch_coven")
COMMAND_DOS = ("leave", "go", "fetch", "release")
# TRY SOMEONE (the `attempt` act). MIRROR: challenge.NPC_ATTEMPT_CTYPES /
# NPC_ATTEMPT_AT_PLAYER and challenge.STAKE_TIERS' keys (the npc_attempt
# probe pins them equal). The player can never be forced: no prying, no
# price, no purchase at him. Seduction is struck from any enum where the
# speaker or the target is not grown (db/ages) — see attempt_ctypes_for.
ATTEMPT_CTYPES = ("persuasion", "seduction", "deception", "extraction",
                  "intimidation", "bribery", "haggle")
ATTEMPT_AT_PLAYER = ("persuasion", "seduction", "deception", "intimidation")
ATTEMPT_STAKES = ("small", "favour", "against", "grave")
FEELING_STATS = ("opinion", "trust", "fear", "attraction", "stress")
# The deeds of two bodies the fade's `finish` key is about.
INTIMACY_WHATS = ("be_intimate", "lie_together")
# The fade's `finish` key (marriage-under-strain P2; Opus's text). The schema
# description, and the cue the prompt's tail carries while the key is open
# (main: the reach block and the hold block) - the grammar alone may never
# show the model a description, so the cue is what he actually reads.
FADE_FINISH_DESC = (
    "Only as the man, and only in the turn you offer or accept lying with "
    "her: 'withdraw' if you will draw back before the end, 'finish' if you "
    "will not. Otherwise null.")
FADE_FINISH_CUE = (
    " If you and she lie together in this hour, how it ends for you is yours "
    "to choose now, in this same turn: the 'finish' key - 'withdraw' to draw "
    "back before the end, 'finish' to go to the end, as may get a child. "
    "Choose as you truly would: by your nature, what she is to you, and "
    "whether a child of hers would be welcome or ruin. Your speech and beat "
    "do not announce it.")
ORDER_DOS = ("leave", "go", "fetch", "release", "address")

# door_locks' perceptual words -> the contract's. `barred` (a thrown bar, the
# night-bar) keeps the word the prompt always used for it; `locked` is now
# ONLY an iron lock turned (door law, 2026-09-28) and needs its own word.
# PROMPT TEXT — orchestrator owns wording.
_DOOR_WORD = {"open": "open", "closed": "shut", "barred": "bolted",
              "locked": "locked"}

# What the speaker may or may not do with a door's bar and lock — the "why
# not" the door law owes every soul, keyed by door_facts. Shown beside the
# door's state in the doors line. PROMPT TEXT — orchestrator owns wording.
_DOOR_HINTS = {
    "bar_here": "its bar hangs on your side",
    "bar_far": "its bar hangs on the far side",
    "key": "it has an iron lock, and you hold the key",
    "no_key": "it has an iron lock, and you have no key to it",
}


def _is_player(c):
    return "Player" in ((c or {}).get("roles") or [])


def _the(name):
    n = re.sub(r"\s*\[\d+\]\s*$", "", str(name or "").strip())
    n = re.sub(r"^the\s+", "", n, flags=re.I)
    return f"the {n}" if n else "somewhere"


def _a(name):
    n = re.sub(r"\s*\[\d+\]\s*$", "", str(name or "").strip())
    n = re.sub(r"^(?:the|a|an)\s+", "", n, flags=re.I)
    if not n:
        return "somewhere"
    return f"{'an' if n[0].lower() in 'aeiou' else 'a'} {n}"


# PROMPT TEXT — orchestrator owns wording (every label below is read by the
# model through menu_prompt_lines).
def _station_label(name):
    return _the(str(name or "").lower())


def _collapse_stations(raw_stations):
    """Collapse multi-asset furnishings or >=3-slot benches/pews into 1 static
    rep per (label, verbs) with a `pool`; keep single <=2-slot assets uncollapsed."""
    groups, out = {}, []
    for e in raw_stations:
        groups.setdefault((e["label"], tuple(e["verbs"])), []).append(e)
    for (label, verbs), grp in groups.items():
        grp.sort(key=lambda x: x["id"])
        if len({x["asset_id"] for x in grp}) >= 2 or len(grp) >= 3:
            out.append({"id": grp[0]["id"], "label": _a(grp[0]["raw_name"]),
                        "verbs": list(verbs), "free": any(x["free"] for x in grp),
                        "pool": [{"id": x["id"], "x": x.get("x"), "z": x.get("z")} for x in grp]})
        else:
            out.extend({"id": x["id"], "label": label, "verbs": list(verbs), "free": x["free"]} for x in grp)
    return out


_DRESS_PRIVATE_RE = re.compile(
    r"bed|chamber|solar|bath|wardrobe|dressing|nursery|garderobe|privy|"
    r"loft|quarters|lodging|cell|closet|alcove|bower", re.IGNORECASE)


def _is_dress_allowed(conn, sid, room_id, garments, pose, offer, sess):
    """True in private chambers/baths/bedrooms, when partly undressed, or intimate."""
    if garments and "body" not in {g.get("place") for g in garments if g.get("worn")}:
        return True
    if (isinstance(pose, dict) and (pose.get("nature") in ("intimate", "coupling")
        or pose.get("verb") in ("lie_beside", "be_intimate", "lie_together", "lie_with"))) \
       or (isinstance(offer, dict) and offer.get("what") in INTIMACY_WHATS) \
       or str(getattr(sess, "scene_tone", None) or "").lower() in ("proposition", "intimate"):
        return True
    if not conn or not room_id:
        return False
    try:
        import json as _json_dr
        from db import prompt_hygiene as _ph_dr, dressing as _dr_h
        r = conn.execute("MATCH (l:LocationNode {id: $rid}) RETURN l.name, l.type, l.blob", {"rid": room_id})
        if not r.has_next():
            return False
        rname, rtype, rblob = r.get_next()
        if rtype != "Room":
            return False
        role = (_json_dr.loads(rblob) or {}).get("room_role") if isinstance(rblob, str) and rblob else None
        if _ph_dr.is_public_hall_room(role, rname):
            return False
        return bool(_DRESS_PRIVATE_RE.search(str(rname or ""))
                    or (sid and _dr_h._home_readonly(conn, sid) == room_id))
    except Exception:
        return False


def _door_label(room_name):
    return f"the door to {_the(room_name)}"


# THE GROUND (street-bodies, 2026-09-28). A virtual station, not an
# AssetPoint: outdoors (a street, a camp, a courtyard) it is always there;
# indoors it is the bare floor (kneel / lie always; sit only when no seat
# in the room is free). Its id is fixed and it always sorts LAST, so every furnishing keeps
# its alias and the cached stations line keeps its prefix. A posture taken
# on it is a floor hold (pose_book.hold_floor with the noun).
GROUND_STATION_ID = "ground"
GROUND_VERBS = ["sit", "kneel", "lie"]
# PROMPT TEXT — orchestrator owns wording (the station's label, read by the
# model in the stations line; the noun is what body_truth's phrase names).
GROUND_LABELS = {"ground": "the ground", "floor": "the floor"}

# The bare kneel line is retired (user 11-08): a kneel names the floor / ground
# station like a lie. The parser still reads a null-target kneel.
BARE_KNEEL_LINE = ""

UNKNOWN_PLAYER_LABEL = "the one before you"

# The player's alias is fixed -- never renumbered by who else is present.
PLAYER_ALIAS = "c0"


def _assign_aliases(stations, doors, places, people, player_ids,
                    garments=(), tellable_deeds=(), put_to=None,
                    blackmail_put=None, infants=(), seal_break_deeds=()):
    """-> (alias, alias_of). Stations in their DISPLAY order (already sorted
    for the cached line); doors, places, people and garments sorted by real
    id; the player `c0`; tellable deeds `t1..` in ranked list order;
    put_to `q1`; the blackmail demand put to the speaker `x1`; infants `b1..`."""
    alias, alias_of = {}, {}

    def _give(real, prefix, n):
        if not real or real in alias_of:
            return n
        n += 1
        alias[f"{prefix}{n}"] = real
        alias_of[real] = f"{prefix}{n}"
        return n

    n = 0
    for s in stations:
        n = _give(s["id"], "s", n)
    n = 0
    for rid in sorted({d["id"] for d in doors}):
        n = _give(rid, "d", n)
    n = 0
    for rid in sorted({p["id"] for p in places}):
        n = _give(rid, "p", n)
    if player_ids:
        alias[PLAYER_ALIAS] = player_ids[0]
        alias_of[player_ids[0]] = PLAYER_ALIAS
    n = 0
    for rid in sorted({p["id"] for p in people} - set(alias_of)):
        n = _give(rid, "c", n)
    n = 0
    for rid in sorted({g["id"] for g in garments or ()}):
        n = _give(rid, "g", n)
    n = 0
    if isinstance(put_to, dict) and put_to.get("id"):
        n = _give(put_to["id"], "q", n)
    n = 0
    if isinstance(blackmail_put, dict) and blackmail_put.get("id"):
        n = _give(blackmail_put["id"], "x", n)
    n = 0
    for td in tellable_deeds or ():
        n = _give(td.get("id") if isinstance(td, dict) else td, "t", n)
    n = 0
    for b in sorted(infants or (), key=lambda x: str(x.get("id") or "")):
        n = _give(b.get("id"), "b", n)
    n = 0
    for sd in seal_break_deeds or ():
        n = _give(sd.get("id") if isinstance(sd, dict) else sd, "z", n)
    return alias, alias_of


def _grown(age):
    """Known to be grown. An unknown age is NOT grown — the fence below must
    never open on a missing number."""
    from db import ages
    return age is not None and not ages.is_romance_minor(age)


def attempt_ctypes_for(target_is_player, target_age, speaker_age):
    """What this speaker may TRY on this target: the player's narrow set or
    the full one, less seduction unless BOTH are known to be grown."""
    base = ATTEMPT_AT_PLAYER if target_is_player else ATTEMPT_CTYPES
    if _grown(speaker_age) and _grown(target_age):
        return list(base)
    return [c for c in base if c != "seduction"]


def alias_for(menu, real):
    """A real id -> the alias the model sees (unchanged if it has none)."""
    return ((menu or {}).get("alias_of") or {}).get(real, real)


def real_id(menu, value):
    """An id the model returned -> the real id. An alias maps back; a real
    id (the json_object fallback's old habit) or anything unknown comes back
    unchanged, so the caller's own membership test decides it."""
    if not isinstance(value, str):
        return value
    return ((menu or {}).get("alias") or {}).get(value, value)


def alias_word(menu, value):
    """A FREE-TEXT field (the `order`/`resolve` keys' place and who) that
    came back holding an alias or a menu id -> the words its resolver reads:
    a place's label, a person's TRUE name. Anything else comes back
    unchanged. Aliases are for acts; a copied one must not reach a
    name-matcher as `p2`."""
    if not isinstance(value, str) or not value.strip():
        return value
    rid = real_id(menu, value.strip())
    for p in (menu or {}).get("places") or []:
        if p.get("id") == rid:
            return p.get("label") or value
    return ((menu or {}).get("names") or {}).get(rid) or value


def ground_of(conn, room_id):
    """-> (outdoors, noun) for the place a body stands in.

    outdoors  True under the open sky: any node that is not a Room or a
              Structure (a settlement's street, the grounds, the road), a
              camp, or an open-air room (light_state.room_aperture: a
              courtyard, the battlements)
    noun      "ground" outdoors, "floor" indoors — what the ground station
              is called there — or None where no body may take the ground:
              the riding column, whose bodies the road holds (main._body_of)
    """
    if not room_id:
        return False, None
    try:
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob, l.z_level",
            {"id": room_id})
        if not res.has_next():
            return False, None
        typ, blob, z = res.get_next()
    except Exception:
        return False, None
    if typ == "Structure":
        return False, "floor"
    if typ != "Room":
        return True, "ground"
    b = {}
    try:
        import json as _json
        b = _json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
    except (TypeError, ValueError):
        b = {}
    if not isinstance(b, dict):
        b = {}
    role = b.get("room_role") or None
    if role == "column":
        return True, None
    if role == "camp":
        return True, "ground"
    try:
        from db import light_state
        style = b.get("style") if isinstance(b.get("style"), dict) else {}
        if light_state.room_aperture(role, style.get("kind") or None,
                                     z if z is not None else 0)[1]:
            return True, "ground"
    except Exception:
        pass
    return False, "floor"


def is_road_held(conn, room_id):
    """True where the road holds every body (the riding column: outdoors, no ground)."""
    outdoors, noun = ground_of(conn, room_id)
    return bool(outdoors and noun is None)


def _info_lines(conn, sid, info_open):
    """cases C6a: [{about, level}] for the subjects `sid` was won over on (the words as HE names them)."""
    out = []
    try:
        from db import testimony as _ty
        for (k, i), lv in sorted((info_open or {}).items()):
            w = _ty.about_words(conn, sid, k, i)
            if w:
                out.append({"about": w, "level": lv})
    except Exception as exc:
        print(f"[info] lines skipped: {exc}")
    return out


_OUTDOOR_DEST_KIND = {
    "town": "in this town",
    "village": "in this village",
    "grounds": "on these grounds",
}

_NO_DOOR_PLOT_STATES = frozenset({"ruin", "fallen", "burnt", "empty", "spare", "building", "abandoned"})
_OUTDOOR_PUBLIC_EXTRA_RE = re.compile(r"\b(?:hof|temple|hörgr|horgr|hall)\b", re.I)


def place_of(conn, room_id):
    """ONE place-capability helper (on-foot P1.2b, S2.3): extends ground_of
    and scene_context.outdoor_place_kind so every caller agrees on what kind of
    place a soul stands in.

      outdoors      True under the open sky (incl. open-air keep courtyards)
      noun          "ground" | "floor" | None
      outdoor_node  True on an outdoor street/village/grounds node (non-Room/Structure)
      place_kind    "town" | "village" | "grounds" | None
      dest_kind     "in this town" | "in this village" | "on these grounds" | None
    """
    outdoors, noun = ground_of(conn, room_id)
    place_kind = None
    if room_id and conn is not None:
        try:
            import scene_context as _sc_pl
            place_kind = _sc_pl.outdoor_place_kind(conn, room_id)
        except Exception:
            place_kind = None
    return {
        "outdoors": bool(outdoors),
        "noun": noun,
        "outdoor_node": place_kind is not None,
        "place_kind": place_kind,
        "dest_kind": _OUTDOOR_DEST_KIND.get(place_kind),
    }


def _outdoor_speaker_pos(conn, room_id, sid, now_min, allow_cold=False):
    """Speaker's live outdoor (x, z) on `room_id`: fresh cached earshot spot map
    (never triggers a cold `/life` sweep unless `allow_cold=True`), else
    `pose_store`, else the scoped street's `lord_xz` when the speaker is a
    member of the talk. None when unknown."""
    from db import earshot as _ear
    spots = _ear._fresh(room_id, int(now_min or 0))
    if spots is None and allow_cold:
        spots = _ear.spot_map(conn, room_id)
    if spots and sid in spots:
        s_xy = spots[sid]
        return float(s_xy[0]), float(s_xy[1])
    from db.pose_store import get_pose
    p_rec = get_pose(conn, sid) or {}
    if (p_rec.get("ref") == room_id
            and isinstance(p_rec.get("x"), (int, float))
            and isinstance(p_rec.get("z"), (int, float))):
        return float(p_rec["x"]), float(p_rec["z"])
    ears = _ear.street_of(room_id)
    if (ears is not None and ears.lord_xz is not None
            and sid in set(ears._members() or ())):
        return float(ears.lord_xz[0]), float(ears.lord_xz[1])
    return None


def _outdoor_earshot_doors(conn, room_id, sid, doors_raw, now_min, allow_cold=False):
    """Outdoors (non-Room, non-Structure nodes such as a town Settlement), keep
    only doors of buildings within earshot (earshot.HEARD_M) of the speaker's
    live street position. Fail closed (no doors) when positions cannot be had.
    On non-street castle grounds (Fortification where earshot runs in room
    mode), every door opening onto the grounds is reachable. Indoors (`Room` /
    `Structure`) returns `doors_raw` untouched.
    `allow_cold=False` (default): read only a fresh cached spot map (`_fresh`),
    never trigger a cold `spot_map` -> `/life` -> `seed_street` ->
    `_street_home_sweep` mutation of `character_locations`."""
    if not room_id or not doors_raw:
        return doors_raw
    pl = place_of(conn, room_id)
    if not pl["outdoor_node"]:
        return doors_raw
    if pl["place_kind"] == "grounds":
        try:
            from db import npc_scene as _ns_od
            if _ns_od._street_town(conn, {"room": room_id}) is None:
                return doors_raw
        except Exception:
            return doors_raw
    import math
    try:
        from db import earshot as _ear
        pos = _outdoor_speaker_pos(conn, room_id, sid, now_min, allow_cold=allow_cold)
        if pos is None:
            return []
        from db import generate_on_demand as _god_od
        from db.street_crowd import StreetPlan
        layout = _god_od.load_cached_layout(room_id)
        plan = StreetPlan(layout) if layout else None
        link = _god_od.castle_link(conn, room_id)
        in_town_frame = isinstance(link, dict) and link.get("town_id") == room_id
        if (plan is None or not plan.doors) and not in_town_frame:
            return []
        rids = sorted({d.get("room_id") for d in doors_raw if d.get("room_id")})
        if not rids:
            return []
        struct_of = {}
        sres = conn.execute(
            "MATCH (s:LocationNode)-[:CONTAINS]->(o:LocationNode) "
            "WHERE o.id IN $ids AND s.type = 'Structure' "
            "RETURN o.id, s.id ORDER BY o.id, s.id", {"ids": rids})
        while sres.has_next():
            oid, st_id = sres.get_next()
            struct_of.setdefault(oid, st_id)
        kept = []
        for d in doors_raw:
            st_id = struct_of.get(d.get("room_id"))
            d_xy = plan.doors.get(st_id) if (plan and st_id) else None
            if d_xy is None and in_town_frame and st_id:
                cd = _god_od.castle_door_of(conn, link, st_id)
                d_xy = (cd.get("sill") or cd.get("stand")) if isinstance(cd, dict) else None
            if d_xy is None:
                continue
            if math.hypot(float(d_xy[0]) - pos[0], float(d_xy[1]) - pos[1]) <= _ear.HEARD_M:
                kept.append(d)
        return kept
    except Exception as exc:
        print(f"[deeds] outdoor door filter failed closed: {exc}")
        return []


def outdoor_destinations(conn, room_id, cid, *, now_min=None, cap=10):
    """Place-aware destinations for an outdoor node (on-foot P1.2b, S2.3).
    Returns None when `room_id` is indoors (Room/Structure), so callers keep the
    indoor path byte-identical. Outdoors returns [{id, name, kind}] holding ONLY
    outdoor places of this town/village/grounds (`kind` = dest_kind) and
    buildings keyed by their Structure id (`kind` = "door" for doors reachable
    via `_outdoor_earshot_doors`, or `dest_kind` for town public places and her
    own home Structure in this town). Never lists any Room or remote keep."""
    pl = place_of(conn, room_id)
    if not pl["outdoor_node"]:
        return None
    dest_kind = pl["dest_kind"] or "in this town"
    out, seen = [], set()

    def _add(did, dname, kind):
        if did and dname and did != room_id and did not in seen:
            seen.add(did)
            out.append({"id": did, "name": dname, "kind": kind})

    if now_min is None:
        try:
            from db import drama_engine as _de_od
            now_min = _de_od.now_abs(conn)
        except Exception:
            now_min = 0

    link = None
    try:
        from db import generate_on_demand as _god_d
        link = _god_d.castle_link(conn, room_id)
    except Exception:
        link = None

    # 1. Reachable building doors (reusing _outdoor_earshot_doors — ONE filter)
    try:
        import act_engine as _ae_od
        doors_raw = list((_ae_od.affordances_for(conn, room_id) or {}).get("doors") or [])
        if link and link.get("fort_id") and link["fort_id"] != room_id:
            doors_raw.extend((_ae_od.affordances_for(conn, link["fort_id"]) or {}).get("doors") or [])
        kept = _outdoor_earshot_doors(conn, room_id, cid, doors_raw, now_min, allow_cold=False)
        krids = sorted({d.get("room_id") for d in (kept or ()) if d.get("room_id")})
        if krids:
            sres = conn.execute(
                "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.id IN $ids AND s.type = 'Structure' "
                "RETURN s.id, s.name ORDER BY s.name, s.id", {"ids": krids})
            while sres.has_next():
                st_id, st_nm = sres.get_next()
                _add(st_id, st_nm, "door")
        if pl["place_kind"] in ("town", "village"):
            # Unvisited (hollow) buildings have no Room / CONNECTS_TO yet, so
            # affordances_for omits them; include StreetPlan doors within earshot.
            pos = _outdoor_speaker_pos(conn, room_id, cid, now_min, allow_cold=False)
            if pos is not None:
                import json as _json_hd
                import math as _math_hd
                from db import earshot as _ear_hd
                from db import generate_on_demand as _god_hd
                from db.street_crowd import StreetPlan
                _lay_hd = _god_hd.load_cached_layout(room_id)
                _plan_hd = StreetPlan(_lay_hd) if _lay_hd else None
                if _plan_hd and _plan_hd.doors:
                    near_dist = {}
                    for _st_id, _d_xy in _plan_hd.doors.items():
                        if not _st_id or _st_id in seen:
                            continue
                        _dist = _math_hd.hypot(float(_d_xy[0]) - pos[0], float(_d_xy[1]) - pos[1])
                        if _dist <= _ear_hd.HEARD_M:
                            near_dist[_st_id] = _dist
                    if near_dist:
                        _hres = conn.execute(
                            "MATCH (s:LocationNode) WHERE s.id IN $ids AND s.type = 'Structure' "
                            "RETURN s.id, s.name, s.blob ORDER BY s.name, s.id",
                            {"ids": sorted(near_dist)})
                        _near_rows = []
                        while _hres.has_next():
                            _sid_h, _snm_h, _sbl_h = _hres.get_next()
                            try:
                                _sb_h = _json_hd.loads(_sbl_h) if isinstance(_sbl_h, str) and _sbl_h else {}
                            except (TypeError, ValueError):
                                _sb_h = {}
                            if isinstance(_sb_h, dict) and str(_sb_h.get("plot_state") or "").lower() in _NO_DOOR_PLOT_STATES:
                                continue
                            _near_rows.append((round(near_dist[_sid_h], 2), _snm_h or "", _sid_h))
                        for _d_h, _snm_h, _sid_h in sorted(_near_rows):
                            import move_engine as _me_hd
                            if _me_hd.lord_on_drawn(room_id, _sid_h):
                                continue
                            _add(_sid_h, _snm_h, "door")
        if pl["place_kind"] == "grounds":
            # Castle grounds: ensure the Keep / bailey structures with rooms are
            # offered by their building door even if no CONNECTS_TO edge was wired.
            gres = conn.execute(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE s.type = 'Structure' AND r.type = 'Room' "
                "RETURN DISTINCT s.id, s.name ORDER BY s.name, s.id", {"f": room_id})
            while gres.has_next():
                st_id, st_nm = gres.get_next()
                _add(st_id, st_nm, "door")
    except Exception as exc:
        print(f"[destinations] outdoor doors skipped for {room_id}: {exc}")

    # 2. Outdoor places of this town/village/grounds (linked fort/town/hamlet)
    try:
        if isinstance(link, dict):
            import move_engine as _me_od
            for _lk in ("fort_id", "town_id"):
                _lid = link.get(_lk)
                # (w1 gate) the castle his town draws, while he stands in its ward: he is there already
                if _lid and _lid != room_id and not _me_od.lord_on_drawn(room_id, _lid):
                    _lr = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                                       {"id": _lid})
                    if _lr.has_next():
                        _add(_lid, _lr.get_next()[0], dest_kind)
        for _q in (
            "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(o:LocationNode) "
            "WHERE o.type IN ['Fortification', 'Settlement', 'Village', 'Hamlet'] "
            "RETURN o.id, o.name ORDER BY o.name, o.id",
            "MATCH (p:LocationNode {id: $p})-[:CONNECTS_TO]-(o:LocationNode) "
            "WHERE o.type IN ['Fortification', 'Settlement', 'Village', 'Hamlet'] "
            "RETURN o.id, o.name ORDER BY o.name, o.id",
        ):
            _or = conn.execute(_q, {"p": room_id})
            while _or.has_next():
                _oid, _onm = _or.get_next()
                _add(_oid, _onm, dest_kind)
        if pl["place_kind"] == "grounds":
            import json as _json_h
            _hr = conn.execute(
                "MATCH (h:LocationNode) WHERE h.type = 'Hamlet' "
                "RETURN h.id, h.name, h.blob ORDER BY h.name, h.id")
            while _hr.has_next():
                _hid, _hnm, _hb = _hr.get_next()
                try:
                    _hd = _json_h.loads(_hb) if isinstance(_hb, str) and _hb else {}
                except (TypeError, ValueError):
                    _hd = {}
                if isinstance(_hd, dict) and _hd.get("fort_id") == room_id:
                    _add(_hid, _hnm, dest_kind)
    except Exception as exc:
        print(f"[destinations] outdoor places skipped for {room_id}: {exc}")

    # 3. In a town/village: speaker's own home Structure in THIS place, plus
    # public venues of THIS place (by Structure id, never inner rooms).
    if pl["place_kind"] in ("town", "village"):
        try:
            import json as _json_s
            import scene_context as _sc_d
            # Structures directly contained in this town/village
            st_rows = []
            _sr = conn.execute(
                "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' "
                "RETURN s.id, s.name, s.blob ORDER BY s.name, s.id", {"p": room_id})
            while _sr.has_next():
                st_rows.append(_sr.get_next())
            st_by_id = {r[0]: (r[1], r[2]) for r in st_rows if r[0]}
            # Speaker's own home/workplace Structure in THIS town (never remote)
            if cid and st_by_id:
                for _hq in (
                    "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
                    "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(l:LocationNode) "
                    "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
                    "MATCH (c:Character {id: $cid}) RETURN c.home_id, ''",
                ):
                    _hres = conn.execute(_hq, {"cid": cid})
                    if not _hres.has_next():
                        continue
                    _hid, _htyp = _hres.get_next()
                    if not _hid:
                        continue
                    if _hid in st_by_id:
                        _add(_hid, st_by_id[_hid][0], dest_kind)
                    elif _htyp == "Room":
                        _pr = conn.execute(
                            "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                            {"r": _hid})
                        if _pr.has_next():
                            _ps = _pr.get_next()[0]
                            if _ps in st_by_id:
                                _add(_ps, st_by_id[_ps][0], dest_kind)
            # Public/civic venues of this town/village up to cap
            for st_id, st_nm, st_blob in st_rows:
                if len(out) >= cap:
                    break
                if not st_id or not st_nm or st_id in seen:
                    continue
                try:
                    _sb = _json_s.loads(st_blob) if isinstance(st_blob, str) and st_blob else {}
                except (TypeError, ValueError):
                    _sb = {}
                if not isinstance(_sb, dict):
                    _sb = {}
                if str(_sb.get("plot_state") or "").lower() in _NO_DOOR_PLOT_STATES:
                    continue
                _probe = f"{st_nm} {_sb.get('charter_subcategory') or ''}"
                if _sc_d.PUBLIC_BUILDING_RE.search(_probe) or _OUTDOOR_PUBLIC_EXTRA_RE.search(_probe):
                    _add(st_id, st_nm, dest_kind)
        except Exception as exc:
            print(f"[destinations] town buildings skipped for {room_id}: {exc}")

    return out[:cap] if cap else out


def build_deed_menu(conn, speaker, all_chars, sess=None, *, locations=None,
                    dests=None, offer=None, now_min=None, room_id=None,
                    intimacy_mode=None, across_door=None, ask_about=None,
                    ask_news=None, ask_matter=None, ask_topic=None, lead_choice_ids=(),
                    put_to=None, blackmail_put=None, arm_ctx=None,
                    formal_council=False, present_labels=None,
                    confession_pending=None, vows_offer=None,
                    amends_offer=None, amends_targets=None,
                    wedding_objection=None, wedding_vows=None,
                    homage_oath=None, annulment_hearing=None, case_kind=None,
                    gathering=None):
    """-> the contract's DeedMenu for `speaker` this turn.

    `arm_ctx` (the arm-wrestle challenge's gate, `arm_wrestle_targets`): the
    turn's context main alone can see - {"formal": a formal sitting,
    "intrusion": the lord is an uninvited guest here, "mood": her mood word,
    "busy": an order is put to her, "player_offer": the offer pending at the
    player ({"from_cid"})}. None = no context known = no challenge offered.

    `dests`: main._destinations_for(conn, speaker id), passed in so the
    prompt's WHERE YOUR FEET block and the menu read ONE list. `offer`: a
    pending reach aimed at this speaker, {"from": cid, "what": verb}, or None.
    `intimacy_mode`: 'fade' | 'play' (main.read_intimacy_setting), passed in
    by the caller; None reads the live setting (handshake.intimacy_mode). It
    decides `lie_together_open` (handshake.lie_together_open, the one gate).

    `across_door` (doors epic WP5): the speaker talks with the lord through
    a door — "shut" or "open". Every soul the menu names who does not stand
    in the speaker's room is across that door: while it is SHUT no body
    reaches them (no approach, touch, strike, offer or give — `out_of_reach`);
    while it stands OPEN they meet at the threshold — a hand may pass across
    it (touch, strike, give), but no hold is taken and nobody is walked up to
    (no approach, no offer — `no_hold`). None: no door between them.
    """
    sid = speaker["id"]
    if room_id is None:
        room_id = (locations or {}).get(sid)
    if now_min is None:
        try:
            from db import drama_engine
            now_min = drama_engine.now_abs(conn)
        except Exception:
            now_min = 0

    # --- people -------------------------------------------------------------
    label_map = {}
    try:
        label_map = (getattr(sess, "label_maps", None) or {}).get(sid) or {}
    except Exception:
        label_map = {}
    people, names, player_ids = [], {}, []
    attempt_ctypes = {}
    for c in all_chars or []:
        cid = c.get("id")
        if not cid or cid == sid or cid in names:
            continue
        nm = c.get("name") or "someone"
        label = label_map.get(nm, nm)
        if _is_player(c):
            try:
                from db import name_knowledge
                if not name_knowledge.perceived_player(conn, sid, c)["known"]:
                    label = UNKNOWN_PLAYER_LABEL
            except Exception:
                pass
        elif present_labels and cid in present_labels and nm not in label_map:
            label = present_labels[cid]
        people.append({"id": cid, "label": label})
        names[cid] = nm
        if _is_player(c):
            player_ids.append(cid)
        # TRY SOMEONE: what this speaker may try on this soul (the one
        # table the grammar and the executor both read).
        attempt_ctypes[cid] = attempt_ctypes_for(
            _is_player(c), c.get("age"), speaker.get("age"))

    # THE MINOR FENCE (2026-10-04): the people romantic offers are struck
    # for — a minor (or an unknown age) on either side. The true ages come
    # from the graph in one read (contact_engine.ages_of), never from the
    # character dicts: those default a missing birthday to thirty, which is
    # exactly the number this fence must not trust. Fail CLOSED: a read that
    # throws bars everyone.
    romance_barred = []
    # THE CHILD'S CALL FOR HELP (2026-10-07): a speaker aged 15 or under is
    # offered the `chaperone` act. Read from the same true age as the fence
    # above; an unknown age is NOT a child here (the act summons a household).
    speaker_minor = False
    try:
        from db import contact_engine as _ce_mf
        from db import ages as _ages_mf
        _ids_mf = [p["id"] for p in people]
        _got_mf = _ce_mf.ages_of(conn, [sid] + _ids_mf)
        _me_mf = _got_mf.get(sid)
        _me_barred = _me_mf is None or _ages_mf.is_romance_minor(_me_mf)
        _sp_age = (speaker.get("age") if speaker.get("age") is not None
                   else _me_mf)
        speaker_minor = _sp_age is not None and _ages_mf.is_minor(_sp_age)
        for _pid_mf in _ids_mf:
            _a_mf = _got_mf.get(_pid_mf)
            if _me_barred or _a_mf is None or _ages_mf.is_romance_minor(_a_mf):
                romance_barred.append(_pid_mf)
    except Exception as exc:
        print(f"[deeds] minor fence failed closed: {exc}")
        romance_barred = [p["id"] for p in people]

    # THE LOVER SET (2026-10-06): people present who are the speaker's lovers
    # (IS_LOVER either direction). Offered in the `break_up` act when non-empty.
    lovers = []
    if conn and sid:
        try:
            res = conn.execute(
                "MATCH (s:Character {id: $sid})-[:IS_LOVER]-(p:Character) RETURN p.id",
                {"sid": sid})
            _lover_ids = set()
            while res.has_next():
                row = res.get_next()
                if row and row[0]:
                    _lover_ids.add(row[0])
            lovers = [p["id"] for p in people if p["id"] in _lover_ids]
        except Exception as exc:
            print(f"[deeds] lover query skipped: {exc}")
            lovers = []

    # --- members -------------------------------------------------------------
    try:
        mset = set(getattr(sess, "members", None) or ())
    except Exception:
        mset = set()
    # The player is always party to his own parley.
    members = [p["id"] for p in people
               if p["id"] in mset or p["id"] in player_ids]

    # --- stations ------------------------------------------------------------
    stations = []
    doors_raw = []
    if room_id:
        aff = {"assets": [], "doors": []}
        try:
            import act_engine
            aff = act_engine.affordances_for(conn, room_id)
        except Exception as exc:
            print(f"[deeds] affordances skipped: {exc}")
        doors_raw = list(aff.get("doors") or [])
        occ = {}
        try:
            from db import pose_book
            occ = pose_book.occupants(conn, room_id, now_min)
        except Exception:
            occ = {}
        raw_stations = []
        for a in aff.get("assets") or []:
            verbs = _VERBS_BY_KIND.get(a.get("kind") or "")
            if not verbs or not a.get("id"):
                continue
            taken = {s for c, s in occ.get(a["id"], ()) if c != sid}
            taken_any = any(c != sid for c, _s in occ.get(a["id"], ()))
            for slot in posture.slots_for(a.get("name") or ""):
                st_id = f"{a['id']}:{slot}" if slot else a["id"]
                free = (slot not in taken) if slot else not taken_any
                raw_stations.append({"id": st_id, "asset_id": a["id"],
                                     "raw_name": str(a.get("name") or "").lower(),
                                     "label": _station_label(a.get("name")),
                                     "verbs": list(verbs), "free": bool(free),
                                     "x": a.get("x"), "z": a.get("z")})
        stations = _collapse_stations(raw_stations)
    # Byte-stable across turns (the stations line rides the CACHED prefix):
    # a room's assets arrive in no particular order.
    stations.sort(key=lambda s: (s["label"], s["id"]))
    # THE GROUND, always LAST (see GROUND_STATION_ID): outdoors always;
    # indoors only when no seat here is free for this speaker.
    outdoors, noun = ground_of(conn, room_id)
    # The riding column: the road holds every body (main._body_of) — no
    # ground, and no bare kneel either.
    road_held = bool(outdoors and noun is None)
    # Indoors the floor is ALWAYS listed (kneel, lie — user 11-08: kneel works
    # like lying on the floor); `sit` on it only when no seat here is free, so
    # nobody sits on the rushes beside empty benches.
    _verbs = list(GROUND_VERBS)
    if noun == "floor" and any(s["free"] and "sit" in s["verbs"]
                               for s in stations):
        _verbs = [v for v in _verbs if v != "sit"]
    if noun:
        stations.append({"id": GROUND_STATION_ID,
                         "label": GROUND_LABELS[noun],
                         "verbs": _verbs, "free": True,
                         "ground": noun})

    # --- doors ---------------------------------------------------------------
    doors_raw = _outdoor_earshot_doors(conn, room_id, sid, doors_raw, now_min, allow_cold=False)
    doors = []
    for d in doors_raw:
        to = d.get("room_id")
        if not to:
            continue
        key = f"?||{to}"
        state = "shut"
        dos = list(DOOR_BASE_DOS)
        hints = []
        try:
            from db import door_state
            key = door_state.door_key(conn, room_id, to)
        except Exception:
            pass
        try:
            from db import door_locks
            # THE DOOR LAW, per door and per speaker: the bar from its
            # inside only, the key to its holders only — the grammar offers
            # exactly what the act would allow, and the hint says why not.
            facts = door_locks.door_facts(conn, room_id, to, now_min,
                                          locations, sid, room_id)
            status = facts["door"]
            state = _DOOR_WORD.get(status, "shut")
            if facts["can_bar"]:
                hints.append("bar_here")
                mine = None
                try:
                    from db import door_state as _ds_m
                    mine = _ds_m.peek(conn, room_id, to, now_min)
                except Exception:
                    mine = None
                dos.append("unbolt" if (mine and mine.get("state") == "bolted")
                           else "bolt")
            elif facts["bar_side"]:
                hints.append("bar_far")
            if facts["has_lock"]:
                if facts["holds_key"]:
                    hints.append("key")
                    dos.append("unlock" if status == "locked" else "lock")
                else:
                    hints.append("no_key")
        except Exception as exc:
            print(f"[deeds] door law skipped for {to}: {exc}")
        doors.append({"id": key, "label": _door_label(d.get("room_name")),
                      "state": state, "room_id": to, "dos": dos,
                      "hints": hints})
    doors.sort(key=lambda d: (d["label"], d["id"]))

    _in_council = bool(formal_council)
    if not _in_council and isinstance(arm_ctx, dict) and arm_ctx.get("formal"):
        try:
            import parley_session as _ps_dm
            _in_council = bool(_ps_dm.formal_is_council())
        except Exception:
            _in_council = False
    _division_live = False
    if _in_council or (isinstance(arm_ctx, dict) and arm_ctx.get("formal")):
        try:
            import parley_session as _ps_dv
            _division_live = bool(_ps_dv.voting_open())
        except Exception:
            _division_live = False

    # --- places --------------------------------------------------------------
    places = []
    _seen_p = set()
    if not _in_council:
        for d in dests or []:
            if d.get("id") and d["id"] not in _seen_p and d.get("name"):
                _seen_p.add(d["id"])
                places.append({"id": d["id"], "label": d["name"]})
    # bf1107 B-SCENE-2 (user report 20261106-211610: a proposition scene
    # walked to the Great Hall "to find a bed"): a proposition scene, or a
    # soul in an intimate / coupling hold, is offered only PRIVATE places.
    try:
        _tone_pl = getattr(sess, "scene_tone", None)
        _pose_pl = None
        try:
            from db import idle_engine as _ie_pl
            _pose_pl = _ie_pl.pose_of(sid)
        except Exception:
            _pose_pl = None
        if places and (_tone_pl == "proposition"
                       or (_pose_pl and (_pose_pl.get("nature") or "tender")
                           in ("intimate", "coupling"))):
            from db import npc_scene as _ns_pl
            _cids_pl = set(getattr(sess, "members", None) or ()) | {sid}
            places = [p for p in places
                      if _ns_pl.private_place(conn, p["id"], _cids_pl,
                                              locations, now_min)]
    except Exception as exc:
        print(f"[deeds] private-places filter skipped: {exc}")

    # --- the speaker's own bind ---------------------------------------------
    pose = None
    try:
        from db import idle_engine
        pose = idle_engine.pose_of(sid)
    except Exception:
        pose = None
    # THE BIND'S OWN DEEDS (db/bind_gate): the positions valid in the hold's
    # context (the `shift` act's enum), and whether this speaker is the MAN
    # of a coupling — the one whose let_go must choose withdraw | finish.
    shift_dos, finish_choice, shift_ctx = [], False, None
    if pose:
        try:
            from db import bind_gate
            # Every position valid in her hold's context AND allowed by its
            # nature (bind_gate.shift_options): the same list the player's
            # own wheel is drawn from.
            shift_dos = bind_gate.shift_options(conn, sid, now_min)
            shift_ctx = bind_gate.shift_context_now(conn, sid, now_min)
            finish_choice = bind_gate.chooses_finish(conn, sid)
        except Exception as exc:
            print(f"[deeds] bind options skipped: {exc}")

    # THE CHILD DEED'S GATE (handshake.lie_together_open, the one door):
    # the offer enum and the prompt read this one bool.
    lie_open = False
    try:
        from db import handshake
        lie_open = handshake.lie_together_open(pose, intimacy_mode)
        # bf1107c same_sex_intercourse (user 11-07): intercourse is only
        # between a man and a woman - two of one sex in a hold are told
        # nothing of it (be_intimate is their full act).
        if lie_open:
            _lp = [p for p in ((pose or {}).get("partners") or []) if p]
            if _lp and not any(handshake.opposite_sex(conn, sid, p)
                               for p in _lp):
                lie_open = False
    except Exception as exc:
        print(f"[deeds] child-deed gate skipped: {exc}")
        lie_open = bool((pose or {}).get("intimate"))

    # THE FADE'S `finish` IS THE MAN'S OWN CHOICE (marriage-under-strain P2):
    # the top-level `finish` key exists in his grammar only when the setting
    # is fade, he is the man of a man-woman pair with the PLAYER (both adult,
    # the minor fence not barring either), and an intimacy deed (be_intimate /
    # lie_together) is pending from her or a hold is already shared with her.
    fade_finish_open = False
    try:
        if player_ids and not _is_player(speaker):
            from db import handshake as _hs_ff
            _ff_mode = (intimacy_mode if intimacy_mode in ("fade", "play")
                        else _hs_ff.intimacy_mode())
            _ff_pl = player_ids[0]
            if _ff_mode == "fade" and _ff_pl not in romance_barred:
                from db import lifecycle_engine as _le_ff
                if _le_ff.coupling_man(conn, sid, _ff_pl) == sid:
                    _ff_pending = bool(
                        offer and offer.get("from") == _ff_pl
                        and offer.get("what") in INTIMACY_WHATS)
                    _ff_held = _ff_pl in ((pose or {}).get("partners") or [])
                    fade_finish_open = _ff_pending or _ff_held
    except Exception as exc:
        print(f"[deeds] fade finish gate skipped: {exc}")

    # --- garments (clothes-values phase 2): what the speaker can put on now
    garments = []
    try:
        from db import dressing
        garments = dressing.menu_garments(conn, sid, room_id=room_id,
                                          locations=locations)
    except Exception as exc:
        print(f"[deeds] garments skipped: {exc}")
        garments = []
    dress_allowed = _is_dress_allowed(conn, sid, room_id, garments, pose, offer, sess)

    # --- tellable deeds (the word W4a): up to 4 deeds the speaker holds and
    # AT LEAST ONE interlocutor does not, with tell_odds > 0, deduped by deed id
    listener = (player_ids[0] if player_ids
                else (members[0] if members
                      else next((m for m in mset if m and m != sid),
                                people[0]["id"] if people else None)))
    listeners = []
    for _lc in (list(player_ids) + list(members) + ([listener] if listener else [])):
        if _lc and _lc != sid and _lc not in listeners:
            listeners.append(_lc)
    # "What is being said?" (Living Towns WP-P5 T2): the lord asks for the
    # talk of the place, no subject - the tellable list below is built as for
    # no subject, and only the prompt line differs.
    ask_news = bool(ask_news or getattr(sess, "ask_news", False)
                    or getattr(getattr(sess, "_m", None), "parley_ask_news",
                               False))
    # "Ask about a matter" (cases C5b): an open case the lord asked this soul about. Its deed is the
    # one thing he may tell (as ask_about narrows the tellable list to a person), and the prompt
    # names the matter. Fail-soft: an unreadable case is no ask.
    ask_matter_cid = str(ask_matter or getattr(sess, "ask_matter", None)
                         or getattr(getattr(sess, "_m", None), "parley_ask_matter", None)
                         or "").strip()
    ask_matter_deed, ask_matter_words = "", ""
    if ask_matter_cid and conn:
        try:
            import justice_api as _ja_am
            from db import justice_engine as _je_am
            _case_am = _je_am.case_of(conn, ask_matter_cid)
            if _case_am:
                ask_matter_deed = _case_am.get("deed_id") or ""
                ask_matter_words = _ja_am.matter_of(_case_am.get("crime") or "")
        except Exception:
            ask_matter_cid = ""
    try:    # asked of ONE soul at a table of several: only he is asked (a cut-in is not)
        _ow_am = getattr(sess, "owed_addressee", None)
        if (ask_matter_cid and isinstance(_ow_am, dict) and _ow_am.get("cid")
                and _ow_am["cid"] != sid):
            ask_matter_cid = ""
    except Exception:
        pass
    if not ask_matter_words:
        ask_matter_cid = ""
    raw_ask = ask_about
    if not raw_ask:
        raw_ask = getattr(sess, "ask_about", None)
    if not raw_ask:
        raw_ask = getattr(getattr(sess, "_m", None), "parley_ask_about", None)
    ask_about_cid, ask_about_name = None, None
    if isinstance(raw_ask, dict):
        ask_about_cid = (raw_ask.get("cid") or raw_ask.get("id")
                         or raw_ask.get("who"))
        ask_about_name = raw_ask.get("name")
    elif isinstance(raw_ask, str) and raw_ask.strip():
        ask_about_cid = raw_ask.strip()
    if ask_about_cid and not ask_about_name:
        ask_about_name = names.get(ask_about_cid)
        if not ask_about_name and conn:
            try:
                _ra = conn.execute(
                    "MATCH (c:Character {id: $id}) RETURN c.name",
                    {"id": ask_about_cid})
                if _ra.has_next():
                    ask_about_name = _ra.get_next()[0]
            except Exception:
                pass
        ask_about_name = ask_about_name or ask_about_cid

    tellable_deeds = []
    # THE INFO LIFT (cases C6a): what this soul has been won over to tell, per subject, for the talk
    # ({(kind, id): level 'full' | 'half'}); the deeds he holds on it join the tellable list below.
    _info_open = {}
    _info_deeds = {}        # deed id -> level, for the subjects that resolve to a deed
    if conn and sid:
        try:
            from db import testimony as _ty_io
            _info_open = {(k, i): lv for k, i, lv in _ty_io.info_open_for(sess, sid)}
        except Exception as _iox:
            print(f"[info] open reads skipped: {_iox}")
    # HALF IS A HINT, NEVER A NAME: only a "full" lift joins tellable_deeds (the half rides the
    # DYN_INFO_HALF line, and a case's saw -> saw_unknown in testimony). Sorted, full dominating.
    for (_ik, _ii), _il in sorted(_info_open.items()):
        if _il != "full":
            continue
        if _ik == "case" and conn:
            try:
                from db import justice_engine as _je_io
                _ic = _je_io.case_of(conn, _ii)
                if _ic and _ic.get("deed_id"):
                    _info_deeds[_ic["deed_id"]] = _il
            except Exception:
                pass
    _info_people = {i: lv for (k, i), lv in sorted(_info_open.items())
                    if k == "person" and lv == "full"}
    # During a formal council sitting, suppress unrelated household gossip deeds
    # ("WHAT YOU COULD TELL THEM") unless the lord explicitly asked about a soul
    # or asked for news.
    if (conn and sid and listeners
            and (not (_in_council and not ask_about_cid and not ask_news
                      and not ask_matter_cid) or _info_open)):
        try:
            from db import deeds as _deeds_tm
            from db import deed_record as _dr_tm
            from db import word_spread as _ws_tm
            _wc = _deeds_tm.has_word_cols(conn)
            _extra = (", coalesce(r.belief, ''), coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')"
                      if _wc else "")
            _rows = _deeds_tm._rows(
                conn,
                f"MATCH (c:Character {{id: $c}})-[r:KNOWS_DEED]->(d:Deed) "
                f"WHERE coalesce(d.part_of, '') = '' AND d.kind <> 'testified' "
                f"RETURN {_deeds_tm._DEED_COLS}, r.via, r.pressed{_extra} "
                f"ORDER BY d.minute DESC, d.id",
                {"c": sid})
            _ncol = len(_deeds_tm._DEED_KEYS)
            _cands, _seen_cands = [], set()
            _hushed_dids = set()
            for _r in _rows:
                _d = _deeds_tm._as_deed(_r[:_ncol])
                _canon_id = str(_d.get("part_of") or _d["id"])
                if _canon_id in _seen_cands:
                    continue
                _via = _r[_ncol] or ""
                _pressed = bool(_r[_ncol + 1])
                _raw_bel = (_r[_ncol + 2] or "") if _wc else ""
                _hushed = (_r[_ncol + 3] or "") if _wc else ""
                _hush_how = (_r[_ncol + 4] or "") if _wc else ""
                if _via in ("saw_unknown", "told_unknown", "pieced_unknown"):
                    continue
                if _hushed:
                    if _hush_how == "seal":
                        continue
                    # a hush holds, unless the soul was won over FULLY on this deed's subject
                    # (checked against the cast below)
                    if "full" not in _info_open.values() and not _info_deeds:
                        continue
                    _hushed_dids.add(_d["id"])
                if _deeds_tm.belief_of(_via, _raw_bel) == "disbelieved":
                    continue
                _fresh = _ws_tm._fresh_mult(_d, now_min)
                if _fresh <= 0:
                    continue
                _seen_cands.add(_canon_id)
                _cands.append((_d, _via, _pressed, _fresh))
            if _cands:
                _dids = [x[0]["id"] for x in _cands]
                _inv_map = _deeds_tm.cast_bulk(conn, _dids)
                # Multi-party eligibility: fetch what EACH interlocutor knows so
                # a deed unknown to AT LEAST ONE interlocutor stays tellable.
                _held_by = {}
                for _hr in _deeds_tm._rows(
                    conn,
                    "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                    "WHERE c.id IN $ls AND d.id IN $dids RETURN c.id, d.id, r.via",
                    {"ls": listeners, "dids": _dids}):
                    _held_by.setdefault(_hr[0], {})[_hr[1]] = _hr[2] or ""
                _unk = ("saw_unknown", "told_unknown", "pieced_unknown")
                _ranked = []
                for _d, _via, _pressed, _fresh in _cands:
                    _did = _d["id"]
                    _dinv = _inv_map.get(_did, ())
                    _cast = {c for c, _role in _dinv}
                    _doers = {c for c, role in _dinv
                              if role in _deeds_tm.DOER_ROLES}
                    if sid in _doers:
                        continue
                    _lift = _info_deeds.get(_did)
                    for _pc in _cast:
                        _lift = _lift or _info_people.get(_pc)
                    if ask_about_cid and ask_about_cid not in _cast:
                        continue
                    if ask_matter_cid and _did != ask_matter_deed:
                        continue
                    if _did in _hushed_dids and _lift != "full":
                        continue
                    if _in_council and not _lift and not (
                            ask_about_cid or ask_news or ask_matter_cid):
                        continue
                    _open_listeners = []
                    for _l in listeners:
                        _carve = bool(
                            (_lift == "full" or (ask_matter_cid and _did == ask_matter_deed))
                            and _l not in _doers)
                        _lh = _held_by.get(_l) or {}
                        if _did in _lh and not (_carve and _lh[_did] in _unk):
                            continue
                        if _l in _cast and not _carve:
                            continue
                        if not _lift and _ws_tm.tell_odds(
                                conn, sid, _l, _did, now_min) <= 0:
                            continue
                        _open_listeners.append(_l)
                    if not _open_listeners:
                        continue
                    _primary_open = bool(listener and listener in _open_listeners)
                    _sev = int(_d.get("severity") or 1)
                    _ranked.append((
                        (0 if _lift else 1, 0 if _primary_open else 1,
                         -_sev * _fresh, -int(_d.get("minute") or 0), _did),
                        _d, _via, _pressed, _dinv))
                _ranked.sort(key=lambda x: x[0])
                if _ranked:
                    _namer = _deeds_tm.viewer_namer(conn, sid)
                    _ncache, _seen_td = {}, set()
                    for _key, _d, _via, _pressed, _dinv in _ranked:
                        if _d["id"] in _seen_td:
                            continue
                        _line = _deeds_tm.render_known(
                            conn, sid, _d, _via, now_min, names=_ncache,
                            namer=_namer, inv=_dinv, pressed=_pressed)
                        if not _line:
                            _line = _dr_tm.render(
                                _d, _dinv, nm=_namer, viewer=sid,
                                secret_ok=True)
                        if not _line:
                            continue
                        _seen_td.add(_d["id"])
                        tellable_deeds.append({"id": _d["id"], "line": _line})
                        if len(tellable_deeds) >= 4:
                            break
        except Exception as exc:
            print(f"[deeds] tellable deeds skipped: {exc}")
            tellable_deeds = []

    # --- put_to (the word W6b): when the lord puts a deed to THIS speaker
    raw_put = put_to
    if not raw_put:
        raw_put = getattr(sess, "put_to", None)
    if not raw_put:
        raw_put = getattr(getattr(sess, "_m", None), "parley_put_to", None)
    put_to_entry = None
    if isinstance(raw_put, dict):
        _pt_did = str(raw_put.get("deed_id") or raw_put.get("id") or "").strip()
        _pt_tcid = str(raw_put.get("target_cid") or raw_put.get("cid")
                       or raw_put.get("who") or "").strip()
        if _pt_did and _pt_tcid == sid and conn:
            try:
                from db import deeds as _deeds_ptm
                from db import deed_record as _dr_ptm
                import justice_api as _ja_ptm
                _pt_d = _deeds_ptm.get(conn, _pt_did)
                if _pt_d:
                    _pt_inv = _deeds_ptm.involved(conn, _pt_did)
                    _pt_true = (not bool(_pt_d.get("rumour")) and any(
                        c == sid and r in ("actor", "partner", "turner")
                        for c, r in _pt_inv))
                    _pt_viewer = (player_ids[0] if player_ids
                                  else (listener or sid))
                    _pt_line = _ja_ptm.deed_sentence(
                        conn, _pt_d, _pt_viewer, now_min).strip().rstrip(".")
                    if not _pt_line:
                        _pt_line = _dr_ptm.render(
                            _pt_d, _deeds_ptm.cast_of(conn, _pt_d),
                            nm=_deeds_ptm.viewer_namer(conn, sid),
                            viewer=sid, secret_ok=True).strip().rstrip(".")
                    put_to_entry = {
                        "id": _pt_did,
                        "line": _pt_line,
                        "true": bool(_pt_true),
                    }
            except Exception as exc:
                print(f"[deeds] put_to skipped: {exc}")
                put_to_entry = None

    # --- blackmail (Epic C7 part 3): an OPEN in-person demand in this talk.
    # The ledger (blackmail_state) is the truth, so the demand stays on the
    # menu turn after turn until the pressed soul answers with an act; a hint
    # on the session / parley globals (the chip's record) is read the same way.
    # Role "target": the speaker is the one pressed -> `blackmail_put`
    # (comply / refuse acts + the BLACKMAIL_TARGET_NOTE). Role "holder": the
    # speaker holds the secret and has put the demand -> `blackmail_pressing`
    # (prompt-only, BLACKMAIL_HOLDER_NOTE).
    blackmail_put_entry = None
    blackmail_pressing_entry = None
    if conn and sid:
        try:
            from db import blackmail as _bm_dm
            _bm_hint = blackmail_put
            if not _bm_hint:
                _bm_hint = getattr(sess, "blackmail_put", None)
            if not _bm_hint:
                _bm_hint = getattr(getattr(sess, "_m", None),
                                   "parley_blackmail_put", None)
            _bm_rec = _bm_dm.active_in_person_for_speaker(
                conn, sid, set(members) | set(player_ids))
            if (not _bm_rec and isinstance(_bm_hint, dict)
                    and _bm_hint.get("id")):
                _h = _bm_dm.get_demand(conn, str(_bm_hint["id"]))
                if (_h and _h.get("status") == "open"
                        and _h.get("via") == "in_person"
                        and _h.get("to_cid") == sid):
                    _bm_rec = dict(_h, role="target")
            if _bm_rec:
                _bm_dl = _bm_dm.deed_line(conn, sid, _bm_rec["deed_id"])
                _bm_dm_line = _bm_dm.demand_line(conn, _bm_rec, sid)
                _bm_from = (names.get(_bm_rec["from_cid"])
                            or _bm_dm._name(conn, _bm_rec["from_cid"]))
                if _bm_rec.get("role") == "target":
                    _ok, _why = _bm_dm.can_comply(conn, _bm_rec)
                    # HER OWN TRUTH (WP-TRUTH): a tale she knows she never did - the pressed
                    # soul's knowledge, never shown to the lord
                    try:
                        from db import deeds as _dd_bm
                        _bm_d = _dd_bm.get(conn, _bm_rec["deed_id"]) or {}
                        # involved (INVOLVED_IN, the truth), never cast_of: cast_of reads
                        # ALLEGED_IN on a tale, so she would always "be in it"
                        _bm_false = bool(_bm_d) and not any(
                            c == sid and r in ("actor", "partner", "turner")
                            for c, r in _dd_bm.involved(conn, _bm_rec["deed_id"]))
                    except Exception:
                        _bm_false = False
                    blackmail_put_entry = {
                        "id": _bm_rec["id"], "from_cid": _bm_rec["from_cid"],
                        "to_cid": _bm_rec["to_cid"], "from_name": _bm_from,
                        "deed_line": (_bm_dl or "").strip().rstrip("."),
                        "demand_line": _bm_dm_line,
                        "can_comply": bool(_ok), "why_cannot": _why,
                        "extort_n": int(_bm_rec.get("extort_n") or 1),
                        "false_tale": _bm_false}
                else:
                    _bm_to_cid = _bm_rec.get("to_cid") or ""
                    _bm_to = (next((p["label"] for p in people if p["id"] == _bm_to_cid), None)
                              or names.get(_bm_to_cid)
                              or _bm_dm._name(conn, _bm_to_cid)
                              or "them")
                    _bm_gen = ""
                    try:
                        _g_row = conn.execute(
                            "MATCH (c:Character {id: $id}) RETURN coalesce(c.gender, '')",
                            {"id": _bm_to_cid})
                        if _g_row.has_next():
                            _bm_gen = str(_g_row.get_next()[0] or "").strip().lower()
                    except Exception:
                        _bm_gen = ""
                    if not _bm_gen:
                        _to_char = next((c for c in (all_chars or ()) if c.get("id") == _bm_to_cid), None)
                        _bm_gen = str((_to_char or {}).get("gender") or "").strip().lower()
                    _bm_pron = ("She" if _bm_gen.startswith("f")
                                else ("He" if _bm_gen.startswith("m") else "They"))
                    blackmail_pressing_entry = {
                        "id": _bm_rec["id"],
                        "to_cid": _bm_to_cid,
                        "target_name": _bm_to,
                        "pronoun": _bm_pron,
                        "deed_line": (_bm_dl or "").strip().rstrip("."),
                        "demand_line": _bm_dm_line,
                        "extort_n": int(_bm_rec.get("extort_n") or 1)}
        except Exception as exc:
            print(f"[blackmail] menu skipped: {exc}")
            blackmail_put_entry = blackmail_pressing_entry = None

    # --- answer_plot (Epic C2 part 2): the ASKED soul of a live recruitment
    # scene, until an answer is recorded - never the recruiter. The scene
    # hangs its plot_recruit context on the session (npc_scene.open_scene).
    answer_plot_entry = None
    raw_rc = getattr(sess, "recruit_ctx", None)
    if conn and isinstance(raw_rc, dict) and str(raw_rc.get("asked_id") or "") == sid:
        try:
            from db import plots as _plots_ap
            _ap_plot = _plots_ap.get_plot(conn, str(raw_rc.get("plot_id") or ""))
            _ap_pend = ((_ap_plot or {}).get("detail_obj") or {}).get("pending_recruit")
            _ap_asker = str(raw_rc.get("recruiter_id") or (_ap_plot or {}).get("leader_id") or "")
            _ap_label = next((p["label"] for p in people if p["id"] == _ap_asker), "")
            if (_ap_plot and _ap_label and isinstance(_ap_pend, dict)
                    and str(_ap_pend.get("cid") or "") == sid
                    and not _ap_pend.get("answer")):
                answer_plot_entry = {"asker": _ap_label}
        except Exception as exc:
            print(f"[deeds] answer_plot skipped: {exc}")

    # BABES IN THE ROOM (Babies Epic): offered ONLY when an infant is present in
    # room_id and this speaker is an eligible carer/parent (or already carrying).
    infants_menu, carrying_infant, has_cradle = [], None, False
    if conn and room_id and locations and not road_held and across_door != "shut":
        try:
            from db import infant_care as _ic_dm
            from db.ages import is_infant as _is_inf_dm
            _gd_r = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            _gd_d = _gd_r.get_next()[0] if _gd_r.has_next() else None
            _here_ids = sorted(c for c, r in locations.items() if r == room_id and c != sid)
            if _gd_d and _here_ids:
                _ir = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.dob ORDER BY c.id", {"ids": _here_ids})
                _raw_infs = []
                while _ir.has_next():
                    _ic_id, _ic_nm, _ic_dob = _ir.get_next()
                    _ic_age = (_gd_d.year - _ic_dob.year - ((_gd_d.month, _gd_d.day) < (_ic_dob.month, _ic_dob.day))
                               if _ic_dob else None)
                    if _is_inf_dm(_ic_age):
                        _raw_infs.append((_ic_id, _ic_nm or "the babe"))
                if _raw_infs:
                    _cr = conn.execute(
                        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                        "WHERE a.type = 'AssetPoint' AND a.name IS NOT NULL RETURN a.name",
                        {"r": room_id})
                    while _cr.has_next():
                        if "cradle" in str(_cr.get_next()[0] or "").lower():
                            has_cradle = True
                            break
                    carrying_infant = _ic_dm.carried_by(conn, sid)
                    for _iid, _inm in _raw_infs:
                        _car = _ic_dm.carrier_of(conn, _iid)
                        _elig = (_car == sid or any(
                            c.get("id") == sid for c in _ic_dm.eligible_carers_in_room(conn, _iid, room_id, locations=locations)))
                        if _elig:
                            infants_menu.append({
                                "id": _iid, "name": _inm, "carrier_id": _car,
                                "in_cradle": bool(not _car and has_cradle),
                            })
        except Exception:
            infants_menu, carrying_infant, has_cradle = [], None, False

    # Wave 1 faith acts: confession penance, Deceitful seal breach under pressure, vows, amends
    _m_s = getattr(sess, "_m", None)
    _raw_cp = confession_pending or getattr(sess, "confession_pending", None) or getattr(_m_s, "parley_confession_pending", None)
    confession_pending_entry = (dict(_raw_cp) if isinstance(_raw_cp, dict) and (_raw_cp.get("deed_id") or _raw_cp.get("id"))
                                and (_raw_cp.get("priest_id") or _raw_cp.get("target_cid") or sid) == sid else None)
    _raw_vo = (vows_offer or getattr(sess, "vows_offer", None) or getattr(_m_s, "parley_vows_offer", None)
               or (offer if isinstance(offer, dict) and offer.get("what") == "take_vows" else None))
    vows_offer_entry = dict(_raw_vo) if isinstance(_raw_vo, dict) and (_raw_vo.get("target_cid") or sid) == sid else (bool(_raw_vo) or None)
    _raw_ao = (amends_offer or getattr(sess, "amends_offer", None) or getattr(_m_s, "parley_amends_offer", None)
               or (offer if isinstance(offer, dict) and offer.get("what") == "amends" else None))
    amends_offer_entry = dict(_raw_ao) if isinstance(_raw_ao, dict) and (_raw_ao.get("target_cid") or sid) == sid else (bool(_raw_ao) or None)
    amends_targets_list = list(amends_targets or getattr(sess, "amends_targets", None) or getattr(_m_s, "parley_amends_targets", None) or ())
    _rf = lambda v, a: ((dict(r) if (r.get("target_cid") or sid) == sid else None) if isinstance(r, dict) else (True if r else None)) if (r := (v if v is not None else (getattr(sess, a, None) or getattr(_m_s, f"parley_{a}", None)))) else None
    wedding_objection_entry, wedding_vows_entry, homage_oath_entry = _rf(wedding_objection, "wedding_objection"), _rf(wedding_vows, "wedding_vows"), _rf(homage_oath, "homage_oath")
    _ck_raw = case_kind or getattr(sess, "case_kind", None) or getattr(_m_s, "parley_case_kind", None) or ""
    annulment_hearing_entry = bool(annulment_hearing or getattr(sess, "annulment_hearing", None) or getattr(_m_s, "parley_annulment_hearing", None) or str(_ck_raw).lower() == "annulment")
    if not annulment_hearing_entry and conn and sid:
        try:
            import parley_session as _ps_an
            if _ps_an.formal_is_court() and _ps_an.formal_judge() == sid:
                from db import church_session as _cs_an, justice_engine as _je_an
                _cal = (_ps_an.court_state() or {}).get("called") or ""
                if _cs_an.is_church_ev((_ps_an.formal_state() or {}).get("ev_id")) and _cal:
                    annulment_hearing_entry = _cs_an.case_kind_of(_je_an.case_of(conn, _cal)) == "annulment"
        except Exception: pass
    seal_break_deeds = []
    if conn and sid and people and (ask_matter_cid or blackmail_put_entry or getattr(sess, "interrogation", False) or getattr(sess, "seal_pressure", False)):
        try:
            from db import deeds as _deeds_sb
            _sp_tr = set(speaker.get("visible_traits") or ()) | set(speaker.get("hidden_traits") or ()) | set(speaker.get("traits") or ())
            if not _sp_tr:
                _tr_r = _deeds_sb._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])", {"c": sid})
                _sp_tr = (set(_tr_r[0] or ()) | set(_tr_r[1] or ())) if _tr_r else set()
            if "Deceitful" in _sp_tr and _deeds_sb.has_word_cols(conn):
                for _sdid, _spen in _deeds_sb._rows(
                        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                              "WHERE coalesce(r.hush_how, '') = 'seal' AND coalesce(r.hushed_by, '') <> '' "
                              "RETURN d.id, r.hushed_by ORDER BY d.minute DESC, d.id LIMIT 3", {"c": sid}):
                    seal_break_deeds.append({"id": _sdid, "penitent_id": _spen})
        except Exception:
            seal_break_deeds = []

    alias, alias_of = _assign_aliases(stations, doors, places, people,
                                      player_ids, garments, tellable_deeds,
                                      put_to_entry, blackmail_put_entry,
                                      infants_menu, seal_break_deeds)
    for g in garments:
        g["alias"] = alias_of.get(g["id"])

    # THE DOOR BETWEEN THEM (WP5): who stands across it, and what may reach.
    out_of_reach, no_hold = [], []
    if across_door in ("shut", "open"):
        across = [p["id"] for p in people
                  if (locations or {}).get(p["id"]) != room_id]
        if across_door == "shut":
            out_of_reach = across
        else:
            no_hold = across
    if road_held:
        # THE RIDING COLUMN (on-foot G#10): the road holds every body — no
        # approach, no hold offer, no placement beside another rider.
        no_hold = [p["id"] for p in people]

    # VAMPIRES (V6, R6): a vampire speaker may bite anyone a hold could
    # reach, and ask a mortal to let them drink; a mortal may offer their
    # throat only to a vampire they KNOW is one (handshake.feeding_open,
    # the one gate — the settle asks it again).
    speaker_vampire, bite_targets = False, []
    feed_offers = {w: [] for w in FEEDING_WHATS}
    try:
        from db import handshake as _hs_v
        speaker_vampire = _hs_v.is_vampire_soul(conn, speaker)
        # V9: a failed bite bars the next for a day — no throat is offered
        # to a vampire whose cooldown stands (the act's own "cannot feed
        # now"); the willing offers are untouched.
        _can_bite = speaker_vampire
        if speaker_vampire:
            from db import crime_actions as _crime_v
            _can_bite = not _crime_v.bite_barred_hours(
                conn, (speaker or {}).get("id"), now_min)
        _by_id = {c.get("id"): c for c in all_chars or [] if c.get("id")}
        _gone = set(out_of_reach) | set(no_hold)
        for p in people:
            if p["id"] in _gone:
                continue
            rec = _by_id.get(p["id"]) or p["id"]
            if _can_bite:
                bite_targets.append(p["id"])
            if _hs_v.feeding_open(conn, "ask_drink", speaker, rec):
                feed_offers["ask_drink"].append(p["id"])
            if _hs_v.feeding_open(conn, "offer_neck", speaker, rec):
                feed_offers["offer_neck"].append(p["id"])
    except Exception as exc:
        print(f"[deeds] vampire deeds skipped: {exc}")
        speaker_vampire, bite_targets = False, []
        feed_offers = {w: [] for w in FEEDING_WHATS}

    _witch_opts = {"is_witch": False, "craft_offer_targets": [], "initiate_targets": [], "coven_targets": []}
    try: _witch_opts = witch_parley_options(conn, speaker, [m for m in members if m not in set(out_of_reach)])
    except Exception as exc: print(f"[deeds] witch deeds skipped: {exc}")
    _gath_opts = None
    try: _gath_opts = gathering_parley_options(conn, speaker, [m for m in members if m not in set(out_of_reach)], room_id=room_id, gathering=(gathering if gathering is not None else (getattr(sess, "gathering", None) or getattr(_m_s, "parley_gathering", None))))
    except Exception as exc: print(f"[deeds] gathering deeds skipped: {exc}")

    # THE PLACEMENTS: which `do`s the `place` act offers this speaker
    # (place_dos_for) - none held, `beside` alone when lying beside a barred
    # soul. A read that throws offers none.
    place_dos = []
    try:
        from db import bind_gate
        _gone_p = set(out_of_reach) | set(no_hold)
        place_dos = place_dos_for(
            bool(pose) or bool(bind_gate.bound_pose(sid)),
            bind_gate._is_lying(bind_gate._book_rec(conn, sid, now_min)),
            [p["id"] for p in people if p["id"] not in _gone_p],
            romance_barred)
    except Exception as exc:
        print(f"[deeds] place options skipped: {exc}")
        place_dos = []

    # IN A WALKING HOLD (arm-in-arm / hand-in-hand, either side): she walks
    # with her partner already, so `follow` is not offered - a plain follow
    # REPLACED the arm note (chip audit 2026-10-12). `unfollow` stays: in a
    # hold with the lord it now lets go OUT LOUD (parley_turn), and the
    # follower prompt names it.
    walking_hold = False
    try:
        from db import idle_engine as _ie_wh
        walking_hold = bool(_ie_wh.walking_hold_partners(sid))
    except Exception as exc:
        print(f"[deeds] walking-hold read skipped: {exc}")

    # THE ARM-WRESTLE CHALLENGE (2026-11-02): who this soul could fittingly
    # challenge here and now. Natural context only; a read that throws
    # offers no one.
    arm_targets = []
    try:
        arm_targets = arm_wrestle_targets(
            conn, speaker, members, set(out_of_reach) | set(no_hold),
            player_ids, sess, now_min, room_id, offer, put_to_entry,
            blackmail_put_entry, answer_plot_entry, road_held,
            arm_ctx, speaker_minor)
    except Exception as exc:
        print(f"[deeds] arm-wrestle targets skipped: {exc}")
        arm_targets = []

    # bf1107 A-STATE-2 (user: "the NPC keeps offering the bed, or to lie on
    # the bed, even though we already are"): the station the speaker already
    # lies on (the `lie` act is not offered for it) and the people she
    # already shares a bed with, or an intimate / coupling hold with (the
    # `lie_beside` offer is not made at them). Fail-soft: a read that throws
    # offers as before.
    lying_on, bedded = None, []
    try:
        from db import handshake as _hs_ab
        _mine_ab = _hs_ab._lies_on(conn, sid, now_min)
        if _mine_ab:
            _b_ab, _s_ab = _mine_ab[1], _mine_ab[2]
            # bf1107 FX1 (Argon A-STATE-2): the BASE bed id - the menu's
            # `lie` stations are slot-qualified (<bed>:a / <bed>:b), so the
            # filter below drops BOTH places of the bed she lies on.
            lying_on = _b_ab
            try:
                from db import pose_book as _pb_ab
                _on_bed = {c for c, _s in _pb_ab.occupants(
                    conn, room_id, now_min).get(_b_ab, ()) if c != sid}
            except Exception:
                _on_bed = set()
            for p in people:
                if p["id"] in _on_bed:
                    bedded.append(p["id"])
                    continue
                # ...and a partner whose bed comes from body_truth (a
                # schedule rest the book holds nothing for) is abed too.
                try:
                    _pl = _hs_ab._lies_on(conn, p["id"], now_min)
                except Exception:
                    _pl = None
                if _pl and _pl[1] == _b_ab:
                    bedded.append(p["id"])
        # bf1107 lie_beside_floor_reoffered (user 11-07): a speaker lying on
        # the bare floor lies "on the ground" (the lie act is not re-offered
        # for it), and the people lying on the floor of her room with her -
        # or sharing a lie_beside hold - are already beside her.
        if not _mine_ab:
            _fl_ab = _hs_ab._lies_on_floor(conn, sid, now_min)
            if _fl_ab:
                lying_on = GROUND_STATION_ID
                for p in people:
                    _pf = _hs_ab._lies_on_floor(conn, p["id"], now_min)
                    if _pf and _pf[0] == _fl_ab[0] and p["id"] not in bedded:
                        bedded.append(p["id"])
        if pose and (pose.get("verb") == "lie_beside"
                     or (pose.get("nature") or "tender")
                     in ("intimate", "coupling")):
            for _pp in pose.get("partners") or []:
                if _pp not in bedded:
                    bedded.append(_pp)
    except Exception as exc:
        print(f"[deeds] already-abed read skipped: {exc}")
    # bf1107c M1 (user 11-07): (1) people the speaker already shares an
    # intimate / coupling hold with - `be_intimate` is not offered at them
    # again (two men traded it four times on one embrace); (2) people of the
    # speaker's own sex (not a man and a woman) - `intercourse` is not offered
    # at them (be_intimate is their full act). Fail-soft: a throw offers as
    # before, and the settle's backstops still refuse.
    intimate_held, same_sex = [], []
    try:
        if pose and ((pose.get("nature") or "tender") in ("intimate", "coupling")
                     or pose.get("intimate")):
            intimate_held = list(pose.get("partners") or [])
        from db import handshake as _hs_ms
        for p in people:
            if not _hs_ms.opposite_sex(conn, sid, p["id"]):
                same_sex.append(p["id"])
    except Exception as exc:
        print(f"[deeds] intimacy-menu reads skipped: {exc}")
    # C-WHERE-2: a place the speaker is ALREADY leading the lord to is not
    # offered again (it re-rendered the "Go with X to Y" chip mid-walk).
    leading_dest = None
    escort_walk = False
    following = False
    try:
        from db import idle_engine as _ie_ld
        if _ie_ld.leading_target(sid):
            leading_dest = (_ie_ld.lead_info(sid) or {}).get("dest") or None
        # The lord's accepted walk-together is a walk under way too (bug
        # 20261120-223806) - HERS only (R3-P4 3: a bystander, or a background
        # speaker, may go to that room on her own).
        _pw_ld = _ie_ld.player_walk()
        if not leading_dest and _pw_ld and _pw_ld.get("partner") == sid:
            leading_dest = _pw_ld.get("place_id")
        following = bool(_ie_ld.following_target(sid))
        # bugs-1124 R-P4 4 (prompt law 3: a prose ban does not hold while the
        # room list is printed): while an escort walk with the lord has a place
        # (under way, or just arrived) and he asked for no other, 'lead' / 'go'
        # are not OFFERED at all.
        escort_walk = _ie_ld.escort_walk_holds(sid, conn)
    except Exception as exc:
        print(f"[deeds] lead read skipped: {exc}")
    # GROUNDING (2026-11-10): the people the speaker already stands close to -
    # placed before / behind / beside them, or they placed so toward her
    # (pose_book.close_to, both ways). `approach` is not offered at them: a
    # small model stepped up to a lord twice in two minutes though already
    # before him. Fail-soft: a read that throws offers as before.
    near = []
    try:
        from db import pose_book as _pb_nr
        _close = set(_pb_nr.close_to(conn, sid, room_id, now_min,
                                     locations=locations))
        # ...and anyone she HOLDS or is held by (an embrace, lying beside,
        # arm in arm): a hold clears placements (handshake), so close_to
        # alone re-offered `approach` at the very soul in her arms.
        try:
            from db import idle_engine as _ie_nr
            _hp = _ie_nr.pose_of(sid) or {}
            _close.update(c for c in (_hp.get("partners") or ()) if c != sid)
            _close.update(_ie_nr.walking_holds_of(sid) or {})
        except Exception as _hx:
            print(f"[deeds] hold closeness skipped: {_hx}")
        near = [p["id"] for p in people if p["id"] in _close]
    except Exception as exc:
        print(f"[deeds] closeness read skipped: {exc}")
        near = []

    # TESTIMONY (cases C5c): a topic question about the matter just asked - the answers open to
    # this soul (db/testimony.py), None for a plain ask ("general") or an unreadable case.
    testimony = None
    _eff_info = ""
    _ask_topic = str(ask_topic or getattr(sess, "ask_topic", None)
                     or getattr(getattr(sess, "_m", None), "parley_ask_topic", None)
                     or "general")
    if ask_matter_cid and _ask_topic != "general" and not ask_about_cid and conn:
        try:
            from db import testimony as _ty
            # ONE LIFT FOR A CASE AND ITS PEOPLE: the effective info is the max (full > half) of the
            # case's lift and any person lift on the case deed's cast.
            _eff_info = _info_open.get(("case", ask_matter_cid), "")
            _pl = {lv for (k, i), lv in _info_open.items() if k == "person"}
            if _pl:
                from db import justice_engine as _je_ei
                from db import deeds as _deeds_tm_ei
                _ec = _je_ei.case_of(conn, ask_matter_cid)
                _cast = ({c for c, _r in _deeds_tm_ei.involved(conn, _ec["deed_id"])}
                         if _ec and _ec.get("deed_id") else set())
                for (k, i), lv in _info_open.items():
                    if k == "person" and i in _cast and (
                            lv == "full" or not _eff_info):
                        _eff_info = lv
            # in an officer's questioning scene there is no player: the one questioning is the officer
            # (so tell_well weighs the witness against HIS intrigue, not 0)
            _interr = (player_ids[0] if player_ids
                       else str((getattr(sess, "question_ctx", None) or {}).get("officer") or ""))
            testimony = _ty.for_menu(conn, sid, ask_matter_cid, _ask_topic, _interr,
                                     info=_eff_info)
        except Exception as _tyx:
            print(f"[testimony] menu skipped: {_tyx}")
    if testimony:       # the soul answers the question asked: the general tell is not unlocked
        tellable_deeds = []
    # PRESSED / CONFRONTED (cases C5d): the outcome line the server already rolled, for the soul it
    # was put to only (db/case_board.py); the line is the DYN_PRESS_* / DYN_CONFRONT_* constant.
    press_line = ""
    _cp = (getattr(sess, "case_press", None)
           or getattr(getattr(sess, "_m", None), "parley_case_press", None))
    if isinstance(_cp, dict) and _cp.get("soul") == sid and ask_matter_cid:
        press_line = str(_cp.get("line") or "")

    drink_source = None
    try:
        from db import keep_table as _kt_dm
        drink_source = _kt_dm.drink_source_in_room(conn, sid, room_id, locations=locations)
    except Exception as exc:
        print(f"[deeds] drink source read skipped: {exc}")

    can_eat = False
    try:
        from db import keep_table as _kt_em, venue_menu as _vm_em
        if conn and room_id:
            can_eat = bool(
                _vm_em.venue_here(conn, room_id)[0]
                or (_kt_em.is_dining_room(conn, room_id)
                    and _kt_em.table_state_of(conn, None, room_id=room_id, now_min=now_min).get("state") != "empty"))
    except Exception as exc:
        print(f"[deeds] eat source read skipped: {exc}")

    command_targets = []
    if conn and sid and people:
        try:
            from db import eyeshot as _eye_cmd
            import parley_turn as _pt_cmd
            _pl_set = set(player_ids)
            _cand_cmd = [p["id"] for p in people if p["id"] not in _pl_set]
            if _cand_cmd:
                _cmd_ranks = _eye_cmd._station_ranks(conn, [sid] + _cand_cmd)
                command_targets = [
                    cid for cid in _cand_cmd
                    if _pt_cmd._commander_outranks(conn, sid, cid, ranks=_cmd_ranks)]
        except Exception as exc:
            print(f"[deeds] command rank read skipped: {exc}")

    return {"people": people, "members": members, "stations": stations,
            "testimony": testimony, "press_line": press_line,
            # the right line for the right question: a case's testimony turn carries only that case's
            "info_open": _info_lines(conn, sid, (
                ({("case", ask_matter_cid): _eff_info}
                 if (_eff_info and not any(      # a doer (he may confess) is given no info line
                         o.get("kind") == "confess" for o in testimony.get("options") or ())
                     and any(o.get("kind") not in ("cover", "deny", "refuse", "dont_know")
                             for o in testimony.get("options") or ()))
                 else {})
                if testimony else _info_open)),
            "doors": doors, "places": places,
            "lying_on": lying_on, "bedded": bedded,
            # GROUNDING: who she already stands close to (no `approach`).
            "near": near,
            "intimate_held": intimate_held, "same_sex": same_sex,
            "leading_dest": leading_dest,
            "escort_walk": escort_walk,
            "following": following,
            "walking_hold": walking_hold,
            "arm_wrestle_targets": arm_targets,
            "offer_to_me": (dict(offer) if offer and offer.get("from")
                            else None),
            "pose": pose,
            "place_dos": place_dos,
            "shift_dos": shift_dos,
            "shift_ctx": shift_ctx,
            "finish_choice": finish_choice,
            "lie_together_open": bool(lie_open),
            "fade_finish_open": bool(fade_finish_open),
            "garments": garments,
            "dress_allowed": bool(dress_allowed),
            # TRY SOMEONE: {person id: [ctypes]} — the grammar's enums and
            # the executor's check; `purse` bounds a bribe's amount (None =
            # coin not known for this speaker).
            "attempt_ctypes": attempt_ctypes,
            # THE MINOR FENCE: people a romantic `offer` is struck for (the
            # grammar's second `offer` variant keeps the friendly verbs only).
            "romance_barred": romance_barred,
            "purse": (int(speaker["gold"])
                      if isinstance(speaker.get("gold"), (int, float))
                      else None),
            # Under the open sky (ground_of) — the body block's wording.
            "outdoors": bool(outdoors),
            # "ground" | "floor" while the ground station is offered, else
            # None.
            "ground": noun,
            "road_held": road_held,
            # THE DOOR (WP5): people no body reaches through a shut door;
            # people met across an open threshold (no hold, no approach).
            "out_of_reach": out_of_reach,
            "no_hold": no_hold,
            # VAMPIRES: the `bite` act's targets (a vampire speaker only)
            # and each feeding offer's (R6) — the grammar and the executor.
            "speaker_vampire": bool(speaker_vampire),
            "speaker_minor": bool(speaker_minor),
            "bite_targets": bite_targets,
            "feed_offers": feed_offers,
            "speaker_witch": bool(_witch_opts["is_witch"]),
            "witch_craft_targets": list(_witch_opts["craft_offer_targets"]),
            "witch_initiate_targets": list(_witch_opts["initiate_targets"]),
            "witch_coven_targets": list(_witch_opts["coven_targets"]),
            "lovers": lovers,
            "tellable_deeds": tellable_deeds,
            "ask_about": ask_about_cid,
            "ask_about_name": ask_about_name,
            "ask_news": ask_news and not ask_about_cid and not ask_matter_cid,
            "ask_matter": ask_matter_words if ask_matter_cid and not ask_about_cid else "",
            "lead_choice_ids": [str(i) for i in (lead_choice_ids or ())],
            "put_to": put_to_entry,
            "blackmail_put": blackmail_put_entry,
            "blackmail_pressing": blackmail_pressing_entry,
            "answer_plot": answer_plot_entry,
            "infants": infants_menu,
            "carrying_infant": carrying_infant,
            "has_cradle": has_cradle,
            "confession_pending": confession_pending_entry,
            "seal_break_deeds": seal_break_deeds,
            "vows_offer": vows_offer_entry,
            "amends_offer": amends_offer_entry,
            "amends_targets": amends_targets_list,
            "wedding_objection": wedding_objection_entry,
            "wedding_vows": wedding_vows_entry,
            "homage_oath": homage_oath_entry,
            "annulment_hearing": annulment_hearing_entry,
            "gathering": _gath_opts,
            "formal_council": bool(_in_council),
            "division_live": bool(_division_live),
            "council_lean_matter": council_lean_matter(sid),
            "drink_source": drink_source, "can_drink": bool(drink_source),
            "can_eat": bool(can_eat),
            "command_targets": command_targets,
            # internal
            "names": names, "player_ids": player_ids, "room_id": room_id,
            "speaker_id": sid, "alias": alias, "alias_of": alias_of}


# The moods in which nobody squares up for a bout (dialogue_actions.CANONICAL_MOODS).
ARM_WRESTLE_BAD_MOODS = frozenset({"afraid", "sad", "uneasy", "disgust", "ashamed"})
_EXTRA_SERVANT_WORDS = ("valet", "chambermaid", "handmaid", "butler",
                        "footman", "laundress", "washerwoman", "stableboy")
_SACRED_ROOM_RE = re.compile(
    r"chapel|church|crypt|sanctuary|cathedral|shrine|oratory|bedchamber|solar",
    re.IGNORECASE)


def _arm_room_barred(conn, room_id):
    """Is this room one nobody challenges a soul to a bout in: a chapel,
    church, crypt or sanctuary, a bedchamber or the solar? Read from the same
    room facts scene_context uses (room_role, and PRIVATE_ROOM_RE on the
    name - a hall is never private). A read that throws bars it (fail
    closed)."""
    if not room_id:
        return False
    try:
        import json as _json
        import scene_context as _sc
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.blob",
            {"id": room_id})
        if not res.has_next():
            return False
        name, blob = res.get_next()
        b = _json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
        if not isinstance(b, dict):
            b = {}
        role = str(b.get("room_role") or "")
        plan = str(b.get("plan_key") or "")
        if role in ("chapel", "solar", "crypt") or plan in ("chapel", "solar"):
            return True
        if _SACRED_ROOM_RE.search(str(name or "")):
            return True
        if role == "hall":
            return False
        return bool(_sc.PRIVATE_ROOM_RE.search(str(name or "")))
    except Exception as exc:
        print(f"[deeds] arm-wrestle room read failed closed: {exc}")
        return True


def arm_wrestle_targets(conn, speaker, members, across, player_ids, sess,
                        now_min, room_id, offer, put_to_entry,
                        blackmail_put_entry, answer_plot_entry, road_held,
                        arm_ctx, speaker_minor):
    """-> [cid]: the player or members of the talk this soul could challenge
    to an arm-wrestle now. Natural context, no trait or role whitelist: none
    at all in a formal sitting, on the road, in a chapel / crypt /
    bedchamber / solar, on an intrusion turn, with anything already pending
    to or from her, an order put to her, or a mood of fear or grief; and per
    target: met, no minor either side (an unknown age fails closed), nothing
    pending at them, across no door, and not barred by
    fight_law.arm_wrestle_barred (asleep, lying, held, seated apart, the
    pair's 60-minute memory)."""
    ctx = arm_ctx
    if not isinstance(ctx, dict) or not ctx or not members:
        return []
    sid = speaker["id"]
    if (ctx.get("formal") or ctx.get("intrusion") or ctx.get("busy")
            or road_held or speaker_minor or offer or put_to_entry
            or blackmail_put_entry or answer_plot_entry):
        return []
    if str(ctx.get("mood") or "").lower() in ARM_WRESTLE_BAD_MOODS:
        return []
    po = ctx.get("player_offer")
    if isinstance(po, dict) and po.get("from_cid") == sid:
        return []
    if _arm_room_barred(conn, room_id):
        return []
    pend = getattr(sess, "pending_offers", None)
    pend = pend if isinstance(pend, dict) else {}
    for tgt, rec in pend.items():
        if tgt == sid or (isinstance(rec, dict) and rec.get("actor_cid") == sid):
            return []
    from db import ages as _ages
    from db import contact_engine as _ce
    from db import familiarity as _fam
    from db import fight_law as _fl
    from db import outfit_store as _os_aw
    cands = [m for m in members if m not in across]
    # Suppress arm_wrestle for clergy and for low-station servants vs liege.
    _rank_info = {}
    if conn:
        try:
            _rr = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, coalesce(c.is_noble, false), c.roles, coalesce(c.serves_cid, '')",
                {"ids": [sid] + cands})
            while _rr.has_next():
                _row = _rr.get_next()
                _rank_info[_row[0]] = (bool(_row[1]), list(_row[2] or ()), str(_row[3] or ""))
        except Exception:
            pass
    _sp_noble, _sp_roles, _sp_serves = _rank_info.get(
        sid, (bool(speaker.get("is_noble")), list(speaker.get("roles") or ()), str(speaker.get("serves_cid") or "")))
    if speaker.get("roles"):
        _sp_roles = list(speaker.get("roles") or ())
    if speaker.get("is_noble") is not None:
        _sp_noble = bool(speaker.get("is_noble"))
    _sp_station = _os_aw.station_of(_sp_noble, _sp_roles,
                                    faith=speaker.get("public_faith") or speaker.get("religion"))
    if _sp_station == "clergy":
        return []
    _sp_servant = _sp_station == "servant" or (
        not _sp_noble and any(w in " ".join(str(r).lower() for r in _sp_roles) for w in _EXTRA_SERVANT_WORDS))
    got = _ce.ages_of(conn, [sid] + cands)
    me = got.get(sid)
    if me is None or _ages.is_minor(me):
        return []
    out = []
    for m in cands:
        age = got.get(m)
        if age is None or _ages.is_minor(age):
            continue
        _m_noble, _m_roles, _ = _rank_info.get(m, (False, [], ""))
        _m_ruler = any(any(rw in str(r).lower() for rw in _os_aw._RULER_ROLES)
                       for r in _m_roles)
        _m_liege = (bool(_sp_serves) and _sp_serves == m) or (m in player_ids) or _m_noble or _m_ruler
        if (_sp_servant or (not _sp_noble and _sp_serves == m)) and _m_liege:
            continue
        if m in player_ids and isinstance(po, dict) and po:
            continue
        if m in pend or any(isinstance(r, dict) and r.get("actor_cid") == m
                            for r in pend.values()):
            continue
        if not _fam.has_met(conn, sid, m):
            continue
        if _fl.arm_wrestle_barred(conn, sid, m, now_min,
                                  check_cooldown=True):
            continue
        out.append(m)
    return out


# ---------------------------------------------------------------------------
# The grammar
# ---------------------------------------------------------------------------

def _obj(props):
    """An object whose keys are ALL required, in declared order — llama.cpp's
    converter emits required properties in `properties` order, so requiring
    every key is what makes the order part of the fence."""
    return {"type": "object", "properties": props,
            "required": list(props), "additionalProperties": False}


def _enum(values):
    return {"type": "string", "enum": list(values)}


def _nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def _act(verb, **fields):
    return _obj({"verb": {"const": verb}, **fields})


def offer_whats(menu, barred=False, bedded=False, intimate=False,
                same_sex=False):
    """The `offer` enum for this speaker: the child deed (`lie_together`)
    only while the builder's gate is open (`lie_together_open`: her bind is
    intimate; under fade, any bind). A menu without the key falls back to
    the intimate test.

    `barred` (THE MINOR FENCE, 2026-10-04): the target is one romance is
    barred for (menu["romance_barred"]: a minor or an unknown age on either
    side). Every romantic verb is struck from the enum; hold_hands STAYS —
    with a minor party it is the friendly hand of a parent
    (contact_engine.is_romantic).

    `bedded` (bf1107 A-STATE-2): the target already shares the speaker's bed
    or an intimate / coupling hold - `lie_beside` is struck (the user: "the
    NPC keeps offering the bed ... even though we already are").

    `intimate` (bf1107c M1): the target already shares an intimate / coupling
    hold with the speaker - `be_intimate` is struck. `same_sex`: not a man and
    a woman - `lie_together` (intercourse) is struck."""
    if "lie_together_open" in menu:
        open_ = bool(menu.get("lie_together_open"))
    else:
        open_ = bool((menu.get("pose") or {}).get("intimate"))
    from db import contact_engine as _ce_ow
    # bf1107b P2 (user 11-07: "rename to intercourse"): the child deed goes
    # to the model as `intercourse`; dialogue_actions._OFFER_LEGACY and
    # contact_engine.LEGACY_WHATS map it back to lie_together on the way in.
    _names = _ce_ow.MODEL_WHAT_NAMES
    return [_names.get(w, w) for w in OFFER_WHATS
            if (w != "lie_together" or (open_ and not same_sex))
            and w not in FEEDING_WHATS
            and not (bedded and w == "lie_beside")
            and not (intimate and w == "be_intimate")
            and not (barred and _ce_ow.is_romantic(w, True))]


def touch_dos(barred=False):
    """The `touch` act's `do` enum: the three tender hands, less the romantic
    one (caress) for a target romance is barred for (THE MINOR FENCE; the
    same `romance_barred` set the `offer` variants split over)."""
    from db import contact_engine as _ce_td
    return [d for d in TOUCH_DOS
            if not (barred and _ce_td.is_romantic(d, True))]


FACE_DOS = ("away", "toward")
FINISHES = ("withdraw", "finish")


def place_dos_for(held, lying, reach_ids, barred_ids):
    """The `place` act's `do` values this speaker may use (db/bind_gate.place;
    db/bind_rules.PLACE_DOS): none while HELD (the held speaker moves within
    the hold by `shift`, whose dos are the hold's own positions — the server
    also routes a held `place` to the same-named shift); only `beside`
    while the speaker LIES and romance is barred between them and ANY soul in
    reach (lying in front of or behind someone is a romantic closeness, and
    the grammar cannot know which soul the target will be); else all three."""
    from db import bind_rules
    if held:
        return []
    if lying and set(reach_ids or ()) & set(barred_ids or ()):
        return ["beside"]
    return list(bind_rules.PLACE_DOS)


def face_dos(menu):
    """The `face` act's `do` values this speaker may use: both, less any the
    bind table blocks while she is held (db/bind_rules)."""
    pose = menu.get("pose") or None
    if not pose:
        return list(FACE_DOS)
    from db import bind_rules
    out = []
    for do in FACE_DOS:
        r = bind_rules.rule(pose.get("verb"),
                            "face_away" if do == "away" else "face_toward",
                            intimate=bool(pose.get("intimate")),
                            variant=pose.get("variant"))
        if r["effect"] != "blocked":
            out.append(do)
    return out


def act_variants(menu):
    """The Act oneOf, one variant per verb family, each target an enum of
    the menu's ids, spoken as their ALIASES. A family whose enum would be
    empty is left out."""
    def _ids(ids):
        return _enum([alias_for(menu, i) for i in ids])
    people = [p["id"] for p in menu.get("people") or []]
    members = set(menu.get("members") or ())
    stations = menu.get("stations") or []
    doors = [d["id"] for d in menu.get("doors") or []]
    places = [p["id"] for p in menu.get("places") or []]
    player_ids = set(menu.get("player_ids") or ())
    # THE DOOR (WP5): contact stops at the wood. `reach` may be touched,
    # struck or handed coin; `holdable` may also be walked up to or offered
    # a hold.
    _far = set(menu.get("out_of_reach") or ())
    _sill = set(menu.get("no_hold") or ())
    reach = [p for p in people if p not in _far]
    holdable = ([] if menu.get("road_held")
                else [p for p in reach if p not in _sill])
    out = []
    for verb in POSE_VERBS:
        if verb == "gaze":
            # Its own always-offered act below (a window station is one of
            # the targets it may name), never a station-gated variant here.
            continue
        ids = [s["id"] for s in stations if verb in (s.get("verbs") or ())]
        if verb == "lie" and menu.get("lying_on"):
            # bf1107 A-STATE-2: not the station she already lies on (the
            # 2026-09-27 "re-lies every turn" bug, in the grammar this time).
            from db import pose_book as _pb_ly
            ids = [i for i in ids
                   if _pb_ly.split_slot(i)[0] != menu.get("lying_on")]
        if ids:
            out.append(_act(verb, target=_ids(ids)))
        if ids and verb == "kneel":
            # THE MANNER OF A KNEEL (pose_book.KNEEL_MANNERS): the same
            # places, in prayer or in homage. The plain variant above stays
            # as it was, so a kneel written without `do` still fits. The
            # deeds list tells it (dialogue_prompts <deeds>, the 'kneel' line).
            out.append(_act("kneel", target=_ids(ids),
                            do=_enum(KNEEL_DOS)))
    if not menu.get("road_held"):
        out.append(_act("stand"))
    # GROUNDING (2026-11-10): never at someone she already stands close to
    # (menu["near"], both ways - bf1107's `lying_on` precedent); with nobody
    # left to step up to, no `approach` at all.
    _near = set(menu.get("near") or ())
    _approachable = [p for p in holdable if p not in _near]
    if _approachable:
        out.append(_act("approach", target=_ids(_approachable)))
    # No `withdraw` on offer (the user, 2026-10-07): it stood a soul in the
    # doorway, still in the talk. Leaving is `go` to a place (rule 7). The
    # parser still reads a stray `withdraw` (dialogue_actions) as before.
    if doors:
        # Open and close on every door; then one variant per distinct set of
        # the door law's extra verbs (bar/unbar from its inside, lock/unlock
        # for its key-holders), over exactly the doors that allow them. The
        # first variant keeps every door, so the door enum is still the menu.
        out.append(_act("door", target=_ids(doors),
                        do=_enum(DOOR_BASE_DOS)))
        extra = {}
        for d in menu.get("doors") or []:
            more = tuple(x for x in (d.get("dos") or ())
                         if x not in DOOR_BASE_DOS and x in DOOR_DOS)
            if more:
                extra.setdefault(more, []).append(d["id"])
        for more, ids in sorted(extra.items()):
            out.append(_act("door", target=_ids(ids), do=_enum(more)))
    import dialogue_actions
    # THE HELD LOOK (the verb fence, 2026-11-10): `gaze` is ALWAYS offered,
    # its target free words - a person or furnishing id, or a few plain words
    # ("the treeline"). The server resolves it (dialogue_actions
    # execute_structured): a window-kind station steps her to it (the pose
    # path); anything else is a look held for the talk. Measured: with `gaze`
    # offered only beside a window, the model's "g"+"aze" was refused at the
    # second letter and the turn became `go` or `give` with an invented sum
    # (10 of 60 replays; 0 of 60 with gaze legal).
    out.append(_act("gaze", target={"type": "string", "maxLength": 60}))
    out.append(_act("emote", do=_enum(dialogue_actions.EXPRESSIONS),
                    target=(_nullable(_ids(people)) if people
                            else {"type": "null"})))
    if reach:
        # THE MINOR FENCE, as the `offer` act below splits it: one `touch`
        # variant over the people romance is open to (all four hands), one
        # over those it is barred for (touch and peck). `do` is required, like
        # strike's - every object here is.
        _barred_t = set(menu.get("romance_barred") or ())
        _open_t = [p for p in reach if p not in _barred_t]
        _shut_t = [p for p in reach if p in _barred_t]
        if _open_t:
            out.append(_act("touch", target=_ids(_open_t),
                            do=_enum(touch_dos())))
        if _shut_t:
            out.append(_act("touch", target=_ids(_shut_t),
                            do=_enum(touch_dos(barred=True))))
        out.append(_act("strike", target=_ids(reach),
                        do=_enum(STRIKE_DOS)))
        if any("kneel" in (s.get("verbs") or ()) for s in stations):
            # HOMAGE BEFORE SOMEONE: kneel where she stands, turned to them.
            out.append(_act("kneel", target=_ids(reach),
                            do=_enum(("homage",))))
    if holdable:
        # THE MINOR FENCE: one `offer` variant over the people romance is
        # open to (the full set), one over those it is barred for (friendly
        # verbs only). With nobody barred it is the one variant it ever was.
        _barred = set(menu.get("romance_barred") or ())
        _open = [p for p in holdable if p not in _barred]
        _shut = [p for p in holdable if p in _barred]
        # A-STATE-2: a target already abed with (or intimately held by) the
        # speaker gets the same enum less `lie_beside`.
        _bedded = set(menu.get("bedded") or ())
        # bf1107c M1: targets also split by an already-intimate hold and by
        # same-sex, each its own enum (be_intimate / intercourse struck).
        _intim = set(menu.get("intimate_held") or ())
        _same = set(menu.get("same_sex") or ())
        # Deduplicate `offer` anyOf branches by identical `what` enums.
        _offer_buckets = {}
        for p in holdable:
            _ws = tuple(offer_whats(
                menu, barred=p in _barred, bedded=p in _bedded,
                intimate=p in _intim, same_sex=p in _same))
            if _ws:
                _offer_buckets.setdefault(_ws, []).append(p)
        for _ws, _tg in _offer_buckets.items():
            out.append(_act("offer", target=_ids(_tg), what=_enum(_ws)))
    # CONSENSUAL FEEDING (R6): one variant per feeding verb, over exactly
    # the people the gate opened it to (build_deed_menu's feed_offers).
    _feed = menu.get("feed_offers") or {}
    for w in FEEDING_WHATS:
        ids = [p for p in (_feed.get(w) or ()) if p in holdable]
        if ids:
            out.append(_act("offer", target=_ids(ids), what=_enum([w])))
    # THE BITE (V6): a vampire speaker only, anyone a hold could reach.
    _bite = [p for p in (menu.get("bite_targets") or ()) if p in holdable]
    if menu.get("speaker_vampire") and _bite:
        out.append(_act("bite", target=_ids(_bite), do=_enum(BITE_DOS)))
    for _wv, _wk, _wx in (("witch_craft_offer", "witch_craft_targets", {"craft": _enum(WITCH_CRAFT_OFFERS)}),
                          ("witch_initiate", "witch_initiate_targets", {}),
                          ("witch_coven_invite", "witch_coven_targets", {})):
        _wt = [p for p in (menu.get(_wk) or ()) if p in reach]
        if _wt: out.append(_act(_wv, target=_ids(_wt), **_wx))
    # TURN AWAY / FACE THEM (db/bind_gate.face): a soul or the air. While
    # held, a turn the bind table blocks is not offered.
    faces = face_dos(menu)
    if faces:
        out.append(_act("face", do=_enum(faces),
                        target=(_nullable(_ids(people)) if people
                                else {"type": "null"})))
    # THE PLACEMENTS (db/bind_gate.place): stand in front of / behind /
    # beside a soul within reach, or lie so beside them. Not offered while
    # held (menu["place_dos"] is empty then).
    placing = list(menu.get("place_dos") or [])
    if placing and holdable:
        out.append(_act("place", do=_enum(placing), target=_ids(holdable)))
    shifts = list(menu.get("shift_dos") or [])
    if shifts:
        out.append(_act("shift", do=_enum(shifts)))
    # A coupling's MAN must choose how it ends (like reply_to_offer: the key
    # exists, and is required, only then).
    if menu.get("finish_choice"):
        out.append(_act("let_go", finish=_enum(FINISHES)))
    else:
        out.append(_act("let_go"))
    lovers = [p for p in (menu.get("lovers") or ()) if p in people]
    if lovers:
        out.append(_act("break_up", target=_ids(lovers)))
    if not menu.get("walking_hold"):
        out.append(_act("follow"))
    if menu.get("following"):       # R3-P4 3: nothing to unfollow without a tail
        out.append(_act("unfollow"))
    # bf1107 C-WHERE-2 (user report 20261106-191257: mid-walk the NPC offered
    # "Go with X to the hall" again): a place she is ALREADY leading the lord
    # to is not offered for lead or go.
    # R3-P4 2: an escort walk (under way, or just arrived) refuses only the
    # unprompted LEAD / walk-together proposal. In a walking hold her `go` IS
    # that proposal, so it goes too; otherwise her solo `go` (and `command`'s
    # places, below) stay - it is her own feet, and ends her escort.
    lead_places = ([] if menu.get("escort_walk") else
                   [p for p in places if p != menu.get("leading_dest")])
    if lead_places:
        out.append(_act("lead", target=_ids(lead_places)))
    go_places = ([] if (menu.get("escort_walk") and menu.get("walking_hold"))
                 else [p for p in places if p != menu.get("leading_dest")])
    if go_places:
        out.append(_act("go", target=_ids(go_places)))
    # bf1107d (user 11-07: NPCs asked £40 with £3 in their purse): a gift is
    # capped at what the giver carries; an empty purse offers no 'give'.
    _give_cap = menu.get("purse")
    _give_cap = 9999 if _give_cap is None else int(_give_cap)
    if reach and _give_cap >= 1:
        out.append(_act("give", target=_ids(reach),
                        amount={"type": "integer", "minimum": 1,
                                "maximum": min(9999, _give_cap)}))
    outsiders = [p for p in people if p not in members]
    if outsiders:
        out.append(_act("invite", target=_ids(outsiders)))
    # A command the world cannot enforce is not offered: nobody commands the
    # player's feet (he is not an idle soul with a rota), and only a noble who
    # outranks the target (parley_turn._commander_outranks) sees `command`.
    if "command_targets" in menu:
        cmd_targets = [p for p in (menu.get("command_targets") or ())
                       if p in people and p not in player_ids]
    else:
        cmd_targets = [p for p in people if p not in player_ids]
    if cmd_targets:
        out.append(_act(
            "command", target=_ids(cmd_targets), do=_enum(COMMAND_DOS),
            place=(_nullable(_ids(places)) if places else {"type": "null"}),
            who={"type": ["string", "null"]},
            minutes={"type": ["integer", "null"]}))
    # TRY SOMEONE is no longer the model's act (the verb fence, 2026-11-10:
    # used 2 times in 2326 real replies). attempt_variants stays for its other
    # readers; a stray `attempt` is dropped by the catch-all's server fence
    # (act_allowed). The player's attempt chips and the dice are untouched.
    # THE ARM-WRESTLE CHALLENGE: a dedicated act, NOT an `offer` what (those
    # are pinned equal to the pose verbs). The stake is bounded by HER OWN
    # purse in the grammar; an unknown purse stakes nothing (pride alone).
    _arm = [p for p in menu.get("arm_wrestle_targets") or () if p in reach]
    if _arm:
        _pu = menu.get("purse")
        out.append(_act("arm_wrestle", target=_ids(_arm),
                        stake={"type": "integer", "minimum": 0,
                               "maximum": (max(0, int(min(_pu, 9999)))
                                           if _pu is not None else 0)}))
    if menu.get("can_drink"):
        out.append(_act("drink"))
        if reach:
            out.append(_act("offer_drink", target=_ids(reach)))
    if menu.get("can_eat"):
        out.append(_act("eat"))
    # THE CHILD CALLS FOR HELP: a minor speaker's alone, never a grown one's.
    if menu.get("speaker_minor"):
        out.append(_act("chaperone", target={"type": "null"}))
    # DRESS / UNDRESS (clothes-values phase 2), replacing the free-text
    # change_clothing key. `wear` names, per place (slot), one of the
    # speaker's REACHABLE garments or null (that place left as it is); a
    # place with nothing reachable is not a key. Offered only when there is
    # something reachable that is not already worn.
    wear = dress_wear(menu)
    if wear:
        out.append(_act("dress", wear=_obj(wear)))
    if any(g.get("worn") for g in menu.get("garments") or ()):
        out.append(_act("undress"))
    tells = [d["id"] for d in menu.get("tellable_deeds") or ()
             if isinstance(d, dict) and d.get("id")]
    if tells:
        out.append(_act("tell", deed=_ids(tells)))
    put_to = menu.get("put_to")
    if isinstance(put_to, dict) and put_to.get("id"):
        out.append(_act("admit", deed=_ids([put_to["id"]])))
        out.append(_act("deny", deed=_ids([put_to["id"]])))
    bm_put = menu.get("blackmail_put")
    if isinstance(bm_put, dict) and bm_put.get("id"):
        # A demand is answered by an act, never by a line alone: comply (only
        # while the soul can meet the price) or refuse. Both name the demand.
        if bm_put.get("can_comply", True):
            out.append(_act("comply", demand=_ids([bm_put["id"]])))
        out.append(_act("refuse", demand=_ids([bm_put["id"]])))
    if menu.get("answer_plot"):
        out.append(_act("answer_plot", do=_enum(ANSWER_PLOT_DOS)))
    _infs = menu.get("infants") or []
    if _infs:
        _inf_ids = {b["id"] for b in _infs}
        _car = menu.get("carrying_infant")
        _takeable = [b["id"] for b in _infs if not _car and b.get("carrier_id") != menu.get("speaker_id")]
        if _takeable:
            out.append(_act("take_infant", target=_ids(_takeable)))
        if _car and _car in _inf_ids and menu.get("has_cradle"):
            out.append(_act("lay_infant", target=_ids([_car])))
        if _car and _car in _inf_ids and reach:
            out.append(_act("hand_infant", target=_ids([_car]), to=_ids(reach)))
        _cradled = [b["id"] for b in _infs if b.get("in_cradle")]
        if _cradled:
            out.append(_act("rock_cradle", target=_ids(_cradled)))
    _cp = menu.get("confession_pending")
    if isinstance(_cp, dict) and (_cp.get("deed_id") or _cp.get("id")):
        out.append(_act("name_penance", kind=_enum(PENANCE_ACT_KINDS),
                        fee_d=_nullable({"type": "integer", "minimum": 0, "maximum": 9999}),
                        fast_days=_nullable({"type": "integer", "minimum": 0, "maximum": 40})))
    _sb = [d["id"] for d in menu.get("seal_break_deeds") or () if isinstance(d, dict) and d.get("id")]
    _sb_tg = [p for p in (menu.get("seal_break_targets") or people) if p in people]
    if _sb and _sb_tg: out.append(_act("break_seal", deed=_ids(_sb), target=_ids(_sb_tg)))
    if menu.get("vows_offer"): out.extend((_act("accept_vows"), _act("refuse_vows")))
    if menu.get("amends_offer"): out.append(_act("accept_amends"))
    _am_tg = [p for p in (menu.get("amends_targets") or ()) if p in reach]
    if _am_tg and _give_cap >= 1:
        out.append(_act("offer_amends", target=_ids(_am_tg), amount={"type": "integer", "minimum": 1, "maximum": min(9999, _give_cap)}))
    if menu.get("wedding_objection"): out.append(_act("object_wedding", reason=_enum(WEDDING_OBJECT_REASONS)))
    if menu.get("wedding_vows"):
        out.append(_act("swear_vows"))
        if not menu.get("vows_offer"): out.append(_act("refuse_vows"))
    if menu.get("homage_oath"): out.extend((_act("swear_homage"), _act("refuse_homage")))
    if menu.get("annulment_hearing"): out.extend((_act("grant_annulment"), _act("refuse_annulment")))
    _g = menu.get("gathering") if isinstance(menu.get("gathering"), dict) else None
    if _g and _g.get("kind") in ("tournament", "hunt"):
        if (_gf := [p for p in (_g.get("favour_targets") or ()) if p in reach]): out.append(_act("bestow_favour", target=_ids(_gf)))
        if (_gt := [p for p in (_g.get("tilt_targets") or ()) if p in reach]): out.append(_act("challenge_tilt", target=_ids(_gt), outrance=_nullable({"type": "boolean"})))
        if (_gw := [p for p in (_g.get("wager_picks") or ()) if p in people]) and _give_cap >= 1:
            out.append(_act("propose_wager", pick=_ids(_gw), amount={"type": "integer", "minimum": 1, "maximum": min(9999, _give_cap)}))
        if _g.get("can_slip_away"): out.append(_act("propose_slip_away"))
        if (_ga := [p for p in (_g.get("warn_targets") or ()) if p in people]): out.append(_act("warn_accident", target=_ids(_ga)))
    if not menu.get("formal_council"):
        out.append(_act("farewell"))
    return out


def dress_wear(menu):
    """The `dress` act's `wear` object: {slot: nullable enum of garment
    aliases}, in the catalogue's layer order — or {} when nothing reachable
    is unworn or dressing is context-gated off."""
    if not menu.get("dress_allowed", True):
        return {}
    garments = list(menu.get("garments") or ())
    if not any(not g.get("worn") for g in garments):
        return {}
    by_slot = {}
    for g in garments:
        if g.get("place") and g.get("id"):
            by_slot.setdefault(g["place"], []).append(g["id"])
    try:
        from db.outfit_catalogue import SLOTS, SLOT_ACCEPTS
    except Exception:
        SLOTS, SLOT_ACCEPTS = tuple(sorted(by_slot)), {}
    # the second ring slot takes any ring (a ring is catalogued in "ring" alone)
    for _dst, _src in SLOT_ACCEPTS.items():
        if by_slot.get(_src) and not by_slot.get(_dst):
            by_slot[_dst] = list(by_slot[_src])
    return {slot: _nullable(_enum([alias_for(menu, i) for i in by_slot[slot]]))
            for slot in SLOTS if by_slot.get(slot)}


def attempt_variants(menu):
    """TRY SOMEONE — one `attempt` variant per distinct ctype set, each over
    the people it applies to (menu["attempt_ctypes"]). The player always
    lands in a variant of his own (his set lacks extraction/bribery/haggle),
    and a soul not grown in one without seduction. `amount` is required by
    the fence like every key: an integer bounded by the speaker's purse
    where bribery is in the set, else null."""
    table = menu.get("attempt_ctypes") or {}
    groups = {}
    for p in menu.get("people") or []:
        cts = tuple(table.get(p["id"]) or ())
        if cts:
            groups.setdefault(cts, []).append(p["id"])
    if not groups:
        return []
    player_ids = set(menu.get("player_ids") or ())
    purse = menu.get("purse")
    if purse is None:
        coin = _nullable({"type": "integer", "minimum": 1, "maximum": 9999})
    elif purse >= 1:
        coin = _nullable({"type": "integer", "minimum": 1,
                          "maximum": int(min(purse, 9999))})
    else:
        coin = {"type": "null"}
    out = []
    for cts, ids in sorted(groups.items(),
                           key=lambda kv: (not (set(kv[1]) & player_ids),
                                           -len(kv[0]), kv[0])):
        out.append(_act("attempt",
                        target=_enum([alias_for(menu, i) for i in ids]),
                        ctype=_enum(cts), stake=_enum(ATTEMPT_STAKES),
                        amount=(coin if "bribery" in cts
                                else {"type": "null"})))
    return out


# THE CATCH-ALL ACT (the verb fence, 2026-11-10): appended LAST to the acts
# union by turn_schema, never by act_variants. It lets any verb spell out whole
# at sampling; whatever it lets through that the menu does not offer is
# dropped by the server (act_allowed), never mapped onto another verb.
# It holds the VERB AND NOTHING ELSE. With a second key ("target") it shared
# its first two keys with real verbs, so a model writing a real act in the
# prompt's order (`face` / `place`: target, then do, where the variant asks do
# first) or stopping after the target (`touch`, `strike`) fell into it and lost
# the act. With the verb alone, the moment any field follows a real verb only
# that verb's own variant is still alive, and the fence is as tight as it was.
CATCH_ALL_ACT = _obj({"verb": {"type": "string", "maxLength": 24}})

# THE GATE KEYS (the verb fence, 2026-11-10): a yes/no key the model answers
# honestly just BEFORE a slot it would otherwise fill by reflex. Each entry is
# (gate key, the key it stands immediately before, the value that key takes
# when the gate is answered false). turn_schema places each gate (see
# _add_gates' calls); the turn's unpack (main._extract_turn_fields ->
# apply_gates) applies it. A gate key ABSENT from a turn (the json_object
# fallback, old captures, hand-built turns) changes nothing.
# A gate before `feelings` is ONE more entry here: ("<key>", "feelings", []).
TURN_GATES = (
    ("new_purpose", "resolve", None),
)


# THE HEART KEY (2026-11-10): a three-step key before `feelings`, offered only
# when the menu carries `heart_key` (main sets it for a model flagged so in
# llama_launch.MODELS: the small E4B). Only the LAST step lets the turn's shift
# count; the middle step is where a filler parks itself. It is not a TURN_GATE
# because the big models must never see it: any question before `feelings`
# dulled the 31B (19 of 33 charged turns shifted without one, 5 of 35 with).
HEART_STEPS = ("unmoved", "stirred but unchanged", "changed")


def _add_gates(props, key):
    """Put every gate that stands before `key` into the schema's props, in
    TURN_GATES order, at this point of the (ordered) key list."""
    for gate, before, _empty in TURN_GATES:
        if before == key:
            props[gate] = {"type": "boolean"}


def apply_gates(turn):
    """Apply TURN_GATES to a parsed turn dict IN PLACE: a gate answered
    false (the boolean, nothing else) empties the key it stands before. An
    absent gate key leaves the turn exactly as it was. Returns the turn."""
    if not isinstance(turn, dict):
        return turn
    for gate, key, empty in TURN_GATES:
        if gate in turn and turn.get(gate) is False:
            turn[key] = list(empty) if isinstance(empty, list) else empty
    # The heart key (HEART_STEPS): present only on a turn whose schema offered
    # it. Any answer but the last step means her heart did not change.
    if "heart" in turn and turn.get("heart") != HEART_STEPS[-1]:
        turn["feelings"] = []
    return turn


def _schema_fault(schema, v, path="value"):
    """The first way `v` fails `schema` (the subset this module writes: const,
    enum, type incl. lists, anyOf, string maxLength/minLength, integer
    minimum/maximum, object properties/required/additionalProperties, array
    items/maxItems), or None when it fits - what the sampling fence would
    have refused, judged after the fact. No jsonschema library."""
    if not isinstance(schema, dict):
        return None
    if "anyOf" in schema:
        faults = [_schema_fault(s, v, path) for s in schema["anyOf"]]
        if any(f is None for f in faults):
            return None
        return faults[0] if faults else f"{path} fits nothing"
    if "const" in schema and v != schema["const"]:
        return f"{path} is not {schema['const']!r}"
    if "enum" in schema and v not in schema["enum"]:
        return f"{path} {v!r} not offered"
    t = schema.get("type")
    if t is None:
        return None
    types = list(t) if isinstance(t, (list, tuple)) else [t]
    last = None
    for ty in types:
        f = _type_fault(schema, ty, v, path)
        if f is None:
            return None
        last = f
    return last


def _type_fault(schema, ty, v, path):
    if ty == "null":
        return None if v is None else f"{path} is not null"
    if ty == "boolean":
        return None if isinstance(v, bool) else f"{path} is not a boolean"
    if ty == "string":
        if not isinstance(v, str):
            return f"missing {path}" if v is None else f"{path} is not words"
        if "maxLength" in schema and len(v) > schema["maxLength"]:
            return f"{path} too long"
        if "minLength" in schema and len(v) < schema["minLength"]:
            return f"{path} too short"
        return None
    if ty == "integer":
        if isinstance(v, bool) or not isinstance(v, int):
            return f"missing {path}" if v is None else f"{path} is not a whole number"
        if "minimum" in schema and v < schema["minimum"]:
            return f"{path} {v} below {schema['minimum']}"
        if "maximum" in schema and v > schema["maximum"]:
            return f"{path} {v} above {schema['maximum']}"
        return None
    if ty == "array":
        if not isinstance(v, list):
            return f"{path} is not a list"
        if "maxItems" in schema and len(v) > schema["maxItems"]:
            return f"{path} has too many items"
        for i, item in enumerate(v):
            f = _schema_fault(schema.get("items") or {}, item, f"{path}[{i}]")
            if f:
                return f
        return None
    if ty == "object":
        if not isinstance(v, dict):
            return f"{path} is not an object"
        props = schema.get("properties") or {}
        for k in schema.get("required") or ():
            if k not in v:
                return f"missing {k}"
        if schema.get("additionalProperties") is False:
            extra = [k for k in v if k not in props]
            if extra:
                return f"{extra[0]} not offered"
        for k, sub in props.items():
            if k in v:
                f = _schema_fault(sub, v[k], k)
                if f:
                    return f
        return None
    return None


def act_refusal(menu, act, variants=None):
    """-> None when `act` fits one of THIS turn's real act variants exactly as
    the sampling fence would have held it (its verb, every required field,
    every enum, the integer ranges, the nullable fields), else the reason it
    does not. `variants` = act_variants(menu), when the caller already has
    them (one build a turn)."""
    if not isinstance(act, dict):
        return "not an act"
    if variants is None:
        variants = act_variants(menu or {})
    # A REAL id where its alias belongs names the very same soul, station or
    # place (the executor maps both to one id): read it as its alias, so the
    # judgement is about WHAT is aimed at, never about its spelling.
    _al = (menu or {}).get("alias_of") or {}
    if _al:
        act = {k: (_al.get(x, x) if isinstance(x, str) and k != "verb" else x)
               for k, x in act.items()}
    verb = act.get("verb")
    same = [v for v in variants
            if ((v.get("properties") or {}).get("verb") or {}).get("const")
            == verb]
    if not same:
        return "not offered"

    def _fit(v):
        # A bare deed (stand, farewell, follow, drink...) written through the
        # catch-all carries `"target": null`, a key its own variant lacks. A
        # null names nothing, so it is set aside rather than costing her the
        # deed - a farewell she said must still end the talk.
        props = v.get("properties") or {}
        if "target" not in props and "target" in act \
                and act.get("target") is None:
            return {k: x for k, x in act.items() if k != "target"}
        return act
    faults = [_schema_fault(v, _fit(v), "act") for v in same]
    if any(f is None for f in faults):
        return None
    return faults[0]


def act_allowed(menu, act, variants=None):
    """Does `act` fit THIS turn's menu as the old fence held it? The server's
    side of the catch-all (CATCH_ALL_ACT): see act_refusal."""
    return act_refusal(menu, act, variants) is None


def turn_schema(menu, formal=False):
    """The NPC turn's json_schema. Key ORDER is part of the contract; every
    key is required so the grammar fixes it. `reply_to_offer` exists (and is
    required) only when an offer to this speaker is pending; `vote` only at
    a formal sitting."""
    import dialogue_actions
    people = [p["id"] for p in menu.get("people") or []]
    props = {"thought": {"type": "string"}}
    _off_to_me = menu.get("offer_to_me")
    if _off_to_me:
        # a plot proposition (C5) may also be answered with a warning to its target;
        # a face-to-face concubine offer may also ask for time to think ('consider').
        _plot_ask = isinstance(_off_to_me, dict) and _off_to_me.get("kind") == "plot_ask"
        _conc_ask = isinstance(_off_to_me, dict) and _off_to_me.get("kind") == "concubine_ask"
        if _plot_ask:
            props["reply_to_offer"] = _enum(("accept", "decline", "report"))
        elif _conc_ask:
            props["reply_to_offer"] = _enum(
                ("accept", "decline", "consider")
                if _off_to_me.get("can_consider", True)
                else ("accept", "decline"))
        else:
            props["reply_to_offer"] = _enum(("accept", "decline"))
        # An arm-wrestle she cannot cover is answered 'decline' ONLY - by
        # grammar, not prose (prompt law 3), like the blackmail can_comply lock
        # in act_variants. The stake and her own purse ride the offer (main).
        if (isinstance(_off_to_me, dict)
                and _off_to_me.get("what") == "arm_wrestle"
                and int(_off_to_me.get("amount") or 0)
                > int(_off_to_me.get("purse") or 0)):
            props["reply_to_offer"] = _enum(("decline",))
        # A loan asked of a lender who cannot make it (no seal to borrow on, a loan of that kind
        # unpaid, the sum past his purse or the lord's credit) is answered 'decline' ONLY - the same
        # grammar lock (db/loan_in_person.can_lend, riding the offer as `can_lend`). A loan he CAN
        # make is his own to grant or refuse.
        if (isinstance(_off_to_me, dict)
                and _off_to_me.get("what") == "loan"
                and _off_to_me.get("can_lend") is False):
            props["reply_to_offer"] = _enum(("decline",))
        # The way asked (Q2) of a soul who does not KNOW this town (a visitor, a pilgrim, a
        # passing servant): answered 'decline' ONLY, the same grammar lock (main sets `can_tell`
        # from known_places.is_town_resident). A resident's answer is his own.
        if (isinstance(_off_to_me, dict)
                and _off_to_me.get("what") == "ask_way"
                and _off_to_me.get("can_tell") is False):
            props["reply_to_offer"] = _enum(("decline",))
    # THE CATCH-ALL, LAST (the verb fence, 2026-11-10): the fence works
    # character by character, so a verb it did not hold was refused mid-word
    # and the turn became whichever real verb shared its first letters
    # (gaze -> go / give, stare -> stand / strike, frown -> face / follow /
    # farewell). Any verb now spells out whole; the MENU stays the law, on
    # the server (act_allowed, in dialogue_actions.execute_structured).
    # act_variants itself keeps returning only the real variants.
    props["acts"] = {"type": "array",
                     "items": {"anyOf": act_variants(menu) + [CATCH_ALL_ACT]},
                     "maxItems": 3}
    # VOICE BEFORE SPEECH (10-05): with speech first, the model wrote the
    # voice it was about to choose INTO its words - "whisper", "voice",
    # "(whispering) ...", "<whisper>" - at the head of speech, turn after
    # turn, and every guard added after the fact only caught one more
    # spelling. Deciding the voice first discharges it before a word is said.
    # TESTIMONY (cases C5c): the answer is CHOSEN before a word is said (as the voice is), so the
    # speech follows the recorded claim - testify sits BEFORE speech. Exactly the offered ids.
    _ty_ids = tuple(o["id"] for o in ((menu.get("testimony") or {}).get("options") or ()))
    if _ty_ids:
        props["testify"] = _enum(_ty_ids)      # refuse is always an option: he always answers
    props["voice"] = _enum(("whisper", "normal"))
    props["speech"] = {"type": "string"}
    props["beat"] = {"type": "string"}
    if menu.get("heart_key"):
        props["heart"] = _enum(HEART_STEPS)
    _add_gates(props, "feelings")
    props["feelings"] = {
        "type": "array", "maxItems": 3,
        "items": _obj({"toward": _enum(["self"] + [alias_for(menu, p)
                                                    for p in people]),
                       "stat": _enum(FEELING_STATS),
                       # -1..1: a heart moves by small steps (the user's
                       # rule, 10-05; one a turn since 10-20; dialogue_actions.FEEL_TURN_CAP, and
                       # a day's net is held to FEEL_DAY_CAP there too).
                       "delta": {"type": "integer", "minimum": -1,
                                 "maximum": 1}})}
    props["mood"] = _nullable(_enum(dialogue_actions.CANONICAL_MOODS))
    # The fade's withdraw / finish: the NPC man's own choice, a key only he
    # is given and only while an intimacy deed with the player is in play.
    if menu.get("fade_finish_open"):
        _ff = _nullable(_enum(FINISHES))
        if FADE_FINISH_DESC:
            _ff["description"] = FADE_FINISH_DESC
        props["finish"] = _ff
    # The UNCHANGED keys: same meaning, same shapes the prompt describes.
    # During a formal council sitting (unless the lord explicitly put a command
    # order to this soul), lock leave_room to false so councillors stay at the
    # board instead of walking off mid-debate to fetch imaginary ledgers.
    if formal and menu.get("formal_council") and not menu.get("order_put"):
        props["leave_room"] = {"const": False}
    else:
        props["leave_room"] = {"type": "boolean"}
    _add_gates(props, "resolve")
    props["resolve"] = _nullable(_obj({
        "place": {"type": "string"},
        "minutes": {"type": "integer"},
        "because": {"type": "string"}}))
    # Required (no null) on the turn a command is put (menu['order_put'], set by
    # main at the schema call): its answer is the only yes there is now.
    props["order_response"] = (_enum(("accept", "refuse", "defer"))
                               if menu.get("order_put")
                               else _nullable(_enum(("accept", "refuse", "defer"))))
    if formal:
        if menu.get("division_live"):
            props["vote"] = _nullable(_obj({
                "cast": _enum(("for", "against", "abstain")),
                "why": {"type": "string"}}))
        else:
            props["vote"] = {"type": "null"}
        # cases C5b: urging one of the matter's courses - the ids the prompt listed, and only with
        # two or more (one course is no choice to urge); the turn handler re-checks them.
        if len(menu.get("lead_choice_ids") or ()) >= 2:
            props["propose_lead"] = _nullable(_enum(menu["lead_choice_ids"]))
        if menu.get("council_lean_matter"):
            props["lean"] = _nullable(_enum(("for", "against")))
    props["note_to_self"] = {"type": ["string", "null"]}
    return _obj(props)


def response_format(menu, formal=False):
    """The chat.completions `response_format` for a structured turn."""
    return {"type": "json_schema",
            "json_schema": {"name": "turn",
                            "schema": turn_schema(menu, formal),
                            "strict": True}}


# ---------------------------------------------------------------------------
# The prompt side
# ---------------------------------------------------------------------------

# PROMPT TEXT — orchestrator owns wording. Every id the model can put in an
# act reaches it through this ONE helper, in one neutral form. Given the
# menu, a real id is shown as its ALIAS (the model never sees a real id).
def id_tag(the_id, menu=None):
    if menu is not None:
        the_id = alias_for(menu, the_id)
    return f"[{the_id}]"


# ORCHESTRATOR TEXT — placeholders (vampires V6/R6). The act descriptions a
# vampire NPC (or a mortal who knows one is present) is shown, each only
# when its variant is in the grammar. Neutral and factual; no example lines.
VAMPIRE_BITE_ACT_LINE = (
    "- You are a vampire. A 'bite' act with 'target' = a person's id and "
    "'do' = 'drain' (drink, and they live) or 'turn' (make them a vampire) "
    "sinks your teeth into their throat. It truly happens.\n")
VAMPIRE_ASK_DRINK_LINE = (
    "- An 'offer' with 'what' = 'ask_drink' asks a person, openly, to let "
    "you drink from them; if they accept, you drink, and they are "
    "willing.\n")
VAMPIRE_OFFER_NECK_LINE = (
    "- An 'offer' with 'what' = 'offer_neck' offers your throat to a "
    "vampire you know to be one; if they accept, they drink from you.\n")


# PROMPT TEXT — orchestrator owns wording
CHAPERONE_ACT_LINE = (
    "- You are a child. A 'chaperone' act with 'target' null calls a "
    "grown-up of your household into the room at once, to take you out of "
    "it. Use it when what is said to you, or wanted of you, turns toward "
    "courtship, desire or the bed: a child does not stay for that.\n")


# PROMPT TEXT — orchestrator owns wording
TELL_ACT_LINE = (
    "  * TELL WHAT YOU KNOW — 'tell' (`deed` = id from WHAT YOU COULD TELL THEM): "
    "truly shares it with everyone who hears you (only your interlocutors if whispering); say it in your "
    "own words in 'speech'. Tell only what you would tell THIS person now: keep it from one you fear or "
    "distrust; most turns tell nothing.\n")


def arm_wrestle_act_line(purse_pence):
    """The arm-wrestle challenge's act line (user, 2026-11-02): ORCHESTRATOR'S
    TEXT - do not reword. Shown (volatile, with the people lines) only when the
    menu holds someone she could fittingly challenge here, so the act is never
    on a menu where it does not belong. Her own purse rides it: she may not
    stake what she lacks (the grammar's maximum says the same)."""
    try:
        from db.finance_model import fmt_lsd as _fmt
        have_n = max(0, int(purse_pence or 0))
        have = (f"your purse holds {_fmt(have_n)} ({have_n} pence), and you may stake no more than that"
                if have_n > 0 else
                "your purse is empty, so it can only be for pride")
    except Exception as exc:
        print(f"[deeds] arm-wrestle purse line skipped: {exc}")
        have = "you may stake no more than your purse holds"
    return (
        "  * CHALLENGE SOMEONE TO ARM-WRESTLE — 'arm_wrestle' with 'target' = the id of one of those you could "
        "challenge here and 'stake' = the SILVER PENNIES each of you would put on it, or 0 for pride alone; "
        + have + ". It needs their consent: they answer it in their own turn, and only if they take it is the "
        "bout held, here and now; who wins is decided by the bout, not by your words. Challenge only when this "
        "person, in this moment, truly would; most turns challenge no one.\n")


# The answer a soul gives to a plot's asking (plot_recruit.apply_recruit_answer).
ANSWER_PLOT_DOS = ("join", "refuse", "warn")

# PROMPT TEXT — orchestrator owns wording (logs/schemes/c2_opus_text.md)
PLOT_ANSWER_ACT_LINE = (
    "If {asker} plainly asks you to join their plot, your answer is a deed, not only words: an 'answer_plot' act - "
    "do 'join' to join them, 'refuse' to refuse and hold your tongue, 'warn' to refuse and set out to warn the one "
    "it is aimed at or your lord. Answer when you have made up your mind; if the talk ends with no answer, you "
    "have refused.\n")


# PROMPT TEXT — orchestrator owns wording
PUT_TO_ACT_LINE = (
    "  * OWN OR DENY — 'admit' with 'deed' = the id under WHAT YOU ARE ACCUSED OF when you own that you did it; "
    "'deny' with 'deed' when you deny it. Your speech says it in your own words; the act is what the world "
    "records.\n")

# Epic C7 part 3 - c7_opus_text.md section 3 (Opus). Said only to a soul with
# an open demand on them (menu["blackmail_put"]).
BLACKMAIL_ACT_LINE = (
    "If someone puts a demand to you over a secret of yours, your answer is a deed, not only words: a 'comply' act "
    "with demand '{demand_id}' to pay their price, or a 'refuse' act to defy them. Until you list one, you have not "
    "answered.\n")

# The blackmail target / holder notes (c7_opus_text.md sections 4 and 5) now live in
# dialogue_dynamic_ext as DYN_MENU_BLACKMAIL_* (prompt editor v2, P5).

_NTH = {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
        7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}


def blackmail_target_note(bm):
    """DYN_MENU_BLACKMAIL_TARGET with its slots wired; an empty slot drops its sentence."""
    import dialogue_dynamic_ext as ddx
    n = int(bm.get("extort_n") or 1)
    if n <= 1:
        rep = ""
    elif n in _NTH:
        rep = " " + ddx.fill(ddx.DYN_MENU_BLACKMAIL_REPEAT_NTH, nth=_NTH[n])
    else:
        rep = " " + ddx.DYN_MENU_BLACKMAIL_REPEAT_AGAIN
    cant = ""
    if not bm.get("can_comply", True):
        cant = " " + ddx.fill(ddx.DYN_MENU_BLACKMAIL_CANNOT,
                              why=bm.get('why_cannot') or 'it is beyond you')
    return ddx.fill(
        ddx.DYN_MENU_BLACKMAIL_TARGET_FALSE if bm.get("false_tale") else ddx.DYN_MENU_BLACKMAIL_TARGET,
        from_name=bm.get("from_name") or "Someone", deed_line=bm.get("deed_line") or "a secret of yours",
        demand_line=bm.get("demand_line") or "a price", repeat_words=rep, cannot_words=cant)


# ORCHESTRATOR TEXT — placeholder (intimate poses). The position each `shift`
# do names, by the hold's context — NEUTRAL position words only (who is where
# and facing which way), no example lines and no mood. The do alone is
# ambiguous across contexts (`behind` standing is not `behind` lying), so
# the menu's own `shift_ctx` picks the row.
SHIFT_WORDS = {
    ("standing", "front"): "face to face",
    ("standing", "behind"): "you stand close behind them, holding them",
    ("standing", "away"): "your back to them, held from behind",
    ("standing", "beside"): "side by side, an arm about the waist",
    ("lying", "beside"): "lying side by side",
    ("lying", "behind"): "lying close behind them",
    ("lying", "front"): "lying close before them, they behind you",
    ("lying", "on"): "lying over them",
    ("lying", "under"): "lying beneath them",
    ("lap", "sideways"): "across the lap",
    ("lap", "facing"): "on the lap, facing them",
    ("lap", "away"): "on the lap, back to them",
    ("kneeling", "facing"): "both kneeling, face to face",
    ("kneeling", "forward"): "bent forward on hands and knees, they close "
                             "behind you",
    ("kneeling", "behind"): "kneeling close behind them, they bent forward",
}


def shift_act_line(menu):
    """# PROMPT TEXT — orchestrator owns wording.
    One line naming each position the `shift` act offers THIS speaker in her
    hold (menu["shift_dos"], by menu["shift_ctx"]), in neutral position words
    — or "" when none is offered."""
    menu = menu or {}
    dos = list(menu.get("shift_dos") or [])
    if not dos:
        return ""
    ctx = menu.get("shift_ctx")
    said = "; ".join(
        f"'{d}' = {SHIFT_WORDS[(ctx, d)]}" if (ctx, d) in SHIFT_WORDS
        else f"'{d}'" for d in dos)
    return ("- A 'shift' act, with 'do' one of: " + said + ", changes how "
            "you and the one you hold are placed against each other, the "
            "hold keeping.\n")


def is_witch_soul(conn, char_or_cid):
    if isinstance(char_or_cid, dict) and "hidden_traits" in char_or_cid:
        return any(str(t).strip().lower() == "witch" for t in (char_or_cid.get("hidden_traits") or ()))
    cid = str(char_or_cid.get("id") or "") if isinstance(char_or_cid, dict) else str(char_or_cid or "")
    try:
        res = conn.execute("MATCH (c:Character {id: $c}) RETURN coalesce(c.hidden_traits, [])", {"c": cid}) if (conn and cid) else None
        return bool(res and res.has_next() and any(str(t).strip().lower() == "witch" for t in (res.get_next()[0] or ())))
    except Exception: return False

def knows_witch(conn, viewer_cid, subject_cid):
    """Zero-oracle: True iff `viewer_cid` knows `subject_cid` is a witch via KNOWS_DEED/KNOWS_FACT."""
    v, s = str(viewer_cid or ""), str(subject_cid or "")
    if not conn or not v or not s or v == s: return False
    try:
        from db import deeds as _dd_kw
        ex = ", coalesce(k.belief, '')" if _dd_kw.has_word_cols(conn) else ""
        res = conn.execute("MATCH (v:Character {id: $v})-[k:KNOWS_DEED]->(d:Deed)<-[r:INVOLVED_IN]-(s:Character {id: $s}) "
                           f"WHERE coalesce(k.via, '') <> 'claimed' RETURN d.kind, coalesce(d.ref_id, ''), coalesce(d.facts, ''), coalesce(r.role, ''){ex}", {"v": v, "s": s})
        while res.has_next():
            row = res.get_next()
            if ex and str(row[4] or "") == "disbelieved": continue
            k, rf, fl, rl = str(row[0] or ""), str(row[1] or "").strip().lower(), str(row[2] or "").lower(), str(row[3] or "")
            if (k == "concealment" and rl == "actor" and (rf == "witch" or "witch" in fl)) or (k in _WITCH_ACTOR_DEEDS and rl == "actor") or (k in _WITCH_PARTNER_DEEDS and rl == "partner"):
                return True
    except Exception: pass
    try:
        res = conn.execute("MATCH (a:Character {id: $v})-[r:KNOWS_FACT]->(b:Character {id: $s}) WHERE coalesce(r.via, '') <> 'claimed' AND r.key IN ['hidden_trait', 'secret'] RETURN r.claim", {"v": v, "s": s})
        while res.has_next():
            if "witch" in str(res.get_next()[0] or "").lower(): return True
    except Exception: pass
    return False

def _eligible_initiate_target(conn, cid):
    """Observable-only check (living & >=14 years old; zero-oracle on hidden_traits)."""
    if conn is None or not cid: return False
    try:
        r = conn.execute("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.dob", {"c": str(cid)})
        if not r.has_next(): return False
        dead, dob = r.get_next()
        if dead: return False
        if dob is None: return True
        import datetime, world_clock
        cur = world_clock.read_clock(conn)[0] or datetime.date(1066, 9, 15)
        d = dob.date() if hasattr(dob, "date") else dob
        return max(0, (cur - d).days // 365) >= 14
    except Exception:
        return True

def witch_parley_options(conn, actor, target_cids):
    aid, aw = str(actor.get("id") if isinstance(actor, dict) else (actor or "")), is_witch_soul(conn, actor)
    ct, it, vt = [], [], []
    for t in (str(x or "") for x in (target_cids or ())):
        if not t or t == aid: continue
        kt = knows_witch(conn, aid, t)
        if aw or kt: ct.append(t)
        if (not aw and kt) or (aw and not kt and _eligible_initiate_target(conn, t)): it.append(t)
        if aw and kt and knows_witch(conn, t, aid): vt.append(t)
    return {"is_witch": aw, "craft_offer_targets": ct, "initiate_targets": it, "coven_targets": vt}


def gathering_parley_options(conn, actor, target_cids, room_id="", gathering=None):
    aid, g = str(actor.get("id") if isinstance(actor, dict) else (actor or "")), (dict(gathering) if isinstance(gathering, dict) else None)
    if g is None and conn and aid:
        for _gk, _gm in (("tournament", "tournaments"), ("hunt", "hunts")):
            try:
                _m = __import__(f"db.{_gm}", fromlist=[_gm]); _ctx = _m.active_context_for(conn, aid, room_id or "") if hasattr(_m, "active_context_for") else None
                if isinstance(_ctx, dict) and _ctx: g = {**_ctx, "kind": _ctx.get("kind") or _gk}; break
            except Exception: continue
    if not g or g.get("kind") not in ("tournament", "hunt"): return None
    kind, phase, tgs = g["kind"], str(g.get("phase") or "open"), [str(x) for x in (target_cids or ()) if x and str(x) != aid]
    raw_p = {str(x.get("cid") or x.get("id") or "") if isinstance(x, dict) else str(x or "") for x in (g.get("entrants") or g.get("contenders") or g.get("partners") or ())}
    t_use, pc = ([t for t in tgs if t in raw_p] if raw_p else tgs), g.get("plot_clue")
    pc_tid = str(pc.get("target_cid") or pc.get("target_id") or "") if isinstance(pc, dict) else ""
    tr_open = (kind == "tournament" and phase not in ("crowning", "aftermath", "done", "cancelled"))
    slip_open = bool(g.get("can_slip_away", kind == "hunt")) and phase not in ("quarry", "done", "cancelled") and bool(t_use)
    warn_open = bool(pc) and phase not in ("crowning", "aftermath", "done", "cancelled")
    return {"kind": kind, "gathering_id": str(g.get("gathering_id") or g.get("id") or g.get("tourney_id") or g.get("hunt_id") or ""),
            "title": str(g.get("title") or ("the tournament" if kind == "tournament" else "the hunt")), "phase": phase,
            "host_cid": str(g.get("host_cid") or ""), "plot_clue": pc, "favour_targets": t_use if tr_open else [],
            "tilt_targets": t_use if tr_open else [], "wager_picks": t_use if tr_open else [],
            "can_slip_away": slip_open, "slip_targets": t_use if slip_open else [],
            "warn_targets": ([pc_tid] if (warn_open and pc_tid in tgs) else (tgs if warn_open else []))}

def witch_act_lines(menu):
    menu = menu or {}
    reach = {p["id"] for p in menu.get("people") or []} - set(menu.get("out_of_reach") or ())
    init_line = ("- A 'witch_initiate' act with 'target' = a trusted mortal's id formally offers instruction in the craft.\n"
                 if menu.get("speaker_witch") else
                 "- A 'witch_initiate' act with 'target' = a known practitioner's id formally asks them for instruction in the craft.\n")
    return (("- A 'witch_craft_offer' act with 'target' = a person's id and 'craft' = a preparation offers or commissions that craft.\n" if reach & set(menu.get("witch_craft_targets") or ()) else "")
            + (init_line if reach & set(menu.get("witch_initiate_targets") or ()) else "")
            + ("- A 'witch_coven_invite' act with 'target' = a fellow practitioner's id invites them into a shared circle.\n" if reach & set(menu.get("witch_coven_targets") or ()) else ""))


def vampire_act_lines(menu):
    """The vampire deeds' descriptions for this speaker's grammar: "" when
    none of the bite / ask_drink / offer_neck variants is offered."""
    menu = menu or {}
    feed = menu.get("feed_offers") or {}
    reach = {p["id"] for p in (menu or {}).get("people") or []} - set(
        (menu or {}).get("out_of_reach") or ()) - set(
        (menu or {}).get("no_hold") or ())
    lines = ""
    if menu.get("speaker_vampire") and reach & set(
            menu.get("bite_targets") or ()):
        lines += VAMPIRE_BITE_ACT_LINE
    if reach & set(feed.get("ask_drink") or ()):
        lines += VAMPIRE_ASK_DRINK_LINE
    if reach & set(feed.get("offer_neck") or ()):
        lines += VAMPIRE_OFFER_NECK_LINE
    return lines


def menu_prompt_lines(menu):
    """-> {"stations", "people", "doors", "places"}: each a line (with its
    newline) or "". Where each joins the prompt is main's business:

      stations  CACHED — SECTION 0, right after the scene's "Here in the room
                you can see" list. The room holds still for a scene; `free`
                is deliberately NOT shown here (it changes turn to turn and
                would cold-start the prefix — the body lines say who sits
                where).
      people    VOLATILE — beside the BODIES AROUND YOU / IN THIS
                CONVERSATION lines (presence and membership change per turn)
      doors     VOLATILE — a door's state changes when a hand moves it
      places    VOLATILE — beside WHERE YOUR FEET CAN TAKE YOU
    """
    # PROMPT TEXT — orchestrator owns wording (all four lines below).
    import dialogue_dynamic_ext as ddx
    out = {"stations": "", "people": "", "doors": "", "places": "",
           "garments": "", "shifts": "", "tellable": "", "put_to": "",
           "blackmail_put": ""}
    st = menu.get("stations") or []
    if st:
        out["stations"] = ddx.fill(
            ddx.DYN_MENU_STATIONS,
            stations=", ".join(f"{s['label']} {id_tag(s['id'], menu)} "
                               f"({'/'.join(s['verbs'])})"
                               for s in st)) + "\n"
    pp = menu.get("people") or []
    if pp:
        out["people"] = ddx.fill(
            ddx.DYN_MENU_PEOPLE,
            people=", ".join(f"{p['label']} {id_tag(p['id'], menu)}"
                             for p in pp)) + "\n"
    # Priority-capped volatile act reminders on out["people"]:
    # _crit holds binding-turn answers, safety, and cues carrying alias IDs (never dropped);
    # _amb holds optional ambient act reminders capped at VOLATILE_REMINDER_CAP by priority.
    _crit, _amb = [], []
    if menu.get("speaker_minor"):
        _crit.append(CHAPERONE_ACT_LINE)
    if menu.get("blackmail_put"):
        _crit.append(BLACKMAIL_ACT_LINE.format(
            demand_id=alias_for(menu, menu["blackmail_put"]["id"])))
    if menu.get("put_to"):
        _crit.append(PUT_TO_ACT_LINE)
    if menu.get("answer_plot"):
        _crit.append(PLOT_ANSWER_ACT_LINE.format(
            asker=menu["answer_plot"]["asker"]))
    if isinstance(menu.get("confession_pending"), dict) and (menu["confession_pending"].get("deed_id") or menu["confession_pending"].get("id")):
        _crit.append(PENANCE_ACT_LINE)
    _sb_pl = [d for d in (menu.get("seal_break_deeds") or ()) if isinstance(d, dict) and d.get("id")]
    if _sb_pl and menu.get("people"):
        _crit.append(f"- Sealed sins you could betray ({', '.join(id_tag(d['id'], menu) for d in _sb_pl)}): emit 'break_seal' with 'deed' and 'target' to break your sacred vow and reveal it.\n")
    if menu.get("vows_offer"): _crit.append(VOWS_ACT_LINE)
    if menu.get("amends_offer"): _crit.append(AMENDS_ACCEPT_LINE)
    if menu.get("wedding_objection"):
        _wd = menu["wedding_objection"] if isinstance(menu["wedding_objection"], dict) else {}
        _crit.append(ddx.fill(ddx.DYN_WEDDING_OBJECTION, groom=_wd.get("groom") or _wd.get("groom_name") or "the groom", bride=_wd.get("bride") or _wd.get("bride_name") or "the bride") + "\n")
    if menu.get("wedding_vows"): _crit.append(WEDDING_VOWS_ACT_LINE)
    if menu.get("homage_oath"):
        _hd = menu["homage_oath"] if isinstance(menu["homage_oath"], dict) else {}
        _crit.append(ddx.fill(ddx.DYN_HOMAGE_OATH, liege=_hd.get("liege") or _hd.get("liege_name") or "your liege") + "\n")
    if menu.get("annulment_hearing"): _crit.append(ANNULMENT_ACT_LINE)
    _gm = menu.get("gathering") if isinstance(menu.get("gathering"), dict) else None
    if _gm and _gm.get("kind") in ("tournament", "hunt") and (_pc := _gm.get("plot_clue")):
        _pcd = (_pc.get("detail") if isinstance(_pc, dict) else str(_pc)) or "foul play"
        _pct = ((_pc.get("target_name") or (menu.get("names") or {}).get(_pc.get("target_cid"))) if isinstance(_pc, dict) else "") or "the marked soul"
        _crit.append(ddx.fill(ddx.DYN_GATHERING_PLOT_CLUE, detail=_pcd, target=_pct) + "\n")
    _infs_pl = menu.get("infants") or []
    if _infs_pl:
        _btags = ", ".join(f"{b['name']} {id_tag(b['id'], menu)}" for b in _infs_pl)
        _car_pl = menu.get("carrying_infant")
        _verbs_pl = []
        if not _car_pl and any(b.get("carrier_id") != menu.get("speaker_id") for b in _infs_pl):
            _verbs_pl.append("take_infant")
        if _car_pl and menu.get("has_cradle"):
            _verbs_pl.append("lay_infant")
        if _car_pl and menu.get("people"):
            _verbs_pl.append("hand_infant (target + to)")
        if any(b.get("in_cradle") for b in _infs_pl):
            _verbs_pl.append("rock_cradle")
        if _verbs_pl:
            _crit.append(f"Infants at hand ({_btags}): {', '.join(_verbs_pl)}.\n")
    # Ambient optional act reminders, priority-ordered and bounded to VOLATILE_REMINDER_CAP.
    if menu.get("council_lean_matter"):
        _amb.append(COUNCIL_LEAN_CUE)
    if _gm and _gm.get("kind") in ("tournament", "hunt"):
        _gk = "a tournament" if _gm["kind"] == "tournament" else "a hunt"
        _gv = [v for v, ok in (("bestow_favour", _gm.get("favour_targets")), ("challenge_tilt", _gm.get("tilt_targets")),
                               ("propose_wager", _gm.get("wager_picks") and (menu.get("purse") is None or int(menu.get("purse") or 0) >= 1)),
                               ("propose_slip_away", _gm.get("can_slip_away")), ("warn_accident", _gm.get("warn_targets"))) if ok]
        _amb.append(ddx.fill(ddx.DYN_GATHERING_ACTIVE, title=_gm.get("title") or _gk, kind_label=_gk, phase=_gm.get("phase") or "open",
                             acts_hint=(f"emit {', '.join(_gv)} only when taking that act" if _gv else "speak freely in company")) + "\n")
    if menu.get("tellable_deeds"):
        _amb.append(TELL_ACT_LINE)
    for _ln in (vampire_act_lines(menu) + witch_act_lines(menu)).splitlines(True):
        if _ln.strip():
            _amb.append(_ln)
    _aw_reach = {(p.get("id") if isinstance(p, dict) else p)
                 for p in menu.get("people") or []} - set(menu.get("out_of_reach") or ())
    if set(menu.get("amends_targets") or ()) & _aw_reach and (menu.get("purse") is None or int(menu.get("purse") or 0) >= 1):
        _amb.append(AMENDS_OFFER_LINE)
    if set(menu.get("arm_wrestle_targets") or ()) & _aw_reach:
        _amb.append(arm_wrestle_act_line(menu.get("purse")))
    out["people"] += "".join(_crit) + "".join(_amb[:VOLATILE_REMINDER_CAP])
    dd = menu.get("doors") or []
    if dd:
        def _door_words(d):
            said = [d["state"]] + [_DOOR_HINTS[h] for h in d.get("hints") or ()
                                   if _DOOR_HINTS.get(h)]
            return "; ".join(said)
        out["doors"] = ddx.fill(
            ddx.DYN_MENU_DOORS,
            doors=", ".join(f"{d['label']} {id_tag(d['id'], menu)} "
                            f"({_door_words(d)})" for d in dd)) + "\n"
    pl = menu.get("places") or []
    if pl:
        out["places"] = ddx.fill(
            ddx.DYN_MENU_PLACES,
            places=", ".join(f"{p['label']} {id_tag(p['id'], menu)}"
                             for p in pl)) + "\n"
    # garments VOLATILE — beside the people line, and only when there is
    # something to change INTO. Every reachable piece is listed (the worn
    # ones marked) so each alias the grammar offers has its meaning.
    gg = menu.get("garments") or []
    if menu.get("dress_allowed", True) and any(not g.get("worn") for g in gg):
        from db.dressing import place_label
        out["garments"] = ddx.fill(
            ddx.DYN_MENU_GARMENTS,
            garments="; ".join(
                f"{g['phrase']} {id_tag(g['id'], menu)} "
                f"({place_label(g['place'])}"
                f"{', ' + ddx.DYN_MENU_WORN_NOW if g.get('worn') else ''})"
                for g in gg)) + "\n"
    # The positions of a hold (volatile: it changes with every shift).
    out["shifts"] = shift_act_line(menu)
    # PROMPT TEXT — orchestrator owns wording
    td = menu.get("tellable_deeds") or []
    if td:
        t_lines = [ddx.DYN_MENU_TELL_HEADER]
        name = (menu.get("ask_about_name")
                or ((menu.get("names") or {}).get(menu.get("ask_about"))
                    if menu.get("ask_about") else None)
                or menu.get("ask_about"))
        if name:
            # PROMPT TEXT — orchestrator owns wording
            t_lines.append(ddx.fill(ddx.DYN_MENU_TELL_ASKED, name=name))
        elif menu.get("ask_matter") and not (menu.get("testimony") or {}).get("block"):
            t_lines.append(ddx.fill(ddx.DYN_MENU_ASK_MATTER, matter=menu["ask_matter"]))
        elif menu.get("ask_news"):
            # PROMPT TEXT — orchestrator owns wording
            t_lines.append(ddx.DYN_MENU_TELL_NEWS)
        _seen_pl_td = set()
        for d in td:
            if d["id"] in _seen_pl_td:
                continue
            _seen_pl_td.add(d["id"])
            t_lines.append(f"- {alias_for(menu, d['id'])}: {d['line']}")
        out["tellable"] = "\n".join(t_lines) + "\n"
    elif menu.get("ask_news"):
        # Asked for the talk of the place, and nothing to tell: say so as a
        # fact, so she does not invent a rumour to fill the silence.
        # PROMPT TEXT — orchestrator owns wording
        out["tellable"] = ddx.DYN_MENU_TELL_NEWS_NONE + "\n"
    elif menu.get("ask_matter") and not (menu.get("testimony") or {}).get("block"):
        # Asked about a matter and nothing tellable (he is the doer, hushed, or knows
        # nothing): the soul still knows he was asked (C5b diff review).
        out["tellable"] = ddx.fill(ddx.DYN_MENU_ASK_MATTER, matter=menu["ask_matter"]) + "\n"
    for _io in menu.get("info_open") or ():     # cases C6a: won over, for the rest of the talk
        out["tellable"] = (out.get("tellable") or "") + ddx.fill(
            ddx.DYN_INFO_REVEAL if _io["level"] == "full" else ddx.DYN_INFO_HALF,
            about=_io["about"]) + "\n"
    if (menu.get("testimony") or {}).get("block"):     # cases C5c: the topic's answers
        out["tellable"] = (out.get("tellable") or "") + menu["testimony"]["block"]
    if menu.get("press_line"):      # cases C5d: pressed / confronted on his testimony (constant, filled)
        out["tellable"] = (out.get("tellable") or "") + menu["press_line"] + "\n"
    pt = menu.get("put_to")
    if isinstance(pt, dict) and pt.get("id"):
        # PROMPT TEXT — orchestrator owns wording
        pt_lines = [
            ddx.DYN_MENU_ACCUSED_HEADER,
            f"- {alias_for(menu, pt['id'])}: {pt['line']}",
            (ddx.DYN_MENU_ACCUSED_TRUE
             if pt.get("true")
             else ddx.DYN_MENU_ACCUSED_FALSE),
        ]
        out["put_to"] = "\n".join(pt_lines) + "\n"
    # Epic C7: the volatile blackmail note - the pressed soul's, or the holder's.
    bp = menu.get("blackmail_put")
    bh = menu.get("blackmail_pressing")
    if isinstance(bp, dict) and bp.get("id"):
        out["blackmail_put"] = blackmail_target_note(bp) + "\n"
    elif isinstance(bh, dict) and bh.get("id"):
        out["blackmail_put"] = ddx.fill(
            ddx.DYN_MENU_BLACKMAIL_HOLDER,
            target_name=bh.get("target_name") or "them",
            pronoun=bh.get("pronoun") or "They",
            demand_line=bh.get("demand_line") or "a price",
            deed_line=bh.get("deed_line") or "a secret") + "\n"
    return out


VOLATILE_REMINDER_CAP = 3


PENANCE_ACT_KINDS = ("prayer", "fast", "coin", "pilgrimage", "withhold")
PENANCE_ACT_LINE = (
    "- A confession is before you: emit 'name_penance' with 'kind' ('prayer', 'fast', 'coin', "
    "'pilgrimage', or 'withhold' to refuse absolution), setting 'fee_d' for coin or 'fast_days' for a fast.\n")
VOWS_ACT_LINE = "- Holy vows have been put to you: answer with 'accept_vows' or 'refuse_vows' alongside your speech.\n"
AMENDS_ACCEPT_LINE = "- Restitution has been offered to settle a wrong: emit 'accept_amends' if you accept the settlement.\n"
AMENDS_OFFER_LINE = "- To settle a wrong with silver, emit 'offer_amends' with 'target' and 'amount' in pence.\n"
WEDDING_OBJECT_REASONS = ("prior_bond", "kinship", "enmity", "unwilling")
WEDDING_VOWS_ACT_LINE = "- At the altar, wedding vows are put to you: emit 'swear_vows' to wed or 'refuse_vows' to refuse.\n"
ANNULMENT_ACT_LINE = "- An annulment petition stands before your church court: emit 'grant_annulment' or 'refuse_annulment'.\n"

COUNCIL_LEAN_CUE = ("- At this council table, set 'lean' to 'for' or 'against' only when your spoken words "
                    "this turn state or shift to a clear stance on the active matter; otherwise set 'lean' to null.\n")


def council_lean_matter(speaker_id=None):
    try:
        import parley_session as _ps
        if (_ps.formal_is_council() and not _ps.sounding_is_free()
                and _ps.formal_phase() in (_ps.PHASE_MATTER, _ps.PHASE_DEBATE)
                and (not speaker_id or speaker_id in (_ps.formal_seated() or ()))):
            return _ps.formal_matter_id() or _ps.formal_matter_line() or _ps.formal_motion() or ""
    except Exception:
        pass
    return ""


def lead_open(speaker_id, n_choices):
    """THE one predicate for urging a course (cases C5b), shared by the prompt's course ids, the
    turn schema's enum and parley_turn's validation: a formal COUNCIL, in the matter's
    discussion phase only (not a motion's debate, a division or a count), the speaker seated at
    the board, and two or more courses open. Fail-closed."""
    try:
        import parley_session as _ps
        return bool(_ps.formal_is_council() and _ps.formal_phase() == _ps.PHASE_MATTER
                    and speaker_id and speaker_id in (_ps.formal_seated() or ())
                    and int(n_choices or 0) >= 2)
    except Exception:
        return False


def lead_offer(propose_id, ctx, by, by_name):
    """A councillor's `propose_lead` -> the lord's chip {by, by_name, choice_id, label, spec,
    matter_id}, or None (cases C5b). Valid only for a course really open on the matter NOW
    (ctx = main._council_active_matter_context: matter_choices, matter_id); an id that is not one,
    or a course with no spec, yields None - a bad proposal is dropped, never a failed turn."""
    pid_ = str(propose_id or "").strip()
    ch = next((c for c in ((ctx or {}).get("matter_choices") or ())
               if c.get("id") == pid_ and c.get("spec")), None) if pid_ else None
    if not ch:
        return None
    return {"by": by, "by_name": by_name or "", "choice_id": ch["id"],
            "label": ch.get("label") or "", "spec": ch["spec"],
            "matter_id": (ctx or {}).get("matter_id") or ""}
