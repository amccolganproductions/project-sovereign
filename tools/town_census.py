"""town_census.py - MEASURE what a town is in a world, and what building it costs.

    <main venv python> tools/town_census.py <path-to-a-COPY-of-a-world-dir> [--out census.json]

The directory must hold world.kuzu (and the world's assets/tier3 layout cache).
It must be a COPY: opening a Kuzu database read-write mutates it (Kuzu law 7),
and Part 2 BUILDS a town into it. The tool refuses any path inside a
backend/worlds/ directory of any checkout.

Part 1 - the state as found, for the player's seat county: every Settlement
         and Village (structures, rooms, people, written vs thin, the layout's
         Market slot, the Town Hall slot, kin between the castle and the town).
Part 2 - the cost: time generate_on_demand.ensure_settlement_layout on the seat
         town (the full build), re-census it, and time materialize_single_lot
         on 10 lots of another town. Disk size before / after.

The results are merged into --out under the world's directory name.
It changes no game code: it imports the game's modules from the checkout this
file sits in, and opens the copy the way the game does (the Kuzu statement
cache, auto_checkpoint off - backend/db/probe_site/sitecustomize.py).
"""
import argparse
import datetime
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(os.path.dirname(HERE), "backend")


def _norm(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _inside_a_worlds_dir(p):
    parts = _norm(p).split(os.sep)
    for i in range(len(parts) - 1):
        if parts[i] == "backend" and parts[i + 1] == "worlds":
            return True
    return False


def _size(path):
    tot = 0
    for suffix in ("", ".wal"):
        f = path + suffix
        if os.path.isfile(f):
            tot += os.path.getsize(f)
    return tot


# ---------------------------------------------------------------- query helpers
def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def jload(s):
    try:
        v = json.loads(s) if s else {}
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def descendants(conn, root_ids, max_depth=8):
    """{id: type} of everything reachable from root_ids down CONTAINS (BFS in
    Python - no *0.. paths), roots excluded."""
    seen = {}
    frontier = list(root_ids)
    for _ in range(max_depth):
        if not frontier:
            break
        nxt = []
        for p, cid, ctype in rows(
                conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                      "WHERE p.id IN $ids RETURN p.id, c.id, c.type", {"ids": frontier}):
            if cid not in seen:
                seen[cid] = ctype
                nxt.append(cid)
        frontier = nxt
    return seen


def age_of(dob, today):
    if dob is None or today is None:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if isinstance(today, datetime.datetime):
        today = today.date()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def people_in(conn, loc_ids, today, adult_age):
    """Characters whose LOCATED_IN edge points at any of loc_ids, with the
    per-soul facts the census counts."""
    out = {}
    if not loc_ids:
        return out
    for cid, lid, ph, dob, gold, nvis, tier in rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                  "RETURN c.id, l.id, c.is_placeholder, c.dob, c.gold, "
                  "size(c.visible_traits), c.enrich_tier ORDER BY c.id, l.id",
            {"ids": list(loc_ids)}):
        age = age_of(dob, today)
        out[cid] = {"loc": lid, "placeholder": bool(ph), "age": age,
                    "adult": (age is None) or age >= adult_age,
                    "gold": gold or 0, "vis": nvis or 0, "tier": tier}
    return out


def sleepers(conn, cids):
    if not cids:
        return set()
    try:
        return {r[0] for r in rows(
            conn, "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) WHERE c.id IN $ids "
                  "RETURN DISTINCT c.id", {"ids": list(cids)})}
    except Exception as ex:
        return {"__error__": str(ex)}


# ---------------------------------------------------------------- the census
def layout_report(conn, sid, structs, load_cached_layout):
    """What the cached layout json says: slots, linked slots, the Market slot,
    the Town Hall slot. structs = {structure id: (name, blob)}."""
    lay = load_cached_layout(sid)
    if lay is None:
        return {"cached": False}
    bl = lay.get("buildings", [])
    linked = [(i, b) for i, b in enumerate(bl) if b.get("structure_id")]
    by_sid = {}
    for i, b in linked:
        by_sid.setdefault(b["structure_id"], []).append(i)

    def describe(i, b):
        st = structs.get(b.get("structure_id"))
        return {"slot_index": i, "slot_name": b.get("name"), "slot_shape": b.get("shape"),
                "structure_id": b.get("structure_id") or "",
                "structure_exists": st is not None,
                "structure_name": st[0] if st else None,
                "structure_subcategory": (st[1].get("charter_subcategory") if st else None),
                "structure_category": (st[1].get("charter_category") if st else None),
                "slots_sharing_this_structure": by_sid.get(b.get("structure_id"), [])}

    market_slots = [describe(i, b) for i, b in enumerate(bl)
                    if b.get("name") == "Market"
                    or (structs.get(b.get("structure_id")) or ("", {}))[1].get("charter_subcategory") == "Market"]
    hall_slots = []
    for i, b in linked:
        st = structs.get(b["structure_id"])
        if not st:
            continue
        label = f"{st[0]} {st[1].get('charter_subcategory') or ''}"
        if "Town Hall" in label or "City Hall" in label or "Registry" in label:
            hall_slots.append(describe(i, b))
    names = {}
    for b in bl:
        names[b.get("name")] = names.get(b.get("name"), 0) + 1
    return {"cached": True, "slots": len(bl), "slots_linked": len(linked),
            "slot_names": dict(sorted(names.items())),
            "market_slots": market_slots, "town_hall_slots": hall_slots,
            "structures_linked_by_more_than_one_slot":
                {k: v for k, v in by_sid.items() if len(v) > 1}}


def census_settlement(conn, sid, seat_fort, today, adult_age, load_cached_layout):
    name, typ, blob = one(conn, "MATCH (s:LocationNode {id: $i}) RETURN s.name, s.type, s.blob", {"i": sid})
    b = jload(blob)
    rep = {"id": sid, "name": name, "type": typ, "blob_kind": b.get("kind"),
           "blob_seat": b.get("seat"), "blob_keys": sorted(b.keys())}

    # structures and rooms: everything below the settlement over CONTAINS
    below = descendants(conn, [sid])
    struct_ids = [i for i, t in below.items() if t == "Structure"]
    structs = {}
    for bid, nm, bb in rows(conn, "MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(b:LocationNode) "
                                  "WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id", {"i": sid}):
        structs[bid] = (nm, jload(bb))
    below_types = {}
    for t in below.values():
        below_types[t] = below_types.get(t, 0) + 1
    rep["structures"] = len(structs)
    rep["structures_deeper_than_direct_children"] = len(struct_ids) - len(structs)
    rep["rooms"] = below_types.get("Room", 0)
    rep["descendant_types"] = dict(sorted(below_types.items()))
    cats, subs = {}, {}
    for _, (nm, bb) in structs.items():
        cats[bb.get("charter_category") or ""] = cats.get(bb.get("charter_category") or "", 0) + 1
        subs[bb.get("charter_subcategory") or ""] = subs.get(bb.get("charter_subcategory") or "", 0) + 1
    rep["structures_by_category"] = dict(sorted(cats.items()))
    rep["structures_by_subcategory"] = dict(sorted(subs.items()))

    # people: on the node, in a structure / room
    inside = people_in(conn, list(below.keys()), today, adult_age)
    on_node = people_in(conn, [sid], today, adult_age)
    allp = dict(inside)
    allp.update(on_node)
    slp = sleepers(conn, list(allp.keys()))
    rep["sleeps_at_error"] = next(iter(slp)) if "__error__" in slp else None
    slp = {x for x in slp if x != "__error__"}

    def split(d):
        return {"total": len(d),
                "written": sum(1 for v in d.values() if not v["placeholder"]),
                "thin_placeholder": sum(1 for v in d.values() if v["placeholder"]),
                "adults": sum(1 for v in d.values() if v["adult"]),
                "children": sum(1 for v in d.values() if not v["adult"])}
    rep["characters_on_settlement_node"] = split(on_node)
    rep["characters_in_structures_or_rooms"] = split(inside)
    rep["characters_all"] = split(allp)
    rep["characters_all"]["with_sleeps_at"] = sum(1 for c in allp if c in slp)
    rep["characters_all"]["with_visible_traits"] = sum(1 for v in allp.values() if v["vis"] > 0)
    rep["characters_all"]["with_gold_gt_0"] = sum(1 for v in allp.values() if v["gold"] > 0)
    tiers = {}
    for v in allp.values():
        tiers[str(v["tier"])] = tiers.get(str(v["tier"]), 0) + 1
    rep["characters_all"]["by_enrich_tier"] = dict(sorted(tiers.items()))

    # occupied structures by category / subcategory
    occupied_struct = {}
    room_owner = {}
    for rid, t in below.items():
        pass
    # map each below-node to its structure: walk down from each structure
    owner = {s: s for s in structs}
    frontier = list(structs.keys())
    for _ in range(8):
        if not frontier:
            break
        nxt = []
        for p, cid in rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                                 "WHERE p.id IN $ids RETURN p.id, c.id", {"ids": frontier}):
            if cid not in owner:
                owner[cid] = owner.get(p, p)
                nxt.append(cid)
        frontier = nxt
    for cid, v in inside.items():
        s = owner.get(v["loc"])
        if s:
            occupied_struct.setdefault(s, 0)
            occupied_struct[s] += 1
    occ_cat, occ_sub = {}, {}
    for s, n in occupied_struct.items():
        bb = structs[s][1]
        occ_cat[bb.get("charter_category") or ""] = occ_cat.get(bb.get("charter_category") or "", 0) + 1
        occ_sub[bb.get("charter_subcategory") or ""] = occ_sub.get(bb.get("charter_subcategory") or "", 0) + 1
    rep["structures_with_a_resident_by_category"] = dict(sorted(occ_cat.items()))
    rep["structures_with_a_resident_by_subcategory"] = dict(sorted(occ_sub.items()))
    rep["structures_with_a_resident"] = len(occupied_struct)

    rep["layout"] = layout_report(conn, sid, structs, load_cached_layout)

    # kin between the castle's people and this settlement's people
    kin = {"seat_fort": seat_fort}
    if seat_fort:
        castle_nodes = descendants(conn, [seat_fort])
        castle_nodes[seat_fort] = "Fortification"
        castle = people_in(conn, list(castle_nodes.keys()), today, adult_age)
        town = set(allp.keys())
        pairs = set()
        if town and castle:
            tl = list(town)
            for q in ("MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) WHERE a.id IN $t OR b.id IN $t RETURN a.id, b.id",
                      "MATCH (a:Character)-[:IS_CHILD_OF]->(b:Character) WHERE a.id IN $t OR b.id IN $t RETURN a.id, b.id",
                      "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) WHERE a.id IN $t OR b.id IN $t RETURN a.id, b.id"):
                for a, bb in rows(conn, q, {"t": tl}):
                    if (a in town and bb in castle) or (bb in town and a in castle):
                        pairs.add((min(a, bb), max(a, bb), q.split("[:")[1].split("]")[0]))
        castle_souls = {x for p in pairs for x in p[:2] if x in castle}
        town_souls = {x for p in pairs for x in p[:2] if x in town}
        kin.update({"castle_souls_located": len(castle), "castle_souls_with_kin_in_town": len(castle_souls),
                    "town_souls_with_kin_in_castle": len(town_souls), "kin_pairs": len(pairs)})
    rep["kin_to_castle"] = kin
    return rep


def table_counts(conn):
    """Row count of every node and rel table, to diff nodes/edges created."""
    out = {}
    for _id, name, typ, *_ in rows(conn, "CALL show_tables() RETURN *"):
        try:
            if typ == "NODE":
                out[name] = rows(conn, f"MATCH (n:{name}) RETURN count(*)")[0][0]
            elif typ == "REL":
                out[name] = rows(conn, f"MATCH ()-[r:{name}]->() RETURN count(*)")[0][0]
        except Exception as ex:
            out[name] = f"error: {ex}"
    return out


def diff_counts(a, b):
    return {k: b[k] - a.get(k, 0) for k in b
            if isinstance(b[k], int) and isinstance(a.get(k, 0), int) and b[k] != a.get(k, 0)}


def brief(rep):
    c = rep["characters_all"]
    return {"structures": rep["structures"], "rooms": rep["rooms"], "characters": c["total"],
            "written": c["written"], "thin": c["thin_placeholder"],
            "slots": (rep["layout"] or {}).get("slots"), "slots_linked": (rep["layout"] or {}).get("slots_linked")}


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("world_dir")
    ap.add_argument("--out", default=None, help="json file to merge the result into")
    ap.add_argument("--no-part2", action="store_true")
    ap.add_argument("--lots", type=int, default=10)
    a = ap.parse_args()

    wd = os.path.abspath(a.world_dir)
    db_path = os.path.join(wd, "world.kuzu")
    if _inside_a_worlds_dir(wd):
        sys.exit("REFUSED: %s is inside a backend/worlds/ directory. Pass a COPY." % wd)
    if not os.path.isfile(db_path):
        sys.exit("no world.kuzu in %s" % wd)

    # The game's world-aware paths decide ONCE at import: point them at the copy
    # before anything from backend/ is imported.
    os.environ["SOVEREIGN_WORLD_DIR"] = wd
    sys.path.insert(0, BACKEND)
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()           # prepared-statement reuse + auto_checkpoint=False
    import kuzu
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import schema
    schema.ensure_migrations(conn)
    from db import generate_on_demand as god
    from db import ages
    from db import world_paths
    assert _norm(world_paths.tier3_dir()).startswith(_norm(wd)), world_paths.tier3_dir()

    result = {"world_dir_name": os.path.basename(wd.rstrip("\\/")), "tool_checkout": os.path.dirname(HERE),
              "measured_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "tier3_dir": world_paths.tier3_dir()}
    result["disk_bytes_before"] = _size(db_path)

    today = (one(conn, "MATCH (g:GameState) RETURN g.current_date") or [None])[0]
    result["game_date"] = str(today)
    pid, pname = one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id")
    result["player"] = {"id": pid, "name": pname}
    ploc = one(conn, "MATCH (c:Character {id: $i})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.name, l.type", {"i": pid})
    result["player"]["located_in"] = ploc

    try:
        from db import calendar_view
        seat = calendar_view._seat(conn, pid)
    except Exception as ex:
        seat = {"fort_id": "", "fort_name": "", "county_id": "", "error": str(ex)}
    result["seat"] = seat
    county_id, fort_id = seat.get("county_id"), seat.get("fort_id")
    if not county_id:
        sys.exit("could not resolve the player's seat county: %r" % (seat,))
    cname = one(conn, "MATCH (c:LocationNode {id: $i}) RETURN c.name, c.type", {"i": county_id})
    result["seat"]["county_name"] = cname[0]

    places = rows(conn, "MATCH (co:LocationNode {id: $i})-[:CONTAINS]->(s:LocationNode) "
                        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.type ORDER BY s.type, s.id",
                  {"i": county_id})
    result["county_places"] = [{"id": p[0], "name": p[1], "type": p[2]} for p in places]
    settlements = [p for p in places if p[2] == "Settlement"]
    villages = [p for p in places if p[2] == "Village"]
    adult_age = ages.ADULT_AGE

    def cen(sid):
        return census_settlement(conn, sid, fort_id, today, adult_age, god.load_cached_layout)

    # ------------------------------------------------------------ Part 1
    part1 = {}
    for sid, nm, typ in places:
        t0 = time.perf_counter()
        part1[sid] = cen(sid)
        part1[sid]["census_seconds"] = round(time.perf_counter() - t0, 3)
        print("[part1] %s (%s): %s" % (nm, typ, brief(part1[sid])), flush=True)
    result["part1_as_found"] = part1

    # ------------------------------------------------------------ Part 2
    if not a.no_part2 and settlements:
        # THE SEAT TOWN = the Settlement whose blob says seat (a county can hold several
        # Settlements and ORDER BY id does not put the seat first); else the first.
        flagged = [p for p in settlements if part1[p[0]].get("blob_seat")]
        seat_town = flagged[0] if flagged else settlements[0]
        result["seat_town_resolved_by"] = "blob.seat" if flagged else "first Settlement by id (no blob.seat)"
        settlements = [seat_town] + [p for p in settlements if p[0] != seat_town[0]]
        sid = seat_town[0]
        before = part1[sid]
        counts0 = table_counts(conn)
        pending = None
        lay = god.load_cached_layout(sid)
        if lay is not None:
            pending = sum(1 for s in lay.get("buildings", []) if not s.get("structure_id")
                          and s.get("shape") not in god.NON_ENTERABLE_SHAPES)
        t0 = time.perf_counter()
        layout_dict, generated = god.ensure_settlement_layout(conn, sid)
        secs = time.perf_counter() - t0
        counts1 = table_counts(conn)
        after = cen(sid)
        slots = len(layout_dict.get("buildings", []))
        newly = after["structures"] - before["structures"]
        delta = diff_counts(counts0, counts1)
        p2 = {"settlement": {"id": sid, "name": seat_town[1]},
              "ensure_settlement_layout_returned_generated": generated,
              "seconds": round(secs, 3), "layout_slots": slots,
              "lots_pending_enterable_before": pending, "structures_created": newly,
              "seconds_per_structure_created": round(secs / newly, 4) if newly else None,
              "seconds_per_layout_slot": round(secs / slots, 4) if slots else None,
              "rows_created_by_table": delta,
              "nodes_created": sum(v for k, v in delta.items() if k in
                                   {t for t, n in [(r[1], r[2]) for r in rows(conn, "CALL show_tables() RETURN *")] if n == "NODE"}),
              "edges_created": sum(v for k, v in delta.items() if k in
                                   {t for t, n in [(r[1], r[2]) for r in rows(conn, "CALL show_tables() RETURN *")] if n == "REL"}),
              "before": brief(before), "after": brief(after), "census_after": after,
              "disk_bytes_after_build_db_open": _size(db_path)}
        result["part2_full_build"] = p2
        print("[part2] full build %s: %.2fs, %d structures, before %s after %s" %
              (seat_town[1], secs, newly, brief(before), brief(after)), flush=True)

        # the single-lot path, on a DIFFERENT town (a second Settlement in the county, else the
        # next county's) - a county holds one Settlement by construction, so this is usual.
        other = settlements[1] if len(settlements) > 1 else None
        where = "second settlement in the seat county"
        if other is None:
            r = rows(conn, "MATCH (co:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                           "WHERE co.type = 'County' AND co.id <> $c AND s.type = 'Settlement' "
                           "RETURN s.id, s.name, s.type ORDER BY s.id", {"c": county_id})
            other = r[0] if r else None
            where = "the first Settlement of ANOTHER county (the seat county has only one)"
        if other:
            osid = other[0]
            geo = god.ensure_layout_geometry(conn, osid)[0]
            elig = [i for i, s in enumerate(geo["buildings"])
                    if not s.get("structure_id") and s.get("shape") not in god.NON_ENTERABLE_SHAPES]
            step = max(1, len(elig) // a.lots)
            pick = elig[::step][:a.lots]
            ob = cen(osid)
            times, made = [], []
            counts_s0 = table_counts(conn)
            for li in pick:
                t0 = time.perf_counter()
                st, gen = god.materialize_single_lot(conn, osid, li)
                dt = time.perf_counter() - t0
                times.append(dt)
                made.append({"lot_index": li, "slot_name": geo["buildings"][li]["name"],
                             "generated": gen, "seconds": round(dt, 4)})
            counts_s1 = table_counts(conn)
            oa = cen(osid)
            result["part2_single_lot"] = {
                "settlement": {"id": osid, "name": other[1]}, "where": where,
                "layout_slots": len(geo["buildings"]), "lots_timed": len(times),
                "min_s": round(min(times), 4) if times else None,
                "median_s": round(statistics.median(times), 4) if times else None,
                "max_s": round(max(times), 4) if times else None,
                "per_lot": made, "rows_created_by_table": diff_counts(counts_s0, counts_s1),
                "before": brief(ob), "after": brief(oa)}
            print("[part2] single lot %s: n=%d min %.3f med %.3f max %.3f" %
                  (other[1], len(times), min(times or [0]), statistics.median(times or [0]), max(times or [0])), flush=True)

    # village already censused in Part 1 (villages[0] is the one reported in the table)
    result["village_reported"] = villages[0][0] if villages else None

    # ------------------------------------------------------------ close, size, write
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass
    result["disk_bytes_after_close"] = _size(db_path)

    if a.out:
        merged = {}
        if os.path.isfile(a.out):
            with open(a.out, "r", encoding="utf-8") as f:
                merged = json.load(f)
        merged[result["world_dir_name"]] = result
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(merged, f, indent=2, default=str)
        print("wrote", a.out)
    else:
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
