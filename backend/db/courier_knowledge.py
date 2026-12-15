"""
Courier knowledge seeding — couriers know everyone in their home castle,
plus all rulers and noble families in the realm, as part of their duty.

Called from `generate_placeholder_character_on_demand` at the moment a soul
with the Courier role is minted: that is the one point where their sheet
exists and their roles are known.
"""
from db import name_knowledge


def seed_courier_knowledge(conn, courier_cid):
    """Seed HAS_MET and KNOWS_NAME from courier_cid to:
    1. Everyone in the courier's castle/fortification.
    2. All title-holding rulers in the realm and their immediate families.

    Directed, one way only — the courier knows THEM. A duke does not learn a
    messenger's name by being ridden to, and the reverse edge would tell the
    world the lord had met a soul he has never laid eyes on.
    """
    if not courier_cid:
        return
    try:
        now_min = 525600
        try:
            from db import drama_engine
            now_min = drama_engine.now_abs(conn)
        except Exception:
            pass

        # 1. Everyone under the roof of the courier's home fortification.
        #
        # LOCATIONS NEST BY `CONTAINS`, NOT BY `LOCATED_IN`. A character has
        # exactly ONE LOCATED_IN edge, to the node they stand in, and it goes no
        # further: `(c)-[:LOCATED_IN*1..3]->(f)` therefore reaches a fort only
        # for a soul parked directly ON the fort node — an unplaced LOD figure.
        # The moment a courier is given a room (which is the moment they matter)
        # that walk returns the Structure and stops, and the sweep finds nobody.
        # `fort_of_room` walks CONTAINS upward, which is the real containment,
        # and `fort_roster(deep=True)` walks it back down over the whole tree.
        from db.idle_engine import fort_of_room as _fort_of_room
        from db.roster import fort_roster as _fort_roster

        here = conn.execute(
            "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id LIMIT 1", {"cid": courier_cid})
        fid = _fort_of_room(conn, here.get_next()[0]) if here.has_next() else None
        castle_n = 0
        if fid:
            for row in _fort_roster(conn, fid, deep=True):
                other_id = row["id"]
                if other_id == courier_cid:
                    continue
                name_knowledge.ensure_knows_name(
                    conn, courier_cid, other_id, "courier_duty", now_min)
                # KNOWS_NAME for every soul under the roof, HAS_MET only for
                # those the world has actually written. Most of a castle is
                # thin, so filtering the whole sweep on is_placeholder would
                # leave a courier knowing sixteen of the eighty-five faces he
                # passes daily — but HAS_MET is the edge that must not touch
                # them (see _ensure_has_met).
                if not row.get("is_placeholder"):
                    _ensure_has_met(conn, courier_cid, other_id)
                castle_n += 1

        # 2. All title-holding rulers and their families across the realm.
        # `thin` rides along per soul: same split as the household above.
        thin = {}
        rulers_res = conn.execute(
            "MATCH (r:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE coalesce(r.is_dead, false) = false "
            "RETURN DISTINCT r.id, coalesce(r.is_placeholder, false)"
        )
        ruler_ids = set()
        while rulers_res.has_next():
            _rid, _ph = rulers_res.get_next()[:2]
            ruler_ids.add(_rid)
            thin[_rid] = bool(_ph)

        # Include immediate family (spouses, children, parents) of rulers
        family_ids = set()
        for rid in ruler_ids:
            fam_res = conn.execute(
                "MATCH (r:Character {id: $rid})-[rel:MARRIED_TO|IS_CHILD_OF]-(fam:Character) "
                "WHERE coalesce(fam.is_dead, false) = false "
                "RETURN DISTINCT fam.id, coalesce(fam.is_placeholder, false)",
                {"rid": rid}
            )
            while fam_res.has_next():
                _fid2, _ph2 = fam_res.get_next()[:2]
                family_ids.add(_fid2)
                thin[_fid2] = bool(_ph2)

        all_target_ids = (ruler_ids | family_ids) - {courier_cid}
        for target_id in all_target_ids:
            name_knowledge.ensure_knows_name(
                conn, courier_cid, target_id, "courier_duty", now_min)
            if not thin.get(target_id):
                _ensure_has_met(conn, courier_cid, target_id)

        print(f"[courier] Seeded knowledge for courier {courier_cid}: "
              f"{castle_n} of their household, "
              f"{len(all_target_ids)} realm rulers/families known.")
    except Exception as exc:
        print(f"[courier] Knowledge seeding failed for {courier_cid}: {exc}")


def _ensure_has_met(conn, id1, id2):
    """Directed and idempotent.

    PLACEHOLDERS ARE EXCLUDED BY THE CALLERS ABOVE, and must stay so: a great
    deal of the world reads HAS_MET undirected, so an edge touching a thin soul
    flips the met gates that guard portrait enqueue, the physique veil and the
    dossier — painting UUID souls the player has never seen.
    """
    try:
        res1 = conn.execute(
            "MATCH (a:Character {id: $id1})-[r:HAS_MET]->(b:Character {id: $id2}) RETURN r",
            {"id1": id1, "id2": id2}
        )
        if not res1.has_next():
            conn.execute(
                "MATCH (a:Character {id: $id1}), (b:Character {id: $id2}) CREATE (a)-[:HAS_MET]->(b)",
                {"id1": id1, "id2": id2}
            )
    except Exception:
        pass
