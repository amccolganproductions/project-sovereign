"""
Castle households — every fortification staffed like a real 1066 great house.

Three public faces:

  ensure_castle_household(conn, fort_id) — top the fort's roster up to its
      tier's composition (steward to spit-boy, chaplain to night watch).
      Idempotent: existing role-holders (the Liege's named Turn-0 council,
      the legacy Castellan) count toward their quotas. New heads are
      placeholder-class with PRE-ROLLED persisted traits, so the drama
      engine can seed deterministic events off them before any LLM runs.

  household_manifest(conn, fort_id) — the roster expressed as the room-
      requirements contract the castle plan generator builds against:
      one entry per chamber/dorm with owners and bed manifests, plus
      pallets placed inside work rooms, plus which work rooms must exist.

  baseline_relation(conn, a_id, b_id) — how two residents feel about each
      other when no stored edge exists: a deterministic trait-compatibility
      read (no O(N^2) edge writes for 100-head households).

Historical anchors: minor keep 15–30 souls, large castle 50+, magnate
household 120–196 (Joan de Valence). Servants LIVE IN; village workers
live out.
"""
import datetime
import json
import os
import random
import sys
import uuid
import zlib
from types import SimpleNamespace
try:
    from db import pass_memo as _pass_memo
except ImportError:
    import pass_memo as _pass_memo


from db.ages import is_infant, ROMANCE_MIN
from db.castle_tier import castle_tier
from db.generator import (
    calculate_attraction,
    calculate_fear,
    calculate_opinion,
    calculate_trust,
    generate_character,
)
from db.placeholder_generator import (
    FEMALE_NAMES,
    MALE_NAMES,
    PEASANT_SURNAMES,
    generate_dob,
    insert_placeholder_char,
)

# ---- the role catalog --------------------------------------------------------
# counts: headcount per tier (T1..T5). rank: family|officer|courtier|skilled|
# low|garrison. workroom: canonical room_role they work in (None = roving).
# sleep: SLEEP_KINDS entry ("pallet" sleeps in the workroom itself).
# gender: probability of Female. age: (lo, hi).
ROLE_CATALOG = {
    "steward":         {"title": "Steward",          "rank": "officer",  "workroom": "counting",   "sleep": "officer_chamber", "gender": 0.15, "age": (30, 60), "counts": (1, 1, 1, 1, 1)},
    "chamberlain":     {"title": "Chamberlain",      "rank": "officer",  "workroom": "wardrobe",   "sleep": "officer_chamber", "gender": 0.25, "age": (28, 58), "counts": (0, 1, 1, 1, 1)},
    "marshal":         {"title": "Marshal",          "rank": "officer",  "workroom": "armoury",    "sleep": "officer_chamber", "gender": 0.05, "age": (28, 55), "counts": (1, 1, 1, 1, 1)},
    "chaplain":        {"title": "Castle Chaplain",  "rank": "officer",  "workroom": "chapel",     "sleep": "officer_chamber", "gender": 0.10, "age": (30, 65), "counts": (1, 1, 1, 1, 2)},
    # workroom None: she attends the LADY, wherever the lady is (@family in
    # CASTLE_DAY), rather than haunting one room. It was "solar", so up to four
    # of them stood in the lord's private chamber from nine to five.
    "lady_in_waiting": {"title": "Lady-in-waiting",  "rank": "courtier", "workroom": None,         "sleep": "lodging_chamber", "gender": 1.00, "age": (16, 40), "counts": (0, 1, 2, 3, 4)},
    "household_knight": {"title": "Household Knight", "rank": "courtier", "workroom": "courtyard", "sleep": "lodging_chamber", "gender": 0.02, "age": (18, 45), "counts": (0, 1, 3, 5, 8)},
    "courtier":        {"title": "Courtier",         "rank": "courtier", "workroom": "great_hall", "sleep": "lodging_chamber", "gender": 0.45, "age": (18, 60), "counts": (0, 0, 2, 4, 8)},
    # Likewise: a physician keeps his simples in his own chamber and is SENT
    # FOR. "solar" posted him at the lord's bedside for eight hours a day.
    "physician":       {"title": "Physician",        "rank": "courtier", "workroom": None,         "sleep": "lodging_chamber", "gender": 0.15, "age": (32, 65), "counts": (0, 0, 1, 1, 1)},
    "tutor":           {"title": "Tutor",            "rank": "courtier", "workroom": "nursery",    "sleep": "lodging_chamber", "gender": 0.30, "age": (28, 60), "counts": (0, 0, 0, 1, 1)},
    "jester":          {"title": "Jester",           "rank": "skilled",  "workroom": "great_hall", "sleep": "servant_dorm",    "gender": 0.20, "age": (18, 45), "counts": (0, 0, 1, 1, 1)},
    "musician":        {"title": "Court Musician",   "rank": "skilled",  "workroom": "great_hall", "sleep": "servant_dorm",    "gender": 0.30, "age": (18, 50), "counts": (0, 0, 0, 1, 1)},
    "cook":            {"title": "Cook",             "rank": "skilled",  "workroom": "kitchen",    "sleep": "servant_dorm",    "gender": 0.25, "age": (26, 58), "counts": (1, 1, 1, 2, 2)},
    "under_cook":      {"title": "Under-cook",       "rank": "low",      "workroom": "kitchen",    "sleep": "pallet",          "gender": 0.40, "age": (15, 40), "counts": (0, 1, 2, 3, 5)},
    "kitchen_boy":     {"title": "Kitchen Boy",      "rank": "low",      "workroom": "kitchen",    "sleep": "pallet",          "gender": 0.10, "age": (8, 15),  "counts": (1, 1, 2, 3, 5)},
    "butler":          {"title": "Butler",           "rank": "skilled",  "workroom": "buttery",    "sleep": "servant_dorm",    "gender": 0.05, "age": (28, 58), "counts": (0, 1, 1, 1, 1)},
    "pantler":         {"title": "Pantler",          "rank": "skilled",  "workroom": "pantry",     "sleep": "servant_dorm",    "gender": 0.25, "age": (25, 55), "counts": (0, 0, 1, 1, 1)},
    "baker":           {"title": "Baker",            "rank": "skilled",  "workroom": "bakehouse",  "sleep": "servant_dorm",    "gender": 0.30, "age": (22, 55), "counts": (0, 0, 1, 1, 2)},
    "brewer":          {"title": "Brewer",           "rank": "skilled",  "workroom": "brewhouse",  "sleep": "servant_dorm",    "gender": 0.45, "age": (22, 55), "counts": (0, 0, 1, 1, 2)},
    "chambermaid":     {"title": "Chambermaid",      "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 1.00, "age": (14, 45), "counts": (2, 2, 4, 6, 8)},
    # Never minted: a chambermaid is CONVERTED into one while the household
    # holds a child under ages.NURSE_AGE (ensure_nursemaids), and back when it
    # holds none. Counts zero so top-ups leave her alone; she still counts
    # toward the chambermaids' quota (ensure_castle_household). Sleeps in the
    # Children's Chamber when there is one (household_manifest), else the dorm.
    "nursemaid":       {"title": "Nursemaid",        "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 1.00, "age": (14, 45), "counts": (0, 0, 0, 0, 0)},
    "wet_nurse":       {"title": "Wet-Nurse",        "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 1.00, "age": (18, 38), "counts": (0, 0, 0, 0, 0)},
    "laundress":       {"title": "Laundress",        "rank": "low",      "workroom": "laundry",    "sleep": "servant_dorm",    "gender": 1.00, "age": (16, 55), "counts": (1, 1, 2, 2, 3)},
    "hall_servant":    {"title": "Hall Servant",     "rank": "low",      "workroom": "great_hall", "sleep": "servant_dorm",    "gender": 0.40, "age": (14, 45), "counts": (0, 1, 2, 4, 6)},
    "stablemaster":    {"title": "Stablemaster",     "rank": "skilled",  "workroom": "stables",    "sleep": "servant_dorm",    "gender": 0.05, "age": (28, 58), "counts": (0, 1, 1, 1, 1)},
    "groom":           {"title": "Groom",            "rank": "low",      "workroom": "stables",    "sleep": "pallet",          "gender": 0.05, "age": (12, 35), "counts": (1, 2, 2, 3, 4)},
    "huntsman":        {"title": "Huntsman",         "rank": "skilled",  "workroom": "kennels",    "sleep": "servant_dorm",    "gender": 0.05, "age": (20, 50), "counts": (1, 1, 1, 2, 2)},
    "falconer":        {"title": "Falconer",         "rank": "skilled",  "workroom": "mews",       "sleep": "servant_dorm",    "gender": 0.15, "age": (20, 50), "counts": (0, 0, 1, 1, 1)},
    "kennelman":       {"title": "Kennelman",        "rank": "low",      "workroom": "kennels",    "sleep": "pallet",          "gender": 0.10, "age": (12, 40), "counts": (0, 0, 1, 1, 2)},
    "porter":          {"title": "Porter",           "rank": "low",      "workroom": "gatehouse",  "sleep": "barracks_bunks",  "gender": 0.02, "age": (25, 60), "counts": (1, 1, 1, 2, 2)},
    "courier":         {"title": "Courier",          "rank": "low",      "workroom": "stables",    "sleep": "servant_dorm",    "gender": 0.05, "age": (14, 40), "counts": (1, 1, 2, 2, 2)},
    # Pages are minted per-noble by ensure_page (travel epic M5), never by the
    # tier quota — counts stay zero so household top-ups leave them alone.
    # Body service is near-grown work (dressing a lord, carrying his words):
    # 11 is the FLOOR by design — younger reads wrong at the wardrobe.
    "page":            {"title": "Page",             "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 0.00, "age": (11, 16), "counts": (0, 0, 0, 0, 0)},
    "handmaid":        {"title": "Handmaid",         "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 1.00, "age": (11, 16), "counts": (0, 0, 0, 0, 0)},
    "guard_sergeant":  {"title": "Captain of the Guard", "rank": "garrison", "workroom": "gatehouse",  "sleep": "barracks_bunks",  "gender": 0.02, "age": (26, 50), "counts": (1, 1, 1, 1, 1)},
    "guard":           {"title": "Guard",            "rank": "garrison", "workroom": None,         "sleep": "barracks_bunks",  "gender": 0.02, "age": (17, 45), "counts": (4, 8, 13, 20, 27)},
    # The council's own officers. Minted by council_engine per ruler (and by
    # population_engine's court pass), never by the tier quota — counts stay
    # zero so household top-ups leave them alone, exactly as page/handmaid do.
    # They are here because role_key_of returns a CATALOG KEY, and without an
    # entry the Chancellor and the Spymaster resolved to None: no rank, no
    # workroom, no CASTLE_DAY row, and so the ruling family's day by default,
    # which is what put them in the lord's solar every afternoon.
    "chancellor":      {"title": "Chancellor",       "rank": "officer",  "workroom": None,         "sleep": "officer_chamber", "gender": 0.20, "age": (32, 62), "counts": (0, 0, 0, 0, 0)},
    "spymaster":       {"title": "Spymaster",        "rank": "officer",  "workroom": None,         "sleep": "officer_chamber", "gender": 0.30, "age": (28, 58), "counts": (0, 0, 0, 0, 0)},
    "seneschal":       {"title": "Seneschal",        "rank": "officer",  "workroom": "counting",   "sleep": "officer_chamber", "gender": 0.20, "age": (32, 62), "counts": (0, 0, 0, 0, 0)},
    "advisor":         {"title": "Advisor",          "rank": "courtier", "workroom": None,         "sleep": "lodging_chamber", "gender": 0.30, "age": (30, 65), "counts": (0, 0, 0, 0, 0)},
    "astrologer":      {"title": "Astrologer",       "rank": "courtier", "workroom": None,         "sleep": "lodging_chamber", "gender": 0.25, "age": (30, 70), "counts": (0, 0, 0, 0, 0)},
    "antiquarian":     {"title": "Antiquarian",      "rank": "courtier", "workroom": None,         "sleep": "lodging_chamber", "gender": 0.25, "age": (35, 70), "counts": (0, 0, 0, 0, 0)},
    # THE GAOLER (Realm Statecraft 2.4, the cell block): he keeps the cells'
    # keys (door_locks.KEY_OFFICES; his raw title is also a KEY_ROLE_WORDS
    # word), walks the dawn round in person (tick_engine._gaoler_round), and
    # keeps the gaol passage by day (schedule_model CASTLE_DAY). He beds with
    # the garrison beside the gate: the passage is a 1.4-2 m corridor once
    # the cells are cut from it. LAST in this table on purpose: the top-up
    # walks it in order with one rng, so a role added before the end would
    # re-deal every role after it. One per house; a palace keeps two
    # (ensure_castle_household's _gaoler_quota), and a castle built before
    # the cell block gets none (it has no cells for him to keep).
    "gaoler":          {"title": "Gaoler",           "rank": "low",      "workroom": "gaol",       "sleep": "barracks_bunks",  "gender": 0.02, "age": (28, 60), "counts": (1, 1, 1, 1, 1)},
    # Household roles for councillors' families (household-roles spec v1):
    # assigned deterministically from existing kin, never minted by tier quota.
    "keeper_of_linen": {"title": "Keeper of the linen", "rank": "skilled", "workroom": "laundry",   "sleep": "servant_dorm",    "gender": 1.00, "age": (18, 60), "counts": (0, 0, 0, 0, 0)},
    "squire":          {"title": "Squire",           "rank": "low",      "workroom": "courtyard",  "sleep": "servant_dorm",    "gender": 0.00, "age": (17, 21), "counts": (0, 0, 0, 0, 0)},
    "companion":       {"title": "Companion",        "rank": "low",      "workroom": None,         "sleep": "servant_dorm",    "gender": 1.00, "age": (7, 16),  "counts": (0, 0, 0, 0, 0)},
    # THE MASTER OF WORKS (townlay P6, R8/D12): ONE standing foreman, at the PLAYER'S seat
    # only, minted by db/foreman.ensure_player_foreman and appointed through the
    # Offer-a-post door. counts stay zero so no NPC fort mints one and the top-up
    # walks past him without an rng draw (it is the LAST row: nothing re-deals).
    "foreman":         {"title": "Master of Works",  "rank": "officer",  "workroom": None,         "sleep": "officer_chamber", "gender": 0.02, "age": (28, 58), "counts": (0, 0, 0, 0, 0)},
}

# Guest chambers stand empty, reserved, by tier.
GUEST_CHAMBERS = (1, 1, 2, 3, 5)

# Existing role strings that satisfy a quota (normalized lowercase, exact).
# The Liege's Turn-0 council and the legacy keep Castellan count so reruns
# top up instead of duplicating.
ROLE_SYNONYMS = {
    "steward": "steward",
    "chamberlain": "chamberlain",
    "marshal": "marshal",
    "castellan": "marshal",
    "physician": "physician",
    "court physician": "physician",
    "jester": "jester",
    "court musician": "musician",
    "musician": "musician",
    "captain of the guard": "guard_sergeant",
    "guard sergeant": "guard_sergeant",
    # NO 'watch sergeant' synonym: a town Watch Sergeant is the town's watch,
    # not castle garrison. Knights II B0a mapped him to 'guard' for the +1
    # martial, which also gave him the castle guard's day (venue_life.on_duty)
    # and kept him from the tavern - venue_life_probe C1.
    "guard": "guard",
    "gate guard": "guard",
    "castellan's hand": "guard",
    "master of hounds": "huntsman",
    "huntsman": "huntsman",
    "falconer": "falconer",
    "cook": "cook",
    "under-cook": "under_cook",
    "kitchen boy": "kitchen_boy",
    "butler": "butler",
    "cupbearer": "butler",
    "pantler": "pantler",
    "baker": "baker",
    "brewer": "brewer",
    "chambermaid": "chambermaid",
    "nursemaid": "nursemaid",
    "wet-nurse": "wet_nurse",
    "wet nurse": "wet_nurse",
    "laundress": "laundress",
    "hall servant": "hall_servant",
    "stablemaster": "stablemaster",
    "groom": "groom",
    "kennelman": "kennelman",
    "porter": "porter",
    "courier": "courier",
    "herald": "courier",
    "lady-in-waiting": "lady_in_waiting",
    "household knight": "household_knight",
    "courtier": "courtier",
    "tutor": "tutor",
    "page": "page",
    "handmaid": "handmaid",
    # Council seats. Without these, role_key_of returned None for the two
    # officers the player's own council is BUILT from.
    "chancellor": "chancellor",
    "lord chancellor": "chancellor",
    "spymaster": "spymaster",
    "master of whispers": "spymaster",
    "seneschal": "seneschal",
    "advisor": "advisor",
    "adviser": "advisor",
    "astrologer": "astrologer",
    "court astrologer": "astrologer",
    "antiquarian": "antiquarian",
    # The keeper of the cells (the cell block). crime_actions.OFFICER_ROLE_KEYS
    # already named "gaoler"; until now no role resolved to it.
    "gaoler": "gaoler",
    "keeper of the linen": "keeper_of_linen",
    "squire": "squire",
    "companion": "companion",
    "master of works": "foreman",
    "works master": "foreman",
}

# Household & garrison posts allowed to auto-refill for the player (21 binding
# roles -> 20 ROLE_CATALOG keys; 'cupbearer' maps to 'butler' in ROLE_SYNONYMS:169,
# and 'nursemaid' has counts (0,0,0,0,0) and maps to 'chambermaid' in hire_replacement).
# Council seats, herald, castellans, guard_sergeant, physician, jester, huntsman,
# falconer, tutor, knights, courtiers, envoys, spies, and the LORD's OWN page/handmaid wait for
# the player (user 10-31: other nobles' attendants in his court are minted as before - _ATTENDANT_KEYS).
PLAYER_REFILL_SERVANT_ROLES = frozenset({
    "cook", "under_cook", "kitchen_boy", "baker", "brewer", "butler",
    "pantler", "groom", "stablemaster", "laundress", "chambermaid",
    "nursemaid", "wet_nurse", "kennelman", "porter", "hall_servant", "chamberlain",
    "musician", "gaoler", "guard", "courier",
})

# The names the C6 'Offer a post' parts import (c6b spec 6.1). ONE store: the servant set
# is the existing PLAYER_REFILL_SERVANT_ROLES (cupbearer is a ROLE_SYNONYMS alias of butler);
# the post set (PLAYER_WAIT_POST_ROLES, below) is DERIVED from ROLE_CATALOG, so a new catalog
# role waits for the player unless it is added to the servant set. The tutor is the one
# unlisted role that waits (user 10-29, c6b.1); page/handmaid wait only for the player's OWN.
SERVANT_AUTO_REFILL_ROLES = PLAYER_REFILL_SERVANT_ROLES

_INITIAL_STAFFING_FORTS = set()

_FAMILY_ROLES = {"Ruler", "Consort", "Heir", "Player", "King", "Duke", "Count", "Emperor"}


_ATTENDANT_KEYS = frozenset({"page", "handmaid"})

# Every other catalog role waits for the player's appointment once his seat is staffed
# (page/handmaid only when they are HIS - see _is_the_player). Derived, never a second list.
PLAYER_WAIT_POST_ROLES = frozenset(ROLE_CATALOG) - PLAYER_REFILL_SERVANT_ROLES


def _is_the_player(conn, cid) -> bool:
    """The lord's own page waits for his appointment; every other noble's is minted as before."""
    from db import lieges as _lg_pg
    return bool(cid) and cid == _lg_pg.player_id(conn)


def is_player_staffed_fort(conn, fort_id) -> bool:
    """True once `fort_id` belongs to the player and its initial Turn-0
    household staffing has completed (`knights_staffed_v1`, `station_rel_v1`,
    or `staff_bonds_v1` stamped on `LocationNode.blob`)."""
    if conn is None or not fort_id or not isinstance(fort_id, str) or fort_id in _INITIAL_STAFFING_FORTS:
        return False
    try:
        from db import knights as _knights
        if not _knights.is_player_fort(conn, fort_id):
            return False
        blob_row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
            {"id": fort_id},
        )
        blob = json.loads(blob_row[0]) if blob_row and blob_row[0] else {}
        if not isinstance(blob, dict):
            return False
        return bool(
            blob.get("knights_staffed_v1")
            or blob.get("station_rel_v1")
            or blob.get("staff_bonds_v1")
        )
    except Exception:
        return False


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _game_date(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0] if row and row[0] else datetime.date(1066, 1, 1)


def _place_name(fort_name):
    """'Dorwich Keep' / 'Dorburg Castle' -> 'Dorwich' / 'Dorburg'."""
    for suffix in (" Keep", " Castle"):
        if fort_name.endswith(suffix):
            return fort_name[: -len(suffix)]
    return fort_name


def role_key_of(roles):
    """Which catalog quota (if any) an existing character's roles satisfy."""
    found = None
    for role in roles or []:
        norm = str(role).strip().lower()
        if norm in ROLE_SYNONYMS:
            key = ROLE_SYNONYMS[norm]
            if key == "wet_nurse":
                return "wet_nurse"
            if found is None:
                found = key
            continue
        if found is None and ("chaplain" in norm or norm in ("priest", "bishop", "abbot", "imam", "rabbi")):
            found = "chaplain"
        # Every faith's COURT clergy is the chaplain's office (Argon 10-21: a
        # Tengri "Court Kam" counted as family, ranked no officer, and lost
        # her council seat). Exact catalog titles, never a substring.
        elif found is None and norm in _court_clergy_titles():
            found = "chaplain"
    return found


_COURT_CLERGY = None


def _court_clergy_titles():
    global _COURT_CLERGY
    if _COURT_CLERGY is None:
        titles = set()
        try:
            from db import religion_catalog as _rc
            for e in _rc.CATALOG.values():
                t = str((e.get("clergy") or {}).get("court") or "").strip().lower()
                if t:
                    titles.add(t)
        except Exception:
            pass
        _COURT_CLERGY = frozenset(titles)
    return _COURT_CLERGY


def _residents(conn, fort_id):
    """Everyone anchored at the fort node OR inside any structure/room it contains.
    (P1 anchors household at the fort node; the P2 assignment pass re-homes
    them into the castle structure — counting both keeps this idempotent
    across that migration.)"""
    out = {}
    from db import word as _word_hg
    _tree_hg = _word_hg.loc_tree(conn)
    if _tree_hg is not None:
        _, _ch_hg, _ = _tree_hg
        _nids = {fort_id}
        for _s in _ch_hg.get(fort_id, ()):
            _nids.add(_s)
            _nids.update(_ch_hg.get(_s, ()))
        for r in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $nids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
            {"nids": sorted(_nids)},
        ):
            out[r[0]] = {"cid": r[0], "name": r[1], "roles": r[2] or [], "gender": r[3],
                         "dob": r[4], "is_noble": bool(r[5])}
        return list(out.values())
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)<-[:CONTAINS]-(f:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
        "MATCH (c:Character)-[:LOCATED_IN]->(rm:LocationNode)<-[:CONTAINS]-"
        "(s:LocationNode)<-[:CONTAINS]-(f:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
    ):
        for r in _rows(conn, q, {"id": fort_id}):
            out[r[0]] = {"cid": r[0], "name": r[1], "roles": r[2] or [], "gender": r[3],
                         "dob": r[4], "is_noble": bool(r[5])}
    return list(out.values())


def _fort_religion(conn, fort_id):
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.name ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.name ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode)<-[:LOCATED_IN]-(c:Character), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.name ORDER BY c.id LIMIT 1",
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $id}), "
        "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.name ORDER BY c.id LIMIT 1",
    ):
        row = _one(conn, q, {"id": fort_id})
        if row and row[0]:
            return row[0]
    return None


def _fort_religion_id(conn, fort_id):
    """Resolve the religion catalog id for `fort_id` (from its ruler, capital, or county)."""
    for q in (
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $id}), "
        "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(f:LocationNode {id: $id}), "
        "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode)<-[:LOCATED_IN]-(c:Character), "
        "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
        "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $id}), "
        "(county)-[:STATE_RELIGION]->(r:ReligionNode) "
        "RETURN r.id, r.name ORDER BY r.id LIMIT 1",
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}), "
        "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN r.id, r.name ORDER BY c.id LIMIT 1",
    ):
        row = _one(conn, q, {"id": fort_id})
        if row:
            if row[0]:
                return str(row[0])
            if row[1]:
                from db import religion_catalog as _rc
                return _rc.id_for_name(str(row[1]))
    return None


def _guard_sergeant_female_share(conn, fort_id):
    """Chance the Captain of the Guard at `fort_id` is a woman, by the faith's officer share."""
    from db import religion_catalog as _rc
    rel_id = _fort_religion_id(conn, fort_id)
    if not rel_id:
        rname = _fort_religion(conn, fort_id)
        if rname:
            rel_id = _rc.id_for_name(rname)
    return _rc.female_officer_share(rel_id)


def _fort_captain_candidates(conn, fort_id):
    """All living souls belonging to `fort_id` who carry Captain of the Guard or Guard Sergeant,
    sorted elder-first by (dob, cid)."""
    if not fort_id:
        return []
    node_ids = {fort_id}
    from db import word as _word_cc
    _tree_cc = _word_cc.loc_tree(conn)
    if _tree_cc is not None:
        _, _ch_cc, _ = _tree_cc
        room_ids = set()
        for sid in _ch_cc.get(fort_id, ()):
            node_ids.add(sid)
            rms = _ch_cc.get(sid, ())
            node_ids.update(rms)
            room_ids.update(rms)
        seen = {}
        for m in _residents(conn, fort_id):
            seen[m["cid"]] = m
        if room_ids:
            for r in _rows(
                conn,
                "MATCH (c:Character)-[:SLEEPS_AT]->(rm:LocationNode) "
                "WHERE rm.id IN $rids AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
                {"rids": sorted(room_ids)},
            ):
                seen.setdefault(r[0], {"cid": r[0], "name": r[1], "roles": r[2] or [],
                                       "gender": r[3], "dob": r[4], "is_noble": bool(r[5])})
    else:
        for (sid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) RETURN s.id",
            {"id": fort_id},
        ):
            if sid:
                node_ids.add(sid)
        for (rmid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) RETURN rm.id",
            {"id": fort_id},
        ):
            if rmid:
                node_ids.add(rmid)

        seen = {}
        for m in _residents(conn, fort_id):
            seen[m["cid"]] = m

        for r in _rows(
            conn,
            "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
            {"id": fort_id},
        ):
            seen.setdefault(r[0], {"cid": r[0], "name": r[1], "roles": r[2] or [],
                                   "gender": r[3], "dob": r[4], "is_noble": bool(r[5])})

    for r in _rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND c.home_id IN $nids "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
        {"nids": list(node_ids)},
    ):
        seen.setdefault(r[0], {"cid": r[0], "name": r[1], "roles": r[2] or [],
                               "gender": r[3], "dob": r[4], "is_noble": bool(r[5])})

    try:
        from db import household_roles as _hr
        lord_id = _hr.lord_of_keep(conn, fort_id)
        if lord_id:
            for r in _rows(
                conn,
                "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                "AND c.council_of = $lid "
                "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.is_noble, false)",
                {"lid": lord_id},
            ):
                if _hr.fort_of(conn, r[0]) in (None, fort_id):
                    seen.setdefault(r[0], {"cid": r[0], "name": r[1], "roles": r[2] or [],
                                           "gender": r[3], "dob": r[4], "is_noble": bool(r[5])})
    except Exception:
        pass

    cands = []
    for m in seen.values():
        rlows = {str(x).strip().lower() for x in (m["roles"] or [])}
        if "captain of the guard" in rlows or "guard sergeant" in rlows or role_key_of(m["roles"]) == "guard_sergeant":
            cands.append(m)

    def _elder_key(m):
        d = m.get("dob")
        if isinstance(d, datetime.datetime):
            d = d.date()
        if not isinstance(d, datetime.date):
            d = datetime.date(9999, 12, 31)
        return (d, str(m["cid"]))

    cands.sort(key=_elder_key)
    return cands


def _normalized_elder_roles(elder_roles):
    new_elder_roles = []
    inserted_cap = False
    for r in elder_roles:
        rl = str(r).strip().lower()
        if rl in ("guard", "gate guard", "watch sergeant"):
            continue
        if rl in ("captain of the guard", "guard sergeant"):
            if not inserted_cap:
                new_elder_roles.append("Captain of the Guard")
                inserted_cap = True
            continue
        if rl == "household knight" and not inserted_cap:
            new_elder_roles.append("Captain of the Guard")
            inserted_cap = True
        if r not in new_elder_roles:
            new_elder_roles.append(r)
    if not inserted_cap:
        new_elder_roles.append("Captain of the Guard")
    return new_elder_roles


def doctor_fort_captain(conn, fort_id):
    """Idempotent per-seat doctor:
    - Keeps the ELDER captain/sergeant at `fort_id` with role 'Captain of the Guard'.
    - Demotes any other captain/sergeant at `fort_id` to 'Guard' (never deleting a soul).
    Returns the number of Character rows modified."""
    cands = _fort_captain_candidates(conn, fort_id)
    if not cands:
        return 0
    changed = 0
    elder = cands[0]
    elder_roles = list(elder["roles"] or [])
    new_elder_roles = _normalized_elder_roles(elder_roles)
    if new_elder_roles != elder_roles:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.roles = $roles",
            {"cid": elder["cid"], "roles": new_elder_roles},
        )
        changed += 1
    ph_row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN coalesce(c.is_placeholder, false)",
        {"cid": elder["cid"]},
    )
    if ph_row and ph_row[0]:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.is_placeholder = false",
            {"cid": elder["cid"]},
        )
        changed += 1

    for extra in cands[1:]:
        old_roles = list(extra["roles"] or [])
        kept = [
            r for r in old_roles
            if str(r).strip().lower() not in ("captain of the guard", "guard sergeant")
        ]
        kept_low = {str(r).strip().lower() for r in kept}
        if "guard" not in kept_low and "household knight" not in kept_low:
            if not kept:
                kept = ["Resident", "Household", "Guard"]
            else:
                kept.append("Guard")
        if kept != old_roles:
            conn.execute(
                "MATCH (c:Character {id: $cid}) SET c.roles = $roles",
                {"cid": extra["cid"], "roles": kept},
            )
            changed += 1
        # If the demoted captain carried council_of solely from being a duplicate
        # court-minted captain, clear council_of so only the one captain remains
        # in the ruler's court retinue.
        crow = _one(
            conn,
            "MATCH (c:Character {id: $cid}) RETURN coalesce(c.council_of, '')",
            {"cid": extra["cid"]},
        )
        if crow and crow[0] and role_key_of(kept) in (None, "guard", "household_knight"):
            conn.execute(
                "MATCH (c:Character {id: $cid}) SET c.council_of = ''",
                {"cid": extra["cid"]},
            )

    return changed


def doctor_captains(conn):
    """Idempotent world doctor across all seats and town barracks (batched in
    4-6 flat queries across living candidates instead of ~1,200 per-fort queries)."""
    cands = {}
    for cid, roles, home_id, council_of, is_ph in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.roles, coalesce(c.home_id, ''), coalesce(c.council_of, ''), coalesce(c.is_placeholder, false)",
    ):
        rl = list(roles or [])
        rlows = {str(x).strip().lower() for x in rl}
        if "captain of the guard" in rlows or "guard sergeant" in rlows or role_key_of(rl) == "guard_sergeant":
            cands[cid] = {"roles": rl, "home_id": home_id or "", "council_of": council_of or "", "is_ph": bool(is_ph)}
    if not cands:
        return 0
    from db import word as _word
    p_of, ch_of, t_of = _word.loc_tree(conn) or _word._build_loc_tree(conn)

    def _forts_2(nid):
        if not nid:
            return ()
        ps = p_of.get(nid, ())
        cand_n = (nid,) + ps + tuple(gp for p in ps for gp in p_of.get(p, ()))
        return {x for x in cand_n if t_of.get(x) == "Fortification"}

    cand_ids, fort_cands, loc_by_cid, slp_by_cid = sorted(cands), {}, {}, {}
    for rel, store in (("LOCATED_IN", loc_by_cid), ("SLEEPS_AT", slp_by_cid)):
        for cid, lid in _rows(conn, f"MATCH (c:Character)-[:{rel}]->(l:LocationNode) "
                                    "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id, l.id", {"ids": cand_ids}):
            store.setdefault(cid, []).append(lid)
            for fid in _forts_2(lid):
                fort_cands.setdefault(fid, set()).add(cid)
    for cid, m in cands.items():
        for fid in _forts_2(m["home_id"]):
            fort_cands.setdefault(fid, set()).add(cid)

    lord_ids = sorted({m["council_of"] for m in cands.values() if m["council_of"]})
    if lord_ids:
        lord_forts = {}
        for lid, cap_id in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
                                       "WHERE c.id IN $lids RETURN c.id, cap.id", {"lids": lord_ids}):
            for x in ((cap_id,) + ch_of.get(cap_id, ())):
                if t_of.get(x) == "Fortification":
                    lord_forts.setdefault(lid, set()).add(x)
        for q in ("MATCH (c:Character)-[:LOCATED_IN|SLEEPS_AT]->(l:LocationNode) WHERE c.id IN $lids RETURN c.id, l.id",
                  "MATCH (c:Character) WHERE c.id IN $lids AND coalesce(c.home_id, '') <> '' RETURN c.id, c.home_id"):
            for lid, loc_id in _rows(conn, q, {"lids": lord_ids}):
                lord_forts.setdefault(lid, set()).update(_forts_2(loc_id))
        for cid, m in cands.items():
            lf = lord_forts.get(m["council_of"])
            if not lf:
                continue
            cf = None
            for nid in (loc_by_cid.get(cid, [])[:1] + slp_by_cid.get(cid, [])[:1] + ([m["home_id"]] if m["home_id"] else [])):
                cur = nid
                for _ in range(4):
                    if not cur:
                        break
                    if t_of.get(cur) in ("Fortification", "Fort"):
                        cf = cur; break
                    ps = p_of.get(cur); cur = ps[0] if ps else None
                if cf:
                    break
            for fid in lf:
                if cf in (None, fid):
                    fort_cands.setdefault(fid, set()).add(cid)

    total, touched = 0, False
    for fid in sorted(fort_cands):
        fc = fort_cands[fid]
        if len(fc) > 1 or cands[next(iter(fc))]["is_ph"] or _normalized_elder_roles(cands[next(iter(fc))]["roles"]) != cands[next(iter(fc))]["roles"]:
            total += doctor_fort_captain(conn, fid)
            touched = True

    gs_cands = [cid for cid in cand_ids if "Guard Sergeant" in cands[cid]["roles"]]
    if gs_cands:
        gs_rows = (_rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND 'Guard Sergeant' IN c.roles "
                               "RETURN c.id, c.roles ORDER BY c.id", {"ids": gs_cands})
                   if touched else [(cid, cands[cid]["roles"]) for cid in gs_cands])
        for cid, roles in gs_rows:
            lids = loc_by_cid.get(cid) or []
            if lids and t_of.get(lids[0]) == "Fortification":
                total += doctor_fort_captain(conn, lids[0]); continue
            old_roles, new_roles = list(roles or []), []
            for r in old_roles:
                rep = "Watch Sergeant" if str(r).strip().lower() == "guard sergeant" else r
                if rep not in new_roles:
                    new_roles.append(rep)
            if new_roles != old_roles:
                conn.execute("MATCH (c:Character {id: $cid}) SET c.roles = $roles", {"cid": cid, "roles": new_roles})
                total += 1
    return total


def _seeded_roll(seed_key, name, age, gender, is_noble, current_date):
    """generate_character drives the module-global RNG; box it so household
    traits are a pure function of (fort, role, ordinal) and the surrounding
    stream is untouched."""
    state = random.getstate()
    random.seed(zlib.crc32(seed_key.encode()) & 0xFFFFFFFF)
    try:
        return generate_character(name, age, gender, None, is_noble=is_noble,
                                  current_date=current_date)
    finally:
        random.setstate(state)


# ---- local recruitment ---------------------------------------------------------
# Castle staff come from the county's own families where possible: the town
# smith's daughter serves as a castle maid, keeping her surname and her kin
# edges — threads the eventual drama engine will run gossip along. Only the
# common ranks hire locally; officers and courtiers arrive as gentry.
RECRUITABLE_RANKS = {"low", "skilled", "garrison"}


def _age_of(dob, current_date):
    if not dob:
        return 30
    return current_date.year - dob.year - (
        (current_date.month, current_date.day) < (dob.month, dob.day))


def _local_candidates(conn, fort_id, current_date):
    """Unemployed placeholder folk of the fort's own county — prioritizing the
    fort's estate Hamlet and linked manor village, sorted deterministically."""
    own_hamlet = None
    manor_vid = None
    try:
        from db import estate as _est
        own_hamlet = _est.hamlet_of_fort(conn, fort_id)
        mv = _est.manor_village(conn, fort_id)
        manor_vid = mv.get("village_id") if isinstance(mv, dict) else None
    except Exception:
        pass
    pool = []
    for r in _rows(
        conn,
        "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
        "(county)-[:CONTAINS]->(s:LocationNode), "
        "(c:Character)-[:LOCATED_IN]->(b:LocationNode)<-[:CONTAINS]-(s) "
        "WHERE s.type IN ['Settlement', 'Village', 'Hamlet'] AND b.type = 'Structure' "
        "  AND coalesce(c.is_placeholder, false) = true "
        "  AND coalesce(c.is_dead, false) = false "
        "RETURN DISTINCT c.id, c.name, c.gender, c.dob, c.roles, "
        "       size(coalesce(c.visible_traits, [])), s.id, s.type",
        {"fid": fort_id},
    ):
        roles = set(r[4] or [])
        allowed = {"Resident", "Farmhand"} if r[7] == "Hamlet" else {"Resident"}
        if roles - allowed:           # already has a trade, headship, or post
            continue
        sid = r[6]
        prio = 0 if (own_hamlet and sid == own_hamlet) else (
            1 if (manor_vid and sid == manor_vid) else 2)
        pool.append({
            "cid": r[0], "name": r[1], "gender": r[2],
            "age": _age_of(r[3], current_date), "roles": list(r[4] or []),
            "has_traits": bool(r[5]), "priority": prio,
        })
    pool.sort(key=lambda m: (m["priority"], m["cid"]))
    return pool


def _hire_local(conn, fort_id, member, spec, current_date, station_into=None):
    """Give a townsperson the post: role appended, traits pre-rolled if empty
    (canon for drama seeds), home moved into the castle. Family kin edges in
    town remain — that is the point.

    `station_into`: a list to append the hire's cid to INSTEAD of running its
    ensure_station_relations(only_cid=...) here — the caller runs one pass
    over every hire it collected (see ensure_noble_attendants)."""
    base_roles = [r for r in member["roles"] if r != "Farmhand"]
    roles = list(dict.fromkeys(base_roles + ["Resident", "Household", spec["title"]]))
    conn.execute(
        "MATCH (c:Character {id: $cid}) SET c.roles = $roles",
        {"cid": member["cid"], "roles": roles})
    if spec["title"] == "Captain of the Guard":
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.is_placeholder = false",
            {"cid": member["cid"]})
    if not member["has_traits"]:
        mock = _seeded_roll(f"{fort_id}|hire|{member['cid']}", member["name"],
                            member["age"], member["gender"], False, current_date)
        from db import physique as _phys
        from db.physique import roll_physique
        # Keyed to the MEMBER's cid (not the mock's throwaway uuid) so a
        # re-hire rolls the same body. HIS BEARD IS WRITE-ONCE: the townsman
        # was minted with one and keeps it through the re-roll; a sheet that
        # never had one is stamped now from his public faith and new post.
        sheet = roll_physique(
            member["cid"], member["gender"], member["age"], mock.physical_traits,
            visible_traits=mock.visible_traits)
        _old = _one(conn, "MATCH (c:Character {id: $cid}) "
                          "RETURN coalesce(c.physique, '')", {"cid": member["cid"]})
        _kept = (_phys.get_physique(_old[0]) or {}).get(_phys.FACIAL_HAIR_KEY) if _old else None
        if _kept:
            sheet[_phys.FACIAL_HAIR_KEY] = _kept
        else:
            _phys.stamp_facial_hair_sheet(
                sheet, member["cid"], member["gender"], member["age"],
                _phys.public_faith_of(conn, member["cid"]) or _phys.SECULAR,
                roles, False)
        # HIS SKIN LINE IS KEPT too (physique.py): his town kin were settled
        # on the old sheet's line, and a re-roll must not orphan them from it.
        # Re-settled from his parents (if any) once the sheet is written below.
        _old_line = _phys.skin_line_of(_phys.get_physique(_old[0])) if _old else None
        if _old_line:
            sheet[_phys.SKIN_LINE_KEY] = _old_line
        _phys.settle_founder_skin(sheet, member["cid"],
                                  albino="Albino" in (mock.physical_traits or ()))
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET "
            "c.visible_traits = $vis, c.hidden_traits = $hid, "
            "c.physical_traits = $phys, c.sexuality = $sex, "
            "c.health = $health, c.piety = $piety, c.stress = $stress, "
            "c.physique = $physique",
            {"cid": member["cid"], "vis": mock.visible_traits,
             "hid": mock.hidden_traits, "phys": mock.physical_traits,
             "sex": mock.sexuality, "health": int(mock.health),
             "piety": int(mock.piety), "stress": int(mock.stress),
             "physique": json.dumps(sheet)})
        try:
            _phys.harmonise_skin_lines_db(conn, [member["cid"]])
        except Exception as _skin_exc:
            print(f"[physique] skin line skipped for {member['cid']}: {_skin_exc}")
        # A hire dealt Vampire keeps a vampire's body (vampires V1): through
        # the one turning door, AFTER the row and its sheet are written.
        try:
            from db import vampire as _vamp_h
            if _vamp_h.is_vampire(mock.hidden_traits):
                from db.generator import vampire_turned_age
                _vamp_h.make_vampire(
                    conn, member["cid"],
                    (current_date.toordinal() * 1440) if current_date else 0,
                    fresh=False,
                    turned_age=vampire_turned_age(member["cid"], member["age"]))
        except Exception as _vh_exc:
            print(f"[vampire] hire body skipped for {member['cid']}: {_vh_exc}")
    conn.execute(
        "MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->(:LocationNode) DELETE l",
        {"cid": member["cid"]})
    conn.execute(
        "MATCH (c:Character {id: $cid}), (f:LocationNode {id: $fid}) "
        "CREATE (c)-[:LOCATED_IN]->(f)",
        {"cid": member["cid"], "fid": fort_id})
    try:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.home_id = $fid",
            {"cid": member["cid"], "fid": str(fort_id)})
    except Exception:
        pass
    # A new post is a new station: re-dressed for it from the soul's values,
    # through the one writer (clothes as values).
    try:
        from db.outfit_store import dress as _dress_for_post
        _dress_for_post(conn, member["cid"], today=current_date)
    except Exception as exc:
        print(f"[outfit] post dress skipped for {member['cid']}: {exc}")
    if station_into is not None:
        station_into.append(member["cid"])
        return
    try:
        ensure_station_relations(conn, fort_id, only_cid=member["cid"])
    except Exception:
        pass


def _matches_role(member, spec, gender_override=None):
    lo, hi = spec["age"]
    # Adult roles stretch two years younger for a near-fit local; the YOUNG
    # roles (page/handmaid) never stretch downward — their lo IS the law
    # (an 11-minimum attendant must not be undercut by a 9-year-old hire).
    lo_eff = lo if lo <= 12 else max(10, lo - 2)
    if not (lo_eff <= member["age"] <= hi + 4):
        return False
    if gender_override is not None:
        return member["gender"] == gender_override
    if spec["gender"] >= 0.9 and member["gender"] != "Female":
        return False
    if spec["gender"] <= 0.1 and member["gender"] != "Male":
        return False
    return True


def _member_house(role_key, spec, name):
    """The house a household noble is minted with (heraldry P1a: the writer
    would otherwise read one off the name). A household knight is "of" the
    keep he serves, not of its lord's house, and a lady-in-waiting is of no
    recorded house: neither bears the lord's arms. A courtier is of the
    outside house _member_name drew for him, particle or none ("MacAlpin")."""
    if role_key in ("household_knight", "lady_in_waiting"):
        return ""
    if spec["rank"] == "courtier":
        return name.split(" ", 1)[1] if " " in name else ""
    return None


def _member_name(rng, role_key, spec, gender, place):
    first = rng.choice(FEMALE_NAMES if gender == "Female" else MALE_NAMES)
    if role_key == "household_knight":
        return f"Sir {first} of {place}" if gender == "Male" else f"Dame {first} of {place}"
    if role_key == "lady_in_waiting":
        return f"Lady {first} {rng.choice(PEASANT_SURNAMES)}"
    if spec["rank"] == "courtier":
        # Courtiers carry an outside noble house so an unrelated resident is
        # not mistaken for the seat holder's kin (user, 2026-10-19).
        from db import world_params
        place_norm = place.strip().lower() if place else ""
        candidates = [d for d in world_params.DYNASTIES if not place_norm or place_norm not in d.lower()]
        # Its own seeded draw, not the household's rng: one extra draw on that
        # stream shifted every later roll (who is hired to the council among them).
        import random as _random
        house = _random.Random(f"courtier-house:{first}:{place}:{gender}").choice(
            candidates or world_params.DYNASTIES)
        return f"{first} {house}"
    return f"{first} {rng.choice(PEASANT_SURNAMES)}"


def hire_replacement(conn, fort_id, role_key, seed_key, as_of_date=None, force=False):
    """One deterministic hire for a drama-created vacancy. Identity — cid,
    name, dob, traits — is a pure function of (seed_key, as_of_date), so the
    drama day loop can replay it after a crash or during catch-up and land
    on the exact same person. as_of_date is the HIRE DAY from the queue —
    never the wall clock, which sits days ahead during a catch-up jump.
    County families are tried first, like any honest steward would.
    (ensure_noble_attendants hires many at once through _hire_many, which
    decides each exactly as this does — keep the two in step.)"""
    if conn is None or not fort_id or not isinstance(fort_id, str):
        return None
    if role_key in ("nursemaid", "wet_nurse"):
        # A nurse is never hired, only converted: her vacancy is a chambermaid
        # the next ensure_nursemaids pass may turn nurse again.
        role_key = "chambermaid"
    # Pages and handmaids pass here: only the LORD's OWN attendant waits for his
    # appointment (user 2026-10-31), and that is gated where the noble is known
    # (ensure_page, ensure_noble_attendants, page_of's auto-heal).
    if (role_key not in PLAYER_REFILL_SERVANT_ROLES and role_key not in _ATTENDANT_KEYS
            and not force and is_player_staffed_fort(conn, fort_id)):
        return None
    spec = ROLE_CATALOG.get(role_key)
    if not spec:
        return None
    fort_row = _one(conn, "MATCH (f:LocationNode {id: $id}) RETURN f.name", {"id": fort_id})
    if not fort_row:
        return None
    current_date = as_of_date or _game_date(conn)
    h = zlib.crc32(seed_key.encode()) & 0xFFFFFFFF
    cid = f"ch_{h:08x}{zlib.crc32((seed_key + '|salt').encode()) & 0xFFFF:04x}"
    if _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        return cid  # crash replay — already hired

    # The castle-body structure (where the great hall is): hires must join
    # the roster immediately, not wait for the fort-open re-home pass.
    body = _one(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "  AND rm.name CONTAINS 'Great Hall' RETURN b.id LIMIT 1",
        {"fid": fort_id})
    home_id = body[0] if body else fort_id

    def _anchor(cid_, node_id):
        """Both halves of taking service: the LOCATED_IN edge AND home_id.

        The backfill that stamps home_id runs once, early, in the realm
        doctors — a soul hired AFTER it (every attendant the household pass
        takes on) would carry an empty home_id until the next boot. Where
        someone lives is settled when they are hired, not a day later."""
        conn.execute(
            "MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->(:LocationNode) "
            "DELETE l", {"cid": cid_})
        conn.execute(
            "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
            "CREATE (c)-[:LOCATED_IN]->(b)", {"cid": cid_, "bid": node_id})
        conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $bid",
                     {"cid": cid_, "bid": node_id})

    f_share = (
        _guard_sergeant_female_share(conn, fort_id)
        if role_key in ("guard_sergeant", "household_knight", "squire")
        else spec["gender"]
    )
    gender = "Female" if (h % 1000) / 1000.0 < f_share else "Male"
    gender_ovr = gender if role_key in ("guard_sergeant", "household_knight", "squire") else None

    if spec["rank"] in RECRUITABLE_RANKS:
        if role_key in ("page", "handmaid"):
            from db.household_roles import officer_attendant_candidates
            off_pool = officer_attendant_candidates(conn, fort_id, current_date)
            off_matches = [m for m in off_pool if _matches_role(m, spec)]
            if off_matches:
                member = off_matches[h % len(off_matches)]
                _hire_local(conn, fort_id, member, spec, current_date)
                _anchor(member["cid"], home_id)
                return member["cid"]
        pool = _local_candidates(conn, fort_id, current_date)
        matches = [m for m in pool if _matches_role(m, spec, gender_override=gender_ovr)]
        if matches:
            member = matches[h % len(matches)]
            _hire_local(conn, fort_id, member, spec, current_date)
            _anchor(member["cid"], home_id)
            return member["cid"]

    lo, hi = spec["age"]
    age = lo + (h >> 4) % max(1, hi - lo + 1)
    place = _place_name(fort_row[0] or "")
    rng = random.Random(h)  # local instance: names only, never shared stream
    name = _member_name(rng, role_key, spec, gender, place)
    dob = datetime.date(max(1000, current_date.year - age),
                        1 + (h >> 8) % 12, 1 + (h >> 13) % 28)
    if (dob.month, dob.day) > (current_date.month, current_date.day):
        # The rolled age must HOLD at the mint: a birthday still to come
        # this year displays one year UNDER the roll (the nine-year-old
        # handmaid bug) — push the birth year back one instead.
        dob = dob.replace(year=max(1000, dob.year - 1))
    is_noble = (role_key == "household_knight")
    mock = _seeded_roll(seed_key, name, age, gender, is_noble, current_date)
    insert_placeholder_char(
        conn, cid, name, dob, gender, is_noble=is_noble,
        roles=["Resident", "Household", spec["title"]],
        visible_traits=mock.visible_traits, hidden_traits=mock.hidden_traits,
        physical_traits=mock.physical_traits, sexuality=mock.sexuality,
        health=mock.health, piety=mock.piety, stress=mock.stress,
        dynasty=_member_house(role_key, spec, name) if is_noble else None)
    if role_key == "guard_sergeant":
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.is_placeholder = false",
            {"cid": cid})
    _anchor(cid, home_id)
    religion = _fort_religion(conn, fort_id)
    if religion:
        conn.execute(
            "MATCH (c:Character {id: $cid}), (r:ReligionNode {name: $name}) "
            "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
            {"cid": cid, "name": religion})
    # His beard, now that his faith is set (none -> the secular row).
    try:
        from db.physique import stamp_facial_hair
        stamp_facial_hair(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[physique] beard stamp skipped for {cid}: {exc}")
    # And his clothes, from the same faith and his post (clothes as values).
    try:
        from db.outfit_store import ensure_dressed
        ensure_dressed(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[outfit] dress skipped for {cid}: {exc}")
    try:
        # Deterministic (traits + crc32 jitter; noble set is anchored by
        # structures and beds, not transient positions) — safe for catch-up.
        ensure_station_relations(conn, fort_id, only_cid=cid)
    except Exception:
        pass
    return cid


def _ensure_hedge_knight_martial_floor(conn, cid):
    """A hedge knight is never minted below green (martial >= 5): if his
    materialised martial reads hopeless (<= 4), set c.martial to 5 once."""
    if not cid:
        return
    try:
        from db import war_engine as _we
        if int(_we.martial_of(conn, cid)) <= 4:
            conn.execute("MATCH (c:Character {id: $cid}) SET c.martial = 5", {"cid": cid})
    except Exception as exc:
        print(f"[household] hedge knight martial floor skipped for {cid}: {exc}")


def mint_hedge_knight(conn, fort_id, seed_key, current_date=None):
    """Mint a dubbed hedge knight at the gatehouse of `fort_id` (Knights P2:
    `knights_make.hedge_knight_offer`). Carries `roles=['Knight']` while
    lodged waiting for the lord's answer so he does not enter the sworn
    household knight roster unless taken into service."""
    spec = ROLE_CATALOG["household_knight"]
    current_date = current_date or _game_date(conn)
    h = zlib.crc32(seed_key.encode()) & 0xFFFFFFFF
    cid = f"ch_{h:08x}{zlib.crc32((seed_key + '|salt').encode()) & 0xFFFF:04x}"
    if _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        _ensure_hedge_knight_martial_floor(conn, cid)
        return cid

    # room_role lives in the room blob, never a column (a Cypher rm.room_role
    # is a binder error): read the blobs and pick the gatehouse in Python.
    gate = None
    for _rid, _bid, _blob, _rnm in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE b.type = 'Structure' AND rm.type = 'Room' "
            "RETURN rm.id, b.id, rm.blob, rm.name ORDER BY rm.id",
            {"fid": fort_id}):
        try:
            _b = json.loads(_blob) if _blob else {}
        except (TypeError, ValueError):
            _b = {}
        if ((isinstance(_b, dict) and _b.get("room_role") == "gatehouse")
                or "Gatehouse" in (_rnm or "")):
            gate = (_rid, _bid)
            break
    anchor_id = gate[1] if gate else fort_id
    gate_room_id = gate[0] if gate else None

    from db.religion import h01 as _rel_h01
    faith_id = _fort_religion_id(conn, fort_id) or "rel_catholic"
    f_share = float(_guard_sergeant_female_share(conn, fort_id))
    gender = "Female" if _rel_h01(f"knight_sex|{faith_id}|{cid}") < f_share else "Male"
    lo, hi = spec["age"]
    age = lo + (h >> 4) % max(1, hi - lo + 1)
    frow = _one(conn, "MATCH (f:LocationNode {id: $id}) RETURN f.name", {"id": fort_id})
    place = _place_name((frow[0] if frow else "") or "the March")
    rng = random.Random(h)
    name = _member_name(rng, "household_knight", spec, gender, place)
    dob = datetime.date(
        max(1000, current_date.year - age),
        1 + (h >> 8) % 12,
        1 + (h >> 13) % 28,
    )
    if (dob.month, dob.day) > (current_date.month, current_date.day):
        dob = dob.replace(year=max(1000, dob.year - 1))
    mock = _seeded_roll(seed_key, name, age, gender, True, current_date)
    insert_placeholder_char(
        conn, cid, name, dob, gender, is_noble=True,
        roles=["Knight"],
        visible_traits=mock.visible_traits, hidden_traits=mock.hidden_traits,
        physical_traits=mock.physical_traits, sexuality=mock.sexuality,
        health=mock.health, piety=mock.piety, stress=mock.stress,
        dynasty=_member_house("household_knight", spec, name),
    )
    conn.execute(
        "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
        "CREATE (c)-[:LOCATED_IN]->(b)",
        {"cid": cid, "bid": anchor_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $cid}) SET c.home_id = $bid",
        {"cid": cid, "bid": anchor_id},
    )
    if gate_room_id:
        try:
            import tick_engine
            locs = tick_engine._get_locations()
            if isinstance(locs, dict):
                locs[cid] = gate_room_id
        except Exception:
            pass
    religion = _fort_religion(conn, fort_id)
    if religion:
        conn.execute(
            "MATCH (c:Character {id: $cid}), (r:ReligionNode {name: $name}) "
            "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
            {"cid": cid, "name": religion},
        )
    try:
        from db.physique import stamp_facial_hair
        stamp_facial_hair(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[physique] beard stamp skipped for {cid}: {exc}")
    try:
        from db.outfit_store import ensure_dressed
        ensure_dressed(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[outfit] dress skipped for {cid}: {exc}")
    _ensure_hedge_knight_martial_floor(conn, cid)
    return cid


# ---- pages & handmaids (travel epic M5) --------------------------------------
# Every noble keeps one dedicated page (boy) or handmaid (girl): a named
# household servant bound to them (Character.serves_cid), who runs their
# errands and carries their reminders. Minted per-noble — never by the tier
# quota — so the catalog counts stay zero and top-ups leave them alone.

def _ensure_serves_column(conn):
    # Probe the catalog READ-ONLY first: a failed statement (even a benign
    # duplicate ALTER) poisons an open kuzu transaction — at world-gen that
    # rolled back the entire realm. New worlds carry the column from the
    # base schema; the ALTER remains only for pre-valet saves.
    if conn.__dict__.get("_sov_ddl_serves_col"):
        return
    try:
        res = conn.execute("CALL table_info('Character') RETURN *")
        while res.has_next():
            if "serves_cid" in [str(v) for v in res.get_next()]:
                conn.__dict__["_sov_ddl_serves_col"] = True
                return
    except Exception:
        pass  # catalog call unavailable: fall through to the old path
    try:
        conn.execute("ALTER TABLE Character ADD serves_cid STRING DEFAULT ''")
        print("[household] Added Character.serves_cid column.")
    except Exception:
        pass  # already present
    conn.__dict__["_sov_ddl_serves_col"] = True


@_pass_memo.snapshot("hg.bound_pages", r"serves_cid|is_dead|\broles\b|Character\s*\{")
def _bound_pages_all(conn):
    best = {}  # serves_cid -> (rank, pid)
    for pid, scid, roles in _rows(
            conn,
            "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') <> '' "
            "AND coalesce(p.is_dead, false) = false "
            "RETURN p.id, p.serves_cid, p.roles"):
        rs = roles or ()
        if "Lady-in-waiting" in rs or "Companion" in rs or "Squire" in rs:
            continue
        key = (0 if ("Page" in rs or "Handmaid" in rs) else 1, pid)
        prev = best.get(scid)
        if prev is None or key < prev:
            best[scid] = key
    return {scid: pid for scid, (_, pid) in best.items()}


def _bound_page_id(conn, noble_cid):
    snap = _bound_pages_all(conn)
    if snap is not None:
        return snap.get(noble_cid)
    row = _one(conn,
               "MATCH (p:Character) WHERE p.serves_cid = $cid "
               "AND coalesce(p.is_dead, false) = false "
               "AND NOT ('Lady-in-waiting' IN p.roles OR 'Companion' IN p.roles OR 'Squire' IN p.roles) "
               # (bug inbox 10-21) the bonded Page/Handmaid first: a roleless
               # child with a stray serves_cid must not outrank her by id.
               "RETURN p.id ORDER BY ('Page' IN p.roles OR 'Handmaid' IN p.roles) DESC, p.id LIMIT 1",
               {"cid": noble_cid})
    return row[0] if row else None


def _knight_keeps_page(conn, k_id, k_roles=None, council_of=None):
    """True when `k_id` is the ruler himself or holds a council seat (the only
    knights who keep a bound page/handmaid)."""
    if not k_id:
        return False
    if k_roles is None or council_of is None:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.council_of, '')",
            {"id": k_id},
        )
        if not row:
            return False
        k_roles, council_of = row[0] or [], row[1] or ""
    rlist = [str(r) for r in (k_roles or []) if r]
    rlower = {r.strip().lower() for r in rlist}
    if "player" in rlower:
        return True
    if _one(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(:TitleNode) RETURN 1 LIMIT 1",
        {"id": k_id},
    ):
        return True
    if rlower & {"marshal", "steward", "chancellor", "spymaster", "chaplain", "court chaplain"}:
        return True
    if str(council_of or "").strip() and "captain of the guard" not in rlower:
        return True
    return False


def free_knight_pages(conn, knight_cid=None):
    """Clear `serves_cid` on any Page or Handmaid whose `serves_cid` points at a
    Household Knight (unless that knight is the ruler himself or holds a council
    seat). Never touches the page's roles, LOCATED_IN, or SLEEPS_AT."""
    _ensure_serves_column(conn)
    if knight_cid:
        krow = _one(
            conn,
            "MATCH (k:Character {id: $id}) RETURN k.roles, coalesce(k.council_of, '')",
            {"id": knight_cid},
        )
        if not krow:
            return 0
        k_roles = [str(r) for r in (krow[0] or []) if r]
        if "Household Knight" not in k_roles and role_key_of(k_roles) != "household_knight":
            return 0
        if _knight_keeps_page(conn, knight_cid, k_roles, krow[1]):
            return 0
        pages = _rows(
            conn,
            "MATCH (p:Character) WHERE p.serves_cid = $k "
            "AND ('Page' IN p.roles OR 'Handmaid' IN p.roles OR 'page' IN p.roles OR 'handmaid' IN p.roles) "
            "RETURN p.id ORDER BY p.id",
            {"k": knight_cid},
        )
        for (pid_,) in pages:
            conn.execute("MATCH (p:Character {id: $id}) SET p.serves_cid = ''", {"id": pid_})
        return len(pages)

    bound_pages = _rows(
        conn,
        "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') <> '' "
        "AND ('Page' IN p.roles OR 'Handmaid' IN p.roles OR 'page' IN p.roles OR 'handmaid' IN p.roles) "
        "RETURN p.id, p.serves_cid ORDER BY p.id",
    )
    if not bound_pages:
        return 0
    target_ids = sorted({str(s) for _p, s in bound_pages if s})
    if not target_ids:
        return 0
    k_map = {}
    for kid, kroles, kco in _rows(
        conn,
        "MATCH (k:Character) WHERE k.id IN $ids "
        "RETURN k.id, k.roles, coalesce(k.council_of, '') ORDER BY k.id",
        {"ids": target_ids},
    ):
        k_map[kid] = (list(kroles or []), str(kco or ""))
    freed = 0
    for pid_, scid in bound_pages:
        kinfo = k_map.get(scid)
        if not kinfo:
            continue
        kroles, kco = kinfo
        if "Household Knight" not in kroles and role_key_of(kroles) != "household_knight":
            continue
        if _knight_keeps_page(conn, scid, kroles, kco):
            continue
        conn.execute("MATCH (p:Character {id: $id}) SET p.serves_cid = ''", {"id": pid_})
        freed += 1
    return freed


def page_of(conn, noble_cid):
    """The living page/handmaid bound to this noble, or None."""
    if not noble_cid:
        return None
    _ensure_serves_column(conn)
    nrow = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.roles, coalesce(c.council_of, '')",
        {"cid": noble_cid},
    )
    if nrow and ("Household Knight" in (nrow[0] or []) or role_key_of(nrow[0] or []) == "household_knight"):
        if not _knight_keeps_page(conn, noble_cid, nrow[0], nrow[1]):
            return None
    bound = _bound_page_id(conn, noble_cid)
    if bound:
        return bound
    if nrow and ("Household Knight" in (nrow[0] or []) or role_key_of(nrow[0] or []) == "household_knight"):
        return None
    # Auto-heal: if a living Page/handmaid exists in noble's fort with an empty serves_cid, bind them.
    try:
        from db import household_roles as _hr
        from db import knights as _knights
        fort = _hr.fort_of(conn, noble_cid)
        if fort:
            if _is_the_player(conn, noble_cid) and is_player_staffed_fort(conn, fort):
                return None
            nodes = sorted(_knights._fort_node_tree(conn, fort))
            if nodes:
                p_row = _one(
                    conn,
                    "MATCH (p:Character)-[:LOCATED_IN]->(r:LocationNode) "
                    "WHERE r.id IN $nodes "
                    "AND ('Page' IN p.roles OR 'Handmaid' IN p.roles OR 'handmaid' IN p.roles) "
                    "AND (p.serves_cid IS NULL OR p.serves_cid = '') "
                    "AND coalesce(p.is_dead, false) = false "
                    "RETURN p.id ORDER BY p.id LIMIT 1",
                    {"nodes": nodes},
                )
                if p_row:
                    page_cid = p_row[0]
                    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
                                 {"id": page_cid, "s": noble_cid})
                    bond_attendant(conn, noble_cid, page_cid)
                    print(f"[household] Auto-bound Page {page_cid} to noble {noble_cid}")
                    return page_cid
    except Exception as ex:
        print(f"[household] page_of auto-heal skipped: {ex}")
    return None


def bond_attendant(conn, noble_cid, attendant_cid):
    """A noble and the servant who attends them daily are no strangers.

    KNOWS_NAME both ways + HAS_MET — the two edges recognition is made of
    (see db/name_knowledge). Idempotent, and safe on a placeholder
    attendant: hire_replacement mints them with a REAL name, so this is
    never the UUID-painting hazard the household seed guards against.

    Extracted so the bond can be laid on a pair that already exists —
    ensure_page returns early for a noble already served, so a binding made
    before this seeding existed would otherwise never heal, and the lady
    would go on treating her own handmaid as a stranger.
    """
    if not noble_cid or not attendant_cid or noble_cid == attendant_cid:
        return False
    try:
        from db.name_knowledge import ensure_knows_name
        ensure_knows_name(conn, attendant_cid, noble_cid, "service", 0)
        ensure_knows_name(conn, noble_cid, attendant_cid, "service", 0)
    except Exception:
        pass
    try:
        met = _one(conn,
                   "MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character {id: $b}) "
                   "RETURN r LIMIT 1", {"a": attendant_cid, "b": noble_cid})
        if not met:
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:HAS_MET]->(b)",
                {"a": attendant_cid, "b": noble_cid})
    except Exception:
        pass
    return True


def ensure_noble_attendants(conn, fort_id):
    """The law of the house: EVERY noble under this roof keeps one page
    (boy) or handmaid (girl), and the two of them know each other by face
    and by name from the day the household exists.

    This used to run only for the PLAYER's own fort, at boot — so 396 of a
    realm's 417 nobles had no bound attendant at all, and the handmaid who
    dressed a visiting lady every morning met her as a stranger. It belongs
    to the household pass instead: every fort staffs itself once (at world
    birth for the player's and his liege's seats, on first approach for the
    rest), and the attendants are part of that staffing.

    Idempotent and LLM-free. Returns the number of attendants newly bound.
    """
    if not fort_id:
        return 0
    free_knight_pages(conn)
    made = 0
    # ONE STATION PASS FOR THE WHOLE INTAKE (2026-09-28). Each new page used
    # to run ensure_station_relations(only_cid=...) inside its own hire — 39
    # passes for a tier-4 keep, re-reading every noble's edges each time: ten
    # seconds of a first visit. The hires now collect their cids and one pass
    # covers them all, then the bonds are laid — in the same order as before
    # (station edges first, THEN bond_attendant), because bond_attendant
    # writes KNOWS_NAME via 'service' and the station pass via 'household':
    # whichever writes first owns the edge, and the old order was the
    # station's. A new attendant's pairs (with the nobles and officers) never
    # overlap another's, so one pass decides exactly what the per-hire passes
    # did. The pages are asked for in one read, the hiring pool is read once
    # and drained as locals take posts, and the fresh mints are written in
    # batches (_hire_many / _MintBatch) with the same ids, rolls and edges.
    nobles = sorted(_fort_nobles(conn, fort_id))
    if not nobles:
        return 0
    pages = _pages_of(conn, nobles)
    jobs, owners, served = [], [], []
    for noble_cid in nobles:
        existing = pages.get(noble_cid)
        if existing:
            served.append((noble_cid, existing))
            continue
        owners.append(noble_cid)
    if served:
        _bond_attendants(conn, served)   # heal older saves (bond_attendant, in bulk)
    if owners and is_player_staffed_fort(conn, fort_id):
        owners = [c for c in owners if not _is_the_player(conn, c)]   # only the lord's own waits
    if owners:
        from db import ruler_ai as _ruler_ai
        if _ruler_ai.fort_paused(conn, fort_id):
            owners = []      # a retrenched lord under his reserve takes on no page (macro-economy M1, R6)
    if owners:
        genders = {c: g for c, g in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender",
            {"ids": owners})}
        owners = [n for n in owners if n in genders]   # ensure_page: no row, no mint
        jobs = [("handmaid" if genders[n] == "Female" else "page", f"page|{n}")
                for n in owners]
    station_cids = []   # cids whose hire would have run the per-hire pass
    cids = []
    if jobs:
        from db.household_roles import officer_attendant_candidates
        today_att = _game_date(conn)
        officer_pool = officer_attendant_candidates(conn, fort_id, today_att)
        pool = _local_candidates(conn, fort_id, today_att)
        cids = _hire_many(conn, fort_id, jobs, station_cids, pool,
                          officer_pool=officer_pool)
    fresh = [(n, c) for n, c in zip(owners, cids) if c]
    made = len(fresh)
    if station_cids:
        try:
            ensure_station_relations(conn, fort_id, only_cids=station_cids)
        except Exception:
            pass
    if fresh:
        # serves_cid AFTER the station pass: the per-hire pass ran before
        # ensure_page bound the page, so a page minted for the lord was not
        # yet "his own page" to it (he meets it through bond_attendant).
        conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.c}) "
                     "SET c.serves_cid = r.s",
                     {"rows": [{"c": c, "s": n} for n, c in fresh]})
        _bond_attendants(conn, fresh)
    if made:
        # A new hire sleeps under the roof they serve: deal beds to anyone
        # the mint left standing.
        try:
            from db.sleep_assign import ensure_sleep_assignments
            for (sid,) in _rows(
                    conn,
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                    "(b:LocationNode) WHERE b.type = 'Structure' "
                    "RETURN b.id", {"f": fort_id}):
                ensure_sleep_assignments(conn, sid)
        except Exception as e:
            print(f"[household] attendant beds skipped: {e}")
    return made


def ensure_page(conn, fort_id, noble_cid):
    """Ensure this noble's page/handmaid exists at the fort — idempotent,
    identity deterministic (hire_replacement's seeded mint, county families
    first). Seeds KNOWS_NAME both ways + HAS_MET: a lord knows his own page.
    Returns the page's cid, or None if the mint could not run."""
    if not fort_id or not noble_cid:
        return None
    _ensure_serves_column(conn)
    existing = page_of(conn, noble_cid)
    if existing:
        bond_attendant(conn, noble_cid, existing)
        return existing
    if _is_the_player(conn, noble_cid) and is_player_staffed_fort(conn, fort_id):
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.gender, c.roles, coalesce(c.council_of, '')",
        {"id": noble_cid},
    )
    if not row:
        return None
    if ("Household Knight" in (row[1] or []) or role_key_of(row[1] or []) == "household_knight") and not _knight_keeps_page(conn, noble_cid, row[1], row[2]):
        return None
    role_key = "handmaid" if row[0] == "Female" else "page"
    cid = hire_replacement(conn, fort_id, role_key, f"page|{noble_cid}")
    if not cid:
        return None
    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
                 {"id": cid, "s": noble_cid})
    bond_attendant(conn, noble_cid, cid)
    return cid


def ensure_attendant_age_floor(conn, min_age=11):
    """Body service is near-grown work: no page or handmaid under min_age.
    Existing saves age their young attendants UP by shifting the birth year
    — name, story, and bonds untouched. Idempotent; returns how many came
    of serving age."""
    import datetime as _dt
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    gd = row[0] if row and row[0] else _dt.date(1066, 1, 1)
    aged = 0
    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND ('Page' IN c.roles OR 'Handmaid' IN c.roles) "
        "RETURN c.id, c.dob")
    rows_att = []
    while res.has_next():
        rows_att.append(res.get_next())
    for cid, dob in rows_att:
        if not dob:
            continue
        age = gd.year - dob.year - ((gd.month, gd.day) < (dob.month, dob.day))
        if age < min_age:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.dob = $d",
                {"id": cid,
                 "d": dob.replace(year=dob.year - (min_age - age))})
            aged += 1
    if aged:
        print(f"[household] {aged} young attendants came of serving age "
              f"(floor {min_age})")
    return aged


def _kin_outside(conn, cid, fort_id):
    for table in ("IS_CHILD_OF", "MARRIED_TO", "IS_PARENT_OF"):
        for (kid,) in _rows(conn,
                            f"MATCH (c:Character {{id: $c}})-[:{table}]-(k:Character) RETURN k.id",
                            {"c": cid}):
            inside = _one(conn,
                          "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                          "<-[:LOCATED_IN]-(k:Character {id: $k}) "
                          "WHERE b.type = 'Structure' RETURN k.id",
                          {"f": fort_id, "k": kid})
            if not inside:
                return True
    return False


def _has_kin(conn, cid):
    return bool(_one(
        conn,
        "MATCH (c:Character {id: $c})-[:IS_CHILD_OF|MARRIED_TO|IS_PARENT_OF]-(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN k.id ORDER BY k.id LIMIT 1",
        {"c": cid}))


def restaff_with_locals(conn, fort_id):
    """One-time swap for households staffed before local recruitment
    shipped: synthesized common staff trade places with county townsfolk.
    The recruit takes the post AND the bed; the retiree takes the recruit's
    vacated home in town. The kin threads into town are the point — gossip
    needs a road to travel. Idempotent via a fort-blob flag; enriched
    (named, met) staff are never swapped out."""
    import json as _json
    doctor_fort_captain(conn, fort_id)
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": fort_id})
    try:
        blob = _json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        blob = {}
    if blob.get("restaffed_v1"):
        return 0
    current_date = _game_date(conn)
    pool = _local_candidates(conn, fort_id, current_date)
    if not pool:
        return 0
    swapped = 0
    swaps = {}
    for member in _residents(conn, fort_id):
        key = role_key_of(member["roles"])
        if key == "guard_sergeant":
            continue
        spec = ROLE_CATALOG.get(key) if key else None
        if not spec or spec["rank"] not in RECRUITABLE_RANKS:
            continue
        ph = _one(conn,
                  "MATCH (c:Character {id: $cid}) RETURN coalesce(c.is_placeholder, false)",
                  {"cid": member["cid"]})
        if not (ph and ph[0]):
            continue  # named faces stay
        if _has_kin(conn, member["cid"]):
            continue  # already has town/hamlet roots or in-castle family
        match = next((m for m in pool if _matches_role(m, spec)), None)
        if not match:
            continue
        pool.remove(match)
        # The recruit's vacated home, before _hire_local moves them out.
        old_home = _one(conn,
                        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(h:LocationNode) RETURN h.id",
                        {"cid": match["cid"]})
        _hire_local(conn, fort_id, match, spec, current_date)
        # The retiree's castle bed passes to the recruit.
        bed = _one(conn,
                   "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id",
                   {"cid": member["cid"]})
        conn.execute("MATCH (c:Character {id: $cid})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                     {"cid": member["cid"]})
        conn.execute("MATCH (c:Character {id: $cid})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                     {"cid": match["cid"]})
        new_home_id = str(fort_id)
        if bed:
            conn.execute("MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)",
                         {"cid": match["cid"], "rid": bed[0]})
            rb_row = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.blob", {"rid": bed[0]})
            if rb_row and rb_row[0]:
                try:
                    rb = _json.loads(rb_row[0])
                    if isinstance(rb.get("owner_cids"), list) and member["cid"] in rb["owner_cids"]:
                        rb["owner_cids"] = [match["cid"] if x == member["cid"] else x for x in rb["owner_cids"]]
                        conn.execute("MATCH (r:LocationNode {id: $rid}) SET r.blob = $b", {"rid": bed[0], "b": _json.dumps(rb)})
                except (TypeError, ValueError):
                    pass
            # The recruit LIVES where they sleep — into the castle body, so
            # the roster and the tick see them immediately.
            struct = _one(conn,
                          "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) "
                          "WHERE b.type = 'Structure' RETURN b.id", {"rid": bed[0]})
            if struct:
                new_home_id = str(struct[0])
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                    {"cid": match["cid"]})
                conn.execute(
                    "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
                    "CREATE (c)-[:LOCATED_IN]->(b)",
                    {"cid": match["cid"], "bid": struct[0]})
        try:
            conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid",
                         {"cid": match["cid"], "hid": new_home_id})
        except Exception:
            pass
        # The retiree steps down and takes the vacated cottage.
        keep_roles = [r for r in member["roles"]
                      if r not in ("Household", spec["title"])]
        conn.execute("MATCH (c:Character {id: $cid}) SET c.roles = $roles",
                     {"cid": member["cid"], "roles": keep_roles or ["Resident"]})
        # The post's BOND goes with the post (Argon 10-21): a retired page who
        # kept serves_cid was still "the lord's page" to page_of, so the
        # recruit was never bound and nobody attended him. Never NULL.
        try:
            sv = _one(conn, "MATCH (c:Character {id: $cid}) "
                            "RETURN coalesce(c.serves_cid, '')", {"cid": member["cid"]})
            if sv and sv[0]:
                conn.execute("MATCH (c:Character {id: $cid}) SET c.serves_cid = $s",
                             {"cid": match["cid"], "s": sv[0]})
                conn.execute("MATCH (c:Character {id: $cid}) SET c.serves_cid = ''",
                             {"cid": member["cid"]})
                try:
                    bond_attendant(conn, sv[0], match["cid"])
                except Exception:
                    pass
        except Exception as exc:
            print(f"[household] restaff bond not passed on: {exc}")
        conn.execute("MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"cid": member["cid"]})
        if old_home:
            conn.execute("MATCH (c:Character {id: $cid}), (h:LocationNode {id: $hid}) "
                         "CREATE (c)-[:LOCATED_IN]->(h)",
                         {"cid": member["cid"], "hid": old_home[0]})
            try:
                conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid",
                             {"cid": member["cid"], "hid": str(old_home[0])})
            except Exception:
                pass
        swaps[member["cid"]] = match["cid"]
        swapped += 1
    if swaps:
        try:
            from db import castle_plan as _cp
            plan = _cp.load_cached_plan(fort_id)
            if plan and isinstance(plan.get("rooms"), list):
                changed = False
                for rm in plan["rooms"]:
                    oc = rm.get("owner_cids")
                    if isinstance(oc, list) and any(x in swaps for x in oc):
                        rm["owner_cids"], changed = [swaps.get(x, x) for x in oc], True
                if changed: _cp._resave_plan(fort_id, plan, "restaff_with_locals")
        except Exception:
            pass
    blob["restaffed_v1"] = True
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": fort_id, "b": _json.dumps(blob)})
    print(f"[household] re-staffed {swapped} posts from county families at {fort_id}")
    return swapped


def _insert_member(conn, fort_id, name, age, gender, roles, is_noble, mock,
                   current_date, religion=None):
    cid = str(uuid.uuid4())
    insert_placeholder_char(
        conn, cid, name, generate_dob(age, current_date), gender,
        is_noble=is_noble, roles=roles,
        visible_traits=mock.visible_traits, hidden_traits=mock.hidden_traits,
        physical_traits=mock.physical_traits, sexuality=mock.sexuality,
        health=mock.health, piety=mock.piety, stress=mock.stress,
    )
    conn.execute(
        "MATCH (c:Character {id: $cid}), (f:LocationNode {id: $fid}) "
        "CREATE (c)-[:LOCATED_IN]->(f)",
        {"cid": cid, "fid": fort_id},
    )
    # ...and the home beside the anchor, as batch.flush does (L2369: a mint
    # path that left home_id blank, healed only by the boot doctor)
    # (Character.home_id comes from schema.POST_BIRTH_MIGRATIONS; before
    # those have run the column is absent and the boot doctor heals it)
    try:
        conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $fid",
                     {"cid": cid, "fid": fort_id})
    except Exception:
        pass
    if religion:
        conn.execute(
            "MATCH (c:Character {id: $cid}), (r:ReligionNode {name: $name}) "
            "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
            {"cid": cid, "name": religion},
        )
    # His beard, now that his faith is set (none -> the secular row).
    try:
        from db.physique import stamp_facial_hair
        stamp_facial_hair(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[physique] beard stamp skipped for {cid}: {exc}")
    # And his clothes, from the same faith and his post (clothes as values).
    try:
        from db.outfit_store import ensure_dressed
        ensure_dressed(conn, cid, today=current_date)
    except Exception as exc:
        print(f"[outfit] dress skipped for {cid}: {exc}")
    return cid


# ---- the batched mint (2026-09-28) ------------------------------------------
# A fresh tier-4 keep mints a hundred souls, and each mint was some twenty
# auto-committed statements (insert, anchor, faith, beard, dress). The DECISIONS
# are still taken one soul at a time, in the old order — every rng draw, every
# uuid4, every generate_dob — and only the WRITES are gathered and flushed in
# UNWIND batches: the same rows, the same edges, the same sheets. Each soul's
# writes touch only that soul, so writing them later changes nothing a later
# decision reads, with one exception the callers honour: a station pass (a
# county hire's) reads the house's nobles, and a minted courtier IS one, so
# pending mints are flushed before any such pass runs.

class _MintBatch:
    """Pending fresh mints for one fort, written by flush() in the old
    per-soul order of operations: insert, LOCATED_IN + home_id, the fort's
    faith, the beard, the clothes, then kin edges and the children's skin
    lines. No transaction (the connection is shared across threads)."""

    def __init__(self, conn, fort_id, current_date, religion):
        self.conn, self.fort_id = conn, fort_id
        self.current_date, self.religion = current_date, religion
        self.rows, self.anchor, self.home = [], [], []
        self.links, self.kids = [], []

    def add(self, cid, name, dob, gender, roles, is_noble, mock, anchor_id,
            home_id=None, dynasty=None):
        row = dict(
            char_id=cid, name=name, dob=dob, gender=gender, is_noble=is_noble,
            roles=roles, visible_traits=mock.visible_traits,
            hidden_traits=mock.hidden_traits, physical_traits=mock.physical_traits,
            sexuality=mock.sexuality, health=mock.health, piety=mock.piety,
            stress=mock.stress)
        if dynasty is not None:
            row["dynasty"] = dynasty
        self.rows.append(row)
        self.anchor.append({"c": cid, "b": anchor_id})
        if home_id is not None:
            self.home.append({"c": cid, "b": home_id})
        return cid

    def link(self, tbl, a, b):
        self.links.append((tbl, a, b))

    def flush(self):
        if not self.rows and not self.links:
            return
        conn = self.conn
        from db.placeholder_generator import insert_placeholder_chars
        insert_placeholder_chars(conn, self.rows)
        ids = [r["char_id"] for r in self.rows]
        for i in range(0, len(self.anchor), 500):
            conn.execute(
                "UNWIND $rows AS r MATCH (c:Character {id: r.c}), "
                "(b:LocationNode {id: r.b}) CREATE (c)-[:LOCATED_IN]->(b)",
                {"rows": self.anchor[i:i + 500]})
        for i in range(0, len(self.home), 500):
            try:
                from db.generate_rulers import _ensure_home_id_column
                _ensure_home_id_column(conn)
            except Exception:
                pass
            conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.c}) "
                         "SET c.home_id = r.b", {"rows": self.home[i:i + 500]})
        if self.religion and ids:
            conn.execute(
                "UNWIND $ids AS i MATCH (c:Character {id: i}), "
                "(r:ReligionNode {name: $name}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                {"ids": ids, "name": self.religion})
        # His beard, now that his faith is set (none -> the secular row).
        try:
            from db.physique import stamp_facial_hair_many
            stamp_facial_hair_many(conn, ids, today=self.current_date)
        except Exception as exc:
            print(f"[physique] beard stamp skipped for {len(ids)} mint(s): {exc}")
        # And his clothes, from the same faith and his post (clothes as values).
        try:
            from db.outfit_store import dress_many
            dress_many(conn, ids, today=self.current_date)
        except Exception as exc:
            print(f"[outfit] dress skipped for {len(ids)} mint(s): {exc}")
        by_tbl = {}
        for tbl, a, b in self.links:
            by_tbl.setdefault(tbl, []).append({"a": a, "b": b})
        for tbl, rows in by_tbl.items():
            conn.execute(
                "UNWIND $rows AS r MATCH (a:Character {id: r.a}), "
                f"(b:Character {{id: r.b}}) CREATE (a)-[:{tbl}]->(b)", {"rows": rows})
        if self.kids:
            # THE SKIN LINE (physique.py): each child takes its parents' line
            # now the edges exist. Parents outside the list are read, never
            # rewritten, so one call over the children equals one per child.
            try:
                from db.physique import harmonise_skin_lines_db
                harmonise_skin_lines_db(conn, list(self.kids))
            except Exception as _skin_exc:
                print(f"[physique] skin line skipped for {self.kids}: {_skin_exc}")
        self.rows, self.anchor, self.home = [], [], []
        self.links, self.kids = [], []


def _plan_member(batch, name, age, gender, roles, is_noble, mock, current_date,
                 dynasty=None):
    """_insert_member's decisions — its uuid4 and its generate_dob draw, in
    that order — with the writes left to batch.flush()."""
    cid = str(uuid.uuid4())
    return batch.add(cid, name, generate_dob(age, current_date), gender, roles,
                     is_noble, mock, batch.fort_id, home_id=batch.fort_id,
                     dynasty=dynasty)


def _pages_of(conn, nobles):
    """page_of for many nobles, in order: {noble: page cid or None}.

    The bound page is asked in one read. page_of's LIMIT 1 has no ORDER BY, so
    a noble with more than one living page is asked page_of's own question.
    Its auto-heal climbs to a LocationNode of type 'Fort' — a type the realm
    may not have at all (fortresses are 'Fortification'); when none exists
    that climb can find nothing and is skipped, otherwise page_of runs."""
    _ensure_serves_column(conn)
    nobles = list(nobles)
    by = {}
    for s, p in _rows(conn,
                      "MATCH (p:Character) WHERE p.serves_cid IN $ids "
                      "AND coalesce(p.is_dead, false) = false "
                      "AND NOT ('Lady-in-waiting' IN p.roles OR 'Companion' IN p.roles OR 'Squire' IN p.roles) "
                      "RETURN p.serves_cid, p.id ORDER BY p.id", {"ids": nobles}):
        by.setdefault(s, []).append(p)
    heal = bool(_one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fort' "
                           "RETURN f.id ORDER BY f.id LIMIT 1"))
    out = {}
    for n in nobles:
        got = by.get(n, [])
        if len(got) == 1:
            out[n] = got[0]
        elif got or heal:
            out[n] = page_of(conn, n)
        else:
            out[n] = None
    return out


def _hire_many(conn, fort_id, jobs, station_into, pool, officer_pool=None):
    """hire_replacement for many (role_key, seed_key) jobs at once, in order,
    as_of today: the same identities (crc32 of the seed), the same county
    picks, the same names and rolls. County hires go through _hire_local as
    before; fresh mints are gathered into one _MintBatch. Each hire's cid is
    appended to station_into where hire_replacement would have run its
    station pass (never for a crash replay). Returns [cid or None] per job."""
    current_date = _game_date(conn)
    plan = []
    for role_key, seed_key in jobs:
        spec = ROLE_CATALOG.get(role_key)
        if not spec:
            plan.append(None)
            continue
        h = zlib.crc32(seed_key.encode()) & 0xFFFFFFFF
        cid = f"ch_{h:08x}{zlib.crc32((seed_key + '|salt').encode()) & 0xFFFF:04x}"
        plan.append((role_key, seed_key, spec, h, cid))
    want = [p[4] for p in plan if p]
    if not want:
        return [None] * len(jobs)
    existing = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                          "RETURN c.id", {"ids": want})}
    body = _one(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "  AND rm.name CONTAINS 'Great Hall' RETURN b.id ORDER BY b.id LIMIT 1",
        {"fid": fort_id})
    home_id = body[0] if body else fort_id
    batch = _MintBatch(conn, fort_id, current_date, _fort_religion(conn, fort_id))
    place = None
    out = []
    for p in plan:
        if p is None:
            out.append(None)
            continue
        role_key, seed_key, spec, h, cid = p
        if cid in existing:
            out.append(cid)          # crash replay — already hired
            continue
        f_share = (
            _guard_sergeant_female_share(conn, fort_id)
            if role_key in ("guard_sergeant", "household_knight", "squire")
            else spec["gender"]
        )
        gender = "Female" if (h % 1000) / 1000.0 < f_share else "Male"
        gender_ovr = gender if role_key in ("guard_sergeant", "household_knight", "squire") else None
        if spec["rank"] in RECRUITABLE_RANKS:
            if officer_pool and role_key in ("page", "handmaid"):
                off_matches = [m for m in officer_pool if _matches_role(m, spec)]
                if off_matches:
                    member = off_matches[h % len(off_matches)]
                    officer_pool.remove(member)
                    _hire_local(conn, fort_id, member, spec, current_date,
                                station_into=station_into)
                    conn.execute("MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->"
                                 "(:LocationNode) DELETE l", {"cid": member["cid"]})
                    conn.execute("MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
                                 "CREATE (c)-[:LOCATED_IN]->(b)",
                                 {"cid": member["cid"], "bid": home_id})
                    conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $bid",
                                 {"cid": member["cid"], "bid": home_id})
                    out.append(member["cid"])
                    continue
            matches = [m for m in pool if _matches_role(m, spec, gender_override=gender_ovr)]
            if matches:
                member = matches[h % len(matches)]
                pool.remove(member)
                _hire_local(conn, fort_id, member, spec, current_date,
                            station_into=station_into)
                conn.execute("MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->"
                             "(:LocationNode) DELETE l", {"cid": member["cid"]})
                conn.execute("MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
                             "CREATE (c)-[:LOCATED_IN]->(b)",
                             {"cid": member["cid"], "bid": home_id})
                conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $bid",
                             {"cid": member["cid"], "bid": home_id})
                out.append(member["cid"])
                continue
        lo, hi = spec["age"]
        age = lo + (h >> 4) % max(1, hi - lo + 1)
        if place is None:
            place = _place_name(_one(conn, "MATCH (f:LocationNode {id: $id}) RETURN f.name",
                                     {"id": fort_id})[0])
        rng = random.Random(h)
        name = _member_name(rng, role_key, spec, gender, place)
        dob = datetime.date(max(1000, current_date.year - age),
                            1 + (h >> 8) % 12, 1 + (h >> 13) % 28)
        if (dob.month, dob.day) > (current_date.month, current_date.day):
            dob = dob.replace(year=max(1000, dob.year - 1))
        is_noble = (role_key == "household_knight")
        mock = _seeded_roll(seed_key, name, age, gender, is_noble, current_date)
        batch.add(cid, name, dob, gender, ["Resident", "Household", spec["title"]],
                  is_noble, mock, home_id, home_id,
                  dynasty=_member_house(role_key, spec, name) if is_noble else None)
        existing.add(cid)
        if station_into is not None:
            station_into.append(cid)
        out.append(cid)
    batch.flush()
    return out


def _bond_attendants(conn, pairs):
    """bond_attendant for many (noble, attendant) pairs, in order: KNOWS_NAME
    {via 'service', minute 0} attendant->noble and noble->attendant where
    absent, then HAS_MET attendant->noble where neither direction exists.
    The pairs of one intake never share a soul, so asking the graph once up
    front sees what each per-pair call would have seen."""
    pairs = [(n, a) for n, a in pairs if n and a and n != a]
    if not pairs:
        return
    scope = list({x for pr in pairs for x in pr})
    try:
        named = {(a, b) for a, b in _rows(
            conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                  "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": scope})}
        met = {(a, b) for a, b in _rows(
            conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
                  "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": scope})}
    except Exception as exc:
        print(f"[household] bulk attendant bond read failed ({exc}) - one at a time")
        for n, a in pairs:
            bond_attendant(conn, n, a)
        return
    kn, hm = [], []
    for noble, att in pairs:
        for x, y in ((att, noble), (noble, att)):
            if (x, y) not in named:
                kn.append({"a": x, "b": y, "v": "service", "m": 0})
                named.add((x, y))
        if (att, noble) not in met and (noble, att) not in met:
            hm.append({"a": att, "b": noble})
            met.add((att, noble))
    if kn:
        _flush_station_writes(conn, {"KNOWS_NAME": [(r["a"], r["b"], None) for r in kn]},
                              scope, via="service")
    if hm:
        _flush_station_writes(conn, {"HAS_MET": [(r["a"], r["b"], None) for r in hm]},
                              scope)


STATION_FEAR_BASE = 26
STATION_OPINION_BASE = 8
_STATION_TRAIT_FEAR = {"Craven": 12, "Humble": 6, "Zealous": 2,
                       "Brave": -12, "Ambitious": -6, "Deceitful": -3}


def _fort_nobles(conn, fort_id, include_ladies_in_waiting=False):
    """Every noble living under this roof: souls anchored at the bare fort
    node, structure-anchored residents, anyone standing in a room of the
    fort, and anyone whose BED is here (the player roams — his bed is his
    tie to home).

    By default, ladies-in-waiting and household knights are EXEMPT
    (`include_ladies_in_waiting=False`): a lady-in-waiting is the attendant, so
    the noble attendant law gives her no handmaid; squires attend knights.
    `ensure_station_relations` and `valet_engine.ensure_pallets` pass
    `include_ladies_in_waiting=True`.
    """
    liw_clause = "" if include_ladies_in_waiting else (
        " AND NOT 'Lady-in-waiting' IN c.roles AND NOT 'Household Knight' IN c.roles"
    )
    nobles = set()
    from db import word as _word_fn
    _tree_fn = _word_fn.loc_tree(conn)
    if _tree_fn is not None:
        _, _ch_fn, _ty_fn = _tree_fn
        loc_nids = {fort_id}
        room_nids = set()
        for bid in _ch_fn.get(fort_id, ()):
            if _ty_fn.get(bid) == "Structure":
                loc_nids.add(bid)
                rms = _ch_fn.get(bid, ())
                loc_nids.update(rms)
                room_nids.update(rms)
        for (nid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            f"WHERE l.id IN $ids AND coalesce(c.is_noble, false) = true{liw_clause} RETURN c.id",
            {"ids": sorted(loc_nids)},
        ):
            nobles.add(nid)
        if room_nids:
            for (nid,) in _rows(
                conn,
                "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                f"WHERE r.id IN $ids AND coalesce(c.is_noble, false) = true{liw_clause} RETURN c.id",
                {"ids": sorted(room_nids)},
            ):
                nobles.add(nid)
        return nobles
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
        f"WHERE coalesce(c.is_noble, false) = true{liw_clause} RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        f"WHERE b.type = 'Structure' AND coalesce(c.is_noble, false) = true{liw_clause} "
        "RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        f"WHERE b.type = 'Structure' AND coalesce(c.is_noble, false) = true{liw_clause} "
        "RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
        f"WHERE b.type = 'Structure' AND coalesce(c.is_noble, false) = true{liw_clause} "
        "RETURN c.id",
    ):
        for (nid,) in _rows(conn, q, {"fid": fort_id}):
            nobles.add(nid)
    return nobles


def _player_and_circle(conn):
    """The player, and the souls a lord arrives already knowing.

    His sworn council (council_of points at him) and his own page (the one
    body assigned to his person). Deliberately NOT the household: see the
    note in ensure_station_relations. Returns (player_cid, circle_ids);
    (None, empty) on any trouble, which simply restores the old behaviour
    rather than dropping a castle's staffing pass.
    """
    circle = set()
    try:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.id")
        if not row:
            return None, circle
        pid = row[0]
        for (cid,) in _rows(
                conn, "MATCH (o:Character) WHERE o.council_of = $p "
                      "AND coalesce(o.is_dead, false) = false RETURN o.id",
                {"p": pid}):
            circle.add(cid)
        for (cid,) in _rows(
                conn, "MATCH (o:Character) WHERE o.serves_cid = $p "
                      "AND coalesce(o.is_dead, false) = false "
                      "AND NOT ('Lady-in-waiting' IN o.roles OR 'Companion' IN o.roles OR 'Squire' IN o.roles) "
                      "RETURN o.id",
                {"p": pid}):
            circle.add(cid)
        # HIS LIEGE, AND HIS OWN VASSALS. A man does not come to rule without
        # having knelt to the lord above him, and a duke or a king has taken
        # the oaths of the rulers below (the user, 2026-09-06: "you have to
        # assume the player has met their liege when they became ruler, same
        # with subjects of a duke and king"). Earth's Duke Egil was EAGER-
        # written at the forge and yet a stranger to the count he held.
        # Only his ONE liege (lieges.liege_of: living, never himself, from his
        # top title). The old walk took every direct liege of every held title,
        # so a duke holding a county under his own duchy seeded HIMSELF.
        from db import lieges
        lg = lieges.liege_of(conn, pid)
        if lg:
            circle.add(lg)
        for (cid,) in _rows(
                conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                      "<-[:DE_FACTO_VASSAL_OF]-(vt:TitleNode)"
                      "<-[:HOLDS_TITLE]-(h:Character) "
                      "WHERE coalesce(h.is_dead, false) = false RETURN h.id",
                {"p": pid}):
            circle.add(cid)
        # HIS SWORN HOUSEHOLD KNIGHTS: living knights sworn to his seat
        # (including any away on patrol or held captive elsewhere — home_id
        # stays at his seat while foreign/unhired/retired knights do not).
        try:
            from db import knights as _knights
            top_tid = _knights.top_title_of(conn, pid)
            seat_fort = (_knights.seat_fort_of(conn, top_tid, holder_cid=pid)
                         if top_tid else "")
            if not seat_fort:
                hrow = _one(
                    conn,
                    "MATCH (p:Character {id: $p}) RETURN coalesce(p.home_id, '')",
                    {"p": pid},
                )
                if hrow and hrow[0]:
                    seat_fort = _knights.fort_of_node(conn, hrow[0]) or ""
            if seat_fort:
                homes = _knights.seat_homes(conn, seat_fort)
                if homes:
                    for (kid,) in _rows(
                            conn,
                            "MATCH (k:Character) "
                            "WHERE k.home_id IN $homes "
                            "AND coalesce(k.is_dead, false) = false "
                            "AND 'Household Knight' IN k.roles "
                            "AND NOT 'Player' IN k.roles RETURN k.id",
                            {"homes": homes}):
                        circle.add(kid)
        except Exception:
            pass  # minimal test DB without home_id or knights schema
        circle.discard(pid)
        return pid, circle
    except Exception as exc:
        print(f"[household] player circle lookup skipped: {exc}")
        return None, circle


def ensure_lord_knows_his_circle(conn):
    """The lord arrives knowing his own council and his page — all of them.

    The intro slides walk the player through every officer by name before he
    takes a single step: he is dropped into a snapshot of a life already being
    lived, and a man who has just been shown his chancellor, marshal, steward
    and spymaster does not then meet them as strangers.

    This used to fall out of ensure_station_relations as a side effect — the
    servant/noble acquaintance loop happened to pair him with whichever
    officers were also counted as household staff, which in play meant ONE of
    eight (the court volkhv) while his chancellor and marshal stayed unknown.
    Stated outright here instead, so it cannot depend on who the staffing pass
    happens to enumerate. Idempotent; runs every boot, so an existing save
    picks its council up on the next load.
    """
    pid, circle = _player_and_circle(conn)
    if not pid or not circle:
        return 0
    made = 0
    for cid in sorted(circle):
        try:
            # ensure_has_met/ensure_knows_name are both idempotent and return
            # nothing useful, so count the circle, not the writes.
            _mark_acquainted(conn, cid, pid)
            made += 1
        except Exception as exc:
            print(f"[household] the lord's circle skipped {cid}: {exc}")
    if made:
        print(f"[household] the lord's own circle: {made} soul(s) he arrived "
              f"already knowing (council + page + knights + liege + vassals)")
    return made


def ensure_station_relations(conn, fort_id, only_cid=None, only_cids=None):
    """A servant does not meet their lord as a stranger: household commoners
    hold a baseline of deference — fear tempered by their own courage, a
    loyal sliver of opinion — toward every noble under the roof. Values are
    deterministic per (member, noble); an edge that already exists (earned
    in play) is never touched. Call again for the fort whenever a NEW noble
    takes residence (succession, marriage).

    `only_cids` is only_cid for many members at once (in that order) — one
    pass instead of one per soul."""
    nobles = _fort_nobles(conn, fort_id, include_ladies_in_waiting=True)
    if not nobles:
        return 0
    # THE LORD IS A NOBLE UNDER THIS ROOF, AND THAT USED TO FLOOD HIM. This
    # pass acquaints every servant with every noble here, which is right for
    # NPCs — a scullion who cannot place her own chancellor is a bug. Run at
    # the player it handed him the whole castle at once: 52 introductions on
    # the first boot, 34 of them unenriched placeholders with no sheet and no
    # voice, filling his roster with strangers before he had hailed a soul.
    # HAS_MET is read undirected everywhere, so there is no "they know him but
    # he does not know them" half to keep.
    #
    # He starts knowing the people a lord genuinely arrives knowing: his own
    # council, and his page. Everyone else he meets by meeting them. The
    # deference loop below is untouched — the staff still FEEL the station,
    # they simply have not been introduced.
    _player_cid, _player_circle = _player_and_circle(conn)
    if only_cids is not None:
        members = list(dict.fromkeys(c for c in only_cids if c))
    elif only_cid:
        members = [only_cid]
    else:
        members = [r[0] for r in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND 'Household' IN c.roles "
            "  AND coalesce(c.is_noble, false) = false "
            "RETURN c.id", {"fid": fort_id})]
    made = 0

    # THE ROUND TRIPS WERE THE COST, NOT THE WORK.
    #
    # Measured on a played fifty-head castle: this sweep took 4.53s of an
    # 8.6s boot — over half the entire start-up — while seeding exactly
    # nothing, because on any world past its first boot every edge below
    # already exists. It asked Kuzu one question per (member, noble, table)
    # pair and three more per acquaintance, and it rebuilt the officer list —
    # two variable-length CONTAINS*0..2 traversals — once per household
    # member. Some four thousand round trips to decide "no change".
    #
    # Same edges, same decisions, asked in bulk: the officers once, and every
    # existing edge read up front into Python sets. This is the house answer
    # to a correlated existence check (a per-pair EXISTS is both slow and,
    # in Kuzu, not to be trusted — do the set difference in Python). The
    # rules below are untouched; only the asking changed.
    officers = [o for o in _fort_officers(conn, fort_id) if o not in nobles]
    _scope = list({*members, *nobles, *officers})
    _regard = {}
    for _tbl in ("FEAR_OF", "OPINION_OF"):
        _regard[_tbl] = {
            (a, b) for a, b in _rows(
                conn,
                f"MATCH (a:Character)-[:{_tbl}]->(b:Character) "
                "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
                {"s": _scope})}
    _met_dir = {(a, b) for a, b in _rows(
        conn,
        "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
        "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": _scope})}
    _named = {(a, b) for a, b in _rows(
        conn,
        "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
        "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": _scope})}

    # AND THE WRITES WERE THE REST OF IT (2026-09-28). The reads above were
    # bulked, but every decision below still WROTE one statement at a time —
    # and _mark_acquainted -> ensure_has_met re-asked Kuzu per pair, re-rolled
    # first_glance, looked the player up and checked the painters' queue. A
    # freshly staffed tier-4 keep (Dormere: 39 nobles, 16 officers) is some
    # four thousand pairs: 100s single-threaded, 153s live, holding
    # world_api._generation_lock the whole time so the player's own castle
    # could not load. Same decisions now, taken in Python against the sets
    # read up front, and written in UNWIND batches at the end. Nothing here
    # opens a transaction: the connection is shared with every request thread
    # and a transaction on it is rolled back by any other thread's failing
    # statement (see ensure_castle_household).
    #
    # What each helper wrote, restated so the batch writes EXACTLY that:
    #   first_glance(a, b)      ATTRACTION_TO + FEAR_OF, a->b and b->a, each
    #                           only where absent (_first_glance_rolls: same
    #                           seed, same rolls, same clamp).
    #   _mark_acquainted(a, b)  ensure_has_met: HAS_MET a->b, b->a where
    #                           absent; the painters' queue for b then a;
    #                           first_glance(a, b) again; a thin soul the
    #                           PLAYER meets queued for enrichment. Then
    #                           KNOWS_NAME {via 'household', learned_minute 0}
    #                           a->b, b->a where absent.
    # `_live` mirrors the graph as the old per-pair checks saw it (read up
    # front + everything this pass writes); `_regard` stays the station
    # loop's own view, exactly as before.
    _live = {"FEAR_OF": set(_regard["FEAR_OF"]),
             "OPINION_OF": set(_regard["OPINION_OF"]),
             "ATTRACTION_TO": {
                 (a, b) for a, b in _rows(
                     conn,
                     "MATCH (a:Character)-[:ATTRACTION_TO]->(b:Character) "
                     "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
                     {"s": _scope})}}
    # first_glance's per-pair spouse and kin questions, asked once. The
    # patterns are _close_kin's own, three of them, read both ways round.
    _spouses, _kin = _spouse_kin_sets(conn, _scope)
    _traits_of = {}
    for tid, vis, hid in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.visible_traits, []), "
            "coalesce(c.hidden_traits, [])", {"ids": list(members)}):
        _traits_of[tid] = set((vis or []) + (hid or []))
    # ensure_has_met's player lookup, asked the same way, once.
    _pr = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    _met_pid = _pr[0] if _pr else None

    try:
        _shims = _relation_shims(conn, _scope)
    except Exception as _sx:
        print(f"[household] bulk relation read skipped ({_sx}) — per soul")
        _shims = {}

    def _shim(c):
        if c not in _shims:
            _shims[c] = _relation_shim(conn, c)
        return _shims[c]

    _pending = {"FEAR_OF": [], "OPINION_OF": [], "ATTRACTION_TO": [],
                "HAS_MET": [], "KNOWS_NAME": []}
    _painted = []        # ensure_has_met's portrait_engine.enqueue calls, in order
    _met_lord = []       # (pair) where one side is the player: the enrichment door

    def _write(tbl, a, b, score=None):
        _pending[tbl].append((a, b, score))
        if tbl in _live:
            _live[tbl].add((a, b))

    def _glance(a_id, b_id):
        """first_glance(conn, a_id, b_id), decided against `_live`."""
        n = 0
        try:
            sa, sb = _shim(a_id), _shim(b_id)
            if not sa or not sb:
                return 0
            rolls = _first_glance_rolls(
                a_id, b_id, sa, sb,
                is_spouse=(a_id, b_id) in _spouses,
                is_close_kin=(a_id, b_id) in _kin)
            for (x, y, tbl), score in rolls.items():
                if (x, y) in _live[tbl]:
                    continue
                _write(tbl, x, y, int(max(-100, min(100, score))))
                n += 1
        except Exception as exc:
            print(f"[glance] first glance skipped ({a_id} <-> {b_id}): {exc}")
        return n

    def _acquainted(a, b):
        """True only when everything _mark_acquainted would write is already
        written — HAS_MET BOTH ways (it mints both, and a half-formed pair
        must still be healed) and each name known. Anything less and the
        call is made, exactly as before."""
        return ((a, b) in _met_dir and (b, a) in _met_dir
                and (a, b) in _named and (b, a) in _named)

    def _acquaint(a, b):
        # _mark_acquainted(conn, a, b), step for step (see the table above).
        for x, y in ((a, b), (b, a)):
            if (x, y) not in _met_dir:
                _write("HAS_MET", x, y)
        _painted.extend((b, a))
        _glance(a, b)
        if _met_pid in (a, b):
            _met_lord.append(b if _met_pid == a else a)
        for x, y in ((a, b), (b, a)):
            if (x, y) not in _named:
                _write("KNOWS_NAME", x, y)
        _met_dir.add((a, b)); _met_dir.add((b, a))
        _named.add((a, b)); _named.add((b, a))

    for cid in members:
        if cid in nobles:
            continue
        traits = _traits_of.get(cid, set())
        fear_adj = sum(v for t, v in _STATION_TRAIT_FEAR.items() if t in traits)
        for nid in nobles:
            if nid == cid:
                continue
            jitter = (zlib.crc32(f"{cid}|{nid}|station".encode()) % 9) - 4
            for table, score in (
                ("FEAR_OF", max(8, STATION_FEAR_BASE + fear_adj + jitter)),
                ("OPINION_OF", STATION_OPINION_BASE + (jitter // 2)),
            ):
                if (cid, nid) in _regard[table]:
                    continue  # earned in play — theirs to keep
                _write(table, cid, nid, int(score))
                _regard[table].add((cid, nid))
                made += 1
            # And the first glance, both ways: a house has laid eyes on its
            # nobles, and they on it. Attraction is a thing seen, not earned.
            made += _glance(cid, nid)
            # ...AND THEY KNOW EACH OTHER'S FACES AND NAMES.
            #
            # This pass has always given a servant a settled feeling ABOUT
            # every noble under the roof, while minting no acquaintance
            # whatever — so the dossier builder, which asks HAS_MET, called
            # them strangers. A handmaid who has dressed her lady's guests
            # for years read the castle's own chancellor as "A stranger…
            # judge them by dress and bearing alone".
            #
            # ensure_social_fabric_met's household mesh does not cover this:
            # above twelve souls under a roof it gives each only five
            # deterministic room-mates, so in a ninety-head castle the
            # servants and the court almost never drew each other.
            #
            # via='household' deliberately, NOT 'seeded':
            # name_knowledge.repair_placeholder_leak deletes seeded KNOWS_NAME
            # edges that point at placeholders with no HAS_MET, and would
            # otherwise strip these on the next boot.
            if nid == _player_cid and cid not in _player_circle:
                continue  # the lord meets his own staff by meeting them
            if not _acquainted(cid, nid):
                _acquaint(cid, nid)
        # THE OFFICERS TOO — and acquaintance ONLY, never deference. The court
        # priest, the marshal, the physician and the master of hounds are as
        # much a daily fact of the house as its nobles, and the dump that
        # started this showed every one of them as "A stranger" to the lady's
        # own handmaid. But several of those offices are held by commoners,
        # and the loop above mints FEAR_OF/OPINION_OF — a scullion must not
        # learn to fear the physician for holding an office. So they are
        # acquainted here, outside the regard loop.
        for oid in officers:   # hoisted: this list does not change per member
            if oid != cid and not _acquainted(cid, oid):
                _acquaint(cid, oid)

    _flush_station_writes(conn, _pending, _scope)
    # ensure_has_met's side doors, after the edges they read exist. The
    # painters' queue is idempotent and its gate (may_paint) only ever opens
    # as HAS_MET grows, so one call per soul after the writes queues the same
    # souls the per-pair calls did.
    try:
        import portrait_engine
        # enqueue_many: enqueue's own gate for every soul, asked in bulk.
        portrait_engine.enqueue_many(conn, list(dict.fromkeys(_painted)))
    except Exception:
        pass
    for other in _met_lord:
        try:
            _tr = _one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.is_placeholder, false)", {"id": other})
            if _tr and _tr[0]:
                from db import idle_engine as _ie_met
                _ie_met.enqueue_enrichment(conn, other, why="met the lord")
        except Exception as _ex_en:
            print(f"[enrich] met-enrichment skipped ({other}): {_ex_en}")
    return made


# The batch forms of the single-edge writes ensure_station_relations used to
# make, one statement per chunk. Property sets are the old statements' own.
_STATION_EDGE_WRITES = {
    "FEAR_OF": ("{score: r.s}", "{score: $s}"),
    "OPINION_OF": ("{score: r.s}", "{score: $s}"),
    "TRUST_OF": ("{score: r.s}", "{score: $s}"),
    "ATTRACTION_TO": ("{score: r.s}", "{score: $s}"),
    "HAS_MET": ("", ""),
    "KNOWS_NAME": ("{via: r.v, learned_minute: r.m}",
                   "{via: $v, learned_minute: $m}"),
}
_STATION_CHUNK = 1000


def _flush_station_writes(conn, pending, scope, via="household"):
    """Write ensure_station_relations' decided edges in UNWIND batches.

    Auto-committed per chunk, never inside an explicit transaction (the
    connection is shared across request threads). Just before writing, each
    table is re-read over the pass's scope: an edge another thread wrote
    since the up-front read is left alone, as the old per-pair check would
    have. A batch form that fails falls back to one edge at a time, so it
    costs speed, never edges (acquaintance._create_edges' rule)."""
    for tbl, rows in pending.items():
        if not rows:
            continue
        try:
            now = {(a, b) for a, b in _rows(
                conn,
                f"MATCH (a:Character)-[:{tbl}]->(b:Character) "
                "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": scope})}
        except Exception:
            now = set()
        if tbl == "KNOWS_NAME":
            todo = [{"a": a, "b": b, "v": via, "m": 0}
                    for a, b, _s in rows if (a, b) not in now]
        elif tbl == "HAS_MET":
            todo = [{"a": a, "b": b} for a, b, _s in rows if (a, b) not in now]
        else:
            todo = [{"a": a, "b": b, "s": int(s)}
                    for a, b, s in rows if (a, b) not in now]
        batch_props, one_props = _STATION_EDGE_WRITES[tbl]
        for i in range(0, len(todo), _STATION_CHUNK):
            chunk = todo[i:i + _STATION_CHUNK]
            try:
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                    f"CREATE (a)-[:{tbl} {batch_props}]->(b)", {"rows": chunk})
            except Exception as exc:
                print(f"[household] batched {tbl} write unavailable ({exc}) — "
                      f"one edge at a time")
                for p in chunk:
                    try:
                        conn.execute(
                            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                            f"CREATE (a)-[:{tbl} {one_props}]->(b)", p)
                    except Exception:
                        pass


def _fort_officers(conn, fort_id):
    """The sworn council of this fort's lord — whatever their station.

    Officers are seated at the seat's great hall and carry `council_of`
    pointing at the ruler, so they are not reliably caught by the
    room/structure walks in _fort_nobles (and the commoner ones never are,
    since that query filters on is_noble)."""
    out = set()
    try:
        for q in (
            # ...via the fort's resident nobles' own council
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS*0..2]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(lord:Character) "
            "WHERE coalesce(lord.is_noble, false) = true "
            "MATCH (o:Character) WHERE o.council_of = lord.id "
            "  AND coalesce(o.is_dead, false) = false "
            "RETURN o.id",
            # ...and anyone holding an office who simply lives here
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS*0..2]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(o:Character) "
            "WHERE o.council_of IS NOT NULL AND o.council_of <> '' "
            "  AND coalesce(o.is_dead, false) = false "
            "RETURN o.id",
        ):
            for (oid,) in _rows(conn, q, {"fid": fort_id}):
                out.add(oid)
    except Exception as _ox:
        print(f"[household] officer lookup skipped: {_ox}")
    return out


def _mark_acquainted(conn, a_cid, b_cid):
    """Two souls of one house know each other: HAS_MET both ways, and each
    other's names. Idempotent and never raises — an acquaintance is a nicety,
    and must not take a castle's staffing pass down with it."""
    try:
        from db import name_knowledge as _nk
        # NOT `import main`. Staffing runs in the world-gen child too, and there
        # `import main` would execute the whole boot against the world.kuzu the
        # child already holds open read-write — replaying and truncating the WAL
        # that IS the save. db/acquaintance owns this now.
        from db.acquaintance import ensure_has_met as _ensure_met
        _ensure_met(conn, a_cid, b_cid)
        _nk.ensure_knows_name(conn, a_cid, b_cid, "household", 0)
        _nk.ensure_knows_name(conn, b_cid, a_cid, "household", 0)
    except Exception as _ax:
        print(f"[household] acquaintance skipped {a_cid}/{b_cid}: {_ax}")


# ---------------------------------------------------------------------------
# BELOW-STAIRS BONDS. The population engine rolls attraction and opinion for
# the cast and mints IS_FRIEND / IS_RIVAL / IS_LOVER at ±80 between souls who
# have met. Staff never enter that roll: they are minted here, with station
# regard toward the nobles and nothing toward each other, so a fresh world
# has no kitchen friendship, no stable feud and no scullery courtship for the
# idle brain to work with (the user, 2026-09-05). This deals a few, SCALED TO
# THE SIZE OF THE HOUSE: per fifteen staff, so many of each. Deterministic on
# the fort, written once — every pick is re-derived identically on a re-run
# and every edge is MERGEd or existence-checked, so a boot that re-staffs a
# fort changes nothing already written.
#
# The bonds are OPEN: a below-stairs courtship is between two unwed souls,
# never an affair (affairs are the secret store's, dealt for the cast). Kin
# and spouses are never paired, nor is anyone under the child line, nor a
# lover under the adult line.
STAFF_BONDS_PER_15 = {"friend": 3, "rival": 1, "lover": 1}
STAFF_BOND_SCORE = 82          # past the writers' ±80 so the bond reads as earned


def _staff_bond_quota(n_staff, kind):
    per = STAFF_BONDS_PER_15[kind]
    q = int(round(n_staff * per / 15.0))
    if n_staff >= 4 and kind == "friend":
        q = max(q, 1)
    return q


def _staff_sex_ok(a, b):
    """The population engine's rule (population_engine.is_sexuality_compatible),
    restated here so staffing never imports the world-gen engine (scipy rides
    with it, and this runs at boot). One direction; called both ways."""
    sx = (a.get("sexuality") or "")
    if sx.startswith("Asexual"):
        return False
    if sx == "Heterosexual" and a["gender"] == b["gender"]:
        return False
    if sx == "Homosexual" and a["gender"] != b["gender"]:
        return False
    return True


def ensure_staff_bonds(conn, fort_id):
    """Deal the house its below-stairs friendships, feuds and courtships.
    Returns the number of pairs written this call (0 on a re-run)."""
    from db.ages import ADULT_AGE, CHILD_AGE
    today = _game_date(conn)
    staff = _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND 'Household' IN c.roles "
        "  AND coalesce(c.is_noble, false) = false "
        "  AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.sexuality, '') "
        "ORDER BY c.id", {"fid": fort_id})
    people = []
    for cid, name, gender, dob, sx in staff:
        age = _age_of(dob, today) if dob else None
        if age is None or age < CHILD_AGE:
            continue
        people.append({"cid": cid, "name": name, "gender": gender,
                       "age": age, "sexuality": sx})
    if len(people) < 2:
        return 0
    ids = [p["cid"] for p in people]

    # Everything already written, read once (the house answer to a
    # correlated EXISTS: sets in Python).
    def _pairs(q):
        return {(a, b) for a, b in _rows(
            conn, q + " WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
            {"s": ids})}
    kin = set()
    for q in ("MATCH (a:Character)-[:MARRIED_TO]-(b:Character)",
              "MATCH (a:Character)-[:IS_CHILD_OF]-(b:Character)",
              "MATCH (a:Character)-[:IS_CHILD_OF]->(:Character)<-[:IS_CHILD_OF]-(b:Character)"):
        try:
            kin |= _pairs(q)
        except Exception:
            pass
    # What the house already holds, PER KIND: the quota is a top-up, never a
    # fresh deal, or every re-staffing would add another six friendships
    # (measured: a second call on Holloway Keep dealt ten more).
    bonded = set()
    have = {"friend": set(), "rival": set(), "lover": set()}
    for tbl, kind in (("IS_FRIEND", "friend"), ("IS_RIVAL", "rival"), ("IS_LOVER", "lover")):
        try:
            got = {frozenset(p) for p in _pairs(f"MATCH (a:Character)-[:{tbl}]-(b:Character)")}
        except Exception:
            got = set()
        have[kind] |= got
        bonded |= got
    wed = set()
    try:
        for a, b in _rows(conn, "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
                                "WHERE a.id IN $s RETURN a.id, b.id", {"s": ids}):
            wed.add(a)
    except Exception:
        pass
    regard = {}
    for tbl in ("OPINION_OF", "ATTRACTION_TO", "TRUST_OF"):
        try:
            regard[tbl] = _pairs(f"MATCH (a:Character)-[:{tbl}]->(b:Character)")
        except Exception:
            regard[tbl] = set()

    # Decided pair by pair as ever, WRITTEN at the end (2026-09-28): the
    # scores, the bond edges and each pair's acquaintance (_acquaint_pairs,
    # _mark_acquainted's writes decided in bulk) — twenty pairs were some six
    # hundred statements. Every write concerns its own pair only, so writing
    # later changes nothing a later decision reads.
    pending = {"OPINION_OF": [], "TRUST_OF": [], "ATTRACTION_TO": []}
    merges = {}
    acquaint = []

    def _score(a, b, tbl, score):
        if (a, b) in regard[tbl]:
            return  # earned in play — theirs to keep
        pending[tbl].append((a, b, int(score)))
        regard[tbl].add((a, b))

    def _edge(a, b, tbl):
        merges.setdefault(tbl, []).append({"a": a, "b": b})

    rng = random.Random(f"staffbonds:{fort_id}")
    by_id = {p["cid"]: p for p in people}
    # A soul with a lover already (dealt here before, or found in play) takes
    # no second one below stairs.
    taken_lover = {c for pair in have["lover"] for c in pair}
    # ...nor one whose lover lives ABOVE stairs (a servant lover homed at the
    # keep node, the lord's own): _pairs reads staff-to-staff only (L3736).
    try:
        taken_lover |= {r[0] for r in _rows(
            conn, "MATCH (a:Character)-[:IS_LOVER]-(b:Character) "
                  "WHERE a.id IN $s AND coalesce(b.is_dead, false) = false "
                  "RETURN DISTINCT a.id", {"s": ids})}
    except Exception:
        pass
    written = 0
    for kind in ("lover", "friend", "rival"):
        quota = _staff_bond_quota(len(people), kind) - len(have[kind])
        if quota <= 0:
            continue
        cands = []
        for i, a in enumerate(people):
            for b in people[i + 1:]:
                key = frozenset((a["cid"], b["cid"]))
                if key in bonded or (a["cid"], b["cid"]) in kin or (b["cid"], a["cid"]) in kin:
                    continue
                if kind == "lover":
                    if (a["age"] < ROMANCE_MIN or b["age"] < ROMANCE_MIN
                            or a["cid"] in wed or b["cid"] in wed
                            or a["cid"] in taken_lover or b["cid"] in taken_lover
                            or not (_staff_sex_ok(a, b) and _staff_sex_ok(b, a))):
                        continue
                cands.append(key)
        rng.shuffle(cands)
        for key in cands[:quota]:
            a, b = sorted(key)
            jitter = (zlib.crc32(f"{a}|{b}|{kind}".encode()) % 9) - 4
            if kind == "friend":
                for x, y in ((a, b), (b, a)):
                    _score(x, y, "OPINION_OF", STAFF_BOND_SCORE + jitter)
                    _score(x, y, "TRUST_OF", 60 + jitter)
                    _edge(x, y, "IS_FRIEND")
            elif kind == "rival":
                for x, y in ((a, b), (b, a)):
                    _score(x, y, "OPINION_OF", -(STAFF_BOND_SCORE + jitter))
                    _score(x, y, "TRUST_OF", -(40 + jitter))
                    _edge(x, y, "IS_RIVAL")
            else:
                for x, y in ((a, b), (b, a)):
                    _score(x, y, "ATTRACTION_TO", STAFF_BOND_SCORE + jitter)
                    _score(x, y, "OPINION_OF", 60 + jitter)
                    _edge(x, y, "IS_LOVER")
                taken_lover.add(a); taken_lover.add(b)
            acquaint.append((a, b))
            bonded.add(key)
            written += 1
            print(f"[household] below stairs: {by_id[a]['name']} and {by_id[b]['name']} "
                  f"— {kind}")
    if written:
        _acquaint_pairs(conn, ids, acquaint, pending)
        for tbl, rows in merges.items():
            try:
                conn.execute(
                    "UNWIND $rows AS r MATCH (a:Character {id: r.a}), "
                    f"(b:Character {{id: r.b}}) MERGE (a)-[:{tbl}]->(b)", {"rows": rows})
            except Exception as exc:
                print(f"[household] batched {tbl} merge unavailable ({exc}) — one at a time")
                for r in rows:
                    conn.execute(
                        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                        f"MERGE (a)-[:{tbl}]->(b)", r)
    return written


def _spouse_kin_sets(conn, scope):
    """first_glance's spouse and close-kin questions for every pair in scope,
    asked once: (spouses, kin) as sets of ordered pairs, both ways round. The
    kin patterns are _close_kin's own three."""
    spouses = set()
    for a, b in _rows(
            conn,
            "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
            "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": scope}):
        spouses.add((a, b)); spouses.add((b, a))
    kin = set()
    for q in (
        "MATCH (a:Character)-[:IS_PARENT_OF|IS_CHILD_OF]-(b:Character) "
        "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
        "MATCH (a:Character)<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->"
        "(b:Character) WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
        "MATCH (a:Character)-[:IS_CHILD_OF]->(:Character)<-[:IS_CHILD_OF]-"
        "(b:Character) WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id",
    ):
        for a, b in _rows(conn, q, {"s": scope}):
            kin.add((a, b)); kin.add((b, a))
    return spouses, kin


def _acquaint_pairs(conn, scope, pairs, pending):
    """_mark_acquainted(conn, a, b) for each pair in order, decided against
    edges read once over `scope` plus everything `pending` already holds, and
    written with it by _flush_station_writes: HAS_MET a->b, b->a where absent;
    the painters' queue for b then a; first_glance(a, b) (ATTRACTION_TO and
    FEAR_OF both ways where absent, same dice); a thin soul the player meets
    queued for enrichment; KNOWS_NAME {via 'household', minute 0} both ways
    where absent. `pending` maps table -> [(a, b, score)] and is extended."""
    scope = list(dict.fromkeys(scope))
    for tbl in ("FEAR_OF", "ATTRACTION_TO", "HAS_MET", "KNOWS_NAME"):
        pending.setdefault(tbl, [])

    def _pairs(tbl):
        return {(a, b) for a, b in _rows(
            conn, f"MATCH (a:Character)-[:{tbl}]->(b:Character) "
                  "WHERE a.id IN $s AND b.id IN $s RETURN a.id, b.id", {"s": scope})}
    live = {t: _pairs(t) for t in ("FEAR_OF", "ATTRACTION_TO", "HAS_MET", "KNOWS_NAME")}
    for tbl, rows in pending.items():
        if tbl in live:
            live[tbl].update((a, b) for a, b, _s in rows)
    spouses, kin = _spouse_kin_sets(conn, scope)
    pr = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    met_pid = pr[0] if pr else None
    try:
        shims = _relation_shims(conn, scope)
    except Exception as sx:
        print(f"[household] bulk relation read skipped ({sx}) — per soul")
        shims = {}
    painted, met_lord = [], []

    def _write(tbl, a, b, score=None):
        pending[tbl].append((a, b, score))
        live[tbl].add((a, b))

    for a, b in pairs:
        for x, y in ((a, b), (b, a)):
            if (x, y) not in live["HAS_MET"]:
                _write("HAS_MET", x, y)
        painted.extend((b, a))
        try:
            for c in (a, b):
                if c not in shims:
                    shims[c] = _relation_shim(conn, c)
            sa, sb = shims[a], shims[b]
            if sa and sb:
                rolls = _first_glance_rolls(a, b, sa, sb,
                                            is_spouse=(a, b) in spouses,
                                            is_close_kin=(a, b) in kin)
                for (x, y, tbl), score in rolls.items():
                    if (x, y) not in live[tbl]:
                        _write(tbl, x, y, int(max(-100, min(100, score))))
        except Exception as exc:
            print(f"[glance] first glance skipped ({a} <-> {b}): {exc}")
        if met_pid in (a, b):
            met_lord.append(b if met_pid == a else a)
        for x, y in ((a, b), (b, a)):
            if (x, y) not in live["KNOWS_NAME"]:
                _write("KNOWS_NAME", x, y)
    _flush_station_writes(conn, pending, scope)
    try:
        import portrait_engine
        portrait_engine.enqueue_many(conn, list(dict.fromkeys(painted)))
    except Exception:
        pass
    for other in met_lord:
        try:
            tr = _one(conn, "MATCH (c:Character {id: $id}) "
                            "RETURN coalesce(c.is_placeholder, false)", {"id": other})
            if tr and tr[0]:
                from db import idle_engine as _ie_met
                _ie_met.enqueue_enrichment(conn, other, why="met the lord")
        except Exception as ex:
            print(f"[enrich] met-enrichment skipped ({other}): {ex}")


def _built_lockup(conn, fort_id):
    """The lock-up roles of the fort's keep as it stands in the world (empty
    when no keep is materialized yet)."""
    roles = set()
    for (blob,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
            "RETURN r.blob", {"fid": fort_id}):
        if not blob or "gaol" not in str(blob):
            continue
        try:
            b = json.loads(blob) if isinstance(blob, str) else (blob or {})
        except (TypeError, ValueError):
            continue
        if isinstance(b, dict) and b.get("room_role") in ("gaol", "cell"):
            roles.add(b["room_role"])
    return roles


def _gaoler_quota(fort_id, tier, conn=None):
    """How many gaolers this house keeps (the cell block, Realm Statecraft
    2.4): one, two for a palace, and NONE for a castle built before the cell
    block — a keep already standing with a gaol and no cell, or a plan cached
    with none (it has its one gaol room, and stays the castle it was). The
    archetype is the cached plan's, else the one the plan's first attempt
    rolls (castle_grammar.assemble: fort id + tier, no world read) — a fresh
    world staffs its castles before it solves them."""
    if conn is not None:
        built = _built_lockup(conn, fort_id)
        if "gaol" in built and "cell" not in built:
            return 0
    try:
        from db.castle_plan import load_cached_plan
        plan = load_cached_plan(fort_id)
        if plan is not None:
            if not any(r.get("kind") == "cell" for r in plan.get("rooms") or ()):
                return 0
            arch = plan.get("archetype")
        elif conn is not None:
            # (CT-3) the pick on the castle's ground, from the same envelope and site source castle_plan's solve
            # will read (the fort's blob: one node), so the quota agrees with the plan
            from db import castle_envelope as _ce
            from db.castle_grammar import assemble as _asm
            from db.castle_plan import site_source
            arch = _asm.first_pick(fort_id, int(tier), _ce.read(conn, fort_id), site_source(conn, fort_id))
        else:
            import random as _random
            from db.castle_grammar import assemble as _asm
            arch = _asm._pick_archetype(
                int(tier), _random.Random(_asm._seed_for(fort_id, 0)))[0]
    except Exception as exc:          # pure Python; never a world read
        print(f"[household] gaoler quota for {fort_id}: {exc!r}")
        return ROLE_CATALOG["gaoler"]["counts"][int(tier) - 1]
    return 2 if arch == "palace" else ROLE_CATALOG["gaoler"]["counts"][int(tier) - 1]


def ensure_castle_household(conn, fort_id):
    """Top the fort's household up to its tier composition. Idempotent."""
    fort = _one(conn, "MATCH (f:LocationNode {id: $id}) RETURN f.name, f.type",
                {"id": fort_id})
    if not fort or fort[1] != "Fortification":
        return 0
    fort_name = fort[0]
    tier = castle_tier(conn, fort_id)
    place = _place_name(fort_name)
    current_date = _game_date(conn)
    rng = random.Random(zlib.crc32(f"{fort_id}|household".encode()))

    try:
        doctor_fort_captain(conn, fort_id)
    except Exception as exc:
        print(f"[household] captain doctor skipped: {exc}")

    try:
        from db import household_roles as _hr
        _hr.assign_officer_wives_before_quota(conn, fort_id)
        _chain_mistress = _hr.lady_of_keep(conn, fort_id, allow_noble_fallback=False)
        _any_mistress = _hr.lady_of_keep(conn, fort_id, allow_noble_fallback=True)
    except Exception as exc:
        print(f"[household] officer wife pre-quota skipped: {exc}")
        _chain_mistress = None
        _any_mistress = None

    have = {}
    for member in _residents(conn, fort_id):
        key = role_key_of(member["roles"])
        if key and key != "household_knight":
            have[key] = have.get(key, 0) + 1
    cap_cands = _fort_captain_candidates(conn, fort_id)
    if cap_cands:
        have["guard_sergeant"] = max(have.get("guard_sergeant", 0), len(cap_cands))

    # Household knights are counted by home_id (captives and travellers
    # included), never by LOCATED_IN; for the player's seat, no knights are
    # minted after the first staffing.
    _player_seat_staffed = False
    try:
        from db import knights as _knights
        _knights.backfill_fort_knight_homes(conn, fort_id)
        have["household_knight"] = _knights.count_at_fort(conn, fort_id)
    except Exception as exc:
        print(f"[household] knight home_id count fallback: {exc}")
        for member in _residents(conn, fort_id):
            if role_key_of(member["roles"]) == "household_knight":
                have["household_knight"] = have.get("household_knight", 0) + 1

    # Drama-created vacancies are the drama engine's to fill (deterministic
    # hires inside its day loop) — a fort-load top-up racing it would make
    # the replacement depend on player navigation.
    try:
        blob_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                        {"id": fort_id})
        _init_blob = json.loads(blob_row[0]) if blob_row and blob_row[0] else {}
        if not isinstance(_init_blob, dict):
            _init_blob = {}
        pending = _init_blob.get("pending_hires", {}) or {}
        for role_key, n in pending.items():
            have[role_key] = have.get(role_key, 0) + int(n)
        _player_seat_staffed = is_player_staffed_fort(conn, fort_id)
    except (TypeError, ValueError):
        pass
    # A nursemaid is a converted chambermaid (ensure_nursemaids): she fills a
    # chambermaid's place in the quota, or every conversion minted a new maid.
    if have.get("nursemaid"):
        have["chambermaid"] = have.get("chambermaid", 0) + have.pop("nursemaid")
    if have.get("wet_nurse"):
        have["chambermaid"] = have.get("chambermaid", 0) + have.pop("wet_nurse")

    religion = _fort_religion(conn, fort_id)

    # The hiring pool: county folk without a trade, prioritizing estate Hamlet
    # and linked manor village first while shuffling within each tier.
    pool = _local_candidates(conn, fort_id, current_date)
    rng.shuffle(pool)
    pool.sort(key=lambda m: m.get("priority", 2))

    _srv_fam_keys = frozenset({
        "cook", "butler", "pantler", "baker", "brewer",
        "stablemaster", "huntsman", "falconer", "guard_sergeant", "porter", "groom"})
    _srv_fams, _max_srv_fams = 0, max(1, min(tier, 3))

    def _maybe_servant_family(host_cid, host_name, host_age, host_gender, rkey):
        nonlocal _srv_fams
        if _srv_fams >= _max_srv_fams or rkey not in _srv_fam_keys or host_age < 24:
            return 0
        sr = random.Random(f"{fort_id}|srv_fam|{host_cid}")
        if sr.random() >= 0.25:
            return 0
        def _det_dob(yrs):
            d = datetime.date(max(1000, current_date.year - yrs), sr.randint(1, 12), sr.randint(1, 28))
            return d.replace(year=max(1000, d.year - 1)) if (d.month, d.day) > (current_date.month, current_date.day) else d
        surname = host_name.split()[-1] if host_name and host_name.split() else sr.choice(PEASANT_SURNAMES)
        sg = "Female" if host_gender == "Male" else "Male"
        sn = f"{sr.choice(FEMALE_NAMES if sg == 'Female' else MALE_NAMES)} {surname}"
        sa = max(ROMANCE_MIN, host_age + sr.randint(-6, 4))
        sid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign:srvfam:{fort_id}:{host_cid}:spouse"))
        batch.add(sid, sn, _det_dob(sa), sg, ["Resident", "Household"], False,
                  _seeded_roll(f"{fort_id}|srv_fam|{host_cid}|spouse", sn, sa, sg, False, current_date), fort_id, home_id=fort_id)
        batch.link("MARRIED_TO", host_cid, sid)
        added = 1
        max_ka = min(host_age, sa) - ROMANCE_MIN
        if max_ka >= 2 and sr.random() < 0.55:
            kg = "Male" if sr.random() < 0.5 else "Female"
            kn = f"{sr.choice(MALE_NAMES if kg == 'Male' else FEMALE_NAMES)} {surname}"
            ka = sr.randint(2, min(max_ka, 14))
            kid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign:srvfam:{fort_id}:{host_cid}:child"))
            batch.add(kid, kn, _det_dob(ka), kg, ["Resident", "Household"], False,
                      _seeded_roll(f"{fort_id}|srv_fam|{host_cid}|child", kn, ka, kg, False, current_date), fort_id, home_id=fort_id)
            for p_id in (host_cid, sid):
                batch.link("IS_PARENT_OF", p_id, kid); batch.link("IS_CHILD_OF", kid, p_id)
            batch.kids.append(kid); added += 1
        _srv_fams += 1
        return added

    created = 0
    hired = 0
    # The physique sheet column must exist BEFORE the hire: the hire's writes
    # set it. Old saves and probe-built worlds heal here, once.
    try:
        conn.execute("ALTER TABLE Character ADD physique STRING DEFAULT ''")
    except Exception:
        pass
    # NO TRANSACTION AROUND THE HIRE (2026-09-28). It used to run inside
    # BEGIN/COMMIT on this connection, and the connection is SHARED: every
    # request thread, the idle pump and the enrichment threads execute on it.
    # In Kuzu 0.11 any failing statement inside an open transaction rolls it
    # back — including another thread's swallowed probe of a missing column —
    # after which the hire's remaining statements auto-commit and COMMIT
    # raises "No active transaction for COMMIT". Live on Dormere Keep: the
    # heads written before the stray failure vanished, the rest stayed, the
    # exception skipped station seeding, and the next caller re-hired the
    # gap. A separate Connection is no cure (it would make every other
    # thread's write fail while the hire held the one write slot). Each
    # statement auto-commits; a top-up interrupted part-way is finished by
    # the next call, which counts the heads already present. Measured: 6.0s
    # auto-committed against 5.4s in a transaction for a 77-head tier-4 keep.
    #
    # THE MINTS ARE WRITTEN IN BATCHES (2026-09-28): every decision below is
    # taken in the old order (rng, uuid4, generate_dob), the writes gathered
    # in a _MintBatch. A county hire runs its own station pass, which reads
    # the house's nobles — and a minted courtier is one — so pending mints are
    # flushed before any county hire, exactly as they stood when it ran.
    batch = _MintBatch(conn, fort_id, current_date, religion)
    # A lord's OTHER castle keeps the reduced household of its castellan (scarcity v2.17,
    # db/castellans.py): the top-up must not mint back a servant that was let go.
    try:
        from db import castellans as _castellans
        _reduced = _castellans.reduced_quota(conn, fort_id)
    except Exception:
        _reduced = None
    for role_key, spec in ROLE_CATALOG.items():
        if _player_seat_staffed and role_key not in PLAYER_REFILL_SERVANT_ROLES:
            continue
        elif role_key == "gaoler":
            want = _gaoler_quota(fort_id, tier, conn)
        elif role_key == "lady_in_waiting" and not _any_mistress:
            want = 0
        else:
            want = spec["counts"][tier - 1]
        if _reduced is not None:
            want = min(want, int(_reduced.get(role_key, 0)))
        if role_key == "gaoler" and want < have.get("gaoler", 0):
            surplus = have.get("gaoler", 0) - want
            for member in _residents(conn, fort_id):
                if surplus <= 0:
                    break
                if role_key_of(member["roles"]) == "gaoler":
                    new_roles = [r for r in (member["roles"] or [])
                                 if str(r).strip().lower() != "gaoler"]
                    if "Guard" not in new_roles:
                        new_roles.append("Guard")
                    conn.execute(
                        "MATCH (c:Character {id: $cid}) SET c.roles = $roles",
                        {"cid": member["cid"], "roles": new_roles},
                    )
                    surplus -= 1
            have["gaoler"] = want
        need = max(0, want - have.get(role_key, 0))
        if not need:
            continue

        # Common ranks hire from the county first — the smith's daughter
        # becomes a castle maid and keeps her family ties in town.
        cap_gender_ovr = None
        if role_key in ("guard_sergeant", "squire"):
            cap_gender_ovr = (
                "Female"
                if rng.random() < _guard_sergeant_female_share(conn, fort_id)
                else "Male"
            )
        if spec["rank"] in RECRUITABLE_RANKS:
            matches = [m for m in pool if _matches_role(m, spec, gender_override=cap_gender_ovr)]
            if matches[:need]:
                batch.flush()
            for member in matches[:need]:
                _hire_local(conn, fort_id, member, spec, current_date)
                pool.remove(member)
                need -= 1
                hired += 1
                created += 1
                if role_key in _srv_fam_keys and not _has_kin(conn, member["cid"]):
                    created += _maybe_servant_family(
                        member["cid"], member["name"], member["age"], member["gender"], role_key)

        for i in range(need):
            if role_key == "guard_sergeant":
                gender = cap_gender_ovr if i == 0 and cap_gender_ovr else (
                    "Female" if rng.random() < _guard_sergeant_female_share(conn, fort_id) else "Male"
                )
            elif role_key in ("household_knight", "squire"):
                gender = cap_gender_ovr if i == 0 and cap_gender_ovr and role_key == "squire" else (
                    "Female"
                    if rng.random() < _guard_sergeant_female_share(conn, fort_id)
                    else "Male"
                )
            else:
                gender = "Female" if rng.random() < spec["gender"] else "Male"
            age = rng.randint(*spec["age"])
            name = _member_name(rng, role_key, spec, gender, place)
            mock = _seeded_roll(
                f"{fort_id}|{role_key}|{have.get(role_key, 0) + i}",
                name, age, gender, spec["rank"] == "courtier", current_date)
            cid = _plan_member(
                batch, name, age, gender,
                ["Resident", "Household", spec["title"]],
                spec["rank"] == "courtier", mock, current_date,
                dynasty=_member_house(role_key, spec, name))
            created += 1
            if role_key in _srv_fam_keys:
                created += _maybe_servant_family(cid, name, age, gender, role_key)

            # Senior officers at grand courts bring family of their own
            # (chaplains are celibate — spec rule 5).
            if spec["rank"] == "officer" and role_key != "chaplain" and tier >= 3:
                if rng.random() < 0.45:
                    s_gender = "Female" if gender == "Male" else "Male"
                    s_first = rng.choice(FEMALE_NAMES if s_gender == "Female" else MALE_NAMES)
                    s_name = f"{s_first} {name.split()[-1]}"
                    s_age = max(18, age + rng.randint(-8, 4))
                    s_mock = _seeded_roll(f"{fort_id}|{role_key}|{i}|spouse",
                                          s_name, s_age, s_gender, False, current_date)
                    s_roles = ["Resident", "Household"]
                    if s_gender == "Female":
                        if _chain_mistress:
                            s_roles.append("Lady-in-waiting")
                            have["lady_in_waiting"] = have.get("lady_in_waiting", 0) + 1
                        else:
                            s_roles.append("Keeper of the linen")
                    sid = _plan_member(batch, s_name, s_age, s_gender,
                                       s_roles, False, s_mock,
                                       current_date)
                    batch.link("MARRIED_TO", cid, sid)
                    created += 1
                    if rng.random() < 0.30:
                        k_gender = "Male" if rng.random() < 0.5 else "Female"
                        k_first = rng.choice(MALE_NAMES if k_gender == "Male" else FEMALE_NAMES)
                        k_name = f"{k_first} {name.split()[-1]}"
                        k_age = rng.randint(1, max(2, min(age - 18, 14)))
                        k_mock = _seeded_roll(f"{fort_id}|{role_key}|{i}|child",
                                              k_name, k_age, k_gender, False, current_date)
                        kid = _plan_member(batch, k_name, k_age, k_gender,
                                           ["Resident", "Household"], False, k_mock,
                                           current_date)
                        for parent in (cid, sid):
                            batch.link("IS_PARENT_OF", parent, kid)
                            batch.link("IS_CHILD_OF", kid, parent)
                        # THE SKIN LINE (physique.py): the child takes its
                        # parents' line once the edges exist (in flush).
                        batch.kids.append(kid)
                        created += 1
    batch.flush()

    if created:
        print(f"[household] {fort_name}: staffed {created} new heads "
              f"(tier {tier}; {hired} hired from the county, "
              f"{created - hired} from afar).")

    # The nurse(s), before any castle plan reads the roster: the manifest
    # beds a nursemaid in the Children's Chamber.
    try:
        ensure_nursemaids(conn, fort_id)
    except Exception as e:
        print(f"[household] nursemaid pass skipped: {e}")

    # Station: the household holds its baseline deference toward the nobles
    # of the house. Full pass once per fort (flag) or when heads were added.
    try:
        blob_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                        {"id": fort_id})
        blob = json.loads(blob_row[0]) if blob_row and blob_row[0] else {}
    except (TypeError, ValueError):
        blob = {}
    if created or not blob.get("station_rel_v1"):
        try:
            seeded = ensure_station_relations(conn, fort_id)
            if seeded:
                print(f"[household] {fort_name}: seeded station deference "
                      f"({seeded} edges).")
            if not blob.get("station_rel_v1"):
                blob["station_rel_v1"] = True
                blob["knights_staffed_v1"] = True
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": fort_id, "b": json.dumps(blob)})
        except Exception as e:
            print(f"[household] station seeding skipped: {e}")
    if not blob.get("knights_staffed_v1"):
        try:
            blob["knights_staffed_v1"] = True
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": fort_id, "b": json.dumps(blob)})
        except Exception as e:
            print(f"[household] knights_staffed_v1 stamp skipped: {e}")
    # The house's own bonds, dealt once per fort and flagged on the blob so a
    # re-staffed fort is not re-dealt (the deal is deterministic anyway, and
    # every write is idempotent; the flag saves the reads).
    if created or not blob.get("staff_bonds_v1"):
        try:
            _sb = ensure_staff_bonds(conn, fort_id)
            if _sb:
                print(f"[household] {fort_name}: dealt {_sb} below-stairs bond(s).")
            if not blob.get("staff_bonds_v1"):
                blob["staff_bonds_v1"] = True
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": fort_id, "b": json.dumps(blob)})
        except Exception as e:
            print(f"[household] staff bonds skipped: {e}")

    # One attendant per noble, and they know each other. Part of STAFFING a
    # house, not a courtesy the player's own keep alone enjoys — a lady's
    # handmaid must not meet her as a stranger in Lesser Mere either.
    if not _player_seat_staffed:
        _INITIAL_STAFFING_FORTS.add(fort_id)
    try:
        if not _player_seat_staffed:
            try:
                bound = ensure_noble_attendants(conn, fort_id)
                if bound:
                    print(f"[household] {fort_name}: {bound} noble attendants take "
                          f"up their posts (one per chamber, known to their own)")
            except Exception as e:
                print(f"[household] noble attendants skipped: {e}")

        try:
            from db import household_roles as _hr_post
            _hr_post.ensure_fort_household_roles(conn, fort_id, is_doctor=False)
        except Exception as e:
            print(f"[household] household roles skipped: {e}")
    finally:
        _INITIAL_STAFFING_FORTS.discard(fort_id)
    return created


# ---- the nursemaid (2026-09-29) ----------------------------------------------
# A castle whose household holds a living child under ages.NURSE_AGE keeps ONE
# nursemaid, TWO from NURSE_TWO_AT such children: a chambermaid CONVERTED —
# never a soul minted — and converted back when the last child grows past it
# or dies. Which maid is a stable crc32 on (fort, cid): no draw in any rng
# stream. By day she follows the children (schedule_model "@nursery"); by
# night she sleeps in the Children's Chamber (household_manifest at the
# forge, _rehouse_nurse in play). Run at the forge (ensure_castle_household)
# and once per crossed day (lifecycle_engine.daily_pass). Idempotent.

NURSE_TWO_AT = 4
CHILDREN_CHAMBER = "Children's Chamber"


def _nurse_rank(fort_id, cid):
    return (zlib.crc32(f"{fort_id}|{cid}|nursemaid".encode()), cid)


def nurses_wanted(n_children):
    """How many nursemaids a household with n children under NURSE_AGE keeps."""
    if n_children <= 0:
        return 0
    return 2 if n_children >= NURSE_TWO_AT else 1


def _swap_title(roles, old, new):
    out, done = [], False
    for r in roles or []:
        if not done and str(r).strip().lower() == old.lower():
            out.append(new)
            done = True
        else:
            out.append(r)
    if not done:
        out.append(new)
    return out


def _nurse_census(conn, today, fort_id=None):
    """{fort_id: {"kids": n, "maids": [cid], "nurses": [cid]}} over the living
    residents anchored at a fort or at anything it contains (_residents'
    two anchors). Only forts with a child, a maid or a nurse appear."""
    from db.ages import in_nurse_care, NURSE_AGE
    cut = today - datetime.timedelta(days=366 * (NURSE_AGE + 1))
    where = ("coalesce(c.is_dead, false) = false AND f.type = 'Fortification' "
             "AND (c.dob > $cut OR 'Chambermaid' IN c.roles "
             "OR 'Nursemaid' IN c.roles OR 'Wet-Nurse' IN c.roles)")
    params = {"cut": cut}
    if fort_id:
        where += " AND f.id = $fid"
        params["fid"] = fort_id
    rows = []
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode) "
        f"WHERE {where} RETURN f.id, c.id, c.roles, c.dob",
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
        "<-[:CONTAINS]-(f:LocationNode) "
        f"WHERE {where} RETURN f.id, c.id, c.roles, c.dob",
    ):
        rows.extend(_rows(conn, q, params))
    out, seen = {}, set()
    for fid, cid, roles, dob in rows:
        if cid in seen:
            continue
        seen.add(cid)
        rec = out.setdefault(fid, {"kids": 0, "infants": 0, "maids": [], "nurses": []})
        key = role_key_of(roles or [])
        if key == "chambermaid":
            rec["maids"].append(cid)
        elif key in ("nursemaid", "wet_nurse"):
            rec["nurses"].append(cid)
        elif dob and "Player" not in (roles or []):
            age = _age_of(dob, today)
            if age >= 0 and in_nurse_care(age):
                rec["kids"] += 1
                if is_infant(age):
                    rec["infants"] += 1
    return out


def _fort_rooms(conn, fort_id):
    """[(rid, name, blob_dict)] of the fort's built rooms, by id."""
    out = []
    for rid, name, blob_str in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE b.type = 'Structure' AND rm.type = 'Room' "
            "RETURN rm.id, rm.name, rm.blob ORDER BY rm.id", {"fid": fort_id}):
        try:
            blob = json.loads(blob_str) if blob_str else {}
        except (TypeError, ValueError):
            blob = {}
        out.append((rid, name or "", blob if isinstance(blob, dict) else {}))
    return out


def _children_chamber(conn, rooms, today, nurse_cid):
    """The fort's Children's Chamber: the room the manifest labelled so, else
    the lowest-id room every other owner of which is a minor (the children's
    own chamber under another name). Never a solar. None when there is none."""
    from db.ages import is_minor
    for rid, name, blob in rooms:
        if name == CHILDREN_CHAMBER:
            return rid
    for rid, _n, blob in rooms:
        if "nursery" in (blob.get("room_role"), blob.get("plan_key")):
            return rid
    owners = set()
    for _rid, _n, blob in rooms:
        owners.update(c for c in (blob.get("owner_cids") or []) if c)
    if not owners:
        return None
    ages = {cid: _age_of(dob, today) for cid, dob in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
        {"ids": sorted(owners)})}
    for rid, _n, blob in rooms:
        if "solar" in (blob.get("room_role"), blob.get("plan_key")):
            continue
        own = [c for c in (blob.get("owner_cids") or [])
               if c and c != nurse_cid]
        if own and all(is_minor(ages.get(c)) for c in own):
            return rid
    return None


def _maids_dorm(rooms):
    """The dormitory a chambermaid sleeps in: a servant_dorm room, the maids'
    own first (by name), then the lowest id. None when there is none."""
    dorms = [(rid, name) for rid, name, blob in rooms
             if "servant_dorm" in (blob.get("room_role"), blob.get("plan_key"))]
    if not dorms:
        return None
    maids = [rid for rid, name in dorms if "maid" in name.lower()]
    return (maids or [rid for rid, _n in dorms])[0]


def _rehouse_nurse(conn, fort_id, cid, to_nurse, today):
    """Move her bed with her post in a BUILT castle: the Children's Chamber
    for a nurse, the maids' dormitory for a maid again — both the room blobs'
    owner_cids (the ownership record assign_castle_rooms re-writes SLEEPS_AT
    from on every serve) and SLEEPS_AT itself. No castle built yet, or no
    such room: her bed stays where it is (the manifest decides at the plan)."""
    rooms = _fort_rooms(conn, fort_id)
    if not rooms:
        return None
    target = (_children_chamber(conn, rooms, today, cid) if to_nurse
              else _maids_dorm(rooms))
    if target is None:
        return None
    for rid, _name, blob in rooms:
        own = [c for c in (blob.get("owner_cids") or []) if c]
        new = [c for c in own if c != cid]
        if rid == target:
            new.append(cid)
        if new != own:
            blob["owner_cids"] = new
            conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                         {"id": rid, "b": json.dumps(blob)})
    bed = _one(conn, "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->"
                     "(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1",
               {"cid": cid})
    if not bed or bed[0] != target:
        conn.execute("MATCH (c:Character {id: $cid})-[s:SLEEPS_AT]->"
                     "(:LocationNode) DELETE s", {"cid": cid})
        conn.execute("MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"cid": cid, "rid": target})
    if to_nurse:
        try:
            from db import infant_care as _ic_hn
            _ic_hn.ensure_cradles_and_nursery(conn, fort_id)
        except Exception as exc:
            print(f"[household] nurse bed fit skipped for {cid}: {exc}")
    return target


def _convert_nurse(conn, fort_id, cid, to_nurse, today):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, c.name",
               {"id": cid})
    if not row:
        return
    old, new = (("Chambermaid", "Nursemaid") if to_nurse
                else ("Nursemaid", "Chambermaid"))
    roles_new = _swap_title(row[0], old, new)
    if not to_nurse:
        roles_new = [r for r in roles_new if str(r).strip().lower() not in ("wet-nurse", "wet nurse")]
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $roles",
                 {"id": cid, "roles": roles_new})
    try:
        bed = _rehouse_nurse(conn, fort_id, cid, to_nurse, today)
    except Exception as exc:
        bed = None
        print(f"[household] nurse bed move skipped for {cid}: {exc}")
    print(f"[household] {row[1] or cid} at {fort_id}: {old} -> {new}"
          + (f" (sleeps at {bed})" if bed else ""))


def _record_nurse_short(conn, fort_id, short):
    """No chambermaid left to convert: the want is recorded on the fort blob
    (`nursemaid_short`), written only when it changes."""
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
               {"id": fort_id})
    try:
        blob = json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        blob = {}
    if int(blob.get("nursemaid_short") or 0) == short:
        return
    if short:
        blob["nursemaid_short"] = short
        print(f"[household] {fort_id}: wants {short} more nursemaid(s) and "
              f"has no chambermaid to spare — none is minted")
    else:
        blob.pop("nursemaid_short", None)
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": fort_id, "b": json.dumps(blob)})


def ensure_nursemaids(conn, fort_id=None, today=None):
    """Convert chambermaids to/from Nursemaid so each castle keeps
    nurses_wanted(its children under NURSE_AGE). One fort, or every fort
    (fort_id None — the lifecycle day). Returns the conversions made."""
    today = today or _game_date(conn)
    if isinstance(today, datetime.datetime):
        today = today.date()
    census = _nurse_census(conn, today, fort_id)
    changed = 0
    for fid in sorted(census):
        rec = census[fid]
        want = nurses_wanted(rec["kids"])
        if not want and not rec["nurses"]:
            continue  # no child, no nurse: nothing to do (most forts, most days)
        if fort_id is None and not rec["maids"] and not rec["nurses"]:
            # A house never staffed has no maids yet — it is not SHORT of
            # one. The forge's own per-fort call (ensure_castle_household)
            # records a staffed house that truly has none.
            continue
        lovers = set()
        try:
            from db import noble_lodging as _nl_lv
            lord = _nl_lv._lord_of_fort_safe(conn, fid)
            if lord:
                lovers = {r[0] for r in _rows(
                    conn, "MATCH (:Character {id: $l})-[:IS_LOVER]-(m:Character) "
                          "WHERE coalesce(m.is_dead, false) = false RETURN DISTINCT m.id",
                    {"l": lord})}
        except Exception:
            lovers = set()
        nurses = sorted(rec["nurses"], key=lambda c: (1 if c in lovers else 0, _nurse_rank(fid, c)))
        maids = sorted(rec["maids"], key=lambda c: (1 if c in lovers else 0, _nurse_rank(fid, c)))
        while len(nurses) > want:
            _convert_nurse(conn, fid, nurses.pop(), False, today)
            changed += 1
        while len(nurses) < want and maids:
            cid = maids.pop(0)
            _convert_nurse(conn, fid, cid, True, today)
            nurses.append(cid)
            changed += 1
        if nurses:
            want_wn = {nurses[0]} if rec.get("infants", 0) > 0 else set()
            for ncid in nurses:
                rrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": ncid})
                rlist = list(rrow[0] or []) if rrow else []
                has_wn = any(str(r).strip().lower() in ("wet-nurse", "wet nurse") for r in rlist)
                if ncid in want_wn and not has_wn:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                                 {"id": ncid, "r": ["Wet-Nurse"] + rlist})
                elif ncid not in want_wn and has_wn:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                                 {"id": ncid, "r": [r for r in rlist if str(r).strip().lower() not in ("wet-nurse", "wet nurse")]})
        _record_nurse_short(conn, fid, want - len(nurses))
    return changed


def _is_fort(conn, loc_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": loc_id})
    return bool(row and row[0] == "Fortification")


def _fort_around(conn, char_id):
    """The fortification of the county around wherever a character is
    anchored — walking CONTAINS edges by id, which survives the legacy
    stale-county rows that title CAPITAL_LOCATION edges can dangle on.
    Climbs out of rooms/structures first: a player standing in his own
    great hall is still 'at' his fort."""
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type", {"cid": char_id})
    if not row:
        return None
    loc_id, loc_type = row
    from db import word
    tree = word.loc_tree(conn)
    for _hop in range(4):
        if loc_type == "Fortification":
            return loc_id
        if loc_type not in ("Room", "Structure", "Window", "AssetPoint"):
            break
        if tree is not None:
            ps = tree[0].get(loc_id)
            if not ps:
                break
            loc_id, loc_type = ps[0], tree[2].get(ps[0], "")
        else:
            parent = _one(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $lid}) "
                "RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"lid": loc_id})
            if not parent:
                break
            loc_id, loc_type = parent
    if tree is not None:
        return min((fid for c in tree[0].get(loc_id, ()) for fid in tree[1].get(c, ())
                    if tree[2].get(fid) == "Fortification"), default=None)
    hit = _one(
        conn,
        "MATCH (county:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $lid}), "
        "(county)-[:CONTAINS]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"lid": loc_id})
    return hit[0] if hit else None


def ensure_startup_households(conn):
    """The player's and his liege's home castles get their full court at
    startup (population before buildings); every other fort staffs itself on
    first approach via ensure_poi_structures.

    Home-castle resolution is defensive: a Turn-0 title's CAPITAL_LOCATION
    can dangle on a stale landless county row, so when the de-jure seat is
    not a fort we fall back to the fort of the county the character actually
    lives in."""
    from db.generate_rulers import _seat_for
    from db import lieges

    try:
        doctor_captains(conn)
    except Exception as exc:
        print(f"[household] startup captain doctor skipped: {exc}")

    seats = []
    players = _rows(
        conn,
        "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE 'Player' IN p.roles RETURN DISTINCT p.id, t.id")
    for pid, tid in players:
        seat = _seat_for(conn, tid)
        if not (seat and _is_fort(conn, seat)):
            seat = _fort_around(conn, pid)
        seats.append(seat)
        liege_tid = lieges.liege_title_of(conn, pid)
        if liege_tid:
            liege_seat = _seat_for(conn, liege_tid)
            if not (liege_seat and _is_fort(conn, liege_seat)):
                holder = lieges.holder_of(conn, liege_tid)
                liege_seat = _fort_around(conn, holder) if holder else None
            seats.append(liege_seat)

    staffed = 0
    done = set()
    for seat in seats:
        if not seat or seat in done or not _is_fort(conn, seat):
            continue
        done.add(seat)
        staffed += ensure_castle_household(conn, seat)
    return staffed


# ---- the room-requirements contract (consumed by the castle plan generator) --

def household_manifest(conn, fort_id):
    """The fort's roster expressed as room requirements. See plan §Part B."""
    tier = castle_tier(conn, fort_id)
    members = _residents(conn, fort_id)
    current_date = _game_date(conn)

    lord_id, lord_tier_rank = None, -1
    for r in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
        "(t)-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}) "
        "RETURN c.id, t.tier", {"fid": fort_id},
    ):
        rank = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}.get(r[1], 1)
        if rank > lord_tier_rank:
            lord_id, lord_tier_rank = r[0], rank
    if lord_id is None:
        # A LIVING resident who holds a title is the lord (read from
        # HOLDS_TITLE: Ruler/Duke/Count roles stay stamped on a deposed
        # lord for life, so they no longer decide). Highest tier, then id.
        from db import lieges
        held = lieges.top_tiers_of(conn, [m["cid"] for m in members])
        if held:
            lord_id = sorted(held, key=lambda c: (-lieges._tier_rank(held[c]), c))[0]
    if lord_id is None:
        for m in members:
            # The title words are stripped: only Consort / Heir / Player
            # (who hold no title) still mark the household's head by role.
            if set(lieges.strip_title_roles(m["roles"])) & _FAMILY_ROLES:
                lord_id = m["cid"]
                break

    consort_id = None
    lord_wives = set()       # every OTHER wife of the lord (a second wife)
    lord_concubines = set()  # CONCUBINE_OF -> lord
    children = []
    if lord_id:
        # The consort is the lord's first spouse by id (the old `LIMIT 1` had
        # no ORDER BY, so a polygynous lord's "consort" was whichever row Kuzu
        # handed back, differently per world). Every other spouse is a wife of
        # her own: the lord sleeps alone, and each wife and concubine below
        # gets a chamber of her own on the family floor.
        spouse_ids = [r[0] for r in _rows(
            conn,
            "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
            "RETURN DISTINCT b.id ORDER BY b.id", {"id": lord_id})]
        consort_id = spouse_ids[0] if spouse_ids else None
        lord_wives = set(spouse_ids[1:])
        try:
            # CONCUBINE_OF is a LAZY table: a never-booted world has none.
            lord_concubines = {r[0] for r in _rows(
                conn,
                "MATCH (k:Character)-[:CONCUBINE_OF]->(a:Character {id: $id}) "
                "RETURN DISTINCT k.id", {"id": lord_id})}
        except Exception:
            lord_concubines = set()  # table appears with religion_mechanics.ensure_schema
        children = [r[0] for r in _rows(
            conn,
            "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $id}) "
            "RETURN DISTINCT k.id", {"id": lord_id})]

    by_key = {}
    kin = []
    wives, concubines = [], []
    catalogued = set()
    member_ids = {m["cid"] for m in members}
    for m in members:
        if m["cid"] in (lord_id, consort_id) or m["cid"] in children:
            catalogued.add(m["cid"])
            continue
        key = role_key_of(m["roles"])
        if key and not m["is_noble"] and key in ("keeper_of_linen", "lady_in_waiting", "companion"):
            # Officer wives and daughters keep their trundle bed in the officer's
            # chamber when their husband/parent is in the fort's household.
            has_kin_host = False
            for (hid,) in _rows(
                conn,
                "MATCH (a:Character {id: $id})-[:MARRIED_TO|IS_CHILD_OF]-(b:Character) "
                "RETURN DISTINCT b.id",
                {"id": m["cid"]},
            ):
                if hid in member_ids and hid != m["cid"]:
                    has_kin_host = True
                    break
            if has_kin_host:
                key = None
        if key:
            by_key.setdefault(key, []).append(m["cid"])
            catalogued.add(m["cid"])
        elif m["cid"] in lord_wives:
            # Before the noble-kin test: a noble second wife must not be dealt
            # into a kin chamber two to a room. She, like the consort, owns a
            # chamber alone — and being catalogued HERE (not in the attach
            # walk below) means her own children find her already catalogued
            # whatever order `members` came in.
            wives.append(m["cid"])
            catalogued.add(m["cid"])
        elif m["cid"] in lord_concubines:
            concubines.append(m["cid"])
            catalogued.add(m["cid"])
        elif m["is_noble"]:
            kin.append(m["cid"])
            catalogued.add(m["cid"])

    # Spouses, concubines, and children of any catalogued member attach to that
    # member's root entry (2-pass transitive so spouse -> child never orphans).
    primary_cat = set(catalogued)
    attach, attach_root = {}, {}
    pending = [m for m in members if m["cid"] not in catalogued]
    def _pick_host(ids):
        return next((x for x in ids if x in primary_cat), None) or next((x for x in ids if x in catalogued), None)
    for _pass in range(2):
        nxt = []
        for m in pending:
            cid = m["cid"]
            host_id = _pick_host([r[0] for r in _rows(
                conn, "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) RETURN DISTINCT b.id ORDER BY b.id", {"id": cid})])
            if not host_id:
                try:
                    host_id = _pick_host([r[0] for r in _rows(
                        conn, "MATCH (a:Character {id: $id})-[:CONCUBINE_OF]->(b:Character) RETURN DISTINCT b.id ORDER BY b.id", {"id": cid})])
                except Exception:
                    host_id = None  # table appears with religion_mechanics.ensure_schema
            if not host_id:
                host_id = _pick_host([p[0] for p in _rows(
                    conn, "MATCH (a:Character {id: $id})-[:IS_CHILD_OF]->(b:Character) RETURN DISTINCT b.id ORDER BY b.id", {"id": cid})])
            if host_id and host_id in catalogued:
                root = attach_root.get(host_id, host_id)
                attach.setdefault(root, []).append(cid)
                attach_root[cid] = root
                catalogued.add(cid)
            else:
                nxt.append(m)
        if len(nxt) == len(pending):
            break
        pending = nxt
    stray = pending

    requirements = []
    pallets = []

    if lord_id:
        # THE LORD SLEEPS ALONE (user, 2026-10-06). The Lord's Bed still takes
        # two, so a wife or a concubine may visit it, but nobody OWNS a place
        # in it except the lord: no wife, second wife or concubine beds in his
        # chamber. `lord_extra` is only what `attach` hung on the lord himself
        # that is neither wife nor concubine. Both of those are catalogued
        # above and have chambers of their own below, so it cannot occur by
        # construction (the lord's children are catalogued, a spouse or a
        # concubine is caught first); it is kept so a soul who ever does land
        # there still gets a trundle rather than no bed at all. The bed
        # arithmetic has to stay honest: castle_plan.validate_plan fails a room
        # whose owners outnumber its bed capacity, and one failure throws the
        # WHOLE castle back to the minimal synthetic keep.
        lord_extra = attach.pop(lord_id, [])
        requirements.append({
            "kind": "canopy_chamber", "label": "Lord's Bedchamber",
            "owners": [lord_id] + lord_extra,
            "beds": ([("Lord's Bed", 1)]
                     + ([("Trundle Bed", len(lord_extra))] if lord_extra else [])),
            "near": "solar", "z": "top",
        })
        # The family floor: the consort, then any other wife, then each
        # concubine. ONE chamber each, never paired (kind canopy_chamber, NOT
        # lodging_chamber: castle_grammar.budget.pair_lodgings pairs
        # consecutive lodging chambers two to a room whoever is in them). Her
        # own dependants (children of hers who are not the lord's, hung on her
        # through `attach`) lie on trundles by her bed. A babe in arms has no
        # bed: the cradle pass below lays her in HER MOTHER's chamber, and a
        # lady's handmaid follows her (valet_engine.ensure_pallets).
        for woman in (([consort_id] if consort_id else [])
                      + sorted(wives) + sorted(concubines)):
            dependants = attach.pop(woman, [])
            requirements.append({
                "kind": "canopy_chamber", "label": None,
                "owners": [woman] + dependants,
                "beds": ([("Bed", 1)]
                         + ([("Trundle Bed", len(dependants))] if dependants else [])),
                "near": "canopy_chamber", "z": "top",
                # a plan with no chamber left for the consort folds her into
                # the ruler's solar (castle_plan.house_spilled_nobles)
                **({"consort": True} if woman == consort_id else {}),
            })
    present_children = [c for c in children if any(m["cid"] == c for m in members)]
    # A babe in arms is NOT given a bed of her own. She is laid in a cradle in
    # her mother's chamber, so she must neither own the children's chamber nor
    # consume one of its Bed allocations — castle_plan.validate_plan checks
    # owners against bed capacity, and a cradle is never bed capacity.
    _dob_of = {m["cid"]: m.get("dob") for m in members}
    present_infants = [c for c in present_children
                       if is_infant(_age_of(_dob_of.get(c), current_date))]
    present_older = [c for c in present_children if c not in present_infants]
    children_req = None
    if present_older:
        child_deps = [d for c in present_older for d in attach.pop(c, [])]
        children_req = {
            "kind": "canopy_chamber", "label": "Children's Chamber",
            "owners": present_older + child_deps,
            "beds": ([("Bed", len(present_older))]
                     + ([("Trundle Bed", len(child_deps))] if child_deps else [])),
            "near": "canopy_chamber", "z": "top",
        }
        requirements.append(children_req)
    # THE NURSEMAID sleeps with the children she minds (ensure_nursemaids): a
    # truckle bed in the Children's Chamber, counted as bed capacity so
    # validate_plan still holds. No such chamber (only babes in arms, who lie
    # in their mothers' rooms) — she keeps her dormitory cot below.
    if children_req is not None and (by_key.get("nursemaid") or by_key.get("wet_nurse")):
        nurses = by_key.pop("nursemaid", []) + by_key.pop("wet_nurse", [])
        children_req["owners"] = children_req["owners"] + nurses
        children_req["beds"] = (children_req["beds"]
                                + [("Trundle Bed", len(nurses))])
    for i in range(0, len(kin), 2):
        group = kin[i:i + 2]
        kin_deps = [d for k in group for d in attach.pop(k, [])]
        requirements.append({
            "kind": "canopy_chamber", "label": None,
            "owners": group + kin_deps,
            "beds": ([("Bed", len(group))]
                     + ([("Trundle Bed", len(kin_deps))] if kin_deps else [])),
            "near": "canopy_chamber", "z": "top",
        })

    for key, spec in ROLE_CATALOG.items():
        cids = by_key.get(key, [])
        if not cids:
            continue
        sleep = spec["sleep"]
        if sleep == "officer_chamber":
            for cid in cids:
                dependants = attach.pop(cid, [])
                beds = [("Bed", 1)] + ([("Trundle Bed", len(dependants))] if dependants else [])
                requirements.append({
                    "kind": "officer_chamber", "label": f"The {spec['title']}'s Chamber",
                    "owners": [cid] + dependants, "beds": beds, "near": "family", "z": None,
                })
        elif sleep == "lodging_chamber":
            for cid in cids:
                dependants = attach.pop(cid, [])
                beds = [("Bed", 1)] + ([("Trundle Bed", len(dependants))] if dependants else [])
                requirements.append({
                    "kind": "lodging_chamber", "label": None,
                    "owners": [cid] + dependants, "beds": beds,
                    "near": "lodging_range", "z": None,
                })
        elif sleep == "pallet":
            pallets.append({
                "room_role": spec["workroom"] or "great_hall",
                "count": len(cids), "asset": "Straw Pallet", "owners": cids,
            })

    _gender_of = {m["cid"]: m.get("gender", "Male") for m in members}
    dorm_members = {"Female": [], "Male": []}
    dorm_seen = set()
    def _add_dorm(cid):
        if cid in dorm_seen:
            return
        dorm_seen.add(cid)
        dorm_members["Female" if _gender_of.get(cid) == "Female" else "Male"].append(cid)

    for key, spec in ROLE_CATALOG.items():
        if spec["sleep"] != "servant_dorm":
            continue
        for cid in by_key.get(key, []):
            _add_dorm(cid)
    # Every attached spouse/child of a servant_dorm, pallet, nursemaid, or
    # barracks_bunks host gets a real dorm bed (never unbedded or stranded).
    for host_id in sorted(attach):
        for dep_cid in attach[host_id]:
            _add_dorm(dep_cid)
    # Anyone still unhoused (kinless stragglers) gets a dorm cot.
    for m in stray:
        _add_dorm(m["cid"])
    dorm_max = 10
    dorm_ordinals = ("Second", "Third", "Fourth", "Fifth", "Sixth",
                     "Seventh", "Eighth", "Ninth", "Tenth")
    from db.castle_grammar.budget import dorm_beds
    for gender, cids in dorm_members.items():
        if not cids:
            continue
        base_label = "Maids' Dormitory" if gender == "Female" else "Servants' Dormitory"
        for idx, start in enumerate(range(0, len(cids), dorm_max)):
            chunk = cids[start:start + dorm_max]
            n = len(chunk)
            beds = dorm_beds(n)
            if idx == 0:
                label = base_label
            elif idx - 1 < len(dorm_ordinals):
                label = f"{dorm_ordinals[idx - 1]} {base_label}"
            else:
                label = f"{idx + 1}th {base_label}"
            requirements.append({
                "kind": "servant_dorm", "label": label,
                "owners": chunk, "beds": beds,
                "near": "kitchen", "z": None,
            })

    garrison = []
    for key in ("porter", "guard_sergeant", "guard", "gaoler"):
        garrison.extend(by_key.get(key, []))
    if garrison:
        requirements.append({
            "kind": "barracks_bunks", "label": None,
            "owners": garrison, "beds": [("Bunk Bed", (len(garrison) + 1) // 2)],
            "near": "gatehouse", "z": None,
        })

    for _ in range(GUEST_CHAMBERS[tier - 1]):
        requirements.append({
            "kind": "guest_chamber", "label": None,
            "owners": [], "beds": [("Bed", 1)], "near": "lodging_range", "z": None,
        })

    # Cradles. Each babe in arms adds ONE Cradle furnishing to the chamber her
    # mother owns; the room's bed manifest is untouched (a cradle is never a
    # bed). With no mother identifiable — or a mother who owns no chamber here
    # — she falls back to the children's chamber, still asking for a Cradle and
    # never for a Bed. Guarded: a world mid-migration must not lose its castle.
    for _cid in present_infants:
        mother = None
        try:
            row = _one(
                conn,
                "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character {id: $cid}) "
                "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
                {"cid": _cid})
            if not row:
                # The world writes the parent link in BOTH encodings; a babe
                # born in play carries only IS_CHILD_OF.
                row = _one(
                    conn,
                    "MATCH (c:Character {id: $cid})-[:IS_CHILD_OF]->(m:Character) "
                    "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
                    {"cid": _cid})
            mother = row[0] if row else None
        except Exception as exc:
            print(f"[manifest] cradle mother lookup failed for {_cid}: {exc}")
        target = None
        if mother:
            for req in requirements:
                if mother in req["owners"]:
                    target = req
                    break
        if target is None:
            if children_req is None:
                children_req = {
                    "kind": "canopy_chamber", "label": "Children's Chamber",
                    "owners": [], "beds": [],
                    "near": "canopy_chamber", "z": "top",
                }
                requirements.append(children_req)
            target = children_req
        target["cradles"] = int(target.get("cradles", 0)) + 1

    workrooms = sorted({
        spec["workroom"] for key, spec in ROLE_CATALOG.items()
        if by_key.get(key) and spec["workroom"]
    })

    return {
        "fort_id": fort_id,
        "tier": tier,
        "generated_date": str(current_date),
        "lord": lord_id,
        "requirements": requirements,
        "pallets": pallets,
        "workrooms": workrooms,
    }


# ---- baseline relations (no stored edge needed) -------------------------------

def _relation_shim(conn, cid):
    # `id` and `physique` are here for db/taste.py: the taste sheet is derived
    # from the evaluator's id and scored against the target's feature sheet, so
    # a shim missing either silently scores every runtime glance a flat 0 while
    # world-gen (which passes whole Character objects) scores properly — the
    # two lanes would then disagree about the same pair.
    #
    # Asked in ONE query on the fast path, but a world forged before the
    # physique column existed answers that query with an exception, and this
    # shim sits under baseline_relation on the DOSSIER READ PATH, which does
    # not catch. So the widened read falls back to the original columns: an old
    # world loses its types, not its dossiers.
    _COLS = ("c.visible_traits, c.hidden_traits, c.physical_traits, "
             "c.sexuality, c.gender, c.dob")
    try:
        row = _one(conn, f"MATCH (c:Character {{id: $id}}) RETURN {_COLS}, "
                         "c.physique", {"id": cid})
    except Exception:
        row = _one(conn, f"MATCH (c:Character {{id: $id}}) RETURN {_COLS}",
                   {"id": cid})
    if not row:
        return None
    game_date = _game_date(conn)
    title = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.tier LIMIT 1", {"id": cid})
    return _shim_from_row(cid, row, game_date, title)


def _shim_from_row(cid, row, game_date, title):
    """The shim itself, from _relation_shim's row, game date and title row."""
    dob = row[5]
    age = 30
    if dob:
        age = game_date.year - dob.year - ((game_date.month, game_date.day) < (dob.month, dob.day))
    return SimpleNamespace(
        id=cid,
        visible_traits=row[0] or [], hidden_traits=row[1] or [],
        physical_traits=row[2] or [], sexuality=row[3] or "Heterosexual",
        gender=row[4] or "Male", age=age,
        physique=(row[6] if len(row) > 6 else "") or "",
        title_tier=title[0] if title else None)


def _relation_shims(conn, cids):
    """_relation_shim for many souls in three reads instead of three each —
    {cid: shim or None}, each shim equal to what _relation_shim returns.

    The one read that cannot simply be bulked is the title: _relation_shim
    takes `t.tier LIMIT 1` with no ORDER BY, so for a soul holding titles of
    DIFFERENT tiers its answer is whichever row Kuzu hands back first. Such a
    soul is asked the per-soul question itself, so the answer is the same
    one; everyone else has a single tier (or none) and the bulk row is it."""
    ids = list(dict.fromkeys(c for c in cids if c))
    if not ids:
        return {}
    _COLS = ("c.visible_traits, c.hidden_traits, c.physical_traits, "
             "c.sexuality, c.gender, c.dob")
    try:
        got = _rows(conn, f"MATCH (c:Character) WHERE c.id IN $ids "
                          f"RETURN c.id, {_COLS}, c.physique", {"ids": ids})
    except Exception:
        got = _rows(conn, f"MATCH (c:Character) WHERE c.id IN $ids "
                          f"RETURN c.id, {_COLS}", {"ids": ids})
    by_id = {}
    for r in got:
        by_id.setdefault(r[0], list(r[1:]))
    game_date = _game_date(conn)
    tiers = {}
    for c, tier in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE c.id IN $ids RETURN c.id, t.tier", {"ids": ids}):
        tiers.setdefault(c, set()).add(tier)
    out = {}
    for c in ids:
        row = by_id.get(c)
        if not row:
            out[c] = None
            continue
        held = tiers.get(c)
        if not held:
            title = None
        elif len(held) == 1:
            title = (next(iter(held)),)
        else:
            title = _one(
                conn,
                "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.tier LIMIT 1", {"id": c})
        out[c] = _shim_from_row(c, row, game_date, title)
    return out


def _close_kin(conn, a_id, b_id):
    # in a daily pass: b is in a's close-kin set from the kin index (db/kin.py); the three
    # queries in _close_kin_q are the per-call path every live request still takes
    from db import kin as _kin
    return _kin.answer(conn, "hg.close_kin", a_id,
                       lambda g, a: b_id in _kin.g_close_kin_set(g, a),
                       lambda c, a: _close_kin_q(c, a, b_id))


def _close_kin_q(conn, a_id, b_id):
    """Parent/child or shared-parent (sibling) — the incest test for the graph.

    The mirror of population_engine.closely_related, which works off the
    world-gen parent map; this one asks the same question of two ids already in
    the world. Siblings have NO edge of their own — they are two children of one
    parent — so a plain adjacency check silently misses them, and a missed
    sibling is an unpenalised one. Both parent encodings are honoured: the world
    writes IS_PARENT_OF and IS_CHILD_OF in different places.
    """
    q = (
        # parent <-> child, either encoding, either way round
        "MATCH (a:Character {id: $a})-[:IS_PARENT_OF|IS_CHILD_OF]-(b:Character {id: $b}) "
        "RETURN 1 LIMIT 1",
        # siblings: a shared parent, via IS_PARENT_OF...
        "MATCH (a:Character {id: $a})<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->"
        "(b:Character {id: $b}) RETURN 1 LIMIT 1",
        # ...or via IS_CHILD_OF. (Direction matters: an undirected two-hop would
        # read a GRANDPARENT as a sibling.)
        "MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(:Character)<-[:IS_CHILD_OF]-"
        "(b:Character {id: $b}) RETURN 1 LIMIT 1",
    )
    return any(_one(conn, s, {"a": a_id, "b": b_id}) for s in q)


def close_kin_set(conn, a_id):
    from db import kin as _kin
    return _kin.answer(conn, "hg.close_kin_set", a_id, _kin.g_close_kin_set, _close_kin_set_q)


def _close_kin_set_q(conn, a_id):
    """Every id _close_kin(conn, a_id, b) is true for, in three queries —
    the SAME three patterns (direction matters: see _close_kin)."""
    out = set()
    for q in (
        "MATCH (a:Character {id: $a})-[:IS_PARENT_OF|IS_CHILD_OF]-"
        "(b:Character) RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $a})<-[:IS_PARENT_OF]-(:Character)-"
        "[:IS_PARENT_OF]->(b:Character) RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(:Character)<-"
        "[:IS_CHILD_OF]-(b:Character) RETURN DISTINCT b.id",
    ):
        res = conn.execute(q, {"a": a_id})
        while res.has_next():
            out.add(res.get_next()[0])
    return out


def _first_glance_rolls(a_id, b_id, sa, sb, is_spouse, is_close_kin):
    """first_glance's dice, apart from its reads and writes: the four scores
    keyed (from, to, table), in the order first_glance writes them. Seeded per
    pair and the global random state restored, so ensure_station_relations'
    batch path rolls exactly what a per-pair first_glance would."""
    state = random.getstate()
    random.seed(zlib.crc32(f"{a_id}|{b_id}|baseline".encode()) & 0xFFFFFFFF)
    try:
        rolls = {}
        for x, y, sx, sy in ((a_id, b_id, sa, sb), (b_id, a_id, sb, sa)):
            # the MASKED attraction: -100 around anyone under 16, never shown otherwise
            rolls[(x, y, "ATTRACTION_TO")] = calculate_attraction(
                sx, sy, is_closely_related=is_close_kin, is_spouse=is_spouse)[1]
            rolls[(x, y, "FEAR_OF")] = calculate_fear(sx, sy)
    finally:
        random.setstate(state)
    return rolls


def first_glance(conn, a_id, b_id):
    """What two people can tell of each other ON SIGHT, written to the graph
    once, both ways: ATTRACTION_TO and FEAR_OF. Opinion, trust and esteem are
    NOT rolled here - they are history, and two souls who have just met have
    none (the user's rule, 2026-09-06: "you can tell if you are attracted to
    someone on first glance"; opinion and trust "haven't had the time to form").

    A thin soul is everything the server can assign without the model, and
    until today a servant the lord had spoken to read as zero on every bar
    because no lane ever wrote these edges for a soul minted after genesis.
    Deterministic per pair (the same seed baseline_relation uses), skips any
    edge already present (earned in play is theirs to keep), never raises.
    Returns the number of edges written."""
    made = 0
    try:
        sa, sb = _relation_shim(conn, a_id), _relation_shim(conn, b_id)
        if not sa or not sb:
            return 0
        is_spouse = bool(_one(
            conn,
            "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) "
            "RETURN r LIMIT 1", {"a": a_id, "b": b_id}))
        is_close_kin = _close_kin(conn, a_id, b_id)
        rolls = _first_glance_rolls(a_id, b_id, sa, sb, is_spouse, is_close_kin)
        # Two RULERS also read each other politically (faith, kin, duty, grievance, rivalry; fear of
        # a stronger neighbour or the liege): ruler_circle.political is None for anyone else, so a
        # commoner's first glance is exactly what it was.
        try:
            from db import ruler_circle as _rc
            _pol = _rc.political(conn, a_id, b_id)
        except Exception:
            _pol = None
        for (x, y), terms in (_pol or {}).items():
            rolls[(x, y, "OPINION_OF")] = terms["OPINION_OF"]
            if terms["FEAR_OF"]:
                rolls[(x, y, "FEAR_OF")] = rolls.get((x, y, "FEAR_OF"), 0) + terms["FEAR_OF"]
        for (x, y, tbl), score in rolls.items():
            if _one(conn, f"MATCH (a:Character {{id: $a}})-[r:{tbl}]->(b:Character {{id: $b}}) "
                          f"RETURN r LIMIT 1", {"a": x, "b": y}):
                continue
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                f"CREATE (a)-[:{tbl} {{score: $s}}]->(b)",
                {"a": x, "b": y, "s": int(max(-100, min(100, score)))})
            made += 1
    except Exception as exc:
        print(f"[glance] first glance skipped ({a_id} <-> {b_id}): {exc}")
    return made


def baseline_relation(conn, a_id, b_id):
    """Deterministic feelings between two characters computed from traits —
    the read-time fallback where no OPINION_OF/... edge was ever written.
    Symmetric inputs are NOT symmetric outputs (a may adore b unrequited)."""
    sa, sb = _relation_shim(conn, a_id), _relation_shim(conn, b_id)
    if not sa or not sb:
        return {"opinion": 0, "attraction": 0, "trust": 0, "fear": 0}

    # Blood kin and spouse are DIFFERENT things and must not be conflated: the
    # taboo belongs to the first, the marriage bonus to the second. Folding
    # MARRIED_TO in here once meant a man's own wife drew the incest penalty.
    is_spouse = bool(_one(
        conn,
        "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) "
        "RETURN r LIMIT 1", {"a": a_id, "b": b_id}))
    is_close_kin = _close_kin(conn, a_id, b_id)
    # Attraction answers to BLOOD (a secret daughter is still a daughter);
    # family warmth below stays legal. blood_kin is one read when no SIRED edge
    # touches the pair - this runs for every pair at world-gen.
    is_incest_kin = is_close_kin
    if not is_incest_kin:
        try:
            from db import paternity
            is_incest_kin = paternity.blood_kin(conn, a_id, b_id)
        except Exception:
            is_incest_kin = False
    # Family warmth (opinion/trust) is owed to a spouse as much as to blood.
    is_family = is_close_kin or is_spouse

    state = random.getstate()
    random.seed(zlib.crc32(f"{a_id}|{b_id}|baseline".encode()) & 0xFFFFFFFF)
    try:
        # calculate_attraction returns (raw, masked); surface the masked
        # score — the one the runtime is allowed to show.
        attraction = calculate_attraction(sa, sb, is_closely_related=is_incest_kin,
                                          is_spouse=is_spouse)[1]
        opinion = calculate_opinion(sa, sb, is_family=is_family)
        # Inter-faith baseline (religion epic M13): how a's church regards
        # b's colors the no-edge default, scaled by a's faith's fervor.
        try:
            from db import religion as _religion
            opinion += _religion.interfaith_opinion(conn, a_id, b_id)
        except Exception:
            pass
        return {
            "opinion": max(-100, min(100, opinion)),
            "attraction": attraction,
            "trust": calculate_trust(sa, sb, is_family=is_family),
            "fear": calculate_fear(sa, sb),
        }
    finally:
        random.setstate(state)
