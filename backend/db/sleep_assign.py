"""
SLEEPS_AT assignment (M1 §7): every resident gets a place to sleep.

A bedroom is a room containing a bed-like AssetPoint; failing that, a room
whose name sounds sleepable; failing that, any room (a floor by the hearth
beats the street). Assignment is idempotent and runs lazily when a building
is first served, plus immediately after new households are generated.
"""
import re

# Sleeping spots per asset. Rooms are weighted by total capacity when
# residents are dealt out, and ensure_enough_beds() tops the house up with
# floor Bedrolls when a household outgrows its furniture.
BED_CAPACITY = {
    "Bed": 1, "Bedstead": 1, "Straw Pallet": 1, "Cot": 1, "Sleeping Mat": 1,
    "Bedroll": 1, "Infirmary Bed": 1, "Bunk": 2, "Bunk Bed": 2,
    "High-density Bed": 2, "Lord's Bed": 2, "Canopy Bed": 2, "Trundle Bed": 1,
}
BED_ASSETS = list(BED_CAPACITY.keys())
BEDROOM_NAME_RE = re.compile(r"sleep|chamber|bed|loft|quarters|cell|dormitor", re.IGNORECASE)


def ensure_schema(conn):
    """Create the SLEEPS_AT edge table if it does not exist yet."""
    if conn.__dict__.get("_sov_ddl_sleep_assign"):
        return
    exists = False
    try:
        res = conn.execute("CALL show_tables() RETURN *")
        while res.has_next():
            row = res.get_next()
            if len(row) > 1 and str(row[1]) == "SLEEPS_AT":
                exists = True
                break
    except Exception:
        pass
    if not exists:
        try:
            conn.execute("CREATE REL TABLE SLEEPS_AT (FROM Character TO LocationNode)")
            print("Created SLEEPS_AT relationship table.")
        except Exception:
            pass  # already exists
    conn.__dict__["_sov_ddl_sleep_assign"] = True


def _keep_flags(conn, structure_id):
    """Return `(is_keep, lodging_ready)` for `structure_id`.
    `is_keep` is True for any plan-built castle keep; `lodging_ready` is True
    only after `castle_household_assign.assign_castle_rooms` / `rehouse_keep`
    has completed post-COMMIT."""
    try:
        res = conn.execute(
            "MATCH (b:LocationNode {id: $id}) RETURN b.blob ORDER BY b.id LIMIT 1",
            {"id": structure_id},
        )
        if res.has_next():
            blob_str = res.get_next()[0] or ""
            is_keep = '"castle_plan_version"' in blob_str
            lodging_ready = is_keep and '"noble_lodging_v"' in blob_str
            return is_keep, lodging_ready
    except Exception:
        pass
    return False, False


def _is_castle_keep(conn, structure_id):
    """True when `structure_id` is a plan-built castle keep."""
    return _keep_flags(conn, structure_id)[0]


_PRIVATE_KEEP_ROLES = frozenset({
    "solar", "lord_chamber", "lords_chamber", "great_chamber",
    "family_chamber", "officer_chamber", "lodging", "lodging_chamber",
    "chamber", "private_chamber", "bedchamber", "bedroom", "retainer_chamber",
    "guest_chamber", "guest_room", "nursery",
})


def _bedrooms(conn, structure_id, common_only=False):
    """Rooms to sleep in, weighted by bed capacity: a room with three beds
    appears three times, so round-robin assignment fills real beds first.
    When `common_only=True` (for commoner stragglers in a castle keep), private
    noble chambers and the solar are excluded so servants never wrap into a
    noble's chamber."""
    import json
    import move_engine as _me_sa
    srow = conn.execute(
        "MATCH (b:LocationNode {id: $id}) RETURN b.name, b.blob",
        {"id": structure_id},
    )
    sname, sblob = srow.get_next() if srow.has_next() else ("", "")
    rooms = {}
    common_rooms = {}
    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)
        WHERE r.type = 'Room'
        RETURN r.id, r.name, r.blob ORDER BY r.id
        """,
        {"id": structure_id},
    )
    while res.has_next():
        rid, name, blob_str = res.get_next()
        # Guest chambers stand reserved — the round-robin never fills them.
        if blob_str and '"reserved": true' in blob_str:
            continue
        blob_dict = {}
        if blob_str:
            try:
                _bd = json.loads(blob_str)
                if isinstance(_bd, dict):
                    blob_dict = _bd
            except (TypeError, ValueError):
                blob_dict = {}
        # Open-air town ground rooms (e.g. Market Ground) are never bedrooms
        # (matching generate_on_demand.ensure_enough_beds; Fish Market excluded).
        if _me_sa.grounds_target_types(blob_dict, struct_blob=sblob, struct_name=sname) == ("Settlement", "Village"):
            continue
        role = str(blob_dict.get("room_role") or "").strip().lower()
        entry = {"name": name or "", "capacity": 0, "role": role}
        rooms[rid] = entry
        if role not in _PRIVATE_KEEP_ROLES:
            common_rooms[rid] = entry

    res = conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode)
        WHERE r.type = 'Room' AND a.type = 'AssetPoint' AND a.name IN $beds
        RETURN r.id, a.name ORDER BY r.id, a.id
        """,
        {"id": structure_id, "beds": BED_ASSETS},
    )
    while res.has_next():
        rid, aname = res.get_next()
        if rid in rooms:
            rooms[rid]["capacity"] += BED_CAPACITY.get(aname, 1)

    target_rooms = common_rooms if (common_only and common_rooms) else rooms
    beds = []
    for rid, v in target_rooms.items():
        beds.extend([rid] * v["capacity"])
    if not beds and common_only and common_rooms:
        for rid, v in common_rooms.items():
            if v["role"] in ("servant_dorm", "servants_quarters", "guard_room",
                             "barracks", "garrison_quarters", "great_hall",
                             "servants_hall", "kitchen"):
                beds.append(rid)
    if not beds:
        # (a castle's loft is nobody's bedroom, db/castle_lofts; an inn's common loft has another role)
        beds = [rid for rid, v in target_rooms.items()
                if BEDROOM_NAME_RE.search(v["name"]) and v["role"] != "loft"]
    if not beds:
        beds = list(target_rooms.keys())
    return beds


def _infants_among(conn, cids):
    """The babes in arms of `cids`. db.ages.is_infant is the ONE age test.
    Guarded: a world without a GameState date, or without c.dob, simply has
    no infants here and the round-robin runs exactly as it always did."""
    if not cids:
        return set()
    try:
        from db.ages import is_infant
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        today = res.get_next()[0] if res.has_next() else None
        if not today:
            return set()
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
            {"ids": list(cids)})
        out = set()
        while res.has_next():
            cid, dob = res.get_next()
            if not dob:
                continue
            age = today.year - dob.year - (
                (today.month, today.day) < (dob.month, dob.day))
            if is_infant(age):
                out.add(cid)
        return out
    except Exception as exc:
        print(f"[sleep] infant check skipped: {exc}")
        return set()


def _mother_bed(conn, cid, assigned):
    """The room the babe's mother sleeps in, or None. Mirrors the in-play
    birth path (lifecycle_engine copies the mother's SLEEPS_AT onto a
    newborn) so a babe generated with the world is bedded the same way."""
    try:
        mother = None
        for q in (
            "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character {id: $cid}) "
            "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
            "MATCH (c:Character {id: $cid})-[:IS_CHILD_OF]->(m:Character) "
            "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
        ):
            res = conn.execute(q, {"cid": cid})
            if res.has_next():
                mother = res.get_next()[0]
                break
        if not mother:
            return None
        if mother in assigned:
            return assigned[mother]
        res = conn.execute(
            "MATCH (m:Character {id: $mid})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id LIMIT 1", {"mid": mother})
        return res.get_next()[0] if res.has_next() else None
    except Exception as exc:
        print(f"[sleep] mother bed lookup failed for {cid}: {exc}")
        return None


def ensure_sleep_assignments(conn, structure_id, settled_only=False):
    """
    Assign a SLEEPS_AT room to every resident of the structure who lacks one.
    Returns {room_id: [character_id, ...]} covering ALL residents.

    settled_only=True writes NOTHING: it returns the same map only when this
    call would have had nothing to assign (every resident already bedded, or
    no residents, or no bedrooms), and None otherwise. world_api serves a
    settled building with it while another request holds the generation lock.
    """
    residents = []
    res = conn.execute(
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) RETURN c.id",
        {"id": structure_id},
    )
    while res.has_next():
        residents.append(res.get_next()[0])
    if not residents:
        return {}

    beds = _bedrooms(conn, structure_id)
    if not beds:
        return {}

    assigned = {}
    res = conn.execute(
        """
        MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)
        WHERE c.id IN $ids
        RETURN c.id, r.id
        """,
        {"ids": residents},
    )
    while res.has_next():
        cid, rid = res.get_next()
        assigned[cid] = rid

    if settled_only:
        if any(c not in assigned for c in residents):
            return None
        out = {}
        for cid, rid in assigned.items():
            out.setdefault(rid, []).append(cid)
        return out

    def _bed(cid, rid):
        conn.execute(
            """
            MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid})
            CREATE (c)-[:SLEEPS_AT]->(r)
            """,
            {"cid": cid, "rid": rid},
        )
        assigned[cid] = rid

    # A babe in arms is never dealt a bedroom of her own: the round-robin has
    # no age filter, which is how an infant ended up SLEEPS_AT a chamber apart
    # from her mother (and so out of reach of any cradle). Adults are dealt
    # first so a mother's own room is known before her babe copies it.
    infants = _infants_among(conn, [c for c in residents if c not in assigned])
    # Only ever inside THIS roof: a mother lodged elsewhere must not drag her
    # babe's bed out of the building she stands in.
    here = set()
    try:
        res = conn.execute(
            "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id", {"id": structure_id})
        while res.has_next():
            here.add(res.get_next()[0])
    except Exception as exc:
        print(f"[sleep] room set read failed: {exc}")

    is_keep, lodging_ready = _keep_flags(conn, structure_id)
    common_beds = _bedrooms(conn, structure_id, common_only=True) if is_keep else beds
    if not common_beds:
        common_beds = beds

    i = 0
    for cid in residents:
        if cid in assigned or cid in infants:
            continue
        if lodging_ready:
            try:
                from db import noble_lodging
                if not noble_lodging._is_bedside_attendant(conn, cid) and (
                    noble_lodging.is_noble_lodger(conn, cid)
                    or noble_lodging._is_ruler_or_consort(conn, cid)
                ):
                    rid = noble_lodging.lodge(conn, cid, structure_id)
                    if rid:
                        assigned[cid] = rid
                        continue
            except Exception as exc:
                print(f"[sleep] noble lodge fallback for {cid}: {exc}")
        _bed(cid, common_beds[i % len(common_beds)])
        i += 1

    motherless = []
    for cid in sorted(infants):
        rid = _mother_bed(conn, cid, assigned)
        if rid and here and rid not in here:
            rid = None
        if rid:
            _bed(cid, rid)
        else:
            motherless.append(cid)
    # No mother, or a mother with no bed: fall through unchanged.
    for cid in motherless:
        _bed(cid, common_beds[i % len(common_beds)])
        i += 1

    out = {}
    for cid, rid in assigned.items():
        out.setdefault(rid, []).append(cid)
    return out
