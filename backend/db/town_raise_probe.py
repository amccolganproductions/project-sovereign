"""
town_raise_probe.py — probe for on-demand charter town/village raising
(db/generate_on_demand.py: raise_town, world_api.py: world_raise).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_raise_probe

Checks:
  TR0. the copy has at least one Settlement whose blob kind is "Town" and one
       Village with NO Structure child (two plain queries, difference in Python);
  TR1. raise_town(conn, town) returns a dict with built True; afterwards the
       town has Structure children, at least one Residential and at least one
       not, and at least one living Character LOCATED_IN a Structure or Room;
  TR2. load_cached_layout(town) has at least one slot with a structure_id, and
       every linked structure_id is one of the town's Structures;
  TR3. at least one working Structure of the town has a non-empty title;
  TR4. a second raise_town(conn, town) returns built False and leaves total
       Structure and Character counts in the database unchanged;
  TR5. raise_town(conn, village) returns built True, creates Residential and
       non-Residential Structure children, and locates at least one living
       Character inside a Structure or Room of the village;
  TR6. raise_town on a Settlement that already has Structure children returns
       built False and adds no Structure;
  TR7. raise_town on a County id and on a non-existent id returns built False
       and raises nothing;
  TR8. world_raise on a Structure or Room inside the raised town answers for
       the town (settlement_id == town, built False); world_raise on a
       Fortification id returns built False with empty settlement_id; and after
       world_raise on a second unbuilt Village id, that village has Structures
       and its head (reeves.reeve_of(conn, village, create=False)) is LOCATED_IN
       a Structure of the village, not on the village node;
  TR9. with generate_on_demand._ensure_charter_layout replaced by a function
       that raises, world_raise on a third unbuilt place catches the failure
       and returns ok False (built False, settlement_id set) without raising.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import world_api  # noqa: E402
from db import death_engine  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import reeves  # noqa: E402
from db import schema  # noqa: E402
from db import sleep_assign  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _parse_blob(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _living_occupants_in_settlement_buildings(conn, settlement_id):
    """Count living Characters LOCATED_IN a Structure of `settlement_id` or a
    Room of one (LOCATED_IN does not nest; CONTAINS does)."""
    in_struct = _one(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
        "RETURN count(c)",
        {"sid": settlement_id},
    )
    in_room = _one(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN count(c)",
        {"sid": settlement_id},
    )
    return int((in_struct[0] if in_struct else 0) or 0) + int(
        (in_room[0] if in_room else 0) or 0
    )


def _structure_categories(structs):
    has_res = False
    has_non_res = False
    for st in structs:
        blob = _parse_blob(st.get("blob"))
        cat = str(blob.get("charter_category") or "").strip()
        if cat == "Residential":
            has_res = True
        else:
            has_non_res = True
    return has_res, has_non_res


def _mint_unbuilt_village(conn, suffix):
    """Fallback only if a minimalist world has fewer than 3 unbuilt villages."""
    sample = _one(
        conn,
        "MATCH (v:LocationNode) WHERE v.type = 'Village' "
        "RETURN v.x, v.y, v.elevation, v.blob ORDER BY v.id LIMIT 1",
    )
    vx, vy, velev, vblob = (
        sample if sample else (200.0, 200.0, 10.0, '{"kind": "Village"}')
    )
    vid = f"loc_town_raise_probe_village_{suffix}"
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": vid,
                "name": f"Probe Thorpe {suffix}",
                "type": "Village",
                "x": float(vx or 200.0),
                "y": float(vy or 200.0),
                "elevation": float(velev or 10.0),
                "local_x": 0.0,
                "local_y": 0.0,
                "width": 40.0,
                "height": 40.0,
                "z_level": 0,
                "polygon": "",
                "blob": _parse_blob(vblob) or {"kind": "Village"},
            }
        ],
        [],
    )
    return vid


def run_probe(conn):
    schema.ensure_migrations(conn)
    death_engine.ensure_schema(conn)
    sleep_assign.ensure_schema(conn)

    prev_wa_conn = world_api._conn
    world_api._conn = conn
    try:
        # ------------------------------------------------------------------
        # TR0: two plain queries + set difference in Python (no correlated EXISTS)
        # ------------------------------------------------------------------
        print("\nTR0. find unbuilt Town (blob.kind == 'Town') and unbuilt Village")
        all_places = _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id",
        )
        built_rows = _rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
            "RETURN DISTINCT s.id ORDER BY s.id",
        )
        built_ids = {r[0] for r in built_rows}

        built_settlements = [
            sid
            for sid, stype, _sname, _sblob in all_places
            if stype == "Settlement" and sid in built_ids
        ]
        unbuilt_towns = []
        for sid, stype, sname, raw_blob in all_places:
            if stype != "Settlement" or sid in built_ids:
                continue
            bdict = _parse_blob(raw_blob)
            if god.is_city(sname, bdict):
                continue
            if bdict.get("kind") == "Town":
                unbuilt_towns.append(sid)

        unbuilt_villages = [
            sid
            for sid, stype, _sname, _raw_blob in all_places
            if stype == "Village" and sid not in built_ids
        ]

        if not unbuilt_towns or not unbuilt_villages:
            print(
                "SKIP: build checks TR0..TR5, TR8..TR9 skipped "
                f"(unbuilt_towns={len(unbuilt_towns)}, unbuilt_villages={len(unbuilt_villages)})"
            )
        else:
            town = unbuilt_towns[0]
            village = unbuilt_villages[0]
            town_blob_row = _one(
                conn,
                "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob",
                {"id": town},
            )
            town_bdict = _parse_blob(town_blob_row[1] if town_blob_row else "")
            check(
                "TR0: copy has at least one Settlement with blob kind 'Town' and one Village with no Structure child",
                bool(town)
                and bool(village)
                and town_bdict.get("kind") == "Town"
                and not god.is_city(town_blob_row[0] if town_blob_row else "", town_bdict)
                and town not in built_ids
                and village not in built_ids,
                f"town={town} village={village}",
            )

            # --------------------------------------------------------------
            # TR1: raise_town(conn, town) builds structures and occupants
            # --------------------------------------------------------------
            print("\nTR1. raise_town(conn, town) builds charter structures and occupants")
            res_tr1 = god.raise_town(conn, town)
            town_structs = god.existing_structures(conn, town)
            has_res_tr1, has_non_res_tr1 = _structure_categories(town_structs)
            living_tr1 = _living_occupants_in_settlement_buildings(conn, town)
            check(
                "TR1: raise_town(conn, town) returns built True, creates Residential and non-Residential Structures, and populates living Characters",
                isinstance(res_tr1, dict)
                and res_tr1.get("built") is True
                and len(town_structs) > 0
                and has_res_tr1
                and has_non_res_tr1
                and living_tr1 >= 1,
                f"res={res_tr1} structs={len(town_structs)} res_cat={has_res_tr1} non_res_cat={has_non_res_tr1} living={living_tr1}",
            )

            # --------------------------------------------------------------
            # TR2: load_cached_layout(town) links valid structure_ids
            # --------------------------------------------------------------
            print("\nTR2. load_cached_layout(town) has linked structure_ids matching the town's Structures")
            cached_tr2 = god.load_cached_layout(town)
            slots_tr2 = (cached_tr2 or {}).get("buildings") or []
            linked_ids_tr2 = [
                s.get("structure_id") for s in slots_tr2 if s.get("structure_id")
            ]
            town_struct_ids = {s["id"] for s in town_structs}
            check(
                "TR2: cached layout has at least one slot with a structure_id and every linked structure_id belongs to the town",
                isinstance(cached_tr2, dict)
                and len(linked_ids_tr2) >= 1
                and all(sid in town_struct_ids for sid in linked_ids_tr2),
                f"linked={len(linked_ids_tr2)} town_structs={len(town_struct_ids)}",
            )

            # --------------------------------------------------------------
            # TR3: at least one working Structure of the town has a non-empty title
            # --------------------------------------------------------------
            print("\nTR3. working Structure titles on the raised town")
            title_rows_tr3 = _rows(
                conn,
                "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' "
                "RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
                {"id": town},
            )
            working_titles_tr3 = [
                str(btitle or "").strip()
                for _bid, raw_blob, btitle in title_rows_tr3
                if str(_parse_blob(raw_blob).get("charter_category") or "").strip()
                != "Residential"
                and str(btitle or "").strip()
            ]
            check(
                "TR3: at least one working Structure of the town has a non-empty title",
                len(working_titles_tr3) >= 1,
                f"titled_working={len(working_titles_tr3)} sample={working_titles_tr3[:3]}",
            )

            # --------------------------------------------------------------
            # TR4: second raise_town(conn, town) is a no-op (built False, counts unchanged)
            # --------------------------------------------------------------
            print("\nTR4. idempotence of a second raise_town(conn, town)")
            structs_before_tr4 = _one(
                conn,
                "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
            )[0]
            chars_before_tr4 = _one(
                conn, "MATCH (c:Character) RETURN count(c)"
            )[0]
            res_tr4 = god.raise_town(conn, town)
            structs_after_tr4 = _one(
                conn,
                "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
            )[0]
            chars_after_tr4 = _one(
                conn, "MATCH (c:Character) RETURN count(c)"
            )[0]
            check(
                "TR4: second raise_town(conn, town) returns built False and leaves total Structure and Character counts unchanged",
                isinstance(res_tr4, dict)
                and res_tr4.get("built") is False
                and structs_after_tr4 == structs_before_tr4
                and chars_after_tr4 == chars_before_tr4,
                f"res={res_tr4} structs={structs_before_tr4}->{structs_after_tr4} chars={chars_before_tr4}->{chars_after_tr4}",
            )

            # --------------------------------------------------------------
            # TR5: raise_town(conn, village) builds structures and occupants
            # --------------------------------------------------------------
            print("\nTR5. raise_town(conn, village) builds charter structures and occupants")
            res_tr5 = god.raise_town(conn, village)
            village_structs = god.existing_structures(conn, village)
            has_res_tr5, has_non_res_tr5 = _structure_categories(village_structs)
            living_tr5 = _living_occupants_in_settlement_buildings(conn, village)
            check(
                "TR5: raise_town(conn, village) returns built True, creates Residential and non-Residential Structures, and populates living Characters",
                isinstance(res_tr5, dict)
                and res_tr5.get("built") is True
                and len(village_structs) > 0
                and has_res_tr5
                and has_non_res_tr5
                and living_tr5 >= 1,
                f"res={res_tr5} structs={len(village_structs)} res_cat={has_res_tr5} non_res_cat={has_non_res_tr5} living={living_tr5}",
            )

        # ------------------------------------------------------------------
        # TR6: raise_town on a Settlement that already has Structures
        # ------------------------------------------------------------------
        print("\nTR6. raise_town on an already-built Settlement (seat county's town)")
        already_built_sid = (
            built_settlements[0] if built_settlements else (unbuilt_towns[0] if unbuilt_towns else None)
        )
        if already_built_sid:
            pre_tr6_town_structs = len(god.existing_structures(conn, already_built_sid))
            pre_tr6_total_structs = _one(
                conn,
                "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
            )[0]
            res_tr6 = god.raise_town(conn, already_built_sid)
            post_tr6_town_structs = len(god.existing_structures(conn, already_built_sid))
            post_tr6_total_structs = _one(
                conn,
                "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
            )[0]
            check(
                "TR6: raise_town on a Settlement that already has Structures returns built False and adds no Structure",
                pre_tr6_town_structs > 0
                and isinstance(res_tr6, dict)
                and res_tr6.get("built") is False
                and post_tr6_town_structs == pre_tr6_town_structs
                and post_tr6_total_structs == pre_tr6_total_structs,
                f"sid={already_built_sid} res={res_tr6} structs={pre_tr6_town_structs}->{post_tr6_town_structs}",
            )
        else:
            check(
                "TR6: raise_town on a Settlement that already has Structures returns built False and adds no Structure",
                False,
                "no Settlement with Structure children found",
            )

        # ------------------------------------------------------------------
        # TR7: raise_town on a County id and on a non-existent id
        # ------------------------------------------------------------------
        print("\nTR7. raise_town on a County id and a non-existent id")
        county_row = _one(
            conn,
            "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1",
        )
        county_id = county_row[0] if county_row else None
        missing_id = "loc_town_raise_probe_does_not_exist"
        pre_tr7_structs = _one(
            conn,
            "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
        )[0]
        res_tr7_county = god.raise_town(conn, county_id)
        res_tr7_missing = god.raise_town(conn, missing_id)
        post_tr7_structs = _one(
            conn,
            "MATCH (b:LocationNode) WHERE b.type = 'Structure' RETURN count(b)",
        )[0]
        check(
            "TR7: raise_town on a County id and on a non-existent id returns built False and raises nothing",
            bool(county_id)
            and isinstance(res_tr7_county, dict)
            and res_tr7_county.get("built") is False
            and res_tr7_county.get("structures") == 0
            and isinstance(res_tr7_missing, dict)
            and res_tr7_missing.get("built") is False
            and res_tr7_missing.get("structures") == 0
            and post_tr7_structs == pre_tr7_structs,
            f"county={res_tr7_county} missing={res_tr7_missing} structs={pre_tr7_structs}->{post_tr7_structs}",
        )

        if unbuilt_towns and unbuilt_villages:
            # --------------------------------------------------------------
            # TR8: world_raise endpoint on interior Structure/Room, on Fortification,
            #      and on a second unbuilt Village (seating its reeve in a Structure)
            # --------------------------------------------------------------
            print("\nTR8. world_raise endpoint behaviour across node types and reeve seating")
            struct_in_town = _one(
                conn,
                "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
                {"sid": town},
            )
            room_in_town = _one(
                conn,
                "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE b.type = 'Structure' AND r.type = 'Room' "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"sid": town},
            )
            fort_row = _one(
                conn,
                "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                "RETURN f.id ORDER BY f.id LIMIT 1",
            )
            struct_id_tr8 = struct_in_town[0] if struct_in_town else None
            room_id_tr8 = room_in_town[0] if room_in_town else None
            fort_id_tr8 = fort_row[0] if fort_row else None

            res_tr8_struct = (
                world_api.world_raise(struct_id_tr8) if struct_id_tr8 else None
            )
            res_tr8_room = (
                world_api.world_raise(room_id_tr8) if room_id_tr8 else None
            )
            res_tr8_fort = (
                world_api.world_raise(fort_id_tr8) if fort_id_tr8 else None
            )

            village2 = (
                unbuilt_villages[1]
                if len(unbuilt_villages) > 1
                else _mint_unbuilt_village(conn, "v2")
            )
            # Ensure a reeve exists on the bare village node before world_raise
            # (already true on a booted world; ensures seat_stamped is exercised on raw worlds too).
            reeves.reeve_of(conn, village2, create=True)
            res_tr8_v2 = world_api.world_raise(village2)
            _r8, _n8 = res_tr8_v2, 0
            _built8 = bool(isinstance(_r8, dict) and _r8.get("built"))
            while isinstance(_r8, dict) and _r8.get("ok") and not _r8.get("done") and _n8 < 300:
                _r8 = world_api.world_raise(village2)   # (2026-11-10) ~3 s of the build a request
                _built8 = _built8 or bool(_r8.get("built"))
                _n8 += 1
            # the layout is drawn in a step of its own, so "built" may come on a later request
            if isinstance(res_tr8_v2, dict):
                res_tr8_v2 = dict(res_tr8_v2, built=_built8)
            v2_structs = god.existing_structures(conn, village2)
            v2_struct_ids = {s["id"] for s in v2_structs}
            v2_head = reeves.reeve_of(conn, village2, create=False)
            v2_head_loc_row = (
                _one(
                    conn,
                    "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
                    {"cid": v2_head},
                )
                if v2_head
                else None
            )
            v2_head_loc_id = v2_head_loc_row[0] if v2_head_loc_row else None
            v2_head_loc_type = v2_head_loc_row[1] if v2_head_loc_row else None

            check(
                "TR8: world_raise on Structure/Room answers for the town (built False), on Fortification returns built False with empty settlement_id, and on a second unbuilt Village builds Structures and seats its reeve in a Structure",
                isinstance(res_tr8_struct, dict)
                and res_tr8_struct.get("ok") is True
                and res_tr8_struct.get("settlement_id") == town
                and res_tr8_struct.get("built") is False
                and isinstance(res_tr8_room, dict)
                and res_tr8_room.get("ok") is True
                and res_tr8_room.get("settlement_id") == town
                and res_tr8_room.get("built") is False
                and isinstance(res_tr8_fort, dict)
                and res_tr8_fort.get("ok") is True
                and res_tr8_fort.get("built") is False
                and res_tr8_fort.get("settlement_id") == ""
                and isinstance(res_tr8_v2, dict)
                and res_tr8_v2.get("ok") is True
                and res_tr8_v2.get("built") is True
                and res_tr8_v2.get("settlement_id") == village2
                and len(v2_structs) > 0
                and bool(v2_head)
                and v2_head_loc_id in v2_struct_ids
                and v2_head_loc_id != village2
                and v2_head_loc_type == "Structure",
                f"struct={res_tr8_struct} room={res_tr8_room} fort={res_tr8_fort} v2={res_tr8_v2} head={v2_head} loc={v2_head_loc_row}",
            )

            # --------------------------------------------------------------
            # TR9: world_raise catches build failure when _ensure_charter_layout raises
            # --------------------------------------------------------------
            print("\nTR9. world_raise returns ok False without raising when _ensure_charter_layout fails")
            place3 = (
                unbuilt_villages[2]
                if len(unbuilt_villages) > 2
                else (
                    unbuilt_towns[1]
                    if len(unbuilt_towns) > 1
                    else _mint_unbuilt_village(conn, "v3")
                )
            )
            orig_ecl = god._materialize_structures

            def _boom_charter_layout(*_args, **_kwargs):
                raise RuntimeError("simulated _ensure_charter_layout failure")

            god._materialize_structures = _boom_charter_layout
            tr9_exc = None
            res_tr9 = None
            try:
                res_tr9 = world_api.world_raise(place3)
                if isinstance(res_tr9, dict) and res_tr9.get("ok") and not res_tr9.get("done"):
                    # the first request only drew the layout; the build is the next one
                    res_tr9 = world_api.world_raise(place3)
            except Exception as exc:
                tr9_exc = exc
            finally:
                god._materialize_structures = orig_ecl

            check(
                "TR9: world_raise catches _ensure_charter_layout failure and returns ok False (built False, settlement_id set) without raising",
                tr9_exc is None
                and isinstance(res_tr9, dict)
                and res_tr9.get("ok") is False
                and res_tr9.get("built") is False
                and res_tr9.get("settlement_id") == place3
                and len(god.existing_structures(conn, place3)) == 0,
                f"exc={tr9_exc} res={res_tr9}",
            )

            # --------------------------------------------------------------
            # TR11 (orchestrator, review 2026-11-10): IN STEPS, AND RESUMABLE.
            # A budget of nothing lays the charter (buildings and rooms) and
            # peoples nobody: built True, done False, buildings standing empty.
            # Asking again with a small budget goes on where it stopped, never
            # lays the charter twice, and ends done with people in the houses.
            # --------------------------------------------------------------
            print("\nTR11. raise_town in steps: charter first, people after, resumable")
            step_place = (unbuilt_towns[1] if len(unbuilt_towns) > 1
                          else (unbuilt_villages[4] if len(unbuilt_villages) > 4
                                else _mint_unbuilt_village(conn, "v11")))
            s0 = god.raise_town(conn, step_place, budget_s=0.0)
            drew_first = not s0.get("built") and not s0.get("done")
            if drew_first:
                # a place with no layout yet draws it as a step of its own
                s0 = god.raise_town(conn, step_place, budget_s=0.0)
            n_struct0 = len(god.existing_structures(conn, step_place))
            empty0 = len(god._unpeopled_structures(conn, step_place))
            steps, built_again, last = 0, False, s0
            while not last.get("done") and steps < 400:
                last = god.raise_town(conn, step_place, budget_s=0.5)
                built_again = built_again or bool(last.get("built"))
                steps += 1
            n_struct1 = len(god.existing_structures(conn, step_place))
            people11 = _one(
                conn,
                "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.type = 'Structure' RETURN count(c)", {"id": step_place})
            check(
                "TR11: a zero budget lays the charter and peoples nobody (built, not done, every building empty)",
                s0.get("built") is True and s0.get("done") is False
                and n_struct0 > 0 and empty0 == n_struct0 and int(s0.get("left") or 0) == n_struct0,
                f"s0={s0} structures={n_struct0} empty={empty0}",
            )
            check(
                "TR11: asking again finishes it without laying the charter twice",
                last.get("done") is True and steps >= 1 and not built_again
                and n_struct1 == n_struct0 and int((people11 or [0])[0] or 0) > 0,
                f"steps={steps} last={last} structures {n_struct0}->{n_struct1} people={people11}",
            )

            # --------------------------------------------------------------
            # TR12 (orchestrator, review 2026-11-10): A STRAY LOT DOES NOT COUNT.
            # A place where one lot was raised on a click (or an inn for a
            # halt: lodging.materialise_halt) used to be skipped for good,
            # because it "had a Structure". It is still raised, and the lot
            # that stood there keeps its building.
            # --------------------------------------------------------------
            print("\nTR12. a place with one clicked lot is still raised, and keeps that lot")
            stray_place = (unbuilt_villages[3] if len(unbuilt_villages) > 3
                           else _mint_unbuilt_village(conn, "v12"))
            lay12, _g12 = god.ensure_layout_geometry(conn, stray_place)
            lot12 = next((i for i, sl in enumerate(lay12.get("buildings", []))
                          if not sl.get("structure_id")
                          and sl.get("shape") not in god.NON_ENTERABLE_SHAPES), None)
            stray_sid = None
            if lot12 is not None:
                stray_sid, _gen12 = god.materialize_single_lot(conn, stray_place, lot12)
            before12 = god.existing_structures(conn, stray_place)
            not_charter = not god._charter_built(before12)
            r12 = god.raise_town(conn, stray_place)
            after12 = god.existing_structures(conn, stray_place)
            lay12b = god.load_cached_layout(stray_place) or {}
            slot12 = (lay12b.get("buildings") or [])[lot12] if lot12 is not None else {}
            check(
                "TR12: one clicked lot is not a charter; the place is raised around it and the lot keeps its building",
                stray_sid is not None and len(before12) == 1 and not_charter
                and r12.get("built") is True and r12.get("done") is True
                and len(after12) > 1 and god._charter_built(after12)
                and stray_sid in {st["id"] for st in after12}
                and slot12.get("structure_id") == stray_sid
                and len({sl.get("structure_id") for sl in lay12b.get("buildings", []) if sl.get("structure_id")})
                == sum(1 for sl in lay12b.get("buildings", []) if sl.get("structure_id")),
                f"stray={stray_sid} before={len(before12)} r={r12} after={len(after12)}",
            )
            r12b = god.raise_town(conn, stray_place)
            check(
                "TR12: a second raise lays nothing more",
                r12b.get("built") is False and len(god.existing_structures(conn, stray_place)) == len(after12),
                f"r={r12b}",
            )

            # TR10: the town's cast (reeves.town_cast): its head first, then the
            # keepers of its inns and taverns; living, distinct, at most `limit`.
            print("\nTR10. the raised town's cast: its head, then its innkeepers")
            from db import reeves as _rv
            head10 = _rv.reeve_of(conn, town, create=True)
            cast10 = _rv.town_cast(conn, town, limit=4)
            ids10 = [c[0] for c in cast10]
            alive10 = True
            for cid10 in ids10:
                r10 = _one(conn, "MATCH (c:Character {id: $id}) "
                                 "RETURN coalesce(c.is_dead, false)", {"id": cid10})
                alive10 = alive10 and bool(r10) and not bool(r10[0])
            check(
                "TR10: town_cast gives the head first, then keepers of venue houses; living, distinct, at most 4",
                bool(head10) and bool(cast10) and cast10[0][0] == head10
                and cast10[0][2] == town
                and len(ids10) == len(set(ids10)) and len(ids10) <= 4 and alive10
                and all(c[2] != town for c in cast10[1:]),
                f"head={head10} cast={cast10}",
            )
            check(
                "TR10: town_cast(limit=1) is the head alone; a place with no head and no venue gives []",
                [c[0] for c in _rv.town_cast(conn, town, limit=1)] == [head10]
                and _rv.town_cast(conn, "loc_no_such_place_tr10") == [],
                "",
            )
            # queue_town_cast never raises; with no model (the probes) it queues nobody.
            q10 = _rv.queue_town_cast(conn, town)
            check("TR10: queue_town_cast answers a count and does not raise",
                  isinstance(q10, int) and 0 <= q10 <= 4, f"queued={q10}")
    finally:
        world_api._conn = prev_wa_conn


def main():
    print("=== town_raise probe ===")
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
