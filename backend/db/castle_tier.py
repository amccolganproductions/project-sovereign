"""
Shared castle vocabulary — the anti-drift contract between the castle
architecture generator (castle_plan) and the household/drama systems
(household_generator, schedule_model, drama_engine). Both halves import THIS
module; neither re-declares these strings.
"""
import os
import sys


# ---- fort tier --------------------------------------------------------------
# 1 landless keep · 2 count's keep · 3 duke's castle · 4 royal castle
# · 5 imperial palace-castle
TIER_BY_TITLE = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}

# ---- canonical room roles (Room blob.room_role) ------------------------------
# Work rooms the schedule model sends staff to, and chamber pools the sleep
# assigner draws from. The castle generator stamps these onto rooms it builds.
ROOM_ROLES = (
    "great_hall", "kitchen", "buttery", "pantry", "larder", "servery",
    "counting", "wardrobe", "solar", "chapel", "nursery", "laundry",
    "armoury", "undercroft", "well_chamber", "gaol", "guard_room", "stairs",
    "battlements", "courtyard", "gate_passage", "porter_lodge",
    "family_chamber", "officer_chamber", "lodging", "guest_chamber",
    "servant_dorm", "barracks", "stables", "kennels", "mews",
    "bakehouse", "brewhouse", "garderobe", "antechamber", "mural_passage",
    "forebuilding", "long_gallery", "study", "gatehouse",
    # The council hall — every castle has one, at every tier. `war_room` was
    # emitted by castle_plan for tier 3+ quadrangles and never listed here,
    # which is most of why it drifted into dead scenery: this tuple is what the
    # schedule model and the sleep assigner read to know a role exists.
    "council", "war_room",
    # castle grammar (2026-09-20)
    "great_chamber",
    "wine_cellar", "state_chamber", "library", "parlour",
    "withdrawing_chamber", "still_room", "dairy", "servants_hall",
    "steward_room", "closet", "oratory", "smithy", "chapel_second",
    "treasury", "muniment_room", "bathhouse", "kitchen_court",
    "inner_court", "pleasance",
    # the cell block (Realm Statecraft 2.4): the gaol is its passage
    "cell",
    # the loft under a keep's roof (db/castle_lofts, 2026-11-21): stores, nobody's bed
    "loft",
)

# open-air rooms. The gate court ("courtyard") and, since the castle grammar's
# bailey (2026-09-21), every "inner_court" yard count as the grounds for
# presence/watch (move_engine.GROUNDS_ROOM_KEYS, schedule_model.WATCH_POSTS);
# the kitchen court and pleasance are private courts.
OUTDOOR_ROLES = frozenset({"courtyard", "kitchen_court", "inner_court", "pleasance"})

# ---- sleeping classes (household_manifest requirement kinds) ------------------
SLEEP_KINDS = (
    "canopy_chamber",    # ruling family: canopy/lord's bed, top floor
    "officer_chamber",   # steward/chamberlain/marshal/chaplain: small private room
    "lodging_chamber",   # courtiers & knights: lodging-range cell
    "servant_dorm",      # skilled & upper servants: shared cots
    "barracks_bunks",    # garrison: bunks in barracks/gatehouse
    "guest_chamber",     # kept empty, reserved
    "pallet",            # low servants: straw pallet in their own workroom
)

# ---- bed assets and capacities (mirrored into sleep_assign.BED_CAPACITY) -----
BED_ASSET_CAPACITY = {
    "Lord's Bed": 2, "Canopy Bed": 2, "Bed": 1, "Cot": 1, "Trundle Bed": 1,
    "Bunk Bed": 2, "Straw Pallet": 1, "Bedroll": 1,
}

# ---- work-station assets (SpotManager 'work' stations client-side) ------------
WORK_ASSETS = (
    "Cook's Table", "Butcher Block", "Wash Tub", "Dough Table",
    "Roasting Spit", "Counting Table", "Training Post", "Watch Post", "Broom",
)


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def fort_kind(blob):
    """'Castle' | 'Keep' from a fort's stored blob (a new world's blob.kind,
    poi_generator), else None -- an old world's fort has none and is told by
    its name ("... Castle"). `blob` is the JSON text or the parsed dict."""
    if isinstance(blob, str):
        try:
            import json
            blob = json.loads(blob) if blob else None
        except (TypeError, ValueError):
            blob = None
    k = blob.get("kind") if isinstance(blob, dict) else None
    return k if k in ("Castle", "Keep") else None


def castle_tier(conn, fort_id):
    """Highest title seated at this fortification (1..5), nudged by wealth.

    Traverses by id and edges only — never `WHERE type = 'County'` scans,
    which legacy databases answer unreliably (stale duplicate County rows).
    Two signals, highest wins:
      (a) titles whose CAPITAL_LOCATION county CONTAINS this fort — counts,
          and the player's own seat;
      (b) non-player rulers anchored (LOCATED_IN) at the fort — dukes and
          kings are seated at their premier county's fort by ensure_rulers.
    A fort christened "… Castle" (the legacy wealth marker) rises one tier.
    """
    tiers = []
    for (t,) in _rows(
        conn,
        "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode)"
        "-[:CONTAINS]->(f:LocationNode {id: $fid}) RETURN DISTINCT t.tier",
        {"fid": fort_id},
    ):
        tiers.append(t)
    for (t,) in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}), "
        "(c)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE NOT 'Player' IN c.roles RETURN DISTINCT t.tier",
        {"fid": fort_id},
    ):
        tiers.append(t)
    # Rulers re-homed INTO the keep structure still crown the fort.
    for (t,) in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)<-[:CONTAINS]-"
        "(f:LocationNode {id: $fid}), (c)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE NOT 'Player' IN c.roles RETURN DISTINCT t.tier",
        {"fid": fort_id},
    ):
        tiers.append(t)

    row = _rows(conn, "MATCH (f:LocationNode {id: $fid}) RETURN f.name, f.blob", {"fid": fort_id})
    return tier_of(tiers, fort_kind(row[0][1]) if row else None, row[0][0] if row else "")


def tier_of(title_tiers, kind=None, name=""):
    """THE fort-tier rule, pure (town-layout P4a fix F3): the highest title seated at the fort
    (TIER_BY_TITLE; none = a landless keep, 1), one up for a Castle (`kind`, else the legacy
    "... Castle" name), clamped 1..5. castle_tier() feeds it the titles it finds in the world;
    settlement_setting.castle_setting the same titles from the forge's own facts."""
    base = max((TIER_BY_TITLE.get(t, 1) for t in title_tiers), default=1)
    if kind is not None:
        if kind == "Castle":
            base += 1
    elif name and name.endswith("Castle"):
        base += 1
    return max(1, min(5, base))


def forge_titles(is_kingdom_capital=False, is_duchy_capital=False, player_seat=False):
    """The titles castle_tier() will find seated at a county's fort, from the forge's facts: the
    county's count, and the duke or king of a capital county (ensure_rulers seats an NPC ruler
    at his premier county's fort). The PLAYER's realm title is never counted there:
    castle_tier() reads the player's seat through its count title only (OPEN_ITEMS, P4a)."""
    out = ["Count"]
    if not player_seat:
        if is_duchy_capital:
            out.append("Duke")
        if is_kingdom_capital:
            out.append("King")
    return out
