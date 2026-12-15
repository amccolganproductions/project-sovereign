"""
Deterministic daily schedules — the world's answer to "where is anyone
right now".

Nobody is simulated while unobserved. A character's location is a pure
function of (roles, home anchor, game clock, stable per-character hash), so
asking costs a handful of graph hops and NOT asking costs nothing — the
resource doctrine that keeps the machine free for Gemma. The tick engine
still physically moves the player's settlement bubble; this module answers
for everyone else: dossiers, HUD circle panels, and any future system that
needs a position.

Rules of the day (all times local, varied per character by hash):
  rulers    — toilette, holding court at the seat, dining, riding the
              demesne, the hearth
  council   — serving at their lord's seat through the day
  clergy    — prayers and parish work at the church
  commoners — labours at home/shop, an evening cup at the tavern (the one
              keyed habit in db/venue_life — ~8% of adults on an ordinary
              evening), and bed by nine

The resolver returns {"activity", "node"} where node is the LocationNode
row dict the character currently occupies (or None if truly unknowable).
A road journey (GameState.journeys) overrides everything.
"""
import json
import re
import zlib

import world_clock

RULER_ROLES = {"Ruler", "King", "Duke", "Count", "Liege", "Player"}

# ---------------------------------------------------------------------------
# Castle household plans — where each role WORKS, hour by hour. Room targets
# are canonical room_roles (castle_tier.ROOM_ROLES) resolved against the
# fort's actual rooms; special tokens: @bed (SLEEPS_AT), @chambers (rotate
# the bedchambers being tidied), @inspect (the steward's stores round),
# @watch (the garrison's three-shift rotation).
# ---------------------------------------------------------------------------

CASTLE_MEAL_HOURS = {10: "Dining in the hall", 17: "At supper"}
# The household ate in two sittings: the hall dined first, then the people
# who had served it — cooks, spit-boys, hall servants — took their turn.
CASTLE_SECOND_SITTING = {11: "Dining after service", 18: "At the servers' supper"}


def _meal_sitting(cid, day_key, meal_hour):
    """Which sitting a soul takes: 0 dines at the meal hour, 1 the hour
    after (with the servers), 2-3 take bread at their post and never leave
    their work — a working household did not all sit at once. A stable
    per-(soul, day) hash staggers the crowd so the hall seats a varying
    board instead of pinning at the room cap — and it keys on the DAY too,
    so tomorrow's benches seat different neighbours. Pure function: the
    drama engine's past-hour reconstructions must deal the same sittings."""
    return zlib.crc32(f"{cid}|{day_key}|sitting{meal_hour}".encode()) % 4

# role_key -> (start_hour, end_hour, room_role, activity)
CASTLE_DAY = {
    "cook": (6, 20, "kitchen", "At the roasting spit"),
    "under_cook": (6, 20, "kitchen", "Scrubbing pots"),
    "kitchen_boy": (6, 20, "kitchen", "Turning the spit"),
    "butler": (8, 19, "buttery", "Keeping the butts"),
    "pantler": (8, 18, "pantry", "Counting the loaves"),
    "baker": (4, 14, "bakehouse", "At the ovens"),
    "brewer": (7, 17, "brewhouse", "Minding the mash"),
    "chambermaid": (8, 17, "@chambers", "Tidying the chambers"),
    # A chambermaid turned nurse (household_generator.ensure_nursemaids):
    # @nursery follows the small children she minds — the room they keep, or
    # the family's day beside them (castle_room_target). Meals as a servant's.
    "nursemaid": (6, 20, "@nursery", "Minding the children"),
    "wet_nurse": (6, 20, "@wet_nurse", "Tending the babe"),
    "laundress": (8, 16, "laundry", "At the wash"),
    "hall_servant": (9, 19, "great_hall", "Serving the hall"),
    "stablemaster": (6, 18, "stables", "About the stables"),
    "groom": (6, 18, "stables", "Mucking the stalls"),
    "huntsman": (6, 18, "kennels", "Seeing to the hounds"),
    "kennelman": (6, 18, "kennels", "Feeding the pack"),
    "falconer": (7, 17, "mews", "Manning the hawks"),
    "steward": (8, 17, "@inspect", "At the ledgers"),
    "chamberlain": (8, 17, "wardrobe", "Keeping the wardrobe"),
    "marshal": (9, 17, "armoury", "Seeing to the arms"),
    "chaplain": (7, 19, "chapel", "At the offices"),
    "household_knight": (9, 17, "courtyard", "At drill in the yard"),
    # The council's own officers. role_key_of returned None for Chancellor and
    # Spymaster — they were not in ROLE_SYNONYMS — so they inherited the ruling
    # family's day and stood about the lord's solar all afternoon. They keep
    # their own chambers in the morning (@bed resolves to a soul's OWN room, and
    # every officer chamber has a writing desk) and come to the hall after noon.
    "chancellor": (8, 12, "@bed", "At his letters"),
    "spymaster": (8, 12, "@bed", "At his letters"),
    "seneschal": (8, 17, "@inspect", "At the accounts"),
    "advisor": (9, 17, "council", "About the council hall"),
    "astrologer": (9, 17, "@bed", "At his charts"),
    "antiquarian": (9, 17, "@bed", "At his books"),
    # Attending the LADY, not haunting one room: @family follows whoever she is
    # with, which is the same token the pages use.
    "lady_in_waiting": (9, 17, "@family", "Attending the lady"),
    "courtier": (9, 17, "great_hall", "About the court"),
    # A physician mixes his simples where he keeps them, and is sent for when
    # he is wanted. He does not stand in the lord's bedchamber for eight hours.
    "physician": (9, 17, "@bed", "Mixing his simples"),
    "tutor": (9, 16, "nursery", "At lessons"),
    "jester": (10, 21, "great_hall", "Playing the fool"),
    "musician": (10, 21, "great_hall", "At the strings"),
    "porter": (6, 22, "porter_lodge", "Keeping the gate"),
    "courier": (7, 19, "stables", "Waiting on the post"),
    # Pages shadow the family's day (travel epic M5): wherever the lord's
    # hours put the household, the page stands in attendance.
    "page": (6, 21, "@family", "Attending his lord"),
    "handmaid": (6, 21, "@family", "Attending her lady"),
    "guard_sergeant": (0, 24, "@watch", "On watch"),
    "guard": (0, 24, "@watch", "On watch"),
    # The keeper of the cells (the cell block): by day in the gaol passage,
    # his lodge, where a visitor to a prisoner finds him; he beds with the
    # garrison (household_manifest).
    "gaoler": (6, 21, "gaol", "Keeping the cells"),
    "keeper_of_linen": (7, 18, "laundry", "Keeping the linen"),
    "squire": (7, 19, "courtyard", "Attending his knight"),
    "companion": (9, 17, "@family", "With the ladies"),
    # The Master of Works (townlay P6): about the yard and the bailey where the works go up.
    "foreman": (7, 18, "courtyard", "Walking the works"),
}

# Roles that keep working straight through dinner and supper.
MEAL_EXEMPT = {"cook", "under_cook", "kitchen_boy", "hall_servant", "porter"}

# Rotations for the special tokens.
# `family_chamber` is deliberately NOT here. The solar's room_role IS
# family_chamber, so every chambermaid on the @chambers rotation cycled through
# the lord's private chamber as one more room on her round — up to eight of
# them, all day, on top of everyone else who had been sent there. Chambermaids
# still tidy officer chambers, lodgings and guest rooms; the family's own
# chambers are turned out by the handmaids who serve them.
CHAMBER_ROLES = ("officer_chamber", "lodging", "guest_chamber")
INSPECT_ROLES = ("counting", "undercroft", "buttery", "pantry", "larder")
WATCH_POSTS = ("gate_passage", "battlements", "courtyard", "outer_gate", "inner_court")
# castle grammar: many courts/stairs — the rooms a castle keeps for sitting
# about in. A varied plan raises galleries, a library, a parlour; the off-hours
# fallback below spends its idle share in one instead of sending everyone to
# their bed corner. A plan without any of them behaves exactly as before.
LEISURE_ROLES = ("long_gallery", "library", "parlour", "withdrawing_chamber",
                 "study", "pleasance")
# OI-2864: indoor-only waking rooms for a noble under house arrest (run of the
# keep without solar, council, armoury, counting room, watch posts, or outdoors).
HOUSE_ARREST_ROLES = ("chapel", "long_gallery", "library", "parlour",
                      "withdrawing_chamber")

# Castle-day targets that read as GROUNDS presence from outside the keep:
# a guard on the walls, the porter at his gate, knights at drill are the
# people you see when you approach a fort — resolve_schedule maps these to
# the Fortification node so street life shows them on the castle grounds.
OUTDOOR_CASTLE_POSTS = frozenset(WATCH_POSTS) | {"porter_lodge", "outer_gate", "inner_court"}

# THE SUN KEEPS A VAMPIRE INDOORS (vampires epic R13): every castle-day target
# that stands a soul out of doors — the posts above, the yards, the stables,
# kennels and mews (the grounds when the fort has no such room), a garden —
# is traded, for a vampire in any hour the sun touches, for the great hall or
# the soul's own chamber. Wider than the sickness's own open-sky test
# (db/vampire_sun) on purpose: a soul the schedule keeps in never sickens.
VAMPIRE_SHADE_ROLES = OUTDOOR_CASTLE_POSTS | {
    "courtyard", "kitchen_court", "stables", "kennels", "mews", "pleasance",
    "battlements"}


MARKET_WARDEN_ROLES = frozenset({"Market Warden", "Market Warden's Apprentice", "Market Warden's Hand"})
TOWN_WATCH_ROLES = frozenset({
    "Watchman", "Watchman's Apprentice", "Watchman's Hand",
    "Watch Sergeant", "Watch Sergeant's Hand",
    "Gate Guard", "Gate Guard's Apprentice", "Gate Guard's Hand",
    "Town Guard", "Guard",
})


def _abed(day_key, hour):
    """Is the household abed at this hour of this day? Its night follows the
    season (room lighting epic): bedtime to rising for the DATE, tested at
    the hour's half-past — the castle day is hour-keyed. A day_key that is no
    ISO date ("day", a probe's "probe-day") keeps the old 21-06."""
    return world_clock.household_night_hour(day_key, hour)


def _abed_min(cid, g_date, mod, day_key, hour):
    """Minute-accurate bedtime/rising with per-soul jitter (-15..+20 min) so
    residents filter abed and rise organically instead of snapping at :00."""
    if g_date is None or mod is None:
        return _abed(day_key, hour)
    bed = world_clock.bedtime(g_date) + world_clock.phase_jitter(cid, day_key, "bed", -15, 20)
    up = world_clock.rising(g_date) + world_clock.phase_jitter(cid, day_key, "rise", -15, 20)
    return int(mod) >= bed or int(mod) < up


def _shour(cid, day_key, tag, mod, lo=-12, hi=12):
    """Per-soul minute-jittered hour for smooth transitions across :00."""
    return ((int(mod) + world_clock.phase_jitter(cid, day_key, tag, lo, hi)) % 1440) // 60


def _evening(hour):
    """An hour the season keeps AWAKE past 20:00 (a midsummer 21:00) reads
    the tables as their 20:00 evening entry — never as a daytime work entry,
    and never a bed. Hours before 21 are themselves."""
    return 20 if hour >= 21 else hour


def family_hour(hour, day_key=None):
    """The ruling family's castle day (no catalog role): court, solar, hall.
    Shared by the live tick pass and the drama engine's past-hour oracle.
    `day_key` names the date whose night applies; without it the old 21-06."""
    if _abed(day_key, hour):
        return "@bed", "Asleep"
    hour = _evening(hour)
    if hour in (10, 17):
        return "great_hall", "Dining in the hall"
    if 8 <= hour < 12:
        return "great_hall", "Holding court"
    if 12 <= hour < 17:
        # THE ONE LINE THAT EMPTIED THE SOLAR. This sent the ruling family to
        # "solar" for five of the fifteen waking hours — and on tiers 1-3 the
        # solar pool holds EXACTLY ONE room. Worse, family_hour is the fallback
        # for anyone role_key_of cannot map, which was every noble kin and (until
        # the ROLE_SYNONYMS rows below) the Chancellor and the Spymaster too;
        # and pages resolve @family by calling straight back into here, so each
        # noble dragged their attendant in with them. The lord's private
        # chamber was the busiest room in the castle.
        # The council hall replaced it (large by construction, public by
        # privacy) — and then the whole household, a two-year-old included,
        # loitered in the council hall every afternoon (playtest 2026-09-29).
        # The council hall is for councillors (the "advisor" row, a called
        # sitting's summons) and never a family afternoon room.
        # Now: the answer here is the great hall "at leisure" — a real room
        # role for the callers that hold no pools (door_answer, idle_engine's
        # duty prose, needs, sneak_state, main). castle_room_target, which
        # does hold them, SPREADS each soul across the day rooms the fort
        # actually has (_family_afternoon_role). Never back to the solar.
        return FAMILY_AFTERNOON
    return "great_hall", "At the hearth"


# The family's afternoon as family_hour answers it (see the comment there).
FAMILY_AFTERNOON = ("great_hall", "At leisure")


def _family_afternoon_role(key_cid, day_key, by_role):
    """The day room a family-hour soul spends THIS afternoon in: the great
    hall or one of the LEISURE_ROLES this fort has (never the council hall,
    never the solar), hashed stably on the soul and the day — so the pair of
    a noble and their page (key_cid = the OWNER) share it, the room holds
    all afternoon, and tomorrow may differ. Pure: the drama engine's
    past-hour reconstructions must deal the same room."""
    # A study is a private closet (a lord's or scholar's desk), never a
    # gathering room: in a keep whose only leisure room is the study it
    # packed eight souls into a 2x3 m closet (bf1031). An off-duty officer
    # may still take his leisure there (castle_activity); the family may not.
    rooms = ["great_hall"] + [r for r in LEISURE_ROLES
                              if r != "study" and (by_role or {}).get(r)]
    return rooms[zlib.crc32(f"{key_cid}|{day_key}|afternoon".encode())
                 % len(rooms)]


def _is_family_afternoon(role_key, hour, day_key):
    """True when this soul follows the family's day (no catalog role, or an
    @family attendant) and the hour is the family's afternoon."""
    if role_key is not None:
        plan = CASTLE_DAY.get(role_key)
        if not plan or plan[2] != "@family":
            return False
    return family_hour(hour, day_key) == FAMILY_AFTERNOON


# Room ownership, rid -> frozenset(owner cids), from each room blob's
# owner_cids (the one ownership record: SLEEPS_AT is written from it). A small
# child may keep to her OWN room; a toddler born in play still SLEEPS_AT the
# cradle in her mother's chamber and is not its owner, so she must not be sent
# to sit in her mother's bedchamber all day. Loaded per fort by
# build_castle_pools, like _SERVES, so every placement path shares one truth.
_ROOM_OWNERS = {"map": {}}


def _small_child_room(cid, hour, day_key, by_role, bed_room, age):
    """Where a small child (INFANT_AGE <= age < NO_MEMORY_AGE, db/ages.py)
    spends a waking hour outside meals: the nursery if the fort has one,
    else her own bed room when it is hers and not the lord's bedchamber
    (plan key / role "solar"). None = no such place, or not the hour — the
    caller falls through to the family's day. Infants never get here: the
    castle pass skips them outright (ages.py law)."""
    from db.ages import is_infant, is_small_child
    if age is None or is_infant(age) or not is_small_child(age):
        return None
    if _abed(day_key, hour) or _evening(hour) in CASTLE_MEAL_HOURS:
        return None  # asleep, or at the board with the family
    nursery = (by_role or {}).get("nursery")
    if nursery:
        return nursery[zlib.crc32(cid.encode()) % len(nursery)]
    if (bed_room and bed_room not in ((by_role or {}).get("solar") or ())
            and cid in _ROOM_OWNERS["map"].get(bed_room, ())):
        return bed_room
    return None


# Pages shadow their OWNER's room (travel epic M5): the @family pool pick
# must hash with the owner's identity, not the page's, or a fort with two
# solars scatters the pair. The map is (re)loaded by build_castle_pools —
# the one call every placement path (live pass, /api/room, drama's past-hour
# reconstruction) already makes — so all callers share one truth.
_SERVES = {"map": {}}

# The NURSEMAID's charges (household_generator.ensure_nursemaids), per fort,
# merged like _ROOM_OWNERS: nurse cid -> {"rank": i, "of": n, "kids":
# ((child cid, dob, bed room id), ...)} — every resident child whose dob could
# put her in the nurse's care. Loaded by build_castle_pools, so the live pass
# and the drama engine's past-hour reconstruction follow the same children.
_NURSES = {"map": {}}


def _date_of_key(day_key):
    """day_key as a date, or None ("day", "probe-day": no date, no charge)."""
    if hasattr(day_key, "year"):
        return day_key.date() if hasattr(day_key, "hour") else day_key
    try:
        import datetime as _dt
        return _dt.date.fromisoformat(str(day_key).split("T")[0])
    except (TypeError, ValueError):
        return None


def _nurse_charge(cid, day_key):
    """(child cid, bed, age) the nursemaid follows on day_key, or None — no
    child of INFANT_AGE..NURSE_AGE under the roof (a babe in arms stays in
    her mother's chamber; the nurse does not follow her there). Small
    children (under NO_MEMORY_AGE, who keep a room of their own) first, then
    by cid; nurse `rank` takes the rank-th, so two nurses split two
    toddlers. Stable for the whole day: pure on (cid, day_key)."""
    rec = _NURSES["map"].get(cid)
    when = _date_of_key(day_key)
    if not rec or when is None:
        return None
    from db.ages import INFANT_AGE, NURSE_AGE, is_small_child
    kids = []
    for k_cid, dob, bed in rec["kids"]:
        if not dob:
            continue
        if hasattr(dob, "hour"):
            dob = dob.date()
        age = when.year - dob.year - ((when.month, when.day)
                                      < (dob.month, dob.day))
        if INFANT_AGE <= age < NURSE_AGE:
            kids.append((not is_small_child(age), k_cid, bed, age))
    if not kids:
        return None
    kids.sort()
    _small, k_cid, bed, age = kids[rec["rank"] % len(kids)]
    return k_cid, bed, age


def _polygon_area(poly_str):
    """Area of a polygon from Room.polygon JSON string."""
    if not poly_str:
        return 0.0
    try:
        data = json.loads(poly_str)
        if not data:
            return 0.0
        ring = data[0] if (isinstance(data[0], list) and data[0]
                           and isinstance(data[0][0], (list, tuple))) else data
        n = len(ring)
        if n < 3:
            return 0.0
        area2 = 0.0
        for i in range(n):
            p1 = ring[i]
            p2 = ring[(i + 1) % n]
            area2 += float(p1[0]) * float(p2[1]) - float(p2[0]) * float(p1[1])
        return abs(area2) / 2.0
    except Exception:
        return 0.0


def build_castle_pools(conn, fort_id):
    """Room pools for a fort, keyed by room_role, plus the chamber-rotation
    list. SORTED BY ROOM ID — pool indexing (crc32 % len) must be stable
    across processes and restarts, because the drama engine reconstructs
    past positions from these same pools. Single source of truth with
    tick_engine._castle_pass."""
    import json as _json

    by_role = {}
    chambers = []
    inner_courts = []
    owners_of = {}
    res = conn.execute(
        """
        MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(rm:LocationNode)
        WHERE b.type = 'Structure' AND rm.type = 'Room'
        RETURN rm.id, rm.blob, rm.polygon
        """,
        {"fid": fort_id},
    )
    while res.has_next():
        row = res.get_next()
        rid = row[0]
        blob_str = row[1]
        poly_str = row[2] if len(row) > 2 else None
        role = None
        plan_key = None
        work_role = None
        owners_of[rid] = frozenset()
        if blob_str:
            try:
                b = _json.loads(blob_str)
                role = b.get("room_role")
                plan_key = b.get("plan_key")
                work_role = b.get("work_role")
                _own = b.get("owner_cids") or []
                if isinstance(_own, list):
                    owners_of[rid] = frozenset(c for c in _own if c)
            except (TypeError, ValueError):
                role = None
        # Rooms answer to their plan key as well as their room_role: the
        # solar's role is a chamber kind, so the family's 12-17h "solar"
        # target found no pool and everyone funnelled to the great hall.
        # Grounds chapels ("grounds_chapel") stay distinct from the keep's
        # private chapel ("chapel").
        for key in {role, plan_key, work_role} - {None}:
            by_role.setdefault(key, []).append(rid)
        if role in CHAMBER_ROLES:
            chambers.append(rid)
        if role == "inner_court" or plan_key == "inner_court":
            inner_courts.append((rid, _polygon_area(poly_str)))
    for pool in by_role.values():
        pool.sort()
    chambers.sort()

    # castle grammar: bailey yards of kind inner_court join the COURTYARD pool
    # that drills, musters and off-watch idling draw from, with preference order:
    # the LARGEST inner_court room first, then other inner courts by size,
    # then the house's own "courtyard" LAST. Castles with no inner_court keep
    # today's behaviour exactly.
    if inner_courts:
        inner_courts.sort(key=lambda item: (-item[1], item[0]))
        inner_court_rids = [rid for rid, _ in inner_courts]
        house_courtyards = [r for r in by_role.get("courtyard", [])
                            if r not in set(inner_court_rids)]
        by_role["courtyard"] = inner_court_rids + house_courtyards
        by_role["inner_court"] = inner_court_rids

    # If plan_key 'outer_gate' exists, the gate guard pool prefers it over
    # 'gate_passage' (the house's inner gate) for the watch, and keeps
    # gate_passage as the second post.
    outer_gates = [r for r in by_role.get("outer_gate", [])]
    if outer_gates:
        inner_gates = [r for r in by_role.get("gate_passage", [])
                       if r not in set(outer_gates)]
        by_role["gate_passage"] = outer_gates + inner_gates

    # The grounds themselves: outdoor duties (watch posts, the yard, the
    # stables a keep lacks as rooms) resolve HERE instead of falling back
    # to the great hall — the old crutch that packed the hall with every
    # guard "at ease in the yard".
    by_role["__fort__"] = [fort_id]
    # Per fort, merged rather than replaced: the rids are this fort's own,
    # so a pass over two forts in either order leaves both correct.
    _ROOM_OWNERS["map"].update(owners_of)
    try:
        serves = {}
        marshals = set()
        res2 = conn.execute(
            "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') <> '' "
            "AND coalesce(p.is_dead, false) = false "
            "RETURN p.id, p.serves_cid")
        while res2.has_next():
            page_cid, owner_cid = res2.get_next()
            serves[page_cid] = owner_cid
        if serves:
            owners_list = sorted(set(serves.values()))
            res3 = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles",
                {"ids": owners_list})
            while res3.has_next():
                ocid, oroles = res3.get_next()
                rset = {str(r).lower() for r in (oroles or [])}
                if "marshal" in rset or "castellan" in rset:
                    marshals.add(ocid)
        _SERVES["map"] = serves
        _SERVES["marshals"] = marshals
    except Exception:
        _SERVES["map"] = {}
        _SERVES["marshals"] = set()
    _load_nurses(conn, fort_id)
    return by_role, chambers


def _load_nurses(conn, fort_id):
    """This fort's nursemaids and the children they may mind, into _NURSES
    (see there). Children are read with a generous dob cutoff (NURSE_AGE+2
    years before today) so a past-hour reconstruction a few days back finds
    the same charges; castle_room_target reckons each age on its own day."""
    try:
        import datetime as _dt
        from db.ages import NURSE_AGE
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        today = res.get_next()[0] if res.has_next() else None
        if today is None:
            return
        if hasattr(today, "hour"):
            today = today.date()
        cut = today - _dt.timedelta(days=366 * (NURSE_AGE + 2))
        res = conn.execute(
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "AND ('Nursemaid' IN c.roles OR 'Wet-Nurse' IN c.roles OR c.dob > $cut) "
            "OPTIONAL MATCH (c)-[:SLEEPS_AT]->(bed:LocationNode) "
            "RETURN c.id, c.roles, c.dob, bed.id ORDER BY c.id",
            {"fid": fort_id, "cut": cut})
        nurses, kids = [], []
        while res.has_next():
            cid, roles, dob, bed = res.get_next()
            if "Nursemaid" in (roles or []) or "Wet-Nurse" in (roles or []):
                nurses.append(cid)
            elif dob is not None:
                kids.append((cid, dob, bed))
        kids = tuple(kids)
        for i, cid in enumerate(nurses):
            _NURSES["map"][cid] = {"rank": i, "of": len(nurses), "kids": kids}
    except Exception as exc:
        print(f"[schedule] nursemaid map skipped for {fort_id}: {exc}")


def castle_room_target(cid, role_key, hour, day_key, by_role, chambers,
                       bed_room, overrides=None, age=None, is_vampire=False,
                       off_duty=False, house_arrest=False):
    """THE where-was-who oracle: the exact room a castle household member
    occupies at (day, hour). Pure function of its arguments — the live tick
    pass moves people with it, and the drama engine reconstructs any past
    hour with it, so the two can never disagree.

    overrides: {cid: room_id} — drama beats staging their participants,
    gaol terms, sickbeds. Checked first; an override of None means
    "hold position" (the caller skips the move).

    age: the soul's age on day_key, when the caller knows it. A small child
    keeps to the nursery through her waking hours (_small_child_room);
    None — every caller that has no age — answers exactly as before.

    is_vampire: the soul is a vampire (the caller read its hidden traits). In
    an hour the sun touches (vampire_sun.sun_in_hour — pure on day_key and
    hour) an outdoor target (VAMPIRE_SHADE_ROLES) becomes the great hall, or
    the soul's own bed room in a fort with no hall. False — every caller that
    does not know — answers exactly as before.

    off_duty: the soul is on her HALF-DAY and stays in the keep (db/outings.py:
    no kin the walk reaches): her duty hours are skipped and the castle's own
    off-duty places answer (meals still seat her at the board). False — every
    caller that does not know — answers exactly as before."""
    if overrides and cid in overrides:
        return overrides[cid]

    if house_arrest:
        _br = by_role or {}
        if _abed(day_key, hour) or hour < 8:
            return bed_room or ((_br.get("great_hall") or [None])[0])
        ev_h = _evening(hour)
        hall = _br.get("great_hall") or []
        if ev_h in CASTLE_MEAL_HOURS:
            return hall[zlib.crc32(cid.encode()) % len(hall)] if hall else bed_room
        if ev_h >= 18:
            if hall and _stable(cid, f"{day_key}|{hour}|house") < 0.6:
                return hall[zlib.crc32(cid.encode()) % len(hall)]
            return bed_room or (hall[0] if hall else None)
        roles_in = (["great_hall"] if hall else []) + [
            r for r in HOUSE_ARREST_ROLES if _br.get(r)]
        if not roles_in:
            return bed_room
        pick_r = roles_in[zlib.crc32(f"{cid}|{day_key}|{hour}|house".encode()) % len(roles_in)]
        pool_h = _br.get(pick_r) or []
        return pool_h[zlib.crc32(cid.encode()) % len(pool_h)] if pool_h else bed_room

    child_room = _small_child_room(cid, hour, day_key, by_role, bed_room, age)
    if child_room:
        return child_room

    if role_key is None:
        target_role, _why = family_hour(hour, day_key)
    else:
        # castle grammar: many courts/stairs — the pools go IN so the off-hours
        # fallback can offer a gallery or a library when this fort has one.
        target_role, _why = castle_activity(role_key, cid, day_key, hour,
                                            by_role, off_duty=off_duty)
        # A KNIGHT'S SQUIRE keeps his knight's day: castle_activity keys its
        # pick on the soul's own id, so without this he drifted to the hall
        # while his knight drilled in the yard. (A marshal's squire keeps the
        # armoury rule below.)
        if role_key == "squire":
            _charge = _SERVES["map"].get(cid)
            if _charge and _charge not in (_SERVES.get("marshals") or ()):
                target_role, _why = castle_activity(
                    "household_knight", _charge, day_key, hour, by_role)

    # THE NURSEMAID follows her charge (household_generator.ensure_nursemaids):
    # the room the small child keeps (_small_child_room: the nursery, or her
    # own chamber), else the family's day beside her — the pool pick below
    # hashes with the CHILD's identity, as a page's does with his lord's, so
    # the two share one room. No child to mind: the chambermaid's round.
    nurse_key = None
    if target_role == "@wet_nurse":
        ev_h = _evening(hour)
        if ev_h in CASTLE_MEAL_HOURS or 12 <= ev_h < 17:
            target_role, _why = family_hour(hour, day_key)
        else:
            nursery = (by_role or {}).get("nursery")
            if nursery:
                return nursery[zlib.crc32(cid.encode()) % len(nursery)]
            if bed_room and bed_room not in ((by_role or {}).get("solar") or ()):
                return bed_room
            target_role = "@chambers"
    if target_role == "@nursery":
        charge = _nurse_charge(cid, day_key)
        if charge is None:
            target_role = "@chambers"
        else:
            k_cid, k_bed, k_age = charge
            k_room = _small_child_room(k_cid, hour, day_key, by_role, k_bed,
                                       k_age)
            if k_room:
                return k_room
            target_role, _why = family_hour(hour, day_key)
            nurse_key = k_cid

    # A page, handmaid, lady-in-waiting, companion, or squire stands where
    # their charge's hour puts them — the pick hashes with the charge's
    # identity so the pair share one room.
    key_cid = nurse_key or (
        _SERVES["map"].get(cid, cid)
        if role_key in ("page", "handmaid", "lady_in_waiting", "companion", "squire")
        else cid
    )
    if role_key == "squire" and target_role == "courtyard":
        if key_cid in (_SERVES.get("marshals") or ()):
            if (by_role or {}).get("armoury"):
                target_role = "armoury"
    if target_role == FAMILY_AFTERNOON[0] \
            and _is_family_afternoon(None if nurse_key else role_key,
                                     hour, day_key):
        # The family's afternoon, spread per soul over the day rooms this
        # fort has (the comment in family_hour says why).
        target_role = _family_afternoon_role(key_cid, day_key, by_role)

    if is_vampire and target_role in VAMPIRE_SHADE_ROLES:
        from db.vampire_sun import sun_in_hour
        if sun_in_hour(day_key, hour):
            hall = by_role.get("great_hall") or []
            if hall:
                return hall[zlib.crc32(key_cid.encode()) % len(hall)]
            return bed_room or None

    if target_role == "@bed":
        pool = by_role.get("servant_dorm") or []
        return bed_room or (pool[0] if pool else None)
    if target_role == "@chambers":
        if not chambers:
            return None
        return chambers[(zlib.crc32(cid.encode()) + hour) % len(chambers)]
    pool = by_role.get(target_role)
    if not pool and target_role == "laundry":
        # Water-station fallback (Phase C, db/station_jobs.py): keeps lacking a
        # dedicated laundry room route laundress / keeper_of_linen through
        # laundry -> bathhouse -> well_chamber -> courtyard -> kitchen (never great_hall).
        from db import station_jobs as _sj_sm
        _fb_laundry = _sj_sm.resolve_station_room(None, None, "laundry", by_role=by_role)
        if _fb_laundry:
            return _fb_laundry
        return bed_room or None
    if not pool and target_role == "outer_gate":
        pool = by_role.get("gate_passage")
    if not pool and target_role == "inner_court":
        pool = by_role.get("courtyard")
    if not pool and (target_role in OUTDOOR_CASTLE_POSTS
                     or target_role in ("courtyard", "stables", "kennels",
                                        "mews")):
        # An outdoor duty with no such room: the soul stands on the castle
        # GROUNDS (the fort node), where grounds street-life already looks
        # for them — never packed into the hall.
        grounds = by_role.get("__fort__")
        if grounds:
            return grounds[0]
    pool = pool or by_role.get("great_hall") or []
    return pool[zlib.crc32(key_cid.encode()) % len(pool)] if pool else None


def _watch_shift(cid):
    """Which of the three watches this soldier stands: 0 dawn (6-14),
    1 day (14-22), 2 night (22-6)."""
    return zlib.crc32(f"{cid}|watch".encode()) % 3


def _on_watch(cid, hour):
    shift = _watch_shift(cid)
    if shift == 0:
        return 6 <= hour < 14
    if shift == 1:
        return 14 <= hour < 22
    return hour >= 22 or hour < 6


def castle_activity(role_key, cid, day_key, hour, by_role=None, off_duty=False, active_site=None):
    """(room_target, activity) for a castle household member right now.
    room_target is a room_role, '@bed', '@chambers', '@inspect', or a
    WATCH post room_role. Deterministic per (cid, day, hour).

    by_role: the fort's room pools (build_castle_pools) when the caller has
    them. OPTIONAL and defaulting to None on purpose — every activity-only
    caller (masked_presence, needs, the sneak oracle) keeps its old answer;
    only the placement oracle, castle_room_target, passes pools and so only
    it can spend an off hour in a leisure room (castle grammar).

    off_duty: a servant on her half-day who stays in the keep (db/outings.py) keeps
    the night, the board and the staggered sittings but has NO duty hours: the
    off-hours answer below stands in. Default False: every caller is unchanged."""
    plan = CASTLE_DAY.get(role_key)

    # The garrison ignores meals and nights — the watch is the watch. The
    # three watches are SHIFTS on the clock face, not the dark: _on_watch
    # keeps the real hour whatever the season.
    if plan and plan[2] == "@watch":
        if _on_watch(cid, hour):
            post = WATCH_POSTS[(zlib.crc32(f"{cid}|{day_key}".encode()) + hour) % len(WATCH_POSTS)]
            return post, "On watch"
        if _abed(day_key, hour):
            return "@bed", "Asleep"
        hour = _evening(hour)
        # Off-watch guards dine by sitting like everyone else.
        if hour in CASTLE_MEAL_HOURS and _meal_sitting(cid, day_key, hour) == 0:
            return "great_hall", CASTLE_MEAL_HOURS[hour]
        if (hour - 1) in CASTLE_MEAL_HOURS \
                and _meal_sitting(cid, day_key, hour - 1) == 1:
            return "great_hall", CASTLE_MEAL_HOURS[hour - 1]
        return "courtyard", "At ease in the yard"

    # Abed through the household's night for this date (room lighting epic);
    # a later evening the season keeps awake reads as the 20:00 entry.
    if _abed(day_key, hour):
        return "@bed", "Asleep"
    hour = _evening(hour)
    # Staggered sittings: half the household dines at the meal hour, the
    # other half keeps to its work and takes the board the hour after,
    # beside the servers — the hall breathes instead of pinning at the cap.
    if hour in CASTLE_MEAL_HOURS and role_key not in MEAL_EXEMPT \
            and _meal_sitting(cid, day_key, hour) == 0:
        return "great_hall", CASTLE_MEAL_HOURS[hour]
    if (hour - 1) in CASTLE_MEAL_HOURS and role_key not in MEAL_EXEMPT \
            and _meal_sitting(cid, day_key, hour - 1) == 1:
        return "great_hall", CASTLE_MEAL_HOURS[hour - 1]
    # Half the servers take the board after service; the rest eat where
    # they stand (a cook rarely leaves the spit).
    if hour in CASTLE_SECOND_SITTING and role_key in MEAL_EXEMPT \
            and _meal_sitting(cid, day_key, hour) % 2 == 0:
        return "great_hall", CASTLE_SECOND_SITTING[hour]

    if plan and not off_duty:
        start, end, room_role, activity = plan
        if start <= hour < end:
            if room_role == "@chambers":
                return "@chambers", activity
            if room_role == "@inspect":
                idx = (zlib.crc32(f"{cid}|{day_key}".encode()) + hour) % len(INSPECT_ROLES)
                return INSPECT_ROLES[idx], activity if hour < 12 else "Inspecting the stores"
            if room_role == "@family":
                # In attendance: the page's room is wherever the family's
                # hour puts the household (hall, solar, hall again).
                fam_role, _fw = family_hour(hour, day_key)
                if fam_role == "@bed":
                    return "@bed", "Asleep"
                return fam_role, activity
            if role_key == "foreman" and isinstance(active_site, dict) and 7 <= hour < 17:
                return "courtyard", f"Overseeing the {active_site.get('work_name') or 'works'}"
            return room_role, activity
    # Off hours: the hall's warmth or one's own bed corner.
    roll = _stable(cid, f"{day_key}|{hour}")
    if roll < 0.6:
        return "great_hall", "At the hearth"
    # castle grammar: many courts/stairs — when the fort HAS somewhere to sit
    # about in, the bed-corner share takes it instead; a plan with none of
    # them (and any caller without pools) still answers '@bed', as before.
    _leisure = [r for r in LEISURE_ROLES if (by_role or {}).get(r)]
    if _leisure:
        return (_leisure[zlib.crc32(cid.encode()) % len(_leisure)],
                "At leisure")
    return "@bed", "Resting"
COUNCIL_ROLES = {
    "Chancellor", "Marshal", "Steward", "Spymaster", "Seneschal", "Advisor",
    "Chaplain", "Court Chaplain", "Physician", "Court Physician",
}
# Every faith's clergy titles (Imam, Godi, Rabbi, Volkhv, ...) plus the
# legacy set — sourced from the catalog so a new faith's clergy get
# schedules the day they exist (fixes the old Shaman/High-Priestess gap).
from db import religion_catalog as _religion_catalog
CLERGY_ROLES = set(_religion_catalog.all_clergy_titles())
FIELD_ROLES = {"Farmer", "Shepherd", "Farmhand", "Peasant"}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _node_dict(row):
    if not row:
        return None
    return {"id": row[0], "name": row[1], "type": row[2], "x": row[3], "y": row[4]}


import contextlib as _contextlib
import threading as _threading

_CLOCK_TLS = _threading.local()


@_contextlib.contextmanager
def clock_at(g_date, minutes):
    """Answer every ctx-less schedule question AS OF (g_date, minutes) instead
    of GameState's clock - for THIS THREAD only. The town's night pass asks
    what a resident was doing at 23:30 the evening before, long after the
    clock has moved on (needs.town_night_pass); reading the dawn clock there
    would read the wrong hour."""
    prev = getattr(_CLOCK_TLS, "at", None)
    _CLOCK_TLS.at = (g_date, int(minutes))
    try:
        yield
    finally:
        _CLOCK_TLS.at = prev


def _clock(conn):
    _over = getattr(_CLOCK_TLS, "at", None)
    if _over is not None:
        return _over
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row:
        return None, 480
    return row[0], (row[1] if row[1] is not None else 480)


def _stable(cid: str, day_key: str) -> float:
    """Deterministic 0..1 'randomness' that is stable within a day."""
    return (zlib.crc32(f"{cid}|{day_key}".encode()) % 10_000) / 10_000.0


# The commoner's dinner (resolve_schedule): a 45-minute slot starting somewhere
# between 11:30 and 12:45 so every slot ends by 13:30; the share of the town
# that takes it out of doors (at the market or a cookshop).
DINNER_EARLIEST = 11 * 60 + 30
DINNER_SPREAD = 76          # starts 11:30 .. 12:45 inclusive
DINNER_MINUTES = 45
DINE_OUT = 0.30
DINE_OUT_MARKET = 0.55

# The townsman's day (Living Towns): phased street bucket, market close,
# evening stroll, and weather factors for rain/snow (wet 1) and storm (wet 2).
STREET_BUCKET_MIN = 120     # 2-hour street bucket, phased per soul so faces turn over gradually
# Matches client stall pack-up in game/src/render/settlementLife.ts ~1402 (`minute < Math.min(st.sunset, 15 * 60 + 30)`).
MARKET_CLOSE_MIN = 15 * 60 + 30
EVENING_OUT = 0.18          # share of commoners taking the evening air between 18:00 and 20:00
WET_STROLL_FACTOR = 1.0 / 3.0   # wet 1: a third as many stroll the streets or take the evening air
WET_MARKET_FACTOR = 0.6     # wet 1: three-fifths as many go to market
WET_DINE_OUT_FACTOR = 0.5   # wet 1: half as many dine out of doors
STORM_MARKET_FACTOR = 0.25  # wet 2: a quarter go to market in a storm
_WET_MEMO_MAX = 256         # cap on the fallback module-level (place, day, hour) weather memo
_WET_MEMO = {}
_WET_FN = None


# THE TOWNSFOLK'S ERRANDS (towns-missing B2). A commoner whose hour would have been "At their
# labours" at home may instead be on an errand to a REAL structure of her town: bread at the baker's
# in the morning, water (a city's Wellhouse; in a town or village the square or the green), grain to
# the mill, wares from a maker to a seller of her own trade. The answer keeps `node` = the SETTLEMENT
# (a Structure node would strip her from the street: world_api, move_engine, tick_engine) and carries
# her two ends in `door_of` = (her house's id, the destination's id or None for the square);
# street_crowd.StreetPlan.place puts her on the road between them, a pure function of the clock
# (street_crowd.errand_phase). Errands are drawn ONLY from that at-home bucket, after the street die,
# so the share "About the streets" (town_day_probe TD1/TD3/TD4) is untouched; they obey the _wet
# rule as the street does (thinned in rain, none in a storm), and a day of rest keeps the hearth.
# kind -> (hours it may fall in, the share of households that go, trade subcategories it needs)
ERRAND_SPECS = (
    ("bread", (7, 8), 0.35, ("Bakery",)),
    ("water", (7, 8, 16, 17), 0.30, ()),
    ("mill", (9, 10), 0.05, ("Watermill", "Windmill")),
    ("wares", (10, 11, 14, 16), 0.25, None),
)
ERRAND_MILL_TRADES = {"Baker": 0.5, "Brewer": 0.5}    # the mill's regular customers
# a maker's role -> the shops of the town that sell what she makes (a delivery needs one to exist)
ERRAND_SELLERS = {
    "Weaver": ("Draper", "Mercer", "Tailor"), "Tailor": ("Draper", "Mercer"),
    "Tanner": ("Tailor", "Mercer"), "Blacksmith": ("Armorer", "Stables"),
    "Cooper": ("Brewery", "Tavern"), "Brewer": ("Tavern", "Inn"),
    "Potter": ("Mercer", "Tavern"), "Glassblower": ("Mercer", "Jeweler"),
    "Fletcher": ("Armorer",), "Fisher": ("Fish Market",),
}
_ERRAND_STRUCTS = {}


def reset_errand_memo():
    """A new world's: the ctx-less (sid, day) structure cache is one world's
    (idle_engine.reset_town_memos calls this)."""
    _ERRAND_STRUCTS.clear()
    _WATCH_ROSTER_CACHE.clear()
    _CASTLE_PATROL_CACHE.clear()
    _STRUCT_SETTLEMENT_CACHE.clear()


def _town_structs(conn, ctx, settlement, day_key):
    """{charter_subcategory: [(id, name)]} of a settlement's structures, in id order: one read per
    (place, day), memoised on the bulk context when there is one."""
    sid = settlement["id"]
    memo = _ERRAND_STRUCTS if ctx is None else getattr(ctx, "_errand_structs", None)
    if memo is None:
        memo = {}
        try:
            ctx._errand_structs = memo
        except Exception:
            pass
    key = (sid, str(day_key))
    got = memo.get(key)
    if got is None:
        got = {}
        try:
            for bid, name, blob in _rows(
                    conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                          "WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id",
                    {"id": sid}):
                try:
                    sub = (json.loads(blob or "{}") or {}).get("charter_subcategory")
                except (TypeError, ValueError):
                    sub = None
                if sub:
                    got.setdefault(sub, []).append((bid, name))
        except Exception:
            got = {}
        # a town with NO structures yet is not an answer: its Bakery/Mill/Wellhouse may be raised
        # later this same day, and a cached {} would hide them from every ctx-less read until
        # tomorrow (while /life's ctx reads see them)
        if got:
            if ctx is None and len(memo) >= 64:
                memo.clear()
            memo[key] = got
    return got


def _errand_too_young(conn, ctx, cid, day_key, floor):
    """True when the soul is under `floor` years on `day_key`. An unknown birth date is not young."""
    import datetime as _dt
    try:
        g_date = _dt.date.fromisoformat(str(day_key)[:10])
    except (TypeError, ValueError):
        return False
    dob = None
    if ctx is not None:
        f = ctx.flags.get(cid)
        dob = f[2] if f else None
    if dob is None:
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})
        dob = r[0][0] if r else None
    if dob is None:
        return False
    if hasattr(dob, "hour"):
        dob = dob.date()
    age = g_date.year - dob.year - ((g_date.month, g_date.day) < (dob.month, dob.day))
    return age < floor


def _errand(conn, ctx, cid, role_set, settlement, home, day_key, hour, minutes, wet):
    """The commoner's errand this minute as a schedule answer, or None. Pure in (soul, clock)."""
    if (not settlement or settlement.get("type") not in ("Settlement", "Village")
            or not home or home.get("type") != "Structure" or wet >= 2):
        return None
    if not any(hour in hrs for _k, hrs, _p, _n in ERRAND_SPECS):
        return None
    from db import street_crowd as _sc
    ph = _sc.errand_phase(cid, (minutes or 0) % 60)
    if ph is None:
        return None
    # no toddler or infant walks to the mill alone: the same age floor as village_life.child_at_play
    from db import village_life as _vl_age
    if _errand_too_young(conn, ctx, cid, day_key, _vl_age.CHILD_FROM):
        return None
    structs = None
    for kind, hours, share, needs in ERRAND_SPECS:
        if hour not in hours:
            continue
        # her one trip of this kind today falls in one hour of its list
        if hours[int(_stable(cid, f"{day_key}|errand|{kind}|hour") * len(hours))] != hour:
            continue
        if kind == "mill":
            share = ERRAND_MILL_TRADES.get(next((r for r in role_set if r in ERRAND_MILL_TRADES), ""), share)
        elif kind == "bread" and "Baker" in role_set:
            continue
        elif kind == "wares" and not (role_set & set(ERRAND_SELLERS)):
            continue
        if wet == 1:
            share *= WET_STROLL_FACTOR
        if _stable(cid, f"{day_key}|errand|{kind}") >= share:
            continue
        if structs is None:
            structs = _town_structs(conn, ctx, settlement, day_key)
        dest = None
        if kind == "water":
            wells = structs.get("Wellhouse") or []
            if wells:
                dest = wells[int(_stable(cid, "errand_dest") * len(wells))][0]
        else:
            subs = needs
            if kind == "wares":
                subs = tuple(sub for r in sorted(role_set) for sub in ERRAND_SELLERS.get(r, ()))
            cands = [b for sub in subs for b in structs.get(sub, ())]
            if not cands:
                continue          # the town has no such place: nobody is sent to one
            dest = cands[int(_stable(cid, f"errand_dest|{kind}") * len(cands))][0]
        walk, at = _sc.ERRAND_KINDS[kind]
        return {"activity": at if ph[0] == "at" else walk, "node": settlement,
                "door_of": (home["id"], dest)}
    return None


# P2.1d: commoners at a trade lot whose yard the street draws may step out into their own yard
# during daylight working hours (9-17), never the shop's master/keeper (SHOPS INSIDE THE SHOP ONLY).
# MIRROR: game/src/render/settlementLife.ts tradeOf (yard trades: smith, tanner, dyer, potter,
# carpenter, woodcutter, cooper, brewer, mason).
_YARD_TRADE_RE = re.compile(
    r"smith|forge|armou?r|tann|weav|dye|fuller|potter|glass|"
    r"carpent|wright|joiner|woodcutter|cooper|brew|distill|"
    r"mason|stonecutter|quarry",
    re.I,
)
YARD_SHARE = 1.0 / 3.0


def _struct_subcat(conn, ctx, settlement, day_key, home_id):
    """Charter subcategory of `home_id` under `settlement`, via `_town_structs` (one read/day)."""
    structs = _town_structs(conn, ctx, settlement, day_key)
    if not structs:
        return ""
    if ctx is not None:
        cache = getattr(ctx, "_struct_subcats", None)
        if cache is None:
            cache = {}
            try:
                ctx._struct_subcats = cache
            except Exception:
                pass
        k = (settlement["id"], str(day_key))
        by_id = cache.get(k)
        if by_id is None:
            by_id = {bid: sub for sub, items in structs.items() for bid, _n in items}
            cache[k] = by_id
        return by_id.get(home_id, "")
    for sub, items in structs.items():
        for bid, _n in items:
            if bid == home_id:
                return sub
    return ""


_YARD_MASTER_CACHE = {}   # (id(conn), home_id, subcat, day_key) -> cid | None


def _yard_master_cid(conn, ctx, home_id, subcat, day_key=None):
    """Master cid from `trade_engine._master_of(conn, home_id, subcat)`, memoised on `ctx`
    (with a bounded module-level fallback when `ctx is None`)."""
    if conn is None:
        return None
    key = (home_id, subcat)
    memo = getattr(ctx, "_yard_masters", None) if ctx is not None else None
    if ctx is not None and memo is None:
        memo = {}
        try:
            ctx._yard_masters = memo
        except Exception:
            memo = None
    if memo is not None and key in memo:
        return memo[key]
    mkey = (id(conn), home_id, subcat, day_key)
    if memo is None and mkey in _YARD_MASTER_CACHE:
        return _YARD_MASTER_CACHE[mkey]
    from db import trade_engine as _te
    m = _te._master_of(conn, home_id, subcat)
    mcid = m["cid"] if m else None
    if memo is not None:
        memo[key] = mcid
    else:
        if len(_YARD_MASTER_CACHE) > 512:
            _YARD_MASTER_CACHE.clear()
        _YARD_MASTER_CACHE[mkey] = mcid
    return mcid


def _yard_labours(conn, ctx, cid, role_set, settlement, home, day_key, hour, wet, rest, mod=None, workplace=None):
    """A non-master trade worker stepping out into her own workshop yard (softly
    jittered around 09:00-18:00, dry/rain, not on a rest day, soul-phased 90m bucket)."""
    shop = workplace or home
    if (conn is None or rest or wet >= 2
            or not settlement or settlement.get("type") not in ("Settlement", "Village")
            or not shop or shop.get("type") != "Structure"):
        return None
    if mod is not None:
        y_lo = 9 * 60 + world_clock.phase_jitter(cid, day_key, "yard_in", -15, 15)
        y_hi = 18 * 60 + world_clock.phase_jitter(cid, day_key, "yard_out", -15, 15)
        if not (y_lo <= mod < y_hi):
            return None
        y_phase = world_clock.phase_jitter(cid, "yard_ph", "p", 0, 89)
        y_key = f"{day_key}|yard|{(mod + y_phase) // 90}"
    else:
        if not (9 <= hour < 18):
            return None
        y_key = f"{day_key}|yard|{hour}"
    if not _YARD_TRADE_RE.search(shop.get("name") or ""):
        return None
    if _stable(cid, y_key) >= YARD_SHARE:
        return None
    from db import village_life as _vl_age
    if _errand_too_young(conn, ctx, cid, day_key, _vl_age.CHILD_FROM):
        return None
    subcat = _struct_subcat(conn, ctx, settlement, day_key, shop["id"])
    if not subcat:
        return None
    from db.placeholder_generator import OCCUPATIONS
    title = OCCUPATIONS.get(subcat, ("Keeper", 1))[0].lower()
    if title in {str(r).strip().lower() for r in role_set}:
        if _yard_master_cid(conn, ctx, shop["id"], subcat, day_key=day_key) == cid:
            return None
    return {"activity": "At their labours", "node": settlement, "door_of": shop["id"]}


def _street_die(cid: str, day_key: str, mod: int) -> float:
    """Street die that turns over every STREET_BUCKET_MIN on the soul's own phase."""
    phase = int(_stable(cid, "street_phase") * STREET_BUCKET_MIN)
    bucket = (mod + phase) // STREET_BUCKET_MIN
    return _stable(cid, f"{day_key}|street|{bucket}")


def _wet(conn, ctx, settlement, minutes, day_key=None) -> int:
    """0 (dry), 1 (rain or snow falling), 2 (storm) at `settlement` for this clock
    hour, read once per (place, clock hour) via weather.weather_at."""
    global _WET_FN
    try:
        sid = settlement.get("id") if isinstance(settlement, dict) else settlement
        if not sid:
            return 0
        from db import weather
        fn = weather.weather_at
        if fn is not _WET_FN:
            _WET_MEMO.clear()
            _WET_FN = fn
        hour = ((minutes or 0) // 60) % 24
        if ctx is not None:
            if day_key is None:
                g_date = ctx.clock[0] if getattr(ctx, "clock", None) else None
                day_key = str(g_date) if g_date else "day"
            memo = getattr(ctx, "_wet_memo", None)
            if memo is None or getattr(ctx, "_wet_fn", None) is not fn:
                memo = {}
                try:
                    ctx._wet_memo = memo
                    ctx._wet_fn = fn
                except Exception:
                    pass
            key = (sid, str(day_key), hour)
            if key in memo:
                return memo[key]
        else:
            if day_key is None:
                g_date, _ = _clock(conn)
                day_key = str(g_date) if g_date else "day"
            memo = _WET_MEMO
            key = (sid, str(day_key), hour)
            if key in memo:
                return memo[key]
        w = fn(conn, sid, hour * 60)
        if not isinstance(w, dict):
            val = 0
        elif w.get("storm"):
            val = 2
        elif w.get("sky") in ("rain", "snow"):
            val = 1
        else:
            val = 0
        if memo is _WET_MEMO and len(memo) >= _WET_MEMO_MAX:
            memo.pop(next(iter(memo)), None)
        memo[key] = val
        return val
    except Exception:
        return 0


def _home_of(conn, cid):
    return _node_dict(_one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.name, l.type, l.x, l.y", {"id": cid}))


def _bed_of(conn, cid):
    return _node_dict(_one(
        conn,
        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(l:LocationNode) "
        "RETURN l.id, l.name, l.type, l.x, l.y", {"id": cid}))


def _workplace_of(conn, cid, home, ctx=None):
    """Workplace LocationNode dict via WORKS_AT (bulk ctx first), falling back to `home`."""
    if ctx is not None and (cid in getattr(ctx, "flags", ()) or cid in getattr(ctx, "works_at", ())):
        wid = (getattr(ctx, "works_at", None) or {}).get(cid)
        return (ctx.node_dict(wid) or home) if wid else home
    if conn is not None:
        try:
            from db import workplace as _wp
        except ImportError:
            _wp = None
        if _wp is not None:
            wid = _wp.workplace_of(conn, cid)
            if wid:
                if home and wid == home.get("id"):
                    return home
                node = _node_dict(_one(
                    conn,
                    "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                    {"id": wid}))
                if node:
                    return node
    return home


def _is_open_market(conn, ctx, settlement, day_key, wp):
    """True when `wp` is the open-air Market plaza (not indoor Fish Market / shops)."""
    if not wp or wp.get("type") != "Structure":
        return False
    sub = _struct_subcat(conn, ctx, settlement, day_key, wp["id"]) if settlement else ""
    if sub:
        return sub == "Market"
    return (wp.get("name") or "").strip().lower() in ("market", "market square", "marketplace")


def _settlement_of(conn, node):
    """Walk up CONTAINS to the settlement (or fort grounds, or county)
    around a node. A Fortification counts: keep staff live in the keep
    STRUCTURE once it materializes, and their streets are the castle
    grounds — without this stop their errands resolved to the County and
    matched no scene, so materialized castles showed bare cobbles."""
    current = node
    for _hop in range(6):
        if current is None:
            return None
        if current["type"] in ("Settlement", "Village", "Fortification", "Hamlet", "County"):
            return current      # (a Hamlet: an estate's cottages, estate.HAMLET_TYPE - its fields are the estate's)
        current = _node_dict(_one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id, p.name, p.type, p.x, p.y", {"id": current["id"]}))
    return None


def _fort_of(conn, node):
    """The Fortification enclosing a node (or the node itself), else None.
    Pre-materialization a household soul's home IS the fort node; after
    assign_castle_rooms it is the keep Structure one CONTAINS hop below."""
    current = node
    for _hop in range(4):
        if current is None:
            return None
        if current["type"] == "Fortification":
            return current
        current = _node_dict(_one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id, p.name, p.type, p.x, p.y", {"id": current["id"]}))
    return None


SHERIFF_ROLE_NAME = "Sheriff"      # MIRROR: shire_session.SHERIFF_ROLE
REEVE_ROLE_NAMES = ("Reeve", "Mayor")  # MIRROR: reeves.REEVE_ROLE, reeves.MAYOR_ROLE
CLERK_ROLE_NAME = "Clerk"   # the reeve's clerk (placeholder_generator head_house='town')


_WATCH_ROSTER_CACHE = {}
_CASTLE_PATROL_CACHE = {}
_STRUCT_SETTLEMENT_CACHE = {}


def _castle_patrol_map(conn, fort_id, g_date, minutes):
    if conn is None or not fort_id: return None
    try:
        from db import captain as _cap, war_leaguer as _wl
        mod, day_ord = int(minutes if minutes is not None else 480) % 1440, (g_date.toordinal() if hasattr(g_date, "toordinal") else 0)
        ckey = (id(conn), str(fort_id), day_ord, mod // 15, _cap._PATROL_CACHE_GEN[0], _wl.besieged_at(conn, fort_id) is not None)
        if ckey in _CASTLE_PATROL_CACHE: return _CASTLE_PATROL_CACHE[ckey]
        by_cid = {p["cid"]: p for p in (_cap.castle_patrol_posts(conn, fort_id, now_min=(day_ord * 1440 + mod if day_ord else mod)) or ())}
        if len(_CASTLE_PATROL_CACHE) >= 128: _CASTLE_PATROL_CACHE.clear()
        _CASTLE_PATROL_CACHE[ckey] = by_cid
        return by_cid
    except Exception: return None


def _settlement_of_cached(conn, home):
    if conn is None or not home:
        return None
    if home.get("type") == "Structure":
        k = (id(conn), home["id"])
        if k in _STRUCT_SETTLEMENT_CACHE:
            return _STRUCT_SETTLEMENT_CACHE[k]
        res = _settlement_of(conn, home)
        if len(_STRUCT_SETTLEMENT_CACHE) >= 4096:
            _STRUCT_SETTLEMENT_CACHE.clear()
        _STRUCT_SETTLEMENT_CACHE[k] = res
        return res
    return _settlement_of(conn, home)


def _town_watch_roster(conn, settlement_id, g_date=None, stype=None, use_cache=True):
    """Deterministic {cid: (shift, is_sergeant)} for a town or village.
    shift 0 = day (06:00..18:00), shift 1 = night (18:00..06:00).
    Zero new Character mints; identical with ctx=street_ctx and ctx=None."""
    if conn is None or not settlement_id:
        return {}
    if g_date is None:
        g_date = _clock(conn)[0]
    if hasattr(g_date, "hour"):
        g_date = g_date.date()
    ckey = (id(conn), settlement_id, str(g_date) if g_date else "day")
    if use_cache and ckey in _WATCH_ROSTER_CACHE:
        return _WATCH_ROSTER_CACHE[ckey]
    if stype is None:
        r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": settlement_id})
        stype = r[0] if r else None
    if stype not in ("Settlement", "Village"):
        return {}
    pool = {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob, l.id",
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob, l.id",
    ):
        for cid, rlist, noble, dob, lid in _rows(conn, q, {"sid": settlement_id}):
            pool.setdefault(cid, (list(rlist or []), bool(noble), dob, lid))
    if not pool:
        if len(_WATCH_ROSTER_CACHE) >= 128:
            _WATCH_ROSTER_CACHE.clear()
        _WATCH_ROSTER_CACHE[ckey] = {}
        return {}
    try:
        from db import workplace as _wp
        wp_map = _wp.bulk_workplaces(conn, list(pool)) or {}
    except Exception:
        wp_map = {}
    watch_staff = []
    for cid, (rlist, noble, _dob, lid) in sorted(pool.items()):
        if noble:
            continue
        rset = set(rlist)
        if rset & TOWN_WATCH_ROLES:
            post = wp_map.get(cid) or lid or settlement_id
            is_sgt = "Watch Sergeant" in rset
            is_sub = any("Apprentice" in r or "Hand" in r for r in rlist)
            watch_staff.append((post, 0 if is_sgt else (2 if is_sub else 1), cid, is_sgt))
    if watch_staff:
        by_post = {}
        for post, rank, cid, is_sgt in watch_staff:
            by_post.setdefault(post, []).append((rank, cid, is_sgt))
        out = {}
        for post in sorted(by_post):
            patrol_idx = 0
            for _rank, cid, is_sgt in sorted(by_post[post]):
                if is_sgt:
                    out[cid] = (1, True)
                else:
                    out[cid] = (patrol_idx % 2, False)
                    patrol_idx += 1
        if len(_WATCH_ROSTER_CACHE) >= 128:
            _WATCH_ROSTER_CACHE.clear()
        _WATCH_ROSTER_CACHE[ckey] = out
        return out
    if stype != "Settlement":
        if len(_WATCH_ROSTER_CACHE) >= 128:
            _WATCH_ROSTER_CACHE.clear()
        _WATCH_ROSTER_CACHE[ckey] = {}
        return {}
    excl = (RULER_ROLES | COUNCIL_ROLES | CLERGY_ROLES | FIELD_ROLES | MARKET_WARDEN_ROLES
            | {SHERIFF_ROLE_NAME, CLERK_ROLE_NAME, "Visiting", "Merchant", "Shadow", "Contact"}
            | set(REEVE_ROLE_NAMES))
    cands = []
    for cid, (rlist, noble, dob, _lid) in pool.items():
        if noble or (set(rlist) & excl):
            continue
        if dob is not None and g_date is not None:
            d0 = dob.date() if hasattr(dob, "hour") else dob
            age = g_date.year - d0.year - ((g_date.month, g_date.day) < (d0.month, d0.day))
            if age < 16:
                continue
        cands.append(cid)
    if not cands:
        if len(_WATCH_ROSTER_CACHE) >= 128:
            _WATCH_ROSTER_CACHE.clear()
        _WATCH_ROSTER_CACHE[ckey] = {}
        return {}
    try:
        from db import holy_day as _hd_w
        confined = _hd_w.confined_among(conn, cands)
        cands = [c for c in cands if c not in confined]
    except Exception:
        pass
    cands.sort(key=lambda c: (1 if c in wp_map else 0, zlib.crc32(f"{c}|fbwatch".encode()), c))
    limit = 4 if len(pool) > 200 else 2
    out = {cid: (idx % 2, False) for idx, cid in enumerate(cands[:limit])}
    if len(_WATCH_ROSTER_CACHE) >= 128:
        _WATCH_ROSTER_CACHE.clear()
    _WATCH_ROSTER_CACHE[ckey] = out
    return out


def town_watch_cids(conn, settlement_id, g_date=None):
    """Living patrol watch cids (dedicated watch or Settlement fallback) for priority sorting."""
    return set(_town_watch_roster(conn, settlement_id, g_date=g_date, use_cache=True))


def _town_watch_assignment(conn, cid, settlement, home, wp_fn, g_date, mod, hour, ctx=None):
    """Return watch patrol schedule dict if `cid` is on active town watch shift now, else None."""
    if not settlement or settlement.get("type") not in ("Settlement", "Village"):
        return None
    sid = settlement["id"]
    stype = settlement.get("type")
    tw_map = getattr(ctx, "town_watch", None) if ctx is not None else None
    if tw_map is not None and sid in tw_map:
        roster = tw_map[sid]
    else:
        roster = _town_watch_roster(conn, sid, g_date=g_date, stype=stype)
        if ctx is not None:
            if tw_map is None:
                tw_map = {}
                try:
                    ctx.town_watch = tw_map
                except Exception:
                    tw_map = None
            if tw_map is not None:
                tw_map[sid] = roster
    entry = roster.get(cid)
    if entry is None:
        return None
    shift, is_sgt = entry
    if is_sgt and g_date is not None and not world_clock.household_night(g_date, mod) and (7 * 60 + 30 <= mod < 17 * 60 + 30):
        return None
    on_shift = (6 <= hour < 18) if shift == 0 else (hour >= 18 or hour < 6)
    if not on_shift:
        return None
    _dark = world_clock.is_dark(g_date, mod) if g_date else (hour >= 18 or hour < 6)
    wp = wp_fn() if callable(wp_fn) else wp_fn
    anchor = wp if (wp and wp.get("type") == "Structure") else home
    out = {"activity": "Walking the watch" if _dark else "On patrol",
           "node": settlement, "patrol": True}
    if anchor and anchor.get("type") == "Structure":
        out["home_of"] = anchor["id"]
    return out


def _sheriff_post(conn, cid, home):
    """The county town's Town Hall (City Hall) where shire_session stamps the
    sheriff, as a node dict; his own `home` when the hall is unbuilt or
    anything fails. Asked only of a sheriff, so it costs nobody else a read."""
    try:
        from db import shire_session, clergy_gen
        county = clergy_gen._county_above(conn, home["id"]) if home else None
        hall = shire_session.hall_of(conn, county) if county else None
        if hall and hall.get("structure_id"):
            node = _node_dict(_one(
                conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                {"id": hall["structure_id"]}))
            if node:
                return node
    except Exception:
        pass
    return home


def _reeve_hall(conn, settlement, home):
    """The settlement's Town Hall / City Hall structure when one exists, as a
    node dict; else `home`. Reuses clergy_gen._structures_of and
    shire_session.HALL_SUBCATS (the same reader shire_session.hall_of uses,
    scoped to this settlement so a village reeve stays at home). Asked only of
    a reeve/mayor, so it costs nobody else a read."""
    try:
        if settlement and settlement.get("id"):
            from db import shire_session, clergy_gen
            by_sub = clergy_gen._structures_of(conn, settlement["id"])
            for sub in shire_session.HALL_SUBCATS:
                for bid in by_sub.get(sub, ()):
                    node = _node_dict(_one(
                        conn,
                        "MATCH (l:LocationNode {id: $id}) "
                        "RETURN l.id, l.name, l.type, l.x, l.y",
                        {"id": bid}))
                    if node:
                        return node
    except Exception:
        pass
    return home


def _named_structure_in(conn, settlement, pattern):
    if not settlement:
        return None
    return _node_dict(_one(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        f"WHERE b.type = 'Structure' AND ({pattern}) "
        "RETURN b.id, b.name, b.type, b.x, b.y ORDER BY b.id LIMIT 1",
        {"sid": settlement["id"]}))


def _journey_of(conn, cid):
    row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    if not row or not row[0]:
        return None
    try:
        journeys = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    for j in journeys:
        if j.get("char_id") == cid:
            return j
        # Party journeys carry a retinue: everyone riding in the train is on
        # the road too, not at their station back home.
        party = j.get("party") or {}
        if cid in (party.get("companions") or []) or cid in (party.get("guards") or []):
            return j
    return None


def market_weekday(settlement):
    """The weekday (Monday 0 .. Sunday 6) the settlement keeps its market: the same rule as
    _is_market_day (ordinal % 7), told as a weekday. None for no settlement."""
    sid = settlement.get("id") if isinstance(settlement, dict) else settlement
    if not sid:
        return None
    import datetime
    import zlib
    wd = int((zlib.crc32(f"mkt|{sid}".encode()) % 100_000) / 100_000.0 * 7)
    return datetime.date.fromordinal(wd or 7).weekday()


def _is_market_day(settlement, g_date):
    """Once a week the square fills — the weekday is h01-keyed per
    settlement (finances M3), so everyone agrees without any stored state."""
    if not settlement or not g_date:
        return False
    sid = settlement.get("id") if isinstance(settlement, dict) else settlement
    if not sid:
        return False
    import zlib
    wd = int((zlib.crc32(f"mkt|{sid}".encode()) % 100_000) / 100_000.0 * 7)
    try:
        if g_date.toordinal() % 7 != wd:
            return False
    except Exception:
        return False
    # A TOWN'S LIBERTY (db/town_liberties.py): a place the lord's charters have dealt without the
    # market holds no market day. A set lookup, asked only on the place's own weekday.
    from db import town_liberties
    return not town_liberties.market_lacking(sid)


def _public_justice_any(conn, g_date, minutes):
    """Is any public punishment's crowd or hold on now (db/public_justice, memoised)?"""
    try:
        from db import public_justice as _pj
        if g_date is None:
            return False
        return bool(_pj.active(conn, g_date.toordinal() * 1440 + int(minutes or 0) % 1440))
    except Exception:
        return False


def _public_justice_held(conn, cid, g_date, minutes, ctx=None):
    """resolve_schedule's answer for a soul held on a green (the stocks' term, the lash's
    kneel), or None. Fail-soft None."""
    try:
        from db import public_justice as _pj
        if not _public_justice_any(conn, g_date, minutes):
            return None
        held = _pj.schedule_subject(conn, cid, g_date, minutes)
        if not held:
            return None
        doom, town = held
        node = ctx.node_dict(town) if ctx else None
        if not node:
            node = _node_dict(_one(
                conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                {"id": town}))
        if not node:
            return None
        return {"activity": _pj.SUBJECT_ACTS[doom], "node": node}
    except Exception:
        return None


def _public_justice_watch(conn, cid, settlement, g_date, minutes):
    """resolve_schedule's answer for a townsman whose die sends him to watch a public
    punishment on his own town's green, or None. Fail-soft None."""
    try:
        from db import public_justice as _pj
        sid = settlement.get("id") if isinstance(settlement, dict) else settlement
        if not sid or not _public_justice_any(conn, g_date, minutes):
            return None
        act = _pj.schedule_watch(conn, cid, sid, g_date, minutes)
        if not act:
            return None
        node = settlement if isinstance(settlement, dict) else None
        if not node:
            return None
        return {"activity": act, "node": node}
    except Exception:
        return None


def _vampire_in_sun(conn, cid, day_key, hour, ctx=None):
    """Is `cid` a vampire in an hour the sun touches (vampire_sun.sun_in_hour)?
    Memoises vampire cids on `ctx` in bulk passes so town schedules pay one
    query per pass instead of one per soul. Fail-soft False."""
    try:
        from db.vampire_sun import sun_in_hour
        if not sun_in_hour(day_key, hour):
            return False
        if ctx is not None:
            vset = getattr(ctx, "_vampire_cids", None)
            if vset is None:
                vset = {
                    r[0] for r in _rows(
                        conn,
                        "MATCH (c:Character) WHERE 'Vampire' IN coalesce(c.hidden_traits, []) "
                        "RETURN c.id",
                    )
                }
                ctx._vampire_cids = vset
            return cid in vset
        from db.vampire import is_vampire
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
                   {"id": cid})
        return bool(row and is_vampire(row[0]))
    except Exception:
        return False


def _indoor_shelter(conn, cid, home, fort=None, ctx=None):
    """Best indoor (Structure/Room) shelter for a vampire out of the sun."""
    if isinstance(home, dict) and home.get("type") in ("Structure", "Room"):
        return home
    bed = ctx.bed_of(cid) if ctx else _bed_of(conn, cid)
    if isinstance(bed, dict) and bed.get("type") in ("Structure", "Room"):
        return bed
    fid = (fort.get("id") if isinstance(fort, dict) else None) or (
        home.get("id") if isinstance(home, dict) and home.get("type") == "Fortification" else None)
    if fid and conn is not None:
        try:
            row = _one(
                conn,
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' "
                "RETURN s.id, s.name, s.type ORDER BY s.id LIMIT 1", {"f": fid})
            if row:
                return {"id": row[0], "name": row[1], "type": row[2]}
        except Exception:
            pass
    return home or fort


def _shelter_vampire_result(conn, cid, res, home, day_key, hour, ctx=None):
    """Keep vampires indoors during any daylight hour across town/castle schedules."""
    if not res or not isinstance(res, dict) or not home:
        return res
    act = str(res.get("activity") or "")
    if act in ("Asleep", "In the stocks", "At the post") or act.startswith("On the road"):
        return res
    node = res.get("node") or {}
    nt = node.get("type") or ""
    outdoors = bool(res.get("outdoor")) or nt in ("Settlement", "Village", "Hamlet", "Fortification")
    if not outdoors and nt == "Room":
        if not _vampire_in_sun(conn, cid, day_key, hour, ctx=ctx):
            return res
        try:
            from db.vampire_sun import open_sky
            outdoors = bool(open_sky(conn, node.get("id")))
        except Exception:
            outdoors = False
    elif not outdoors:
        return res
    elif not _vampire_in_sun(conn, cid, day_key, hour, ctx=ctx):
        return res
    if not outdoors:
        return res
    shelter = _indoor_shelter(conn, cid, home, fort=(node if nt == "Fortification" else None), ctx=ctx)
    return {"activity": "Indoors out of the sun", "node": shelter}


AWAY_ACTIVITY = "In the lord's company"


def _outdoor_root(conn, node_id, memo=None):
    """The Settlement / Village / Fortification a node stands in (itself, if it
    is one), or None. Walks CONTAINS upward; LOCATED_IN does not nest."""
    if memo is not None and node_id in memo:
        return memo[node_id]
    cur, out = node_id, None
    for _ in range(8):
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
        if not row:
            break
        if row[0] in ("Settlement", "Village", "Fortification"):
            out = cur
            break
        up = _one(conn,
                  "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                  "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        if not up:
            break
        cur = up[0]
    if memo is not None:
        memo[node_id] = out
    return out


def _away_with_lord(conn, cid, ctx=None):
    """{"activity", "node"} for a soul of the lord's last-trip company whose
    anchor lies in the place that trip ended, when that place is a town or a
    village (at another lord's castle the house's own routine places its
    guests); else None. One read of GameState.last_trip per bulk context."""
    try:
        from db.journey_runtime import last_trip_company
        trip = getattr(ctx, "_away_trip", None) if ctx is not None else None
        if trip is None:
            trip = last_trip_company(conn)
            if ctx is not None:
                try:
                    ctx._away_trip = trip
                except Exception:
                    pass
        to, cids = trip
        if not to or cid not in cids:
            return None
        # (review 2026-11-10) Arrested or put in the stocks in the town he is
        # visiting, she is the law's, not his company: her ordinary branches
        # (and the gaol's own placement) answer for her.
        from db.journey_runtime import company_at_liberty
        if cid not in company_at_liberty(conn, [cid]):
            return None
        memo = getattr(ctx, "_away_roots", None) if ctx is not None else None
        if memo is None:
            memo = {}
            if ctx is not None:
                try:
                    ctx._away_roots = memo
                except Exception:
                    pass
        root = _outdoor_root(conn, to, memo)
        if not root:
            return None
        rt = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": root})
        if not rt or rt[0] == "Fortification":
            return None
        home = _home_of(conn, cid)
        if not home or _outdoor_root(conn, home["id"], memo) != root:
            return None
        node = _node_dict(_one(
            conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
            {"id": root}))
        if not node:
            return None
        g_date, minutes = ctx.clock if ctx is not None else _clock(conn)
        hour = (minutes // 60) % 24
        if _abed(g_date, hour):
            bed = _bed_of(conn, cid)
            if bed and _outdoor_root(conn, bed["id"], memo) == root:
                return {"activity": "Asleep", "node": bed}
            # A bed the lord booked for her in a house of this place (WP-I:
            # the counter books his company; /api/end-scene puts her in it).
            try:
                from db import lodging as _lod
                from db import drama_engine as _de
                _at = _de.abs_of(g_date, minutes) if g_date else None
                bk = _lod.booked_room_of(conn, cid, _at)
                rid = _lod.room_id_of(conn, bk[0], bk[1]) if bk else None
                if rid and _outdoor_root(conn, rid, memo) == root:
                    booked = _node_dict(_one(
                        conn, "MATCH (l:LocationNode {id: $id}) "
                              "RETURN l.id, l.name, l.type, l.x, l.y", {"id": rid}))
                    if booked:
                        return {"activity": "Asleep", "node": booked}
            except Exception as exc:
                print(f"[schedule] booked bed check skipped for {cid}: {exc}")
        return {"activity": AWAY_ACTIVITY, "node": node}
    except Exception as exc:
        print(f"[schedule] away-with-the-lord check skipped for {cid}: {exc}")
        return None


VISITING_ROLE = "Visiting"        # db/merchant_stay.ROLE: the marker of a merchant staying in a town
VISITING_OPEN_MIN = 8 * 60        # his stall opens at eight, closes with the market (MARKET_CLOSE_MIN)


def _visiting_merchant(conn, cid, home, g_date, minutes, hour, day_key, ctx):
    """A staying merchant's day (see resolve_schedule). Uses seasonal daylight
    market_hours with soft per-merchant arrival/pack-up jitter."""
    settlement = ctx.settlement_of(home) if ctx else _settlement_of(conn, home)
    if not settlement or settlement.get("type") not in ("Settlement", "Village"):
        return None
    mod = int(minutes or 0) % 1440
    from db import town_fair as _town_fair
    _fair = _town_fair.fair_on(conn, settlement["id"], g_date) if g_date else False
    op_m, cl_m = world_clock.market_hours(g_date, is_fair=_fair)
    m_in = op_m + world_clock.phase_jitter(cid, day_key, "vm_in", -10, 12)
    m_out = cl_m + world_clock.phase_jitter(cid, day_key, "vm_out", -15, 8)
    if m_in <= mod < m_out:
        return {"activity": "At the market", "node": settlement}
    if _abed_min(cid, g_date, mod, day_key, hour):
        # the loft he paid for, when the ledger holds it; else the taproom floor of his house
        try:
            from db import lodging as _lod
            from db import drama_engine as _de
            bk = _lod.booked_room_of(conn, cid, _de.abs_of(g_date, minutes) if g_date else None)
            rid = _lod.room_id_of(conn, bk[0], bk[1]) if bk else None
            if rid:
                booked = _node_dict(_one(
                    conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                    {"id": rid}))
                if booked:
                    return {"activity": "Asleep", "node": booked}
        except Exception as exc:
            print(f"[schedule] booked bed check skipped for {cid}: {exc}")
        return {"activity": "Asleep", "node": home}
    try:
        from db import merchant_stay as _ms_kin
        _kh_id = _ms_kin.evening_kin_house(conn, cid, mod / 60.0)
    except (ImportError, AttributeError):
        _kh_id = None
    except Exception:
        _kh_id = None
    if _kh_id:
        _kh_node = ctx.node_dict(_kh_id) if ctx else None
        if not _kh_node:
            _kh_node = _node_dict(_one(
                conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                {"id": _kh_id}))
        if _kh_node:
            return {"activity": "Visiting kin", "node": _kh_node}
    if mod < m_in:
        return {"activity": "Breaking their fast", "node": home}
    dusk = int(world_clock.sun_times(g_date)["civil_dusk"])
    ev_in = min(18 * 60, dusk + 20) + world_clock.phase_jitter(cid, day_key, "vm_ev", -10, 10)
    if mod < ev_in:
        return {"activity": "About the streets", "node": settlement}
    return {"activity": "At table", "node": home}


def _siege_blocks(conn, src, dst, g_date=None):
    try:
        from db import conditions as _c
        return _c.crosses_siege(conn, src, dst, g_date.toordinal() if hasattr(g_date, "toordinal") else None)
    except Exception: return False

def _is_besieged_node(conn, node_id, g_date=None):
    try:
        from db import conditions as _c
        return _c.besieged_at_safe(conn, node_id, g_date.toordinal() if hasattr(g_date, "toordinal") else None) is not None
    except Exception: return False


def resolve_schedule(conn, cid, roles=None, ctx=None):
    """
    Where a character is right now and what they are doing.
    Returns {"activity": str, "node": {...}} or None.
    Wraps _resolve_schedule_core to shelter vampires indoors during daylight.
    """
    res = _resolve_schedule_core(conn, cid, roles=roles, ctx=ctx)
    if not res:
        return res
    home = ctx.home_of(cid) if ctx else _home_of(conn, cid)
    if home is None:
        return res
    g_date, minutes = ctx.clock if ctx else _clock(conn)
    hour = (minutes // 60) % 24
    day_key = str(g_date) if g_date else "day"
    return _shelter_vampire_result(conn, cid, res, home, day_key, hour, ctx=ctx)


def _resolve_schedule_core(conn, cid, roles=None, ctx=None):
    """
    Where a character is right now and what they are doing.
    Returns {"activity": str, "node": {...}} or None.

    ctx: an optional bulk-read context (db/bulk_reads.CircleReadCtx) that
    answers the per-character point reads from prefetched maps — the circle
    panels resolve dozens of schedules per call and used to pay ~8 queries
    each here. ctx=None keeps every original query (and stays THE rule; the
    ctx methods mirror these reads exactly, proven by db/circle_probe.py).
    """
    # On the road beats every routine.
    journey = ctx.journey_of(cid) if ctx else _journey_of(conn, cid)
    if journey:
        if ctx:
            dest = ctx.node_dict(journey.get("to", ""))
        else:
            dest = _node_dict(_one(
                conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                {"id": journey.get("to", "")}))
        if dest:
            return {"activity": f"On the road to {dest['name']}", "node": dest}

    # AWAY WITH THE LORD beats every routine too (Living Towns, 2026-11-10). The
    # party that rode in with him stands anchored on the place they rode to, and
    # every branch below would read that anchor as HOME: his sister "dining in
    # the hall" of a town she is only visiting. While her anchor lies in the
    # place his last trip ended, she is in his company there; she sleeps only
    # where she has a bed in that place.
    away = _away_with_lord(conn, cid, ctx)
    if away:
        return away

    if ctx:
        if roles is None:
            roles = ctx.roles_of(cid)
        is_noble = ctx.is_noble(cid)
    else:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, c.is_noble", {"id": cid})
        if roles is None:
            roles = (row[0] if row else None) or []
        is_noble = bool(row[1]) if row else False
    role_set = set(roles)

    home = ctx.home_of(cid) if ctx else _home_of(conn, cid)
    if home is None:
        return None

    g_date, minutes = ctx.clock if ctx else _clock(conn)
    hour = (minutes // 60) % 24
    day_key = str(g_date) if g_date else "day"
    roll = _stable(cid, day_key)

    # PUBLIC JUSTICE (Living Towns P6, db/public_justice.py): a soul set in the stocks or
    # brought to the lash stands on the county town's green for it, whatever her day was.
    # One memoised read a few minutes; no draw added (roll above is untouched).
    _pj_held = _public_justice_held(conn, cid, g_date, minutes, ctx)
    if _pj_held:
        return _pj_held
    # A RITE OF THE TOWN (db/town_rites.py): the family and the few of the town asked to a
    # wedding, a baptism or a burying are in the church for its hour. A dict lookup on any day
    # with no rite (the store is read once, then kept until it is next written).
    try:
        from db import town_rites as _town_rites
        _rite_sc = _town_rites.schedule_for(conn, cid, g_date, minutes)
        if _rite_sc:
            return _rite_sc
    except Exception:
        pass
    # A STRANGER AT A TOWN'S FAIR (Living Towns, db/town_fair.py): a thin soul of another place the
    # street seeding drew to the square. Her day is the fair until it closes, ahead of her own
    # place's routine (a dict lookup when nobody is visiting; the street sweep would otherwise
    # send her home at the next quarter hour).
    from db import town_fair as _town_fair
    _vf = _town_fair.visiting_now(cid, g_date, minutes)
    if _vf:
        return _vf

    # A MERCHANT STAYING IN THE TOWN (Living Towns WP-M3, db/merchant_stay): his roles carry the
    # staying marker, his anchor is the inn (else the market house) of the town he sells in. He
    # keeps his stall from eight to the market's close every day, the rest is the traveller's, and
    # the night is his bed in the inn. Ahead of every routine below: he has none of the town's.
    if VISITING_ROLE in role_set:
        try:
            from db import visits as _visits_stay
            _sp = _visits_stay.staying_place_for(conn, cid, (int(minutes or 0) % 1440) / 60.0)
        except (ImportError, AttributeError):
            _sp = None
        except Exception:
            _sp = None
        if _sp:
            _sp_loc, _sp_act = _sp
            _sp_node = ctx.node_dict(_sp_loc) if ctx else None
            if not _sp_node and _sp_loc:
                _sp_node = _node_dict(_one(
                    conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                    {"id": _sp_loc}))
            if _sp_node:
                return {"activity": _sp_act, "node": _sp_node}
        _vm = _visiting_merchant(conn, cid, home, g_date, minutes, hour, day_key, ctx)
        if _vm:
            return _vm

    # Castle staff answer to the castle-day oracle, and its OUTDOOR posts
    # (gate, walls, yard) read as grounds presence: the same guard the
    # tick pass stands at the gate_passage is the wisp you see hanging
    # about when you approach the keep. Checked before the sleep gate —
    # the night watch is a watch. Everyone at an indoor task falls through
    # to the ordinary branches below, exactly as before.
    # Whether he RULES is read from HOLDS_TITLE (ctx.titled, or one alive-
    # checked fallback when ctx is None), never from the Ruler/Duke roles a
    # deposed lord keeps for life. 'Player' is the one role marker kept: the
    # player is always treated as lord. Lazy and memoised so castle staff,
    # who return from the first branch, never pay the fallback query.
    _ruler_memo = []

    def _holds_rule():
        if not _ruler_memo:
            if "Player" in role_set:
                _ruler_memo.append(True)
            elif ctx:
                _ruler_memo.append(cid in ctx.titled)
            else:
                from db import lieges as _lieges
                _ruler_memo.append(_lieges.is_ruler(conn, cid))
        return _ruler_memo[0]

    if role_set:
        from db.household_generator import role_key_of
        role_key = role_key_of(roles)
        # Only a soul STAMPED as a ruler is asked whether he still holds a
        # title: castle staff carry no such stamp and pay no query here (as
        # before the derivation; the ctx=None path is per soul per request).
        if role_key and not ((role_set & RULER_ROLES) and _holds_rule()):
            fort = ctx.fort_of(home) if ctx else _fort_of(conn, home)
            if fort is not None:
                # THE HALF-DAY (db/outings.py): on her faith's holy day a servant of the keep has
                # half of it to herself - at her kin's house in town, or off duty in the keep.
                # The cheap gates first: a day some faith keeps, the working hours, an allowlisted
                # servant role; otherwise nothing below is asked and nothing changes.
                from db import holy_day as _hd_castle
                from db import outings as _outings
                _st = None
                if (8 <= hour < 18 and g_date and role_key in _outings.OUTING_SERVANT_KEYS
                        and _hd_castle.any_day_on(g_date)):
                    try:
                        _st = _outings.status_now(conn, cid, g_date, int(minutes or 0) % 1440,
                                                  fort_id=fort.get("id"))
                    except Exception:
                        _st = None
                    if _st:
                        _kind, _info = _st
                        if _kind == "away":
                            _house = _info.get("house_node") or home
                            return {"activity": _outings.label(
                                _info["gender"], _info["town_name"], _info.get("dest_kind")),
                                "node": _house}
                        return {"activity": _outings.label(_info["gender"]), "node": fort}
                # THE OFFICE-ONLY FAITHS' HOUR (db/outings.py): a servant whose faith keeps only
                # the office is excused for its hour to the keep's chapel (the castle pass stands
                # her there; the dossier's likely room reads idle_engine._schedule_room).
                if (g_date and role_key in _outings.OUTING_SERVANT_KEYS
                        and _hd_castle.any_day_on(g_date)):
                    try:
                        _of = _outings.office_now(conn, cid, g_date, int(minutes or 0) % 1440,
                                                  fort_id=fort.get("id"))
                    except Exception:
                        _of = None
                    if _of:
                        return {"activity": _hd_castle.ACT_OFFICE, "node": fort}
                if g_date and 8 <= hour < 18 and not _vampire_in_sun(conn, cid, day_key, hour, ctx=ctx):
                    try:
                        from db import keep_errands as _ke_c
                        _ke_sc = _ke_c.schedule_for(
                            conn, cid, g_date, (int(minutes or 0) % 1440) / 60.0,
                            place_id=fort.get("id"))
                        if _ke_sc and not _siege_blocks(
                                conn, fort.get("id"), (_ke_sc.get("node") or {}).get("id"), g_date):
                            return _ke_sc
                    except Exception:
                        pass
                _ch_c, _cd_c = hour, day_key
                if g_date is not None and minutes is not None:
                    _ch_c, _cd_c = world_clock.phased_hour(
                        cid, g_date.toordinal() * 1440 + (int(minutes) % 1440), "castle", 1, 14)
                _fm_site = None
                if role_key == "foreman" and 7 <= _ch_c < 17:
                    try:
                        from db import construction_jobs as _cj_sm, foreman as _fm_sm, knights as _kn_sm
                        _pid_f = _kn_sm.player_id(conn)
                        _fm_info = _fm_sm.of_lord(conn, _pid_f) if _pid_f else None
                        if _fm_info and _fm_info.get("cid") == cid:
                            _fm_site = _cj_sm.active_site_for_lord(conn, _pid_f, fort_id=fort.get("id"))
                    except Exception:
                        _fm_site = None
                if role_key in ("guard", "guard_sergeant") and (_cp_map := _castle_patrol_map(conn, fort.get("id"), g_date, minutes)):
                    if (_cp := _cp_map.get(cid)) is not None:
                        if _vampire_in_sun(conn, cid, _cd_c, _ch_c, ctx=ctx):
                            return {"activity": "Indoors out of the sun", "node": _indoor_shelter(conn, cid, home, fort=fort, ctx=ctx)}
                        return {"activity": _cp["activity"], "node": fort, "outdoor": True, "patrol": True, "post": _cp["post"], "lantern": bool(_cp["lantern"])}
                    return {"activity": "Asleep" if _abed(_cd_c, _ch_c) else "Off watch in the guardroom", "node": home}
                target, act = castle_activity(role_key, cid, _cd_c, _ch_c, active_site=_fm_site)
                if target in VAMPIRE_SHADE_ROLES \
                        and _vampire_in_sun(conn, cid, _cd_c, _ch_c, ctx=ctx):
                    # Shelter ALL outdoor castle posts (courtyard, stables, kennels,
                    # mews, pleasance, battlements, watch posts) from daylight sun.
                    shelter = _indoor_shelter(conn, cid, home, fort=fort, ctx=ctx)
                    return {"activity": "Indoors out of the sun", "node": shelter}
                if _fm_site and target == "courtyard" and _fm_site.get("node"):
                    return {"activity": act, "node": _fm_site["node"], "outdoor": True}
                if target in OUTDOOR_CASTLE_POSTS:
                    return {"activity": act, "node": fort, "outdoor": True}

    is_ruler = _holds_rule()
    is_council = bool(role_set & COUNCIL_ROLES)
    is_clergy = bool(role_set & CLERGY_ROLES)
    is_field = bool(role_set & FIELD_ROLES)
    # There was no martial bucket at all. A household knight is not a ruler, is
    # not on the council, is not clergy, is not a field hand, and household-
    # minted knights are not is_noble either — so he fell all the way through to
    # the COMMONER branch and was handed peasant vocabulary: "At their labours",
    # "In the fields", "At the market". Asked what he was about, the model
    # elaborated that into carrying grain. His only escape was the outdoor-post
    # shortcut above, which fires solely between 9 and 17 and solely when a
    # Fortification sits above his home. outfit_store.is_martial is the same
    # oracle the wardrobe uses, so livery and duty now agree on who is a fighting
    # man. (Marshal and Constable stay COUNCIL: is_council is tested first, and
    # an officer of state keeps his office.)
    from db import outfit_store as _outfit_store
    is_martial = _outfit_store.is_martial(roles)

    # THE EVENING CUP (Living Inn C2): venue_life's ONE keyed tavern habit —
    # the same answer the tick seats them by, minute for minute — replaces the
    # 30-35% hash each branch below used to roll. Ahead of the night gate: a
    # patron whose keyed span runs past the household's bedtime is at the
    # tavern, not abed (the tick agrees). The habit itself turns away minors,
    # gentlefolk and anyone on duty, so rulers and nobles never reach a bench.
    _NO = object()
    settlement = _NO
    _wp_cache = []

    def _wp_node():
        if not _wp_cache:
            _wp_cache.append(_workplace_of(conn, cid, home, ctx=ctx))
        return _wp_cache[0]

    def _commuter_wp(sett):
        wp = _wp_node()
        if (wp and wp.get("type") == "Structure" and wp.get("id") != home.get("id")
                and not _is_open_market(conn, ctx, sett, day_key, wp)):
            return wp
        return None

    # THE DAY OF REST (Living Towns WP-H, db/holy_day.py): a townsman keeps his own faith's
    # weekly day. ONLY a soul who reaches the commoner branch below, in a Settlement or
    # Village (never a castle household, clergy, noble, council, sheriff, reeve, fighting
    # man), pays a faith read, and only in hours the day can touch (05:00-22:59). When
    # day_of is None (six days in seven, or no day for his faith) NOTHING below changes: no
    # draw added, removed or reordered. The OFFICE sits ahead of the evening cup and the
    # night gate on purpose: the Sisters' rite is 21:00 and the Norse 17:00, inside the cup's
    # hours, and an office is not a tavern bench or a bed. A secret faith keeps no visible day.
    # WHO KEEPS IT (review 2026-11-10): not the watch, not a soul the law holds (gaoled, in the
    # stocks, a prisoner), not a soul whose HOME is an always-manned house (the inn's keeper and
    # staff, the market's wardens: the counter never shuts). On a day no faith holds (Tuesday,
    # Wednesday) the hook is skipped whole: not even the faith is read.
    # (holy_day office & feast procession sit ahead of keep_errands so a morning reverse kin visit
    #  never pulls faithful townsfolk out of church office or a feast's procession.)
    from db import holy_day as _holy_day
    _hd = None
    if (_holy_day.any_day_on(g_date) and 5 <= hour < 23
            and not (is_ruler or is_clergy or is_council or is_noble or is_martial)
            and SHERIFF_ROLE_NAME not in role_set
            and not any(r in role_set for r in REEVE_ROLE_NAMES)
            and not _holy_day.watch_role(roles)):
        # the faith first: with no day today for it, the settlement is never walked
        try:
            if ctx:
                _hd_rid = ctx.faith_of(cid)
            else:
                from db import religion as _hd_religion
                _hd_rid = _hd_religion.religion_of(conn, cid)[0]
            _hd = _holy_day.day_of(_hd_rid, g_date)
        except Exception:
            _hd = None
        if _hd and _hd["secret"]:
            _hd = None
        _hd_stamp = (day_key, int(minutes or 0))
        if _hd:
            settlement = ctx.settlement_of(home) if ctx else _settlement_of(conn, home)
            if not (settlement and settlement.get("type") in ("Settlement", "Village", "Hamlet")):
                _hd = None
            elif _holy_day.manned_home(conn, settlement["id"], home.get("id"), _hd_stamp,
                                       workplace_id=(_wp_node() or {}).get("id")):
                _hd = None
            else:
                try:
                    _held = (ctx.confined_of(cid) if ctx
                             else cid in _holy_day.confined_among(conn, [cid]))
                except Exception:
                    _held = False
                if _held:
                    _hd = None
            if _hd and not (_hd.get("feast") or {}).get("secular"):
                _phase = _holy_day.office_phase(_hd, (minutes or 0) % 1440,
                                                cid=cid, day_key=day_key)
                if _phase:
                    _house = _holy_day.house_of(conn, settlement["id"], _hd["rid"], _hd_stamp)
                    if _phase == "office":
                        if _house:
                            return {"activity": _holy_day.ACT_OFFICE, "node": _house}
                        return {"activity": _holy_day.ACT_PRAYER, "node": home}
                    if _house and _wet(conn, ctx, settlement, minutes, day_key) != 2:
                        # (a FEAST's hour after the office is the procession, not the after-talk)
                        return {"activity": (_holy_day.ACT_GATHER if _phase == "gather"
                                             else _holy_day.ACT_PROCESSION if _phase == "procession"
                                             else _holy_day.ACT_AFTER),
                                "node": settlement, "door_of": _house["id"]}

    # KEEP ERRANDS (db/keep_errands.py): reverse holy-day kin visits, weekly shop deliveries, and
    # estate manor-tithe runs up to the keep (never overriding sleep, render_day, outings, Visiting,
    # or the faithful's church office / feast procession).
    _mod_ke = (int(minutes or 0) % 1440) if minutes is not None else None
    if (g_date and 8 <= hour < 18 and not (is_ruler or is_clergy or is_council or is_noble)
            and not _abed_min(cid, g_date, _mod_ke, day_key, hour)
            and not _vampire_in_sun(conn, cid, day_key, hour, ctx=ctx)):
        try:
            from db import keep_errands as _ke_t
            if settlement is _NO and ctx is not None:
                settlement = ctx.settlement_of(home)
            _ke_pid = settlement["id"] if (settlement is not _NO and settlement) else home.get("id")
            _ke_sc = _ke_t.schedule_for(conn, cid, g_date, (_mod_ke if _mod_ke is not None else hour * 60) / 60.0,
                                        place_id=_ke_pid)
            if _ke_sc and not _siege_blocks(
                    conn, _ke_pid, (_ke_sc.get("node") or {}).get("id"), g_date):
                return _ke_sc
        except Exception:
            pass
    _rest = bool(_hd and _hd["rest"] == "full")
    _mod_now = (minutes or 0) % 1440

    # REAL PATROLLING TOWN WATCHMEN (above bedtime so night patrols walk the streets).
    if not is_noble:
        if settlement is _NO:
            settlement = ctx.settlement_of(home) if ctx else _settlement_of_cached(conn, home)
        _watch_out = _town_watch_assignment(
            conn, cid, settlement, home, _wp_node, g_date, _mod_now, hour, ctx=ctx)
        if _watch_out:
            return _watch_out

    _cup = None
    try:
        from db import venue_life as _venue_life
        _arr_lo = _venue_life.evening_arrival_bounds(g_date)[0]
        if _arr_lo <= _mod_now < _venue_life.LATEST_LEAVE:
            if settlement is _NO:
                settlement = ctx.settlement_of(home) if ctx else _settlement_of(conn, home)
            _cup = _venue_life.evening_cup(conn, cid, home, g_date, _mod_now, ctx=ctx,
                                           settlement=settlement)
    except Exception:
        _cup = None
    if _cup and not (hour < 19 and any(r in role_set for r in REEVE_ROLE_NAMES)):
        return {"activity": f"An evening cup at {_cup['name']}", "node": _cup}

    # PUBLIC JUSTICE (Living Towns P6, db/public_justice.py): while the stocks, the lash or a
    # dawn's rope are done on this soul's own town green, her keyed die may send her to watch
    # for the hour - ahead of the night gate (a hanging's crowd gathers before dawn). Never a
    # noble; the castle households returned above. Nothing changes when no spectacle is on.
    if not is_noble:
        _pj_town = settlement
        if _pj_town is _NO and _public_justice_any(conn, g_date, minutes):
            settlement = ctx.settlement_of(home) if ctx else _settlement_of(conn, home)
            _pj_town = settlement
        if _pj_town is not _NO and _pj_town:
            _pj_watch = _public_justice_watch(conn, cid, _pj_town, g_date, minutes)
            if _pj_watch:
                return _pj_watch

    # Night belongs to everyone equally — minute-accurate with per-soul jitter so
    # households filter abed and rise smoothly instead of snapping on :00.
    if _abed_min(cid, g_date, _mod_now if minutes is not None else None, day_key, hour):
        bed = ctx.bed_of(cid) if ctx else _bed_of(conn, cid)
        return {"activity": "Asleep", "node": bed or home}
    # A later evening the season keeps awake reads as the 20:00 entry.
    hour = _evening(hour)
    _sh = _evening(_shour(cid, day_key, "role_sh", _mod_now, -12, 12)) if minutes is not None else hour

    if settlement is _NO:
        settlement = ctx.settlement_of(home) if ctx else _settlement_of(conn, home)

    if is_ruler:
        if _sh < 8:
            return {"activity": "At their morning toilette", "node": home}
        if _sh < 12:
            return {"activity": "Holding court", "node": home}
        if _sh < 14:
            return {"activity": "Dining in the hall", "node": home}
        if _sh < 17:
            _ride_out = roll < 0.5 and not _is_besieged_node(conn, home.get("id"), g_date)
            target = settlement if _ride_out else home
            act = "Riding the demesne" if _ride_out else "At their ledgers"
            return {"activity": act, "node": target or home,
                    "outdoor": _ride_out}
        return {"activity": "At the hearth", "node": home}

    if is_clergy:
        # Find their holy house by canonical blob subcategory — display
        # names vary by faith (Mosque, Hof, Synagogue...), the blob doesn't.
        # Name-CONTAINS stays as fallback for pre-blob structures.
        church = _named_structure_in(
            conn, settlement,
            "b.blob CONTAINS '\"charter_subcategory\": \"Church\"' "
            "OR b.blob CONTAINS '\"charter_subcategory\": \"Cathedral\"' "
            "OR b.blob CONTAINS '\"charter_subcategory\": \"Chapel\"' "
            "OR b.blob CONTAINS '\"charter_subcategory\": \"Monastery\"' "
            "OR b.blob CONTAINS '\"charter_subcategory\": \"Isolated Monastery\"' "
            "OR b.blob CONTAINS '\"kind\": \"Hermitage\"' "
            "OR b.blob CONTAINS '\"charter_subcategory\": \"Shrine\"'",
        ) or _named_structure_in(
            conn, settlement,
            "b.name CONTAINS 'Church' OR b.name CONTAINS 'Chapel' OR b.name CONTAINS 'Cathedral' OR b.name CONTAINS 'Abbey'",
        )
        # On the faith's service day, the office itself (religion epic, M5).
        _rid = None
        try:
            from db import religion as _religion
            from db import religion_calendar as _relcal
            _rid, _ = _religion.religion_of(conn, cid)
            _slot = _relcal.service_slot(_rid) if _rid else None
        except Exception:
            _slot = None
        # A CITY'S GREAT CHURCH (Living Towns, db/city_life.py): the bishop keeps his office in the
        # Cathedral; a town, or any other cleric, is as it was.
        from db import city_life as _city_life
        church = _city_life.great_church(conn, settlement, role_set, _rid, church, home=home)
        # TODO(schedule-epic): this is the ONLY branch in resolve_schedule that
        # consults service_slot, so the office has a celebrant and no
        # CONGREGATION — on Thursday at 17:00 the volkhv leads a rite while every
        # other soul in the county is at the plough. religion_calendar already
        # answers who worships when, per faith; nobody but the clergy asks it.
        # See plans/schedule-epic-worship-and-daily-rhythm.md.
        if _slot and g_date and g_date.weekday() == _slot[0] and hour == _slot[1]:
            return {"activity": "Leading the holy office", "node": church or home}
        # A FEAST of his faith (holy_day.day_of): he leads the feast's office at the feast hour and
        # then the procession from his church to the square (a town; a keep's chaplain has no street).
        try:
            _fd = _holy_day.day_of(_rid, g_date) if (g_date and _rid and _holy_day.any_day_on(g_date)) else None
        except Exception:
            _fd = None
        if _fd and _fd.get("feast") and not _fd["secret"] and not _fd["feast"].get("secular"):
            # a city's feast sets out from the Cathedral (its clergy of the faith lead from it)
            church = _city_life.great_church(conn, settlement, role_set, _rid, church, feast=True)
            # A TOWN's feast is kept in the house of HIS OWN faith (the one the congregation walks to:
            # holy_day.house_of), not whichever church-like building the name search found first
            # (a Mosque, a Hof, a Synagogue, or a second faith's chapel); a city keeps its Cathedral.
            _f_house = None
            if settlement and settlement.get("type") in ("Settlement", "Village"):
                try:
                    _f_house = _holy_day.house_of(conn, settlement["id"], _rid,
                                                  (day_key, int(minutes or 0)))
                except Exception:
                    _f_house = None
            _f_house = _f_house or church
            if hour == _fd["hour"]:
                return {"activity": "Leading the holy office", "node": _f_house or home}
            # ...and in a STORM the folk stay indoors, so he does not march out alone
            # (the congregation's procession is gated on the same weather)
            if (hour == _fd["hour"] + 1 and _f_house and settlement
                    and settlement.get("type") in ("Settlement", "Village")
                    and _wet(conn, ctx, settlement, minutes, day_key) != 2):
                return {"activity": _town_fair.ACT_LEADING, "node": settlement,
                        "door_of": _f_house.get("id")}
        if _sh < 9 or 17 <= _sh < 19:
            return {"activity": "At prayer", "node": church or home}
        return {"activity": "Tending the parish", "node": church or home}

    if is_council:
        if _sh < 8:
            return {"activity": "Breaking their fast", "node": home}
        if _sh < 17:
            return {"activity": "Serving at council", "node": home}
        # (The evening cup is venue_life's, above the night gate.)
        return {"activity": "At the hearth", "node": home}

    if SHERIFF_ROLE_NAME in role_set:
        if _sh < 8:
            return {"activity": "Breaking their fast", "node": home}
        if _sh < 17:
            return {"activity": "Keeping the shire's peace",
                    "node": _sheriff_post(conn, cid, home)}
        return {"activity": "At the hearth", "node": home}

    if (settlement and settlement.get("type") == "Village"
            and not (is_noble or is_martial or is_clergy or is_council)):
        from db import village_life as _village_life
        _vl_court = _village_life.schedule_for(conn, cid, settlement, g_date, minutes)
        if _vl_court:
            return _vl_court

    if (settlement and settlement.get("type") in ("Settlement", "Village")
            and any(r in role_set for r in REEVE_ROLE_NAMES)):
        if _sh < 8:
            return {"activity": "Breaking their fast", "node": home}
        if 8 <= _sh < 17:
            try:
                from db import render_day as _render_day
                if cid in _render_day.away_cids(conn):
                    return {"activity": "At the keep with the month's render", "node": home}
            except Exception:
                pass
        if 8 <= _sh < 17 and _is_market_day(settlement, g_date):
            return {"activity": "Overseeing the market", "node": settlement}
        if 8 <= _sh < 12:
            return {"activity": "About the town's business", "node": settlement}
        if 12 <= _sh < 13:
            return {"activity": "At table", "node": home}
        if 13 <= _sh < 17:
            return {"activity": "Hearing the town's complaints",
                    "node": _reeve_hall(conn, settlement, home)}
        if 17 <= _sh < 19:
            return {"activity": "Walking the bounds", "node": settlement}

    if (CLERK_ROLE_NAME in role_set and not is_noble and not _rest
            and settlement and settlement.get("type") == "Settlement"
            and 8 <= _sh < 17):
        if 12 <= _sh < 13:
            return {"activity": "At table", "node": home}
        return {"activity": "Keeping the hall's rolls",
                "node": _commuter_wp(settlement) or _reeve_hall(conn, settlement, home)}

    # MARKET WARDENS (before is_martial: "warden" matches _MARTIAL_WORDS, which
    # otherwise sent Market Wardens to drill instead of keeping the market).
    if (settlement and settlement.get("type") in ("Settlement", "Village")
            and (role_set & MARKET_WARDEN_ROLES)):
        _w_fair = _town_fair.fair_on(conn, settlement["id"], g_date) if g_date else False
        _w_op, _w_cl = world_clock.market_hours(g_date, is_fair=_w_fair)
        _w_in = _w_op - 15 + world_clock.phase_jitter(cid, day_key, "warden_in", -10, 10)
        _w_out = _w_cl + 15 + world_clock.phase_jitter(cid, day_key, "warden_out", -10, 10)
        if _w_in <= _mod_now < _w_out:
            return {"activity": "At the market", "node": settlement}
        if _mod_now < _w_in:
            return {"activity": "Breaking their fast", "node": home}
        return {"activity": "At the hearth", "node": home}

    # AT-HOME MERCHANTS (not on journey, not Visiting abroad): market/trade rhythm by day, home at hearth/bed.
    if (not is_noble and "Merchant" in role_set and settlement
            and settlement.get("type") in ("Settlement", "Village")):
        _m_fair = _town_fair.fair_on(conn, settlement["id"], g_date) if g_date else False
        _m_op, _m_cl = world_clock.market_hours(g_date, is_fair=_m_fair)
        _m_in = _m_op + world_clock.phase_jitter(cid, day_key, "merch_in", -10, 15)
        _m_out = _m_cl + world_clock.phase_jitter(cid, day_key, "merch_out", -15, 15)
        _m_dusk = min(18 * 60, int(world_clock.sun_times(g_date)["civil_dusk"]) - 15) + world_clock.phase_jitter(cid, day_key, "merch_ev", -10, 15)
        if _mod_now < _m_in:
            return {"activity": "Breaking their fast", "node": home}
        _m_wet = _wet(conn, ctx, settlement, minutes, day_key)
        _m_street = {"activity": "Tending their trade", "node": settlement}
        if home.get("type") == "Structure":
            _m_street["home_of"] = home["id"]
        if _m_in <= _mod_now < _m_out:
            if _m_wet >= 2:
                return {"activity": "Tending their trade", "node": home}
            return {"activity": "At the market", "node": settlement} if _street_die(cid, day_key, _mod_now) < 0.65 else _m_street
        if _mod_now < _m_dusk and _m_wet < 2 and _street_die(cid, day_key, _mod_now) < 0.65:
            return _m_street
        return {"activity": "At the hearth", "node": home}

    # Nobles without office: life about the court.
    if is_noble:
        if _sh < 9:
            return {"activity": "Breaking their fast", "node": home}
        if _sh < 12:
            return {"activity": "About the court", "node": home}
        if _sh < 14:
            return {"activity": "Dining in the hall", "node": home}
        if _sh < 18:
            _go_out = roll < 0.35 and not _is_besieged_node(conn, home.get("id"), g_date)
            act = "Taking the air" if _go_out else "At their letters"
            return {"activity": act,
                    "node": (settlement if _go_out else home) or home,
                    "outdoor": _go_out}
        return {"activity": "At the hearth", "node": home}

    # Fighting men: the garrison day. Drill, the butts, the walls, the guardroom
    # — never the fields and never the market stall.
    if is_martial:
        _m_post = _commuter_wp(settlement) or home
        if _sh < 8:
            return {"activity": "Breaking their fast", "node": home}
        if _sh < 12:
            act = "At drill in the yard" if roll < 0.6 else "Walking the walls"
            return {"activity": act, "node": _m_post}
        if _sh < 14:
            return {"activity": "At table", "node": home}
        if _sh < 18:
            if roll < 0.30:
                return {"activity": "At the butts", "node": _m_post}
            if roll < 0.55:
                return {"activity": "Seeing to harness and blade", "node": _m_post}
            return {"activity": "At drill in the yard", "node": _m_post}
        # (The evening cup is venue_life's, above the night gate.)
        return {"activity": "At the hearth", "node": home}

    # Commoners: the working day — with errands, because streets have people.
    # Three dice replace the old single daily `roll` (which left morning
    # walkers `roll > 0.74` and afternoon market-goers `roll < 0.22` disjoint,
    # emptied the main streets after 13:30 and after the stalls packed up at
    # 15:30, turned the whole street over at noon in one stroke, and sent
    # everyone not at a tavern indoors at 18:00 whatever the sky):
    #   - `_street_die(cid, day_key, mod)`: 2-hour buckets on each soul's own
    #     phase for morning and afternoon "About the streets", so faces come
    #     and go a few at a time and errands continue after 13:30 and 15:30;
    #   - `day_key + "|market"`: an independent afternoon market die before
    #     MARKET_CLOSE_MIN (15:30), so morning walkers can also visit a stall;
    #   - `day_key + "|evening"`: an early-evening stroll ("Taking the evening
    #     air", 18:00-19:59); all three and outdoor dining thin in rain/snow
    #     and clear the streets (and fields) in a storm (`_wet`).
    # Market day (finances M3): once a week, the same h01-keyed weekday for
    # the whole settlement, the square pulls a wider share of the parish.
    mkt = _is_market_day(settlement, g_date)
    mod = (minutes or 0) % 1440
    wet = _wet(conn, ctx, settlement, minutes, day_key)
    # THE TOWN'S FEAST, FAIR AND MARKET-DAY LIFE (Living Towns, db/town_fair.py). On the days of a
    # chartered town's fair its square is a market day's and more (the stalls stay open till the
    # fair closes); a performer or the contest-keeper of the square keeps his post; and on a feast
    # of the place's faith or at the fair a share of the town takes its ale on the green in the
    # afternoon (below). Settlements only; every answer is a (town, date) memo.
    _tf_town = bool(settlement and settlement.get("type") in ("Settlement", "Village"))
    _tf_fair = False
    if _tf_town:
        _tf_fair = _town_fair.fair_on(conn, settlement["id"], g_date)
        mkt = mkt or _tf_fair
        if wet < 2:
            _post = _town_fair.square_post(conn, settlement["id"], cid, g_date, mod)
            if _post:
                _p_out = {"activity": _post, "node": settlement}
                if _post == _town_fair.ACT_CRIER:
                    _p_out["crier"] = True
                return _p_out
        # THE GUILD MASTERS SIT (Living Towns, db/city_life.py): one afternoon a week a city's
        # masters keep the Guildhall. The weekday and the hour are tested before any read.
        if settlement.get("type") == "Settlement":
            from db import city_life as _city_life
            _gpost = _city_life.guild_post(conn, settlement["id"], cid, g_date, mod)
            if _gpost:
                return _gpost
    # DINNER IS STAGGERED (Living Towns WP-C). Every commoner used to sit "At
    # table" at home for the whole of 12:00-12:59, which emptied a 515-building
    # town at midday. Each soul now dines for DINNER_MINUTES in a window of its
    # own (stable per soul and day), and a share of the town takes dinner out
    # of doors, the larger on a market day. Outside its slot a soul follows the
    # morning or afternoon rule below. Keyed on _stable, never `random`; the
    # `roll` above is untouched so no other branch's answer changes.
    # THE NOON CUSTOM (venue_life.noon_dinner, beside the evening's cup): a commoner whose keyed
    # dinner-hour habit is on sits "At table" in the tavern for the span the tick seats her by -
    # and that IS her dinner (she does not also dine at home, below). HERE and not above the
    # posts: the stocks, the rite, the manor court, the square's post and the guild masters'
    # bench all returned already, and the town's head, the sheriff, the households and the clergy
    # never reach this branch - a post keeps its holder (the evening's rule), and the tick reads
    # this very answer for every written soul.
    _dines_at_inn = False
    if 11 <= hour < 15 and settlement:
        try:
            from db import venue_life as _venue_life_noon
            _ncup, _dines_at_inn = _venue_life_noon.noon_dinner(
                conn, cid, home, g_date, mod, ctx=ctx, settlement=settlement)
        except Exception:
            _ncup, _dines_at_inn = None, False
        if _ncup:
            return {"activity": f"At table at {_ncup['name']}", "node": _ncup}
    if hour >= 11 and hour < 14 and not _dines_at_inn:
        _mod = mod
        _dine_at = DINNER_EARLIEST + int(
            _stable(cid, day_key + "|dinner") * DINNER_SPREAD)
        if _dine_at <= _mod < _dine_at + DINNER_MINUTES:
            _out = _stable(cid, day_key + "|dine_out")
            _dine_p = DINE_OUT_MARKET if mkt else DINE_OUT
            if wet == 1:
                _dine_p *= WET_DINE_OUT_FACTOR
            elif wet == 2:
                _dine_p = 0.0
            if settlement and _out < _dine_p and settlement.get("type") in ("Settlement", "Village"):   # (no market, no cookshop in a Hamlet, Fortification or County)
                if _out < _dine_p / 2:
                    return {"activity": "Dinner at the market", "node": settlement}
                return {"activity": "At a cookshop", "node": settlement}
            return {"activity": "At table", "node": home}
    # THE CHILDREN AT PLAY (Living Towns P8, db/village_life.py): a village child by day, on the
    # green, on her own keyed die (the hours before and after dinner; not in a storm). Villages
    # only; her age from the bulk context's dob when there is one.
    if (settlement and settlement.get("type") in ("Village", "Hamlet") and wet < 2
            and 8 <= hour < 19):
        from db import village_life as _village_life
        _vl_dob = None
        if ctx:
            _vl_f = ctx.flags.get(cid)
            _vl_dob = _vl_f[2] if _vl_f else None
        _vl_play = _village_life.child_at_play(
            conn, cid,
            ({**settlement, "type": "Village"} if settlement.get("type") == "Hamlet" else settlement),
            g_date, hour, dob=_vl_dob, minute=mod)
        if _vl_play:
            return {"activity": "Playing in the lane", "node": settlement} if settlement.get("type") == "Hamlet" else _vl_play
    # COMMUTER WORKERS (distinct WORKS_AT Structure, not open-air Market): commute to
    # workplace 07:30..17:30 (jittered, non-rest-day unless HOLY_OPEN_SUBCATS/KEEPER_SUBCATS),
    # breakfast/dinner/evening/night at real residential home.
    _wp = _commuter_wp(settlement)
    if _wp is not None:
        _w_in = 7 * 60 + 30 + world_clock.phase_jitter(cid, day_key, "work_in", -15, 15)
        _w_out = 17 * 60 + 30 + world_clock.phase_jitter(cid, day_key, "work_out", -15, 15)
        if mod < _w_in:
            return {"activity": "Breaking their fast", "node": home}
        _wp_sub = _struct_subcat(conn, ctx, settlement, day_key, _wp["id"]) if settlement else ""
        try:
            from db.trade_engine import HOLY_OPEN_SUBCATS as _HOLY_OPEN
        except Exception:
            _HOLY_OPEN = frozenset({"Market", "Fish Market", "Inn", "Tavern"})
        if _w_in <= mod < _w_out and (not _rest or _wp_sub in _HOLY_OPEN or _wp_sub in _holy_day.KEEPER_SUBCATS):
            if not _rest:
                _yl = _yard_labours(conn, ctx, cid, role_set, settlement, home, day_key, hour, wet, _rest, mod=mod, workplace=_wp)
                if _yl:
                    return _yl
            return {"activity": "At their labours", "node": _wp}
    # Authoritative seasonal daylight market hours + per-soul filtering jitter.
    _mkt_open, _mkt_close = world_clock.market_hours(g_date, is_fair=_tf_fair)
    _dusk = int(world_clock.sun_times(g_date)["civil_dusk"])
    _ch = _shour(cid, day_key, "day_sh", mod, -15, 15) if minutes is not None else hour
    _day_end = min(18 * 60, _dusk - 25) + world_clock.phase_jitter(cid, day_key, "day_end", -10, 10)
    if _ch < 12:
        if is_field and settlement:
            if _rest:
                return {"activity": _holy_day.ACT_KEEPING, "node": home}
            if wet == 2:
                return {"activity": "At their labours", "node": home}
            return {"activity": "In the fields", "node": settlement}
        # Morning market traffic (stallholders & early shoppers, softly jittered inside open hours).
        _mkt_am_in = min(_mkt_close - 30, max(_mkt_open, _mkt_open + world_clock.phase_jitter(cid, day_key, "mkt_am_in", -10, 25)))
        _mkt_am_p = 0.35 if mkt else 0.18
        if wet == 1:
            _mkt_am_p *= WET_MARKET_FACTOR
        elif wet == 2:
            _mkt_am_p *= STORM_MARKET_FACTOR
        if (_mkt_am_in <= mod < _mkt_close and _stable(cid, day_key + "|market_am") < _mkt_am_p
                and settlement and settlement.get("type") in ("Settlement", "Village")):
            return {"activity": "At the market", "node": settlement}
        _morn_t = 0.55 if mkt else 0.74
        if wet == 1:
            _morn_t = 1.0 - (1.0 - _morn_t) * WET_STROLL_FACTOR
        if _rest:
            _morn_t = max(0.0, 1.0 - 1.6 * (1.0 - _morn_t))
        _st_am_lo = 9 * 60 + world_clock.phase_jitter(cid, day_key, "st_am", -15, 20)
        if mod >= _st_am_lo and wet < 2 and _street_die(cid, day_key, mod) > _morn_t and settlement:
            out = {"activity": "About the lane" if settlement.get("type") == "Hamlet" else "About the streets",
                   "node": settlement}
            if home.get("type") == "Structure" and settlement.get("type") in ("Settlement", "Village"):
                out["home_of"] = home["id"]
            return out
        if _rest:
            return {"activity": _holy_day.ACT_KEEPING, "node": home}
        _er = _errand(conn, ctx, cid, role_set, settlement, home, day_key, hour, minutes, wet)
        if _er:
            return _er
        if _wp is None:
            _yl = _yard_labours(conn, ctx, cid, role_set, settlement, home, day_key, hour, wet, _rest, mod=mod, workplace=_wp_node())
            if _yl:
                return _yl
            return {"activity": "At their labours", "node": home}
        return {"activity": "At the hearth", "node": home}
    # AN ALE ON THE GREEN: clamped ahead of winter civil dusk with per-soul departure jitter.
    if _tf_town and wet < 2:
        _g_lo, _g_hi = _town_fair.green_bounds(g_date, cid)
        if _g_lo <= mod < _g_hi:
            _gp = _town_fair.green_p(conn, settlement["id"], g_date)
            if wet == 1:
                _gp *= WET_MARKET_FACTOR
            if _gp and _stable(cid, day_key + "|green") < _gp:
                return {"activity": _town_fair.ACT_GREEN, "node": settlement}
    # Afternoon market guarded by its own seasonal _mkt_out so winter dusk-twilight
    # evening air can begin ahead of pitch dark without cutting market/fair sellers short.
    if not is_field and settlement and settlement.get("type") in ("Settlement", "Village"):
        _mkt_p = 0.5 if mkt else 0.22
        if wet == 1:
            _mkt_p *= WET_MARKET_FACTOR
        elif wet == 2:
            _mkt_p *= STORM_MARKET_FACTOR
        _mkt_out = min(_mkt_close + 10, max(_mkt_open + 60, _mkt_close + world_clock.phase_jitter(cid, day_key, "mkt_pm_out", -20, 10)))
        if mod < _mkt_out and _stable(cid, day_key + "|market") < _mkt_p:
            return {"activity": "At the market", "node": settlement}
    if mod < _day_end:
        if is_field and settlement:
            if _rest:
                return {"activity": _holy_day.ACT_KEEPING, "node": home}
            if wet == 2:
                return {"activity": "At their labours", "node": home}
            return {"activity": "In the fields", "node": settlement}
        _aft_t = 0.60 if mkt else 0.80
        if wet == 1:
            _aft_t = 1.0 - (1.0 - _aft_t) * WET_STROLL_FACTOR
        if _rest:
            _aft_t = max(0.0, 1.0 - 1.6 * (1.0 - _aft_t))
        if wet < 2 and _street_die(cid, day_key, mod) > _aft_t and settlement:
            out = {"activity": "About the lane" if settlement.get("type") == "Hamlet" else "About the streets",
                   "node": settlement}
            if home.get("type") == "Structure" and settlement.get("type") in ("Settlement", "Village"):
                out["home_of"] = home["id"]
            return out
        if _rest:
            return {"activity": _holy_day.ACT_KEEPING, "node": home}
        _er = _errand(conn, ctx, cid, role_set, settlement, home, day_key, hour, minutes, wet)
        if _er:
            return _er
        if _wp is None:
            _yl = _yard_labours(conn, ctx, cid, role_set, settlement, home, day_key, hour, wet, _rest, mod=mod, workplace=_wp_node())
            if _yl:
                return _yl
            return {"activity": "At their labours", "node": home}
        return {"activity": "At the hearth", "node": home}
    # Evening air anchored to daylight/dusk (so winter townsfolk don't stroll in pitch dark).
    _ev_p = EVENING_OUT if wet == 0 else (EVENING_OUT * WET_STROLL_FACTOR if wet == 1 else 0.0)
    _ev_lo = min(18 * 60, _dusk - 45) + world_clock.phase_jitter(cid, day_key, "ev_in", -15, 15)
    _ev_hi = min(20 * 60, _dusk + 20) + world_clock.phase_jitter(cid, day_key, "ev_out", -20, 10)
    if _ev_lo <= mod < _ev_hi and _stable(cid, day_key + "|evening") < _ev_p and settlement:
        out = {"activity": "Taking the evening air", "node": settlement}
        if home.get("type") == "Structure" and settlement.get("type") in ("Settlement", "Village"):
            out["home_of"] = home["id"]
        return out
    return {"activity": "At the hearth", "node": home}
