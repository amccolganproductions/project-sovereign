"""
Scene context — the situational awareness every dialogue prompt needs.

The world graph already knows whose house a room is in (SLEEPS_AT), what the
room is called, and what hour it is; this module distills that into a compact
"THE SCENE" block so the LLM can react the way a real household would when a
ruling Count lets himself into a cottage at midnight.

State: `note_arrival` records how the player got into the current room (set by
/api/room/travel); `build_scene_context` reads the graph fresh each call.
"""
import re

PRIVATE_ROOM_RE = re.compile(
    r"bed|chamber|solar|loft|quarters|cell|dormitor|lodging|privy|garderobe|nursery", re.IGNORECASE
)
# Civic halls and toll/customs offices are public establishments too, even when
# clerks or keepers sleep on the premises (2026-11-15).
PUBLIC_BUILDING_RE = re.compile(
    r"inn|tavern|alehouse|church|chapel|cathedral|monastery|market|shop|store|"
    r"forge|smithy|mill|bakery|brewery|stable|barracks|gatehouse|guardhouse|"
    r"warehouse|granary|dock|quay|"
    r"town hall|city hall|guildhall|court house|registry|customs house|toll house|"
    r"post house",
    re.IGNORECASE,
)
HOME_BUILDING_RE = re.compile(
    r"house|home|cottage|hovel|hut|farm|croft|manor|residence|dwelling|abode",
    re.IGNORECASE,
)

_POSSESSIVE_RE = re.compile(r"^((?:[^\s']+\s)?[^\s']+)'s\s", re.UNICODE)
# A possessive that names a post or a kind, not a person: "the Lord's
# Bedchamber", "the Porter's Lodge" (the generators' own names).
_COMMON_POSSESSORS = frozenset("""
    lord lady children child king queen prince princess duke duchess count
    countess earl baron baroness heir knight knights master mistress steward
    chaplain priest bishop abbot prior marshal chancellor spymaster captain
    guard guards porter cook maid maids servant servants page pages nurse
    groom smith miller baker brewer falconer huntsman hunter ranger reeve
    bailiff warden gaoler jailer keeper constable sheriff shepherd fisherman
    woodcutter merchant traveler traveller smuggler scavenger griffon widow
""".split())


def room_phrase(name):
    """A room's name as it reads in a sentence: "the Great Hall", "the
    Steward's Chamber", "the Lord's Bedchamber", but "Bohemond's Solar" — a
    room named for a PERSON takes no article ("the Bohemond's Solar" was what
    a soul was told she stood in). Drops the " [1]" graph uniquifier. '' when
    there is no name."""
    n = re.sub(r"\s*\[\d+\]\s*$", "", str(name or "").strip())
    if not n:
        return ""
    if n.lower().startswith("the "):
        return "the " + n[4:]
    if n.lower().startswith(("a ", "an ")):
        return n
    m = _POSSESSIVE_RE.match(n)
    if m and m.group(1).split()[-1].lower() not in _COMMON_POSSESSORS:
        return n
    return f"the {n}"


# WHAT THE ROOM IS MADE OF (grounding, 2026-11-10): a model narrated boots "on
# the stone" in a solar whose floor the player could SEE was wood. Every room's
# fabric is stored at generation (blob.style, written by castle_plan and
# poi_generator.room_style by the same rule the client draws with,
# game/src/render/interiorStyles.ts resolveRoomStyle). These are the words for
# the stored tokens - DATA, like trait_play's notes; the line's wording is the
# ddx template DYN_SCENE_UNDERFOOT. A token with no words here prints nothing:
# never a raw key, never a guess.
FLOOR_WORDS = {
    "planks": "wooden boards",
    "stone": "stone flags",
    "dirt": "beaten earth",
    "rushes": "rushes strewn over the floor",
    "carpet": "a carpet over the boards",
}
# The legacy wall finish (interiorStyles VALID_WALLS) ...
WALL_WORDS = {
    "stone": "of stone",
    "timber": "of timber",
    "plaster": "plastered",
}
# ... and the wall KIT a landmark room is built of (landmark_plans KITS and
# MILL_KITS; the client builds the kit INSTEAD of the legacy finish when one is
# stored, interiorStyles kitOf), so the kit's words win.
KIT_WALL_WORDS = {
    "plank": "of planks",
    "timber_frame": "timber-framed",
    "stone_timber": "stone below, timber above",
    "log": "of logs",
    "wattle": "of woven wattle",
    "drystone": "of rough fieldstone",
    "turf": "of turf",
    "cob": "of cob",
}


def room_fabric(conn, room_id, room_name, blob, structure_id=None,
                structure_name=None):
    """{"floor", "wall"} for a ROOFED room - the words for its stored style -
    or None. None for an open-air room (deed_menu.ground_of, the very test the
    body block's DYN_BODY_OUTDOORS reads: a courtyard's stored floor cannot be
    trusted, castle wards are styled without their role), a wild scene's room,
    or a style with no usable floor. A room whose blob has no valid style (an
    old world) falls back to poi_generator.room_style with what is known, the
    client's own fallback; if that cannot be called cleanly, None.
    `wall` is None when the wall token has no words (the line then omits the
    wall sentence). Reads only."""
    try:
        from db import deed_menu as _dm_g
        if _dm_g.ground_of(conn, room_id)[0]:
            return None
    except Exception:
        return None
    b = blob if isinstance(blob, dict) else {}
    st = b.get("style") if isinstance(b.get("style"), dict) else None
    if b.get("room_role") == "wild" or (st or {}).get("wild") is True:
        return None
    # interiorStyles.resolveRoomStyle: a stored pair is used only when BOTH
    # tokens are valid; else the name's rule over the building's kind.
    if not (st and st.get("floor") in FLOOR_WORDS
            and st.get("wall") in WALL_WORDS):
        try:
            from db.poi_generator import room_style as _room_style
            z = 0
            sub = structure_name or ""
            _zr = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.z_level",
                       {"id": room_id})
            if _zr and _zr[0] is not None:
                z = int(_zr[0])
            if structure_id:
                _sr = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob",
                           {"id": structure_id})
                try:
                    import json as _json
                    _sb = _json.loads(_sr[0]) if _sr and _sr[0] else {}
                except (TypeError, ValueError):
                    _sb = {}
                if isinstance(_sb, dict) and _sb.get("charter_subcategory"):
                    sub = str(_sb["charter_subcategory"])
            role = b.get("room_role") if isinstance(b.get("room_role"), str) else None
            fb = _room_style(room_name or "", sub, z, role)
            st = {**(st or {}), "floor": fb.get("floor"), "wall": fb.get("wall")}
        except Exception:
            return None
    floor = FLOOR_WORDS.get(st.get("floor"))
    if not floor:
        return None
    wall = (KIT_WALL_WORDS.get(st.get("kit")) if st.get("kit") in KIT_WALL_WORDS
            else WALL_WORDS.get(st.get("wall")))
    return {"floor": floor, "wall": wall}


# How the player last arrived in a room. Written by /api/room/travel, read by
# build_scene_context, and the one-shot entry reaction is popped by /api/room.
_arrival = {
    "room_id": None,
    "minute": None,  # game clock minutes at entry
    "reaction_pending": False,
    "accost_pending": False,
}

# One confrontation per roof per visit-window: wandering room to room inside
# a house must not restart the scolding — unless the offense escalates
# (hall -> bedchamber) or enough game time passes that a return is a NEW visit.
_confrontations = {}  # structure_id -> {"abs_minute": int, "severity": int}
_SEVERITY = {"home": 1, "bedroom": 2}
CONFRONT_COOLDOWN_MIN = 360


def should_confront(structure_id, kind, abs_minute):
    sev = _SEVERITY.get(kind, 1)
    rec = _confrontations.get(structure_id)
    if rec and abs_minute - rec["abs_minute"] < CONFRONT_COOLDOWN_MIN and sev <= rec["severity"]:
        return False
    _confrontations[structure_id] = {"abs_minute": abs_minute, "severity": sev}
    return True


def abs_minute(scene):
    """Absolute game minutes (date-aware) for cooldown arithmetic."""
    days = scene["date"].toordinal() if scene.get("date") else 0
    return days * 1440 + (scene.get("minute") or 0)


def note_arrival(room_id, minute):
    """The player just walked (unannounced) into `room_id`."""
    _arrival["room_id"] = room_id
    _arrival["minute"] = minute
    _arrival["reaction_pending"] = True
    _arrival["accost_pending"] = True


def pop_entry_reaction(room_id):
    """True exactly once after an arrival in this room — /api/room consumes it."""
    if _arrival["reaction_pending"] and _arrival["room_id"] == room_id:
        _arrival["reaction_pending"] = False
        return True
    return False


def pop_accost_roll(room_id):
    """True exactly once after an arrival in this room — the room-entry
    accost die (idle_engine.accost_on_entry) is rolled at most once per
    entry, and consumed whether or not it fires: standing in a room must
    never earn a sudden accost minutes after the door."""
    if _arrival["accost_pending"] and _arrival["room_id"] == room_id:
        _arrival["accost_pending"] = False
        return True
    return False


def _one(conn, query, params=None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _all(conn, query, params=None):
    res = conn.execute(query, params or {})
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    return rows


def outdoor_place_kind(conn, room_id, room_type=None, room_blob=None):
    """'town' | 'village' | 'grounds' for an outdoor street/grounds node
    (LocationNode whose type is neither 'Room' nor 'Structure'), else None."""
    if not room_id:
        return None
    if room_type is None:
        row = _one(conn, "MATCH (l:LocationNode {id: $rid}) RETURN l.type, l.blob",
                   {"rid": room_id})
        if not row:
            return None
        room_type = row[0]
        if room_blob is None and row[1]:
            try:
                import json as _json
                room_blob = _json.loads(row[1]) if isinstance(row[1], str) else row[1]
            except (TypeError, ValueError):
                room_blob = {}
    if not room_type or room_type in ("Room", "Structure"):
        return None
    if room_type == "Fortification":
        return "grounds"
    if room_type in ("Village", "Hamlet"):
        return "village"
    if isinstance(room_blob, dict):
        if str(room_blob.get("kind") or "").strip().lower() in ("village", "hamlet"):
            return "village"
    try:
        from db.generate_on_demand import load_cached_layout
        if (load_cached_layout(room_id) or {}).get("kind") == "castle_grounds":
            return "grounds"
    except Exception:
        pass
    return "town"


def time_phase(minute, date=None, outdoor_kind=None):
    """The hour in words, for the dialogue model.

    With a DATE the words follow the season (the room-lighting epic): a
    midwinter half past four is already after dark and the household still
    up, a midsummer nine o'clock is still dusk. Without one, the old fixed
    ladder — so a caller that has no date reads exactly as it always did.
    The thresholds are world_clock's own (sun_times / rising / bedtime), so
    what a soul is told matches whether the candles are lit."""
    if date is None:
        return _time_phase_fixed(minute)
    import world_clock
    m = int(minute) % 1440
    st = world_clock.sun_times(date)
    rise, bed = world_clock.rising(date), world_clock.bedtime(date)
    if m < st["civil_dawn"]:
        if m >= rise:
            return "the dark before dawn, the household up by candlelight"
        return "the dead of night"
    if m < st["sunrise"] + 60:
        return "dawn, first light"
    if m < 11 * 60:
        return "morning"
    if m < 14 * 60:
        return "midday"
    if m < min(st["sunset"] - 60, 17 * 60):
        return "afternoon"
    if m < st["sunset"] - 60:
        return "evening"
    if m < st["sunset"]:
        return "evening, the sun low" if m >= 17 * 60 else             "late afternoon, the sun low"
    if m < st["civil_dusk"]:
        return "dusk, growing dark"
    if m < bed:
        if outdoor_kind == "town":
            return "evening, after dark, the town not yet abed"
        if outdoor_kind == "village":
            return "evening, after dark, the village not yet abed"
        return "evening, after dark, the household still up"
    return "night, long after decent visiting hours"


def _time_phase_fixed(minute):
    h = (minute // 60) % 24
    if h < 5:
        return "the dead of night"
    if h < 7:
        return "dawn, first light"
    if h < 11:
        return "morning"
    if h < 14:
        return "midday"
    if h < 17:
        return "afternoon"
    if h < 20:
        return "evening"
    if h < 22:
        return "dusk, growing dark"
    return "night, long after decent visiting hours"


def clock_str(minute):
    h = (minute // 60) % 24
    m = minute % 60
    ampm = "AM" if h < 12 else "PM"
    dh = h % 12 or 12
    return f"{dh}:{m:02d} {ampm}"


def build_scene_context(conn, player, character_locations):
    """
    Everything social about WHERE the player currently stands:
    room, building, whose home it is, whose bed is in it, what hour it is,
    and whether the player's presence amounts to an intrusion.
    Cheap (a handful of graph lookups); safe to call per dialogue turn.
    """
    room_id = character_locations.get(player["id"])
    scene = {
        "room_id": room_id,
        "room_name": None,
        "room_type": None,
        "is_outdoors": False,
        "outdoor_kind": None,
        "structure_id": None,
        "structure_name": None,
        "settlement_id": None,
        "settlement_name": None,
        "spectacle": None,
        "is_public_building": False,
        "is_private_home": False,
        "is_private_room": False,
        "residents": [],          # [{id, name}] who sleep under this roof
        "room_sleepers": [],      # [{id, name}] whose bed is in THIS room
        "objects": [],            # notable furniture/fixtures in the room (the NPC's "eyes")
        "rooms_here": [],         # when standing on a Structure: its rooms, by name
        "player_is_resident": False,
        "minute": 0,
        "date": None,
        "intrusion": None,        # None | 'home' | 'bedroom'
        "arrived_uninvited": False,
        "company_cids": set(),    # cids walking with the lord or here on his trip
        "road_role": None,        # 'camp' | 'column' when the room is the road's
        "journey": None,          # {to_name, from_name, day, days} while travelling
        "fabric": None,           # {floor, wall} words for a roofed room (room_fabric)
    }
    if room_id is None:
        # An unplaced player (pre-boot-doctor edge case): an honest empty
        # scene beats a literal room guess.
        return scene

    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if row:
        scene["date"], scene["minute"] = row[0], row[1] or 0

    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $rid}) RETURN l.name, l.type, l.blob",
        {"rid": room_id},
    )
    if not row:
        return scene
    scene["room_name"], scene["room_type"] = row[0] or "a room", row[1]

    # The NPC's "eyes": the notable fixtures that stand in this room — a hearth
    # to stoke, a table to set a cup on, a window to gaze from. These are the
    # AssetPoint children of the room; deduped (five identical chairs read as
    # "chairs" once) and lowercased for natural prose. Room-level and stable, so
    # everyone present sees the same furniture.
    seen_obj = set()
    for orow in _all(
        conn,
        "MATCH (:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' AND a.name IS NOT NULL RETURN a.name",
        {"rid": room_id},
    ):
        nm = (orow[0] or "").strip()
        key = nm.lower()
        if nm and key not in seen_obj:
            seen_obj.add(key)
            scene["objects"].append(nm)

    # The travel epic's rooms: the night camp and the riding column. Ground
    # the LLM in road life instead of castle etiquette (travel epic M5).
    _room_blob = {}
    try:
        import json as _json
        _room_blob = (_json.loads(row[2]) or {}) if row[2] else {}
        if not isinstance(_room_blob, dict):
            _room_blob = {}
        role = _room_blob.get("room_role")
    except (TypeError, ValueError, AttributeError):
        role = None
        _room_blob = {}
    # "wild" (an open-air scene in open country) and "hall" (a landmark
    # dwelling's one day room, which its household also sleeps in) change how
    # the place is put to the model below (Open Country).
    scene["room_role"] = role
    # "deck": the ship of a sea voyage (take ship, 11-13) - a journey room too.
    if role in ("camp", "column", "deck"):
        scene["road_role"] = role
        try:
            from db.schedule_model import _journey_of
            j = _journey_of(conn, player["id"])
            if j:
                names = {}
                for key in ("from", "to"):
                    r2 = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                              {"id": j.get(key)})
                    names[key] = r2[0] if r2 else None
                scene["journey"] = {
                    "to_name": names["to"], "from_name": names["from"],
                    "day": int(j.get("leg_index", 0)) + 1,
                    "days": max(1, len(j.get("itinerary") or [])),
                    # foot | horse | carriage (travel_api); None when the
                    # journey never said — the column's body line reads it.
                    "mode": j.get("mode"),
                }
                # Held at a toll bar (Atlas phase 4b): {kind, name, key,
                # keeper} while the player's journey waits on the toll.
                if j.get("is_player"):
                    import travel_api as _ta_halt
                    _halt = _ta_halt.toll_halt(j)
                    if _halt:
                        scene["journey"]["halt"] = _halt
        except Exception:
            pass

    if scene["room_type"] != "Room":
        # NOT EVERYTHING THAT IS NOT A ROOM IS OUTDOORS.
        #
        # This branch treated "not a Room node" as "standing in the open", and
        # then printed the node's raw generated name. Standing on a Structure
        # (a keep whose interior has not been walked into yet — interiors are
        # LAZY) therefore rendered as the self-contradicting
        #     "- Location: outdoors, in Keep [1]."
        # and returned early, skipping the settlement parent, the residents,
        # the sleepers and every privacy/intrusion flag. A whole castle came
        # through as one wrong line.
        #
        # A Structure is a BUILDING: inside it, with a name worth printing.
        # Anything else (settlement, grounds, road) really is the open air.
        if scene["room_type"] == "Structure":
            scene["is_outdoors"] = False
            scene["structure_id"] = scene["room_id"]
            scene["structure_name"] = scene["room_name"]
            # The settlement this building stands in, so the line can say
            # where in the world it is rather than just naming the keep.
            parent = _one(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->"
                "(s:LocationNode {id: $sid}) RETURN p.id, p.name, p.type",
                {"sid": scene["room_id"]})
            if parent:
                scene["settlement_id"], scene["settlement_name"] = parent[0], parent[1]
            # Its rooms ARE its furniture at this zoom: a soul standing in the
            # keep can speak of the hall and the chapel, and [go to <place>]
            # resolves against exactly these names.
            for rrow in _all(
                conn,
                "MATCH (:LocationNode {id: $sid})-[:CONTAINS]->"
                "(r:LocationNode) WHERE r.type = 'Room' AND r.name IS NOT NULL "
                "RETURN r.name", {"sid": scene["room_id"]}):
                nm = (rrow[0] or "").strip()
                if nm and nm.lower() not in seen_obj:
                    seen_obj.add(nm.lower())
                    scene["rooms_here"].append(nm)
            scene["spectacle"] = _active_spectacle(conn, scene)
            return scene
        scene["is_outdoors"] = True
        scene["outdoor_kind"] = outdoor_place_kind(
            conn, room_id, room_type=scene["room_type"], room_blob=_room_blob)
        scene["settlement_id"] = room_id
        scene["settlement_name"] = scene["room_name"]
        scene["spectacle"] = _active_spectacle(conn, scene)
        return scene

    row = _one(
        conn,
        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) "
        "WHERE s.type <> 'Room' RETURN s.id, s.name, s.type",
        {"rid": room_id},
    )
    if row:
        scene["structure_id"], scene["structure_name"] = row[0], row[1] or "a building"
        parent = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
            "RETURN p.id, p.name, p.type",
            {"sid": scene["structure_id"]},
        )
        if parent:
            scene["settlement_id"], scene["settlement_name"] = parent[0], parent[1]

    # WHAT THE ROOM IS MADE OF (grounding): its stored floor and walls, for a
    # roofed room only (room_fabric). Never on the road or in open country.
    scene["fabric"] = None
    if not scene.get("road_role") and role != "wild":
        try:
            scene["fabric"] = room_fabric(
                conn, room_id, scene["room_name"], _room_blob,
                scene["structure_id"], scene["structure_name"])
        except Exception as _fbx:
            print(f"[scene] room fabric skipped: {_fbx}")
            scene["fabric"] = None

    # OPEN COUNTRY: the open ground of a landmark (a lighthouse, a cabin) is a
    # room of the landmark's own Structure, beside the building's rooms; a
    # bare point's scene has no other room. The location line says which.
    if scene.get("room_role") == "wild" and scene["structure_id"]:
        _n = _one(conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' RETURN count(r)", {"sid": scene["structure_id"]})
        scene["wild_building"] = bool(_n and _n[0] and _n[0] > 1)

    # Whose roof? — everyone assigned a bed in any room of this structure.
    if scene["structure_id"]:
        from db.ages import is_infant as _is_inf_sc
        _sdate = scene.get("date")
        for cid, cname, rid, cdob in _all(
            conn,
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)"
            "<-[:CONTAINS]-(s:LocationNode {id: $sid}) "
            "RETURN c.id, c.name, r.id, c.dob",
            {"sid": scene["structure_id"]},
        ):
            _cage = (_sdate.year - cdob.year - ((_sdate.month, _sdate.day) < (cdob.month, cdob.day))
                     if (_sdate and cdob) else None)
            _ent = {"id": cid, "name": cname, "infant": _is_inf_sc(_cage)}
            scene["residents"].append(_ent)
            if rid == room_id:
                scene["room_sleepers"].append(_ent)
            if cid == player["id"]:
                scene["player_is_resident"] = True

    name_for_kind = f"{scene['structure_name'] or ''} {scene['room_name'] or ''}"
    scene["is_public_building"] = bool(PUBLIC_BUILDING_RE.search(scene["structure_name"] or ""))
    # A building with beds that isn't a public house reads as somebody's home.
    scene["is_private_home"] = bool(scene["residents"]) and not scene["is_public_building"]
    scene["is_private_room"] = bool(scene["room_sleepers"]) or bool(
        PRIVATE_ROOM_RE.search(scene["room_name"] or "")
    )
    # A cottage's one room is where its household lives AND sleeps: calling at
    # a fisher's shack is coming into his house, not into a bedchamber (the
    # smoke's fisher met every visit as a shocking violation of his bed).
    # A castle's loft (db/castle_lofts) is a store under the roof, nobody's bed;
    # an inn's sleeping loft carries another role and stays private.
    if scene.get("room_role") in ("hall", "loft"):
        scene["is_private_room"] = False
    # Keeps/castles are the lord's household, not a commoner cottage — still a
    # home, but barging into its HALL is court business, its SOLAR an offense.
    if not scene["is_private_home"] and HOME_BUILDING_RE.search(name_for_kind):
        scene["is_private_home"] = not scene["is_public_building"]
    # Open ground has no roof: the quarrymen's bedrolls by the face do not make
    # the open air anybody's home, and walking up is no intrusion. (After the
    # name test above, which must not make a home of a camp by its name.)
    if scene.get("room_role") == "wild":
        scene["is_private_home"] = False
        scene["is_private_room"] = False
    # Nor is an EMPTY landmark anybody's home today: the witch's hut, the
    # smugglers' cove and the bandits' den stand furnished and unpeopled
    # (Open Country; epic 3 gives them people). "Hut" in the name made a home of
    # it, and a companion was told a household was reacting to the intrusion.
    elif scene["is_private_home"] and not scene["residents"] and scene["structure_id"]:
        _srow = _one(conn, "MATCH (s:LocationNode {id: $sid}) RETURN s.blob",
                     {"sid": scene["structure_id"]})
        try:
            import json as _json
            from db import open_country as _oc
            _sblob = _json.loads(_srow[0]) if _srow and _srow[0] else {}
            if _oc.is_unpeopled(_sblob, scene["structure_name"]):
                scene["is_private_home"] = False
        except (TypeError, ValueError, ImportError):
            pass

    # Under your own roof you are never an intruder: your bed, your family's
    # roof, or the seat of a title you hold.
    if scene["is_private_home"] and not scene["player_is_resident"] and scene["structure_id"]:
        scene["player_is_resident"] = _player_owns(
            conn, player["id"], scene["structure_id"], scene["residents"]
        )

    if scene["is_private_home"] and not scene["player_is_resident"]:
        scene["intrusion"] = "bedroom" if scene["is_private_room"] else "home"
        scene["arrived_uninvited"] = _arrival["room_id"] == room_id
        scene["company_cids"] = _company_cids_here(
            conn, player["id"], room_id, scene["structure_id"],
            {r["id"] for r in scene["residents"]}, character_locations,
        )

    scene["spectacle"] = _active_spectacle(conn, scene)
    _dt = scene.get("date")
    _bd = _recent_books_discovery(conn, now_day=(_dt.date() if hasattr(_dt, "date") else _dt).toordinal() if _dt else None) if not (scene.get("road_role") or scene.get("room_role") == "wild") else None
    scene["books_discovery"] = ({"line": _bd["line"], "room_match": _is_books_room(conn, scene.get("room_id")),
                                 "officers": _books_officer_cids(conn, tid=_bd["tid"])} if _bd else None)
    return scene


_SPECTACLE_PRIO = {"hang": 0, "flog": 1, "pillory": 2, "stocks": 3}
_SPECTACLE_PHRASES = {"stocks": "set in the stocks", "pillory": "set in the pillory",
                      "flog": "brought to the lash", "hang": "led to the gallows"}


def _active_spectacle(conn, scene):
    if not conn or not isinstance(scene, dict) or scene.get("road_role") or scene.get("room_role") == "wild":
        return None
    place_id, now_min = scene.get("settlement_id") or scene.get("room_id"), abs_minute(scene)
    if not (place_id and now_min > 0):
        return None
    try:
        from db import public_justice as pj
        live = [s for s in pj.street_view(conn, place_id, now_min) if pj._is_held_now(s, now_min)]
        live.sort(key=lambda s: (_SPECTACLE_PRIO.get("hang" if s["doom"] == "hang" else s.get("prop_kind"), 9), s["start"], s["id"]))
        for s in live:
            subj = s.get("subject") or ""
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, coalesce(c.is_dead, false)", {"id": subj}) if subj else None
            if row and bool(row[1]):
                continue
            return {"subject_id": subj, "subject_name": (row[0] if row and row[0] else "A prisoner"),
                    "kind": "hang" if s["doom"] == "hang" else (s.get("prop_kind") or s["doom"]),
                    "place_name": s.get("town_name") or scene.get("settlement_name") or ""}
    except Exception:
        pass
    return None


def spectacle_line(scene, npc=None):
    sp = (scene or {}).get("spectacle")
    phrase = _SPECTACLE_PHRASES.get(sp.get("kind") or "") if isinstance(sp, dict) else ""
    if not phrase:
        return ""
    who = "You are" if (npc and npc.get("id") and npc.get("id") == sp.get("subject_id")) else f"{str(sp.get('subject_name') or 'A prisoner').strip()} is"
    place = str(sp.get("place_name") or "").strip()
    line = f"- Public justice: {who} currently {phrase} on the green{f' in {place}' if place else ''} today."
    if len(line) > 140:
        line = f"- Public justice: {who} currently {phrase} on the green today."
    return (line[:139].rstrip() + ".") if len(line) > 140 else line


_BOOKS_ROOMS = frozenset(("council", "counting", "steward_room"))


def _is_books_room(conn, room_id):
    row = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.name, r.blob ORDER BY r.id LIMIT 1", {"rid": str(room_id)}) if (conn and room_id) else None
    if not row: return False
    if any(w in str(row[0] or "").lower() for w in ("council", "counting")): return True
    try:
        from db import keys as _k_bk
        b = _k_bk._blob(row[1])
        return b.get("room_role") in _BOOKS_ROOMS or b.get("plan_key") in _BOOKS_ROOMS
    except Exception:
        return False


def _books_officer_cids(conn, tid=""):
    out = set()
    try:
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        pid = str(prow[0]) if prow and prow[0] else ""
        if not pid: return out
        toks = {"steward", "chancellor", "spymaster"}
        for cid, roles in _all(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                                     "AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles", {"p": pid}):
            if any(str(r).strip().lower() in toks for r in (roles or ())):
                out.add(str(cid))
        if tid and _one(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid, "t": str(tid)}):
            from db import finance_engine as _fe_bk
            scid = str(((_fe_bk._load_state(conn).get("steward") or {}).get(str(tid)) or {}).get("cid") or "")
            if scid and scid != pid: out.add(scid)
    except Exception:
        pass
    return out


def _recent_books_discovery(conn, now_day=None):
    try:
        from db import cooked_books as _cb_bk, finance_audit as _fa_bk, finance_model as _fm_bk
        raw = _cb_bk._load_books_state(conn) if conn else None
        if not isinstance(raw, dict): return None
        today = int(now_day) if now_day is not None else _fa_bk._today_ord(conn)
        cands = [((int(e.get("day") or 0), i), e) for i, e in enumerate(raw.get("discovered_recent") or ())
                 if isinstance(e, dict) and e.get("kind") in ("chest_shortfall", "hidden_tally") and 0 <= today - int(e.get("day") or 0) <= 7]
        if not cands: return None
        best = max(cands, key=lambda t: t[0])[1]
        amt = _fm_bk.fmt_lsd(int(best.get("amount_d") or 0)) if int(best.get("amount_d") or 0) > 0 else ""
        line = (f"- Accounts: A recent count found the treasury chest {amt + ' ' if amt else ''}short of the written ledger."
                if best.get("kind") == "chest_shortfall" else
                (f"- Accounts: A secret tally book was recently uncovered showing {amt} skimmed from the renders."
                 if amt else "- Accounts: A secret tally book was recently uncovered contradicting the official accounts."))
        return {"line": (line[:139].rstrip(" ,;:-") + ".") if len(line) > 140 else line, "tid": str(best.get("tid") or "")}
    except Exception:
        return None


def books_discovery_line(conn, room_id, participant_cids=(), now_day=None):
    """Compact 1-sentence grounding (<=140 chars) for a recent (<=7d) chest shortfall or hidden tally."""
    disc = _recent_books_discovery(conn, now_day=now_day)
    if not disc: return ""
    if _is_books_room(conn, room_id) or ({str(c) for c in (participant_cids or ()) if c} & _books_officer_cids(conn, tid=disc["tid"])):
        return disc["line"]
    return ""


def _walkers_with_player():
    """Souls walking WITH the player right now — following at his heels or
    leading him in (idle_engine.player_tails / player_leaders)."""
    try:
        from db import idle_engine as _ie
        return set(_ie.player_tails() or ()) | set(_ie.player_leaders() or ())
    except Exception:
        return set()


def _company_cids_here(conn, player_id, room_id, structure_id, resident_ids,
                       character_locations):
    """Souls in `room_id` who are the lord's own company (2026-11-15): walking
    with him now (tail/lead), or arrived with him on the trip that ended at
    this place (journey_runtime.last_trip_company, at liberty). A resident at
    home under her own roof without a live walk-in is a host, not his
    travelling guest."""
    out = set(_walkers_with_player())
    out.discard(player_id)
    try:
        from db.journey_runtime import (
            _place_above,
            company_at_liberty,
            last_trip_company,
        )
        to_id, cids = last_trip_company(conn)
        if to_id and cids:
            here = _place_above(conn, structure_id or room_id) or structure_id or room_id
            dest = _place_above(conn, to_id) or to_id
            if here and here == dest:
                locs = character_locations or {}
                for cid in company_at_liberty(conn, cids):
                    if (
                        cid
                        and cid != player_id
                        and cid not in resident_ids
                        and (cid not in locs or locs.get(cid) == room_id)
                    ):
                        out.add(cid)
    except Exception:
        pass
    return out


def intrusion_for(scene, npc=None):
    """Effective intrusion kind ('home' | 'bedroom' | None) when speaking with
    `npc` (2026-11-15). Suppressed for the lord's own company — she walked in
    with him rather than being walked in on — while residents and unattached
    bystanders still see the intrusion as before."""
    kind = scene.get("intrusion")
    if not kind or scene.get("player_is_resident"):
        return None
    if npc is None:
        return kind
    nid = npc.get("id")
    if not nid:
        return kind
    if nid in _walkers_with_player() or nid in (scene.get("company_cids") or ()):
        return None
    return kind


# (player_id, structure_id) -> (wall_time, answer) for the family/seat half of
# _player_owns. Kinship and titles do not change within a visit; the bed half
# is re-read every call because a bed can be assigned mid-stay.
_OWNS_MEMO = {}
_OWNS_TTL_S = 120.0


def _player_owns(conn, player_id, structure_id, residents):
    """Is this roof the player's own — their bed, their family, or their seat?"""
    row = _one(
        conn,
        "MATCH (c:Character {id: $pid})-[:SLEEPS_AT]->(r:LocationNode)"
        "<-[:CONTAINS]-(s:LocationNode {id: $sid}) RETURN r.id",
        {"pid": player_id, "sid": structure_id},
    )
    if row:
        return True
    import time as _t
    key = (player_id, structure_id)
    hit = _OWNS_MEMO.get(key)
    if hit and _t.time() - hit[0] < _OWNS_TTL_S:
        return hit[1]
    ans = _family_or_seat(conn, player_id, structure_id, residents)
    _OWNS_MEMO[key] = (_t.time(), ans)
    return ans


def _family_or_seat(conn, player_id, structure_id, residents):
    # THE FAMILY, AS A SET (2026-09-27). This was one query PER RESIDENT, each
    # with five correlated EXISTS subqueries — ~60 of them per dialogue turn at
    # any keep the player does not sleep in, all queued behind the idle pulse
    # on the one shared connection: the playtest's 'voice+scene' went 0.01s at
    # home to 18s at a visited castle. Kuzu's correlated EXISTS is unreliable
    # besides (AGENTS.md). Three plain undirected lookups and a Python
    # intersection answer the same question.
    kin = set()
    for rel in ("MARRIED_TO", "IS_PARENT_OF", "IS_CHILD_OF"):
        for r in _all(conn,
                      f"MATCH (a:Character {{id: $pid}})-[:{rel}]-(k:Character) "
                      "RETURN k.id", {"pid": player_id}):
            kin.add(r[0])
    if kin & {r["id"] for r in residents}:
        return True
    row = _one(
        conn,
        "MATCH (c:Character {id: $pid})-[:HOLDS_TITLE]->(:TitleNode)"
        "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
        "WHERE cap.id = $sid OR EXISTS { MATCH (cap)-[:CONTAINS]->(s:LocationNode {id: $sid}) } "
        "RETURN cap.id",
        {"pid": player_id, "sid": structure_id},
    )
    return bool(row)


def _rank_of(char):
    titles = char.get("titles") or []
    if titles:
        return f"{char['name']}, who holds {', '.join(titles)}"
    if char.get("is_noble"):
        return f"{char['name']}, a noble"
    return f"{char['name']}, a commoner"


def scene_prompt_block(scene, player, npc=None, include_time=True):
    """
    Render the scene as a prompt section. When `npc` is given the block is
    written for THAT character's point of view (is this their roof, their
    bedchamber?); otherwise it is neutral (bidding / director passes).

    `include_time=False` omits the live clock line so the block is stable for a
    whole conversation (the dialogue path renders the clock separately in its
    volatile per-turn message, for KV-cache reuse).
    """
    import dialogue_dynamic_ext as ddx
    lines = [ddx.DYN_SCENE_HEADER]

    def _the(name):
        """"the Keep" from a generated structure name.

        Two jobs. The article comes from db.council_session.the (which strips a
        leading "The " so "the The Great Hall" cannot happen), and the trailing
        " [1]" that generate_on_demand mints into every Structure name is
        dropped — it is a uniquifier for the graph, and reading "Keep [1]" back
        to a soul as the name of her home was pure machinery on the page.
        """
        n = str(name or "").strip()
        n = re.sub(r"\s*\[\d+\]\s*$", "", n)
        try:
            from db.council_session import the as _strip_the
            n = _strip_the(n)
        except Exception:
            pass
        return f"the {n}" if n else "somewhere"

    where = scene["room_name"] or "somewhere"
    # The travel epic's rooms are typed Room so the presence chain holds, but
    # they are open country: the room lines below ("the On the Road of On the
    # Road", "bare walls and floor") contradicted the ON THE ROAD block and
    # the model kept the soul indoors, glancing at doors (playtest 2026-09-22).
    # The road speaks for the location here; the block further down says how.
    if scene.get("road_role"):
        jr = scene.get("journey") or {}
        _dest = jr.get("to_name")
        if scene["road_role"] == "camp":
            lines.append(ddx.fill(ddx.DYN_SCENE_LOC_CAMP,
                                  dest=(f" to {_dest}" if _dest else "")))
        elif scene["road_role"] == "deck":
            lines.append(ddx.fill(ddx.DYN_SCENE_LOC_DECK,
                                  dest=(f", bound for {_dest}" if _dest else "")))
        elif jr.get("halt"):
            # Halted at a toll bar (Atlas phase 4b).
            _h = jr["halt"]
            _hd = _dest or "the road's end"
            if _h.get("kind") == "bridge":
                lines.append(ddx.fill(ddx.DYN_SCENE_LOC_BRIDGE,
                                      name=_h.get('name'), dest=_hd))
            elif _h.get("kind") == "ferry":
                # (PLAN_CT2 X1) a ferry's fare: the road meets a river too wide to bridge
                lines.append(ddx.fill(ddx.DYN_SCENE_LOC_FERRY,
                                      name=_h.get('name'), dest=_hd))
            elif _h.get("kind") == "road":
                lines.append(ddx.fill(ddx.DYN_SCENE_LOC_KINGSROAD,
                                      name=_h.get('name'), dest=_hd))
            else:
                lines.append(ddx.fill(ddx.DYN_SCENE_LOC_PASS,
                                      name=_h.get('name'), dest=_hd))
        else:
            lines.append(ddx.fill(ddx.DYN_SCENE_LOC_HIGHWAY,
                                  dest=(f" to {_dest}" if _dest else "")))
    elif scene.get("room_role") == "wild":
        # OPEN COUNTRY: a point's scene is named for its point ("Tonsea
        # Riverbank"), and so is its one open-air room, so the building line
        # below came out as "the Tonsea Riverbank of Tonsea Riverbank, in Tonsea
        # Riverbank". Say where it is, and that it is open ground.
        _here = scene["structure_name"] or where
        _near = scene["settlement_name"]
        if scene.get("wild_building"):
            # a landmark's own ground: the building stands right here
            lines.append(ddx.fill(
                ddx.DYN_SCENE_LOC_WILD_BUILDING, here=_the(_here),
                near=(f", in the open country of {_near}" if _near and _near != _here else ""),
                here_cap=_the(_here)[0].upper() + _the(_here)[1:]))
        elif _near and _near != _here:
            lines.append(ddx.fill(ddx.DYN_SCENE_LOC_WILD_NEAR,
                                  here=_the(_here), near=_near))
        else:
            lines.append(ddx.fill(ddx.DYN_SCENE_LOC_WILD_PLAIN, here=_here))
    elif scene["is_outdoors"]:
        lines.append(ddx.fill(ddx.DYN_SCENE_LOC_OUTDOORS, where=where))
    else:
        if scene.get("room_type") == "Structure":
            # Standing in the building itself rather than in one of its rooms.
            # Say so plainly instead of the old "outdoors, in Keep [1]".
            _loc = ddx.fill(
                ddx.DYN_SCENE_LOC_INSIDE, building=_the(where),
                settlement=(f", in {scene['settlement_name']}" if scene["settlement_name"] else ""))
        elif scene["structure_name"] and (where or "").lower() in scene["structure_name"].lower():
            # A one-room landmark's room repeats its building's name ("Shack" of
            # "Fishing Shack"): name the building once.
            _loc = ddx.fill(
                ddx.DYN_SCENE_LOC_INSIDE, building=_the(scene['structure_name']),
                settlement=(f", in {scene['settlement_name']}" if scene["settlement_name"] else ""))
        elif scene["structure_name"]:
            _loc = ddx.fill(
                ddx.DYN_SCENE_LOC_ROOM_OF, room=room_phrase(where),
                structure=scene['structure_name'],
                settlement=(f", in {scene['settlement_name']}" if scene["settlement_name"] else ""))
        else:
            _loc = ddx.fill(ddx.DYN_SCENE_LOC_PLAIN, where=where)
        # A PLACE SHE IS IN (grounding, 2026-11-10): "Come to your solar," said
        # in the solar. The line named the room; nothing said she stood in it.
        # Only on a soul's own block (the neutral bid / director block is no
        # one's point of view), and never on the road or in open country
        # (the branches above), where there is no room.
        if npc is not None:
            _loc += " " + ddx.DYN_SCENE_LOC_IN_IT
        lines.append(_loc)
        # ...and what it is made of: the floor the player can see, the walls
        # (room_fabric: a roofed room only; an open-air room's body line
        # already says it is under the sky).
        _fab = scene.get("fabric") or {}
        if _fab.get("floor"):
            if _fab.get("wall"):
                lines.append(ddx.fill(ddx.DYN_SCENE_UNDERFOOT,
                                      floor=_fab["floor"], wall=_fab["wall"]))
            else:
                lines.append(ddx.fill(ddx.DYN_SCENE_UNDERFOOT_FLOOR,
                                      floor=_fab["floor"]))
        if str(scene.get("room_role") or "").strip().lower() in ("cell", "gaol", "dungeon"):
            lines.append(ddx.DYN_SCENE_LOC_CELL_NOTE)

    _open_street = bool(scene.get("is_outdoors") and not scene.get("road_role")
                        and scene.get("room_role") != "wild")
    if scene.get("road_role") == "column" and (scene.get("journey") or {}).get("halt"):
        lines.append(ddx.DYN_SCENE_AROUND_COLUMN_HALT)
    elif scene.get("road_role") == "column":
        lines.append(ddx.DYN_SCENE_AROUND_COLUMN)
    elif scene.get("road_role") == "deck":
        lines.append(ddx.DYN_SCENE_AROUND_DECK)
    elif scene.get("objects"):
        obj_list = ", ".join(o.lower() for o in scene["objects"][:8])
        lines.append(ddx.fill(
            ddx.DYN_SCENE_OBJECTS_OPEN if _open_street else ddx.DYN_SCENE_OBJECTS,
            objects=obj_list))
    elif not scene.get("rooms_here"):
        # SAY SO WHEN THERE IS NOTHING. The bracket vocabulary tells the model
        # to "name a furnishing from 'Here in the room you can see' EXACTLY as
        # listed" — so when that list is absent altogether it was advertising a
        # list that did not exist, and inviting an invented bench.
        lines.append(ddx.DYN_SCENE_OBJECTS_OPEN_NONE if _open_street
                     else ddx.DYN_SCENE_NO_OBJECTS)
    if scene.get("rooms_here"):
        lines.append(ddx.fill(ddx.DYN_SCENE_ROOMS_HERE,
                              rooms=", ".join(scene["rooms_here"][:10])))

    if include_time:
        lines.append(ddx.fill(
            ddx.DYN_SCENE_TIME, clock=clock_str(scene['minute']),
            phase=time_phase(scene['minute'], scene.get('date'),
                             outdoor_kind=(scene.get('outdoor_kind')
                                           if _open_street else None))))

    if scene.get("road_role"):
        jr = scene.get("journey") or {}
        leg = (f"day {jr.get('day')} of {jr.get('days')} on the road to {jr.get('to_name')}"
               if jr.get("to_name") else "on the road, far from any court")
        if scene["road_role"] == "camp":
            lines.append(ddx.fill(ddx.DYN_SCENE_ROAD_CAMP, leg=leg))
        elif scene["road_role"] == "deck":
            # HOW FAR ALONG, AS FACTS (live smoke 11-13): "day 1 of 8" was read as eight
            # days already sailed ("since we have sailed these eight days"). Say what is
            # behind and what is ahead outright; the grounding rule: the fact, not a rewording.
            try:
                _sd, _sn = int(jr.get("day") or 1), int(jr.get("days") or 1)
            except (TypeError, ValueError):
                _sd, _sn = 1, 1
            _sn = max(_sn, _sd, 1)
            _behind = ("the ship has only just put out and no day of the voyage is yet behind you"
                       if _sd <= 1 else
                       f"{_sd - 1} day{'s' if _sd - 1 != 1 else ''} of the voyage "
                       f"{'are' if _sd - 1 != 1 else 'is'} behind you")
            _ahead = ("landfall is expected before this day ends" if _sd >= _sn else
                      f"{_sn - _sd} more day{'s' if _sn - _sd != 1 else ''} of sailing "
                      f"lie{'' if _sn - _sd != 1 else 's'} ahead after today")
            _sleg = (f"bound for {jr.get('to_name')}, a voyage of {_sn} day{'s' if _sn != 1 else ''} "
                     f"in all: {_behind}, and {_ahead}"
                     if jr.get("to_name") else "out of sight of any court")
            lines.append(ddx.fill(ddx.DYN_SCENE_SEA_DECK, leg=_sleg))
        elif jr.get("halt"):
            # Halted at a toll bar (Atlas phase 4b): the column is NOT riding,
            # and this block is read by the keeper on foot as well as the
            # riders, so it says where each of them is.
            lines.append(ddx.fill(ddx.DYN_SCENE_ROAD_HALT, leg=leg))
        else:
            lines.append(ddx.fill(ddx.DYN_SCENE_ROAD_RIDING, leg=leg))

    # OI-3711: never leak the lord's name or home ownership into a masked
    # victim's prompt (name_knowledge.mask_identity).
    _masked = False
    if npc is not None and isinstance(player, dict):
        _obs_id, _pid = npc.get("id"), player.get("id")
        if _obs_id and _pid:
            try:
                from db import name_knowledge as _nk_sc
                _masked = bool(_nk_sc.is_masked(_obs_id, _pid))
            except Exception:
                _masked = False

    res_names = [r["name"] for r in scene["residents"]]
    slp_names = [f"infant {s['name']}" if s.get("infant") else s["name"]
                 for s in scene["room_sleepers"]]
    from db import prompt_hygiene as _ph_sc
    _is_hall_room = _ph_sc.is_public_hall_room(
        scene.get("room_role"), scene.get("room_name"))
    if scene["is_public_building"]:
        lines.append(ddx.DYN_SCENE_PUBLIC)
    elif res_names and not _masked:
        lines.append(ddx.fill(ddx.DYN_SCENE_PRIVATE_HOME,
                              names=', '.join(res_names[:6])))
        if slp_names and _is_hall_room:
            lines.append(ddx.fill(ddx.DYN_SCENE_SLEEP_HALL,
                                  names=', '.join(slp_names[:4])))
        elif slp_names:
            lines.append(ddx.fill(ddx.DYN_SCENE_SLEEP_CHAMBER,
                                  names=', '.join(slp_names[:4])))
        if scene["player_is_resident"]:
            lines.append(ddx.fill(ddx.DYN_SCENE_PLAYER_LIVES, player=player['name']))

    if npc is not None:
        if any(r["id"] == npc["id"] for r in scene["residents"]):
            if any(s["id"] == npc["id"] for s in scene["room_sleepers"]) and _is_hall_room:
                lines.append(ddx.fill(ddx.DYN_SCENE_YOU_HALL, npc=npc['name']))
            elif any(s["id"] == npc["id"] for s in scene["room_sleepers"]):
                lines.append(ddx.fill(ddx.DYN_SCENE_YOU_BEDCHAMBER, npc=npc['name']))
            else:
                lines.append(ddx.fill(ddx.DYN_SCENE_YOU_ROOF, npc=npc['name']))
        elif scene["is_private_home"] and not scene["is_public_building"]:
            lines.append(ddx.fill(ddx.DYN_SCENE_YOU_GUEST, npc=npc['name']))

    # The lord's own company walked in with him, so she never receives the
    # household intrusion prompt while residents and bystanders still do (2026-11-15).
    _intrusion = intrusion_for(scene, npc)
    if _intrusion:
        rank = "an unrecognized stranger" if _masked else _rank_of(player)
        came = (
            ddx.DYN_SCENE_CAME_UNINVITED
            if scene["arrived_uninvited"]
            else ddx.DYN_SCENE_CAME_PRESENT
        )
        if _intrusion == "bedroom":
            lines.append(ddx.fill(
                ddx.DYN_SCENE_INTRUSION_BEDROOM, rank=rank, came=came,
                phase=time_phase(scene['minute'], scene.get('date'))))
        else:
            lines.append(ddx.fill(ddx.DYN_SCENE_INTRUSION_HOME, rank=rank, came=came))
        lines.append(ddx.DYN_SCENE_INTRUSION_TONE)

    _sp_line = spectacle_line(scene, npc)
    if _sp_line:
        lines.append(_sp_line)
    _bk = (scene or {}).get("books_discovery")
    if isinstance(_bk, dict) and _bk.get("line"):
        _nid = str(npc.get("id") or "") if isinstance(npc, dict) else ""
        if _bk.get("room_match") or (_nid and _nid in (_bk.get("officers") or ())):
            lines.append(_bk["line"])

    return "\n".join(lines) + "\n"


def witch_volatile_hint(conn, scene, npc, player=None, *, lit=True):
    """Bounded volatile witch hint (<= 2 short sentences, zero oracle, zero player name leak)."""
    if not conn or not isinstance(npc, dict) or not npc.get("id"): return ""
    sid, rid, pid = str(npc["id"]), str((scene or {}).get("room_id") or ""), str((player or {}).get("id") or "") if isinstance(player, dict) else ""
    try:
        from db import deed_menu as _dm_w, name_knowledge as _nk_w
        masked = (not lit) or bool(pid and _nk_w.is_masked(sid, pid))
        is_w, knows_p = _dm_w.is_witch_soul(conn, npc), bool(pid and not masked and _dm_w.knows_witch(conn, sid, pid))
    except Exception: is_w = knows_p = False
    inq = hideout = False; vis = set()
    if is_w:
        try:
            from db import deeds as _dd_w, witch_law as _wl_w
            cty = (_dd_w.county_of_place(conn, rid) if rid else "") or _dd_w._home_county(conn, sid) or ""
            inq = bool(cty and _wl_w.active_inquiry_in_county(conn, cty))
        except Exception: pass
    if rid and lit:
        try:
            from db import witch_pois as _wp_w
            hideout = bool(_wp_w.is_hideout_station(conn, rid))
        except Exception: pass
        try:
            from db import room_items as _ri_w
            vis = {str(it.get("visual_kind") or "") for it in _ri_w.items_in_room(conn, rid, viewer_cid=sid, lit=True)} & {"hex_poppet", "ward_charm"}
        except Exception: pass
    parts = (["You guard your own hedge-craft closely, for church inquiries into forbidden arts are active in this county."] if (is_w and inq)
             else ["You keep your own craft quiet, and you know the person before you shares that hidden calling."] if (is_w and knows_p)
             else ["You practice hedge-craft in secret and reveal it only to those you deeply trust."] if is_w
             else ["You know from past deeds that the person before you practices forbidden hedge-craft."] if knows_p else [])
    if len(parts) < 2:
        if {"hex_poppet", "ward_charm"} <= vis: parts.append("A wax figure and a woven herb charm lie visible in this room.")
        elif "hex_poppet" in vis: parts.append("A wax figure bound with herbs lies visible in this room.")
        elif "ward_charm" in vis: parts.append("A woven herb charm lies visible in this room.")
        elif hideout: parts.append("Dried roots, glass phials, and working vessels mark this shelter as a place of hedge-craft.")
    return ("THE CRAFT — " + " ".join(parts[:2]) + "\n") if parts else ""


def siege_and_captivity_block(conn, room_id, player_cid, day_ord=None):
    """Compact siege & captivity awareness (<= 1 block, 1-2 short sentences; '' in peacetime)."""
    if conn is None: return ""
    info = None
    if room_id:
        try:
            from db import war_leaguer as _wl
            fn = getattr(_wl, "besieged_at", None)
            if callable(fn):
                info = fn(conn, room_id, day_ord=day_ord)
            else:
                def _pack(_w, _sg, _f):
                    dl = _sg.get("days_left")
                    return {"war": _w, "sg": _sg, "fort": _f, "stage": _wl.siege_stage(_sg),
                            "ration_tier": str(_sg.get("ration_tier") or "full"),
                            "days_left": int(dl) if dl is not None else None,
                            "larder_empty": (int(dl) <= 0) if dl is not None else False}
                info = next((_pack(_w, _sg, _f) for _w, _d, _sg, _f in _wl._live_sieges(conn) if _wl.in_enclosure(conn, _w, _sg, room_id)), None)
                if info is None and _wl.place_locked(conn, room_id):
                    _w, _d, _sg = _wl._player_siege(conn)
                    if _w and _sg and not _sg.get("fallen_day"): info = _pack(_w, _sg, _wl.siege_fort(conn, _sg, _w))
        except Exception:
            info = None
    captor_name, cap_place, cap_cause, pd_lbl = "", "", "", ""
    if player_cid:
        try:
            from db import dungeon as _dg, war_engine as _we_c
            edge = _dg.edge_of(conn, player_cid)
            if edge:
                crow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": edge[0]})
                captor_name = _we_c._collapse_name(crow[0]) if (crow and crow[0]) else "a captor"
                rec_p = (_dg.load_state(conn).get("p") or {}).get(player_cid) or {}
                cap_place = str(rec_p.get("place") or "")
                cap_cause = str(rec_p.get("cause") or "")
                pd = _dg.active_price_demand(conn, player_cid)
                pd_lbl = str((pd.get("payload") or {}).get("price_label") or "") if pd else ""
        except Exception:
            pass
    if not info and not captor_name: return ""
    parts = []
    if info:
        from db import war_engine as _we
        war, sg, fort = info.get("war") or {}, info.get("sg") or {}, info.get("fort") or ""
        atk = _we._strip(_we._det(war.get("detail")).get("atk_name") or "an enemy host")
        stage_lbl = "town walls" if info.get("stage") == "town" else "castle walls"
        rt = str(info.get("ration_tier") or sg.get("ration_tier") or "full")
        dl = info.get("days_left") if info.get("days_left") is not None else sg.get("days_left")
        empty = bool(info.get("larder_empty")) or (dl is not None and int(dl) <= 0)
        r_txt = ("the larder is empty" if empty else "rations are on scraping commons" if rt == "scraping"
                 else "the household is on half rations" if rt == "half" else "full rations hold")
        cellar = ""
        if fort:
            try:
                from db import econ as _ec
                est = _ec.load(conn)
                if est.get("seeded_day") and fort in (est.get("barns") or {}):
                    ha, hw = _ec.barn_has_ale(est, fort), _ec.barn_has_wine(est, fort)
                    cellar = (", and the ale and wine cellars are dry" if (not ha and not hw) else
                              ", and the ale cellar is dry" if not ha else ", and the wine cellar is dry" if not hw else "")
            except Exception:
                pass
        parts.append(f"These {stage_lbl} lie under siege by {atk}; {r_txt}{cellar}.")
        h_names = list(dict.fromkeys(str(h.get("name")).strip() for h in (sg.get("hostages") or [])
                                     if isinstance(h, dict) and not h.get("released") and str(h.get("name") or "").strip()))
        if captor_name and h_names: parts.append(f"The lord is held prisoner by {captor_name}, and hostages are held outside ({', '.join(h_names[:2])}).")
        elif captor_name:
            tag = f" (demanding he {pd_lbl})" if pd_lbl else (" as a hostage" if cap_cause == "hostage" else "")
            parts.append(f"The lord is held prisoner by {captor_name}{tag}.")
        elif h_names: parts.append(f"Hostages from these walls are held in the enemy camp: {', '.join(h_names[:3])}.")
    else:
        where = {"cell": "the cells", "house": "house arrest", "chamber": "a guarded chamber"}.get(cap_place, "captivity")
        if cap_cause == "hostage":
            parts.append(f"The lord is held by {captor_name} as a hostage until his term runs out.")
        elif pd_lbl:
            parts.append(f"The lord is held prisoner by {captor_name} in {where}; the captor demands he {pd_lbl} for his freedom.")
        else:
            parts.append(f"The lord is held prisoner by {captor_name} in {where}, awaiting ransom or release.")
    return "SIEGE & CAPTIVITY: " + " ".join(parts[:2]) + "\n\n"


_CAUSE_LABELS = {
    "war": "taken in war",
    "battle": "taken in battle",
    "escape": "recaptured after flight",
    "envoy_hostage": "held as an envoy hostage",
    "war_hostage": "held as a war hostage",
    "hostage": "held as a hostage",
    "kin_spying": "caught spying",
    "treason": "accused of treason",
    "tyranny": "seized without cause",
    "murder": "accused of murder",
    "poison": "accused of poisoning",
    "assault": "accused of assault",
    "theft": "accused of theft",
    "defied_summons": "defied a summons",
    "crime": "held on a charge",
}


def npc_captivity_line(conn, cid: str) -> str:
    """Compact 1-sentence captivity awareness for a living prisoner NPC (<= 140 chars; '' if free)."""
    if conn is None or not cid:
        return ""
    try:
        from db import dungeon as _dg
        edge = _dg.edge_of(conn, cid)
        if not edge or not _dg.held(conn, cid):
            return ""
        rec = _dg.rec_of(conn, cid, adopt=False)
        if not rec:
            return ""
        ccid = str(rec.get("captor") or _dg.captor_of(conn, cid) or "")
        crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": ccid}) if ccid else None
        trow = (None if (crow and crow[0]) else
                (_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": edge[0]}) if edge[0] else None))
        captor_name = re.sub(
            r"\s*\[\d+\]\s*$", "",
            str((crow[0] if crow and crow[0] else (trow[0] if trow and trow[0] else "")) or "").strip(),
        ) or "your captor"
        raw_cause = str(rec.get("cause") or "").strip().lower()
        cause_label = _CAUSE_LABELS.get(raw_cause) or (raw_cause.replace("_", " ") if raw_cause else "held at their pleasure")
        place = str(rec.get("place") or "").strip().lower()
        guard = ", under close guard" if rec.get("guarded") else ""
        if place == "cell":
            line = f"You are held prisoner by {captor_name} in the cells ({cause_label})."
            short = f"You are held prisoner by {captor_name} in the cells."
        elif place == "house":
            line = f"You are under house arrest in {captor_name}'s keep on your word{guard} ({cause_label})."
            short = f"You are under house arrest in {captor_name}'s keep on your word{guard}."
        else:
            line = f"You are held captive by {captor_name} ({cause_label})."
            short = f"You are held captive by {captor_name}."
        if len(line) > 140:
            line = short
        return (line[:139].rstrip(" ,;:-(") + ".") if len(line) > 140 else line
    except Exception:
        return ""
