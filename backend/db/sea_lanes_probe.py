"""Commodities Wave 3 — Phase A2 probe (db/sea_lanes_probe.py).

Verifies on a world copy:
  1. `ports(conn)` finds Town/City `Settlement` nodes within `PORT_REACH = 25`
     units of a county-bordering `Sea` polygon exterior (never `Village`, never
     requiring `Docks`, and not gated by `blob.has_sea`); prints the world's
     port count and asserts `ports > 0` on coastal worlds.
  2. Every port's county `BORDERS` at least one true `LocationNode` with
     `type = 'Sea'`, and every sea in `port["seas"]` is a true `Sea` node.
  3. No lake-only county is a port county, and no `'Lake'` node appears in
     ports, components, coast_counties, or cove_seas.
  4. `component_of(conn, sea_id)` and `same_waters(conn, sid_a, sid_b)` agree
     with the connected components of the `Sea`–`Sea` `BORDERS` graph.
  5. `itinerary(conn, src_sid, dst_sid)` exists between two ports of one
     component and not across components; every inner path node is a `Sea`;
     `riding_minutes > 0`; and its shape moves cleanly through
     `journey_runtime.advance_party`, `position_model.road_position`,
     `position_model.road_point_at`, and `rider_fog.path_ahead`.
  6. `edge_sea`, `outland_itinerary`, `outland_return`, `coast_counties`, and
     `cove_seas` return valid, deterministic results.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe sea_lanes_probe --world northwatchmoor-81ea56
"""
import json
import math
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from shapely.geometry import Point, Polygon  # noqa: E402

import position_model as pm  # noqa: E402
from db import journey_runtime as jr  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import rider_fog as rf  # noqa: E402
from db import sea_lanes as sl  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def run(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    # Raw ground truth from Kuzu
    sea_rows = rows(
        "MATCH (s:LocationNode) WHERE s.type = 'Sea' "
        "RETURN s.id, s.x, s.y, s.polygon ORDER BY s.id"
    )
    true_seas = {r[0]: (float(r[1] or 0.0), float(r[2] or 0.0), r[3] or "") for r in sea_rows}
    lake_ids = {
        r[0]
        for r in rows("MATCH (l:LocationNode) WHERE l.type = 'Lake' RETURN l.id ORDER BY l.id")
    }
    village_ids = {
        r[0]
        for r in rows("MATCH (v:LocationNode) WHERE v.type = 'Village' RETURN v.id ORDER BY v.id")
    }
    county_sea_borders = {}
    for cid, sid in rows(
        "MATCH (c:LocationNode {type: 'County'})-[:BORDERS]-(s:LocationNode {type: 'Sea'}) "
        "RETURN c.id, s.id ORDER BY c.id, s.id"
    ):
        county_sea_borders.setdefault(cid, set()).add(sid)

    lake_counties = {
        r[0]
        for r in rows(
            "MATCH (c:LocationNode {type: 'County'})-[:BORDERS]-(l:LocationNode {type: 'Lake'}) "
            "RETURN DISTINCT c.id ORDER BY c.id"
        )
    }
    lake_only_counties = lake_counties - set(county_sea_borders)

    p_map = sl.ports(conn)
    pot_map = sl.potential_ports(conn)
    print(f"World port count: {len(p_map)} active of {len(pot_map)} potential (sea_counties={len(county_sea_borders)}, "
          f"true_seas={len(true_seas)}, lakes={len(lake_ids)})")

    if len(p_map) < 2 and len(county_sea_borders) < 2:
        print(f"SKIP: world has only {len(p_map)} port(s) and {len(county_sea_borders)} "
              "sea counties (old pre-coast world; supply a coastal world)")
        return

    check("1a world has ports (> 0)", len(p_map) > 0, f"ports={len(p_map)}")

    # 1b. Every port entry shape, rank, Village exclusion, and distance <= PORT_REACH
    # Scarcity v2.4: 1b means "could be a port", so it reads potential_ports (every coastal
    # Town/City); the active `ports` are the subset checked in 1c-1e.
    req_keys = {"county", "seas", "component", "x", "y", "rank", "dist", "active"}
    bad_shape = []
    for sid, info in sorted(pot_map.items()):
        if not req_keys.issubset(info.keys()):
            bad_shape.append(f"{sid}: missing keys {req_keys - set(info.keys())}")
        if sid in village_ids:
            bad_shape.append(f"{sid}: is a Village")
        if info.get("rank") not in ("Town", "City"):
            bad_shape.append(f"{sid}: bad rank {info.get('rank')}")
        d = float(info.get("dist", 999.0))
        if not (0.0 <= d <= sl.PORT_REACH + 1e-6):
            bad_shape.append(f"{sid}: dist={d} > PORT_REACH={sl.PORT_REACH}")
    check(
        "1b every potential port is a Town or City Settlement within PORT_REACH=25 of a Sea polygon",
        not bad_shape,
        "; ".join(bad_shape[:5]),
    )

    # 1c-1e (scarcity v2.4, F08): ports are the active subset - a City or a county with a built harbour
    check("1c ports is a subset of potential_ports, every City is a port, `active` agrees",
          set(p_map) <= set(pot_map)
          and all(sid in p_map for sid, i in pot_map.items() if i["rank"] == "City")
          and all(bool(i["active"]) == (sid in p_map) for sid, i in pot_map.items()),
          f"ports={len(p_map)} potential={len(pot_map)}")
    comp_counts = {}
    for sid, info in pot_map.items():
        e = comp_counts.setdefault(info["component"], [0, 0])
        e[0] += 1
        e[1] += 1 if sid in p_map else 0
    check("1d every sea with coastal settlements keeps >= min(2, its settlements) active ports",
          all(e[1] >= min(2, e[0]) for e in comp_counts.values()), str(comp_counts))
    idle = sorted(sid for sid in pot_map if sid not in p_map)
    if idle:
        sid_i = idle[0]
        cid_i = pot_map[sid_i]["county"]
        blob_i = json.loads(rows("MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": cid_i})[0][0] or "{}")
        blob_w = json.loads(json.dumps(blob_i))
        blob_w.setdefault("works", {}).setdefault("built", {})["harbour"] = {"condition": 100, "day_done": 1}
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b", {"c": cid_i, "b": json.dumps(blob_w)})
        stale = sid_i not in sl.ports(conn)          # the cache has not heard of it yet
        sl.invalidate(conn)
        fresh = sid_i in sl.ports(conn) and sl.potential_ports(conn)[sid_i]["active"]
        check("1e a finished harbour joins `ports` once the cache is invalidated (and not before)",
              stale and fresh, f"stale={stale} fresh={fresh}")
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b", {"c": cid_i, "b": json.dumps(blob_i)})
        sl.invalidate(conn)
        check("1f dropping the harbour flag and invalidating takes it out of `ports` again",
              sid_i not in sl.ports(conn) and sid_i in sl.potential_ports(conn))
    else:
        print("1e/1f skipped: every coastal settlement of this world is already an active port")

    # 2. Every port's county borders a true Sea; no Lake in port["seas"]
    bad_border = []
    for sid, info in sorted(p_map.items()):
        cid = info["county"]
        real_seas = county_sea_borders.get(cid, set())
        if not real_seas:
            bad_border.append(f"{sid}: county {cid} borders no true Sea")
        if set(info["seas"]) != real_seas:
            bad_border.append(f"{sid}: seas {info['seas']} != {sorted(real_seas)}")
        if any(s in lake_ids or s not in true_seas for s in info["seas"]):
            bad_border.append(f"{sid}: non-Sea in {info['seas']}")
        # Verify shapely distance against the county's Sea polygons
        pt = Point(info["x"], info["y"])
        measured = min(
            Polygon(json.loads(true_seas[s][2])[0]).exterior.distance(pt)
            for s in info["seas"]
            if true_seas[s][2]
        )
        if abs(measured - info["dist"]) > 1e-2:
            bad_border.append(f"{sid}: dist {info['dist']} != measured {measured:.4f}")
    check(
        "2 every port's county borders a true Sea and dist matches Sea polygon exterior",
        not bad_border,
        "; ".join(bad_border[:5]),
    )

    # 3. No lake-only county is a port county; Lake nodes never resolve as Sea
    port_counties = {info["county"] for info in p_map.values()}
    lake_in_ports = port_counties & lake_only_counties
    lake_comp_bad = [lid for lid in sorted(lake_ids) if sl.component_of(conn, lid) is not None]
    lake_coast_bad = [lid for lid in sorted(lake_ids) if sl.coast_counties(conn, lid)]
    check(
        "3 no lake county is a port and no Lake node has a sea component or coast_counties",
        not lake_in_ports and not lake_comp_bad and not lake_coast_bad,
        f"lake_in_ports={lake_in_ports}, lake_comp_bad={lake_comp_bad[:3]}",
    )

    # 4. component_of and coast_counties across all true Sea nodes
    comp_bad = []
    for sid in sorted(true_seas):
        comp = sl.component_of(conn, sid)
        if not comp or comp not in true_seas:
            comp_bad.append(f"{sid}: comp={comp}")
        cc = sl.coast_counties(conn, sid)
        expected_cc = sorted(c for c, sset in county_sea_borders.items() if sid in sset)
        if cc != expected_cc:
            comp_bad.append(f"{sid}: coast_counties {cc} != {expected_cc}")
    for s1, s2 in rows(
        "MATCH (a:LocationNode {type: 'Sea'})-[:BORDERS]-(b:LocationNode {type: 'Sea'}) "
        "RETURN a.id, b.id ORDER BY a.id, b.id"
    ):
        if sl.component_of(conn, s1) != sl.component_of(conn, s2):
            comp_bad.append(f"bordering seas {s1}, {s2} have different components")
    check(
        "4 component_of and coast_counties hold across all Sea nodes and BORDERS edges",
        not comp_bad,
        "; ".join(comp_bad[:5]),
    )

    # 5. Itinerary between two ports of one component
    by_comp = {}
    for sid, info in sorted(p_map.items()):
        by_comp.setdefault(info["component"], []).append(sid)

    same_pair = None
    for comp, sids in sorted(by_comp.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(sids) >= 2:
            # Pick two ports in different counties if possible so the route spans counties
            p0 = sids[0]
            p1 = next((s for s in sids[1:] if p_map[s]["county"] != p_map[p0]["county"]), sids[1])
            same_pair = (p0, p1)
            break

    check("5a found two ports in the same sea component", same_pair is not None)
    if same_pair is not None:
        src_sid, dst_sid = same_pair
        check(
            "5b same_waters is True for two ports in the same component",
            sl.same_waters(conn, src_sid, dst_sid) is True,
        )
        itin = sl.itinerary(conn, src_sid, dst_sid)
        check("5c itinerary exists between two ports of one component", itin is not None)
        if itin is not None:
            node_path = itin.get("node_path") or []
            sea_nodes = itin.get("sea_nodes") or []
            inner_nodes = node_path[1:-1]
            inner_all_sea = (
                len(inner_nodes) >= 1
                and inner_nodes == sea_nodes
                and all(n in true_seas and n not in lake_ids for n in inner_nodes)
            )
            # Check consecutive seas border each other in Kuzu
            sea_edges_ok = True
            for i in range(len(sea_nodes) - 1):
                u, v = sea_nodes[i], sea_nodes[i + 1]
                has_edge = rows(
                    "MATCH (a:LocationNode {id: $u})-[:BORDERS]-(b:LocationNode {id: $v}) "
                    "RETURN a.id ORDER BY a.id LIMIT 1",
                    {"u": u, "v": v},
                )
                if not has_edge:
                    sea_edges_ok = False
                    break
            check(
                "5d every inner path node is a true Sea and consecutive seas border each other",
                node_path[0] == src_sid
                and node_path[-1] == dst_sid
                and inner_all_sea
                and sea_edges_ok,
                f"node_path={node_path}",
            )
            mins = int(itin.get("riding_minutes") or 0)
            legs = itin.get("legs") or []
            check(
                "5e itinerary has riding_minutes > 0, by_sea=True, and valid legs ending in arrive",
                mins > 0
                and itin.get("by_sea") is True
                and len(legs) >= 1
                and legs[-1].get("stop", {}).get("type") == "arrive"
                and sl.itinerary(conn, src_sid, src_sid) is None,
                f"mins={mins}, legs={len(legs)}",
            )

            # Verify journey_runtime.advance_party and travellers payload helpers
            j_row = {
                "char_id": "ch_probe_shipmaster",
                "char_name": "Probe Shipmaster",
                "from": src_sid,
                "to": dst_sid,
                "path": itin["path"],
                "minutes_total": itin["riding_minutes"],
                "minutes_done": 0,
                "is_player": False,
                "v": 2,
                "kind": "cog_run",
                "public": True,
                "by_sea": True,
                "sea_nodes": itin["sea_nodes"],
                "trip_id": "probe_cog_1",
                "mode": "carriage",
                "tier": 1,
                "party": {"leader": "ch_probe_shipmaster", "companions": [],
                          "guards": [], "wounded": [], "carriage": True},
                "provisions": len(legs),
                "provision_cap": max(6, len(legs)),
                "itinerary": [dict(lg) for lg in legs],
                "borders": list(itin.get("borders") or []),
                "tolls": list(itin.get("tolls") or []),
                "leg_index": 0,
                "state": "riding",
                "auto": True,
                "pending_event": None,
                "delay_min": 0,
                "resolved": [],
                "visit": None,
            }
            events = []
            status = jr.advance_party(j_row, 60, events, 540, conn=None)
            frac = jr.party_frac(j_row)
            pos = pm.road_position(j_row["from"], j_row["to"], j_row["path"], frac)
            rx, ry = pm.road_point_at(j_row["path"], frac)
            ahead = rf.path_ahead(j_row["path"], frac)
            check(
                "5f sea itinerary moves via advance_party and draws via road_position/road_point_at/path_ahead",
                status in ("riding", "arrived")
                and j_row["minutes_done"] > 0
                and 0.0 < frac <= 1.0
                and pos["kind"] == "road"
                and len(ahead) >= 1
                and math.isfinite(rx) and math.isfinite(ry),
                f"status={status}, frac={frac}, rx={rx}, ry={ry}",
            )

    # 6. edge_sea, outland_itinerary, outland_return
    if same_pair is not None:
        port_sid = same_pair[0]
        comp = p_map[port_sid]["component"]
        e_sea = sl.edge_sea(conn, comp)
        out_in = sl.outland_itinerary(conn, port_sid)
        out_ret = sl.outland_return(conn, port_sid)
        check(
            "6 edge_sea, outland_itinerary, and outland_return work and route through true Seas",
            e_sea in true_seas
            and sl.component_of(conn, e_sea) == comp
            and out_in is not None
            and out_ret is not None
            and out_in["from"] == e_sea
            and out_in["to"] == port_sid
            and out_in["riding_minutes"] > 0
            and out_in["by_sea"] is True
            and all(s in true_seas for s in out_in["sea_nodes"])
            and out_ret["from"] == port_sid
            and out_ret["to"] == e_sea
            and out_ret["riding_minutes"] > 0
            and out_ret["by_sea"] is True
            and all(s in true_seas for s in out_ret["sea_nodes"]),
            f"e_sea={e_sea}",
        )

    # 7. cove_seas matches counties holding a Smuggler's Cove landmark
    coves = sl.cove_seas(conn)
    expected_cove_counties = set()
    for cid, sid, sname, raw_blob in rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN c.id, s.id, s.name, s.blob ORDER BY c.id, s.id"
    ):
        if str(sid or "").endswith("_scene"):
            continue
        try:
            b = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            b = {}
        if oc.kind_of(b if isinstance(b, dict) else {}, sname) == "Smuggler's Cove":
            expected_cove_counties.add(cid)
    expected_cove_seas = {
        s for cid in expected_cove_counties for s in county_sea_borders.get(cid, ())
    }
    check(
        "7 cove_seas returns the exact set of Seas bordering counties with a Smuggler's Cove",
        isinstance(coves, set)
        and coves == expected_cove_seas
        and all(s in true_seas and s not in lake_ids for s in coves),
        f"coves={len(coves)}, expected={len(expected_cove_seas)}",
    )

    # 8. Cross-component: no itinerary across distinct Sea components
    comp_list = sorted(by_comp)
    if len(comp_list) >= 2:
        pa = by_comp[comp_list[0]][0]
        pb = by_comp[comp_list[1]][0]
        check(
            "8 no itinerary across distinct sea components",
            sl.same_waters(conn, pa, pb) is False
            and sl.itinerary(conn, pa, pb) is None,
        )
    elif same_pair is not None:
        # All coastal ports in this world sit on one ocean component: isolate
        # one port's county sea(s) on this world copy to verify cross-component
        # rejection.
        pa = same_pair[0]
        iso_seas = list(p_map[pa]["seas"])
        pb = next(
            (s for s in by_comp[comp_list[0]] if not (set(p_map[s]["seas"]) & set(iso_seas))),
            None,
        )
        if pb is not None:
            # Kuzu refuses an undirected DELETE: cut both directions.
            conn.execute(
                "MATCH (a:LocationNode)-[r:BORDERS]->(b:LocationNode) "
                "WHERE a.id IN $iso AND b.type = 'Sea' AND NOT b.id IN $iso "
                "DELETE r",
                {"iso": iso_seas},
            )
            conn.execute(
                "MATCH (b:LocationNode)-[r:BORDERS]->(a:LocationNode) "
                "WHERE a.id IN $iso AND b.type = 'Sea' AND NOT b.id IN $iso "
                "DELETE r",
                {"iso": iso_seas},
            )
            sl._W["conn"] = None
            check(
                "8 no itinerary across distinct sea components",
                sl.same_waters(conn, pa, pb) is False
                and sl.itinerary(conn, pa, pb) is None,
            )


def main():
    work = tempfile.mkdtemp(
        prefix="sea_lanes_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "sea_lanes_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
