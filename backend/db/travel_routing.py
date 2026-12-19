import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import contextlib
import kuzu
import os
import json
import math
import networkx as nx

# "Spare the purse" (route_pref "thrifty"): riding hours a toll edge costs the
# search per penny a head it charges. A 2d toll (a pass gate, a plain march)
# weighs 4 hours — half a riding day — so a free road up to about half a day
# longer beats it; a rich county's 4d march weighs a whole day.
THRIFTY_HOURS_PER_PENNY = 2.0

# (PLAN_CT2 X2) bumped when the world gains a toll house in play (tolls.raise_toll_house): every long-lived
# engine (main's, the merchants', the nobles') reloads its toll edges on its next route, as on a hidden-set change.
_ROADS_GEN = [0]


def roads_changed():
    _ROADS_GEN[0] += 1


class RouteEngine:
    def __init__(self, conn=None):
        self.conn = conn
        self.db = None
        self._own_conn = False
        
        # Load connection if not provided
        if self.conn is None:
            from db import world_paths
            db_path = world_paths.db_file()
            # Connect to database (with read-only fallback)
            try:
                self.db = kuzu.Database(db_path)
                self.conn = kuzu.Connection(self.db)
                self._own_conn = True
                print(f"[RouteEngine] Connected to KuzuDB at {db_path} (Read-Write)")
            except Exception as rw_err:
                try:
                    self.db = kuzu.Database(db_path, read_only=True)
                    self.conn = kuzu.Connection(self.db)
                    self._own_conn = True
                    print(f"[RouteEngine] Connected to KuzuDB at {db_path} (Read-Only fallback)")
                except Exception as ro_err:
                    raise Exception(f"Failed to connect to KuzuDB: RW error: {rw_err}, RO error: {ro_err}")
        else:
            print("[RouteEngine] Using existing KuzuDB connection.")
            
        self.locations = {}      # id -> location dict
        self.name_to_ids = {}    # name (lowercase) -> list of ids
        self.parent_map = {}     # child_id -> parent_node dict
        self.G = nx.DiGraph()    # Overworld road graph
        self.inns = []           # Traveler's Inn POIs: {id, name, x, y}
        self.tollgates = []      # Mountain Pass Tollgate structures: {id, name, x, y}
        # Toll houses (db/tolls.py): each bars ONE road edge, both ways.
        # (u, v) -> [{id, name, x, y, kind, per_head, county}]
        self.toll_edges = {}
        self.mountain_edges = set()  # (u, v) pairs a carriage cannot take
        self._banditry_cache = {}    # node_id -> county banditry (0-100)
        self._hidden_ids = frozenset()
        self._hidden_all_ids = frozenset()
        self._pinned_hidden = False

        self.reload()

    def __del__(self):
        # Clean up database resources if we opened them
        if self._own_conn:
            del self.conn
            if self.db:
                del self.db

    def _sync_hidden(self, hidden=None):
        """Refresh the road snapshot when the world's hidden site set changes."""
        if hidden is None:
            if self._pinned_hidden or self.conn is None:
                return self._hidden_ids
            from db import sites
            hidden = sites.hidden_ids(self.conn)
        else:
            hidden = frozenset(hidden)
        if hidden != self._hidden_ids or getattr(self, "_roads_gen", None) != _ROADS_GEN[0]:
            try:
                self.reload(_hidden=hidden)
            except Exception:
                return self._hidden_ids
        return self._hidden_ids

    @contextlib.contextmanager
    def with_hidden(self, hidden):
        """Pin `hidden_ids` across a caller's pass so multi-leg routes (`via`,
        `simple_trip`) do not re-read Kuzu."""
        self._sync_hidden(hidden)
        prev = self._pinned_hidden
        self._pinned_hidden = True
        try:
            yield self._hidden_all_ids
        finally:
            self._pinned_hidden = prev

    def reload(self, _hidden=None):
        """Reload locations, hierarchy containment, and road network from the Kuzu database."""
        from db import sites
        hidden = sites.hidden_ids(self.conn) if _hidden is None else frozenset(_hidden)
        # 1. Fetch all LocationNodes
        # Columns: id, name, type, x, y, local_x, local_y, blob
        res = self.conn.execute("MATCH (n:LocationNode) RETURN n.id, n.name, n.type, n.x, n.y, n.local_x, n.local_y, n.blob")

        self._hidden_ids = hidden
        self._hidden_all_ids = hidden
        self._roads_gen = _ROADS_GEN[0]
        self.locations.clear()
        self.name_to_ids.clear()
        self.parent_map.clear()
        self.G.clear()
        self.inns = []
        self.tollgates = []
        self.toll_edges = {}
        self.mountain_edges = set()
        self._banditry_cache = {}

        while res.has_next():
            nid, name, ltype, x, y, lx, ly, blob_str = res.get_next()
            if nid in hidden:
                continue
            blob = None
            if blob_str:
                try:
                    blob = json.loads(blob_str)
                except Exception:
                    pass
                    
            loc = {
                "id": nid,
                "name": name,
                "type": ltype,
                "x": x,
                "y": y,
                "local_x": lx,
                "local_y": ly,
                "blob": blob
            }
            self.locations[nid] = loc
            
            # Map name for searching
            if name:
                name_lower = name.lower()
                if name_lower not in self.name_to_ids:
                    self.name_to_ids[name_lower] = []
                self.name_to_ids[name_lower].append(nid)
                
        # 2. Fetch Containment hierarchy (CONTAINS edges)
        # We find immediate parent nodes.
        res = self.conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) RETURN c.id, p.id, p.name, p.type")
        eff_hidden = hidden
        if not hidden:
            while res.has_next():
                cid, pid, pname, ptype = res.get_next()
                # If multiple parents exist, we prefer Settlement, Village, Traveler's Inn, Mine
                if cid in self.locations:
                    current_parent = self.parent_map.get(cid)
                    if not current_parent or ptype in ["Settlement", "Village", "Traveler's Inn", "Mine"]:
                        self.parent_map[cid] = {
                            "id": pid,
                            "name": pname,
                            "type": ptype
                        }
        else:
            contains_rows = []
            while res.has_next():
                contains_rows.append(res.get_next())
            eff = set(hidden)
            changed = True
            while changed:
                changed = False
                for cid, pid, _pname, _ptype in contains_rows:
                    if pid in eff and cid not in eff:
                        eff.add(cid)
                        changed = True
            extra = eff - hidden
            if extra:
                for dead_id in extra:
                    dead = self.locations.pop(dead_id, None)
                    if dead and dead.get("name"):
                        nl = dead["name"].lower()
                        ids = self.name_to_ids.get(nl)
                        if ids:
                            ids[:] = [i for i in ids if i != dead_id]
                            if not ids:
                                del self.name_to_ids[nl]
            eff_hidden = frozenset(eff)
            self._hidden_all_ids = eff_hidden
            for cid, pid, pname, ptype in contains_rows:
                if cid in eff_hidden or pid in eff_hidden:
                    continue
                # If multiple parents exist, we prefer Settlement, Village, Traveler's Inn, Mine
                if cid in self.locations:
                    current_parent = self.parent_map.get(cid)
                    if not current_parent or ptype in ["Settlement", "Village", "Traveler's Inn", "Mine"]:
                        self.parent_map[cid] = {
                            "id": pid,
                            "name": pname,
                            "type": ptype
                        }

        # 3. Load Road Edges (HAS_ROAD)
        # Columns: a.id, b.id, travel_cost, path
        res = self.conn.execute("MATCH (a:LocationNode)-[r:HAS_ROAD]->(b:LocationNode) RETURN a.id, b.id, r.travel_cost, r.path")

        # Overworld travel speed model:
        # On foot = 50 units/day = 6.25 units/hour (assuming 8 hours travel per day)
        # Mounted = 150 units/day = 18.75 units/hour
        # Carriage = 100 units/day = 12.5 units/hour, but rutted local roads
        #   punish wheels harder than hooves (0.4x vs 0.5x) and the mountain
        #   pass is impassable to it outright.
        # King's Road (cost 1) = 1.0x speed
        # Local Road (cost 2) = 0.5x speed
        SPEED_FOOT = 6.25
        SPEED_MOUNTED = 18.75
        SPEED_CARRIAGE = 12.5

        while res.has_next():
            u, v, cost, path_str = res.get_next()

            # Skip if nodes are missing (should not happen) or hidden
            if u in eff_hidden or v in eff_hidden or u not in self.locations or v not in self.locations:
                continue

            # Parse path and compute physical distance
            dist = 0.0
            path_pts = []
            if path_str:
                try:
                    path_pts = json.loads(path_str)
                    if isinstance(path_pts, list) and len(path_pts) >= 2:
                        for i in range(len(path_pts) - 1):
                            p1 = path_pts[i]
                            p2 = path_pts[i+1]
                            dist += math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                except Exception:
                    pass

            # If path was empty, fallback to straight-line overworld distance
            if dist == 0.0:
                loc_u = self.locations[u]
                loc_v = self.locations[v]
                dist = math.hypot(loc_v["x"] - loc_u["x"], loc_v["y"] - loc_u["y"])

            # Speed factor based on road cost
            speed_mult = 1.0 if cost == 1 else 0.5
            carriage_mult = 1.0 if cost == 1 else 0.4

            # The pass is written as county-mountain-county hops: any edge
            # touching a Mountain / Highland Pass node is the pass itself.
            mountain = (
                self.locations[u]["type"] in ("Mountain", "Highland Pass")
                or self.locations[v]["type"] in ("Mountain", "Highland Pass")
            )
            if mountain:
                self.mountain_edges.add((u, v))

            # Travel time in hours
            time_foot = dist / (SPEED_FOOT * speed_mult)
            time_mounted = dist / (SPEED_MOUNTED * speed_mult)
            time_carriage = dist / (SPEED_CARRIAGE * carriage_mult)

            self.G.add_edge(u, v,
                            travel_cost=cost,
                            distance=dist,
                            time_foot=time_foot,
                            time_mounted=time_mounted,
                            time_carriage=time_carriage,
                            mountain=mountain,
                            path=path_pts)

        # 4. Trip-planning caches: overnight inns, the pass tollgates (found
        # by proximity, as they always were) and the toll houses (bound to
        # the road edge their blob names).
        from db import tolls as _tolls
        n_houses = 0
        for loc in self.locations.values():
            if loc["type"] == "Traveler's Inn":
                self.inns.append({"id": loc["id"], "name": loc["name"], "x": loc["x"], "y": loc["y"]})
                continue
            if loc["type"] != "Structure":
                continue
            kind = _tolls.toll_kind(loc["name"], loc.get("blob"))
            if kind == "pass":
                self.tollgates.append({"id": loc["id"], "name": loc["name"], "x": loc["x"], "y": loc["y"]})
            elif kind is not None:
                blob = loc.get("blob")
                toll = (blob.get("toll") if isinstance(blob, dict) else None) or {}
                edge = (toll.get("edge") or []) if isinstance(toll, dict) else []
                if len(edge) != 2:
                    continue
                house = {"id": loc["id"], "name": loc["name"], "x": loc["x"], "y": loc["y"],
                         "kind": kind, "per_head": _tolls.per_head({"kind": kind, **toll}),
                         "county": toll.get("county")}
                a, b = edge[0], edge[1]
                if a in eff_hidden or b in eff_hidden:
                    continue
                for key in ((a, b), (b, a)):
                    self.toll_edges.setdefault(key, []).append(house)
                    if self.G.has_edge(*key):
                        d = self.G[key[0]][key[1]]
                        d["toll_per_head"] = d.get("toll_per_head", 0) + house["per_head"]
                n_houses += 1
        # "Spare the purse" also steers around the pass gates: the edges that
        # ride within the planner's snap of one (travel_model.TOLL_SNAP_DIST)
        # are the edges its keeper would stop. Only the thrifty search reads it.
        if self.tollgates:
            from db.travel_model import TOLL_SNAP_DIST
            gate_rate = _tolls.KIND_BASE["pass"]
            for u, v, d in self.G.edges(data=True):
                pts = d.get("path") or [[self.locations[u]["x"], self.locations[u]["y"]],
                                        [self.locations[v]["x"], self.locations[v]["y"]]]
                for tg in self.tollgates:
                    if any(math.hypot(p[0] - (tg["x"] or 0), p[1] - (tg["y"] or 0)) <= TOLL_SNAP_DIST
                           for p in pts):
                        d["toll_per_head"] = d.get("toll_per_head", 0) + gate_rate

        print(f"[RouteEngine] Loaded {len(self.locations)} locations, {len(self.parent_map)} containments, "
              f"{self.G.number_of_edges()} road edges, {len(self.inns)} inns, {len(self.tollgates)} tollgates, "
              f"{n_houses} toll houses.")

    _ANCHOR_TYPES = ("Fortification", "Settlement", "Village", "Traveler's Inn", "Mine")

    def _climb_contains_anchor(self, loc_id, prefer_types=None):
        """Climb CONTAINS (never LOCATED_IN) from a Room/Structure to its overworld anchor."""
        if not loc_id or not isinstance(loc_id, str) or loc_id in self._hidden_all_ids: return None
        want, cur, seen = prefer_types or self._ANCHOR_TYPES, loc_id, set()
        for _ in range(6):
            if not cur or cur in seen or cur in self._hidden_all_ids: return None
            seen.add(cur)
            loc = self.locations.get(cur)
            if loc is not None and loc.get("type") in want: return loc
            parent = self.parent_map.get(cur)
            if parent and parent.get("id"): cur = parent["id"]; continue
            if self.conn is None: break
            try:
                res = self.conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
                row = res.get_next() if res.has_next() else None
            except Exception: row = None
            cur = str(row[0]) if (row and row[0]) else None
        loc = self.locations.get(cur) if (cur and cur not in self._hidden_all_ids) else None
        return loc if (loc is not None and loc.get("type") in want) else None

    def _normalize_endpoint(self, loc):
        """Lift Keep Rooms/Structures via CONTAINS to their Fortification/Settlement anchor."""
        if not loc: return None
        if loc.get("type") in ("Room", "AssetPoint"):
            loc = self._climb_contains_anchor(loc["id"], ("Structure",) + self._ANCHOR_TYPES) or loc
        if loc.get("type") == "Structure":
            par = self.parent_map.get(loc["id"])
            if par and par.get("type") == "Fortification":
                return self.locations.get(par["id"]) or self._climb_contains_anchor(loc["id"]) or loc
        return loc

    def resolve_location(self, query):
        """Resolves a query (either node ID or name) to a location dict."""
        if not query:
            return None
        self._sync_hidden()

        # Try ID lookup
        if query in self.locations:
            return self.locations[query]

        # A wilderness point's own scene Structure (`{point}_scene`, db/open_country)
        # is minted on first need, AFTER this engine snapshotted the world in
        # reload(), so it is not in `locations`: it stands where its point stands.
        # Answered here, at the root, for source and target alike, so no caller has
        # to know a scene from a point.
        point = self.scene_point(query)
        if point is not None:
            return point

        # Try Name lookup (case-insensitive)
        query_lower = query.lower().strip()
        if query_lower in self.name_to_ids:
            # Return the first match
            nid = self.name_to_ids[query_lower][0]
            return self.locations[nid]

        # Try substring match
        for name_lower, nids in self.name_to_ids.items():
            if query_lower in name_lower:
                return self.locations[nids[0]]

        return None

    def scene_point(self, query):
        """The wilderness point (a node whose type is a biome) whose scene Structure
        `query` names, or None: the id ends in `_scene` and the rest is a known
        point (open_country.point_scene_id's own shape)."""
        if not isinstance(query, str) or not query.endswith("_scene"):
            return None
        point = self.locations.get(query[:-len("_scene")])
        if point is None:
            return None
        from db import open_country
        if point["type"] in open_country.BIOMES and open_country.point_scene_id(point["id"]) == query:
            return point
        return None

    def get_parent_settlement(self, loc_id):
        """Finds the parent settlement/village of a location, if any."""
        return self.parent_map.get(loc_id)

    def county_banditry(self, node_id):
        """0-100 road-law of the county containing this node (cached; 0 when
        unknown or on pre-banditry worlds). Feeds the 'safest road' search."""
        if node_id in self._banditry_cache:
            return self._banditry_cache[node_id]
        cur, val = node_id, 0
        for _ in range(6):
            loc = self.locations.get(cur)
            if loc is None:
                break
            if loc["type"] == "County":
                blob = loc.get("blob") or {}
                try:
                    val = int(blob.get("banditry") or 0)
                except (TypeError, ValueError):
                    val = 0
                break
            parent = self.parent_map.get(cur)
            if not parent:
                break
            cur = parent["id"]
        self._banditry_cache[node_id] = val
        return val

    @staticmethod
    def _kind_of(loc):
        """A location's stored kind (blob.kind, new worlds), else None."""
        blob = loc.get("blob") if isinstance(loc, dict) else None
        return blob.get("kind") if isinstance(blob, dict) else None

    def get_settlement_size(self, name, ltype, kind=None):
        """Returns the local layout size for a settlement/village. `kind` is the
        place's stored kind (blob.kind of a new world: City / Town / Village),
        read first; an old world has none and is told by name and type."""
        size = {"City": 2000.0, "Town": 1000.0, "Village": 800.0}.get(kind)
        if size is not None:
            return size
        name_lower = name.lower() if name else ""
        if "city" in name_lower:
            return 2000.0
        elif "town" in name_lower or ltype == "Settlement":
            return 1000.0
        elif "village" in name_lower or ltype == "Village":
            return 800.0
        return 1000.0

    def calculate_local_travel(self, local_x1, local_y1, local_x2, local_y2, mode="foot"):
        """Calculates distance and travel time (in minutes) inside a settlement.
        
        Local scale: 1 unit = 1 meter.
        On foot speed: 80 units/minute.
        Mounted speed: 240 units/minute.
        Winding factor: 1.2x.
        """
        dist_direct = math.hypot(local_x2 - local_x1, local_y2 - local_y1)
        dist_winding = dist_direct * 1.2
        
        speed = 240.0 if mode == "mounted" else 80.0
        time_minutes = dist_winding / speed
        
        return dist_winding, time_minutes

    def get_route_between(self, source_query, target_query, mode="foot", prefer="fastest", mount_speed_mult=1.0):
        """Computes the route and travel time between two locations.

        Supports hierarchical routing (local -> overworld -> local).
        prefer: "fastest" rides the quickest roads; "safest" weights lawless
        counties' edges dearer, trading hours for quieter roads; "thrifty"
        weights toll edges dearer by their rate (THRIFTY_HOURS_PER_PENNY) —
        the summed riding time stays the TRUE time in every case.
        mount_speed_mult: breed speed factor applied to SPEED_MOUNTED (default 1.0).
        """
        # Resolve locations (climb CONTAINS for Keep Rooms/Structures not in locations)
        with self.with_hidden(self._sync_hidden()):
            loc_src = self._normalize_endpoint(
                self.resolve_location(source_query) or self._climb_contains_anchor(source_query)
            )
            loc_tgt = self._normalize_endpoint(
                self.resolve_location(target_query) or self._climb_contains_anchor(target_query)
            )
        
        if not loc_src:
            return {"success": False, "error": f"Source location '{source_query}' not found."}
        if not loc_tgt:
            return {"success": False, "error": f"Target location '{target_query}' not found."}
            
        mode = mode.lower()
        if mode not in ("foot", "mounted", "carriage"):
            mode = "foot"
        
        # Check if they are the exact same node
        if loc_src["id"] == loc_tgt["id"]:
            return {
                "success": True,
                "same_location": True,
                "source": loc_src,
                "target": loc_tgt,
                "mode": mode,
                "total_time_minutes": 0.0,
                "total_time_hours": 0.0,
                "total_time_days": 0.0,
                "segments": []
            }

        # Resolve parent settlements for hierarchy
        parent_src = self.get_parent_settlement(loc_src["id"])
        parent_tgt = self.get_parent_settlement(loc_tgt["id"])
        
        src_is_struct = (loc_src["type"] == "Structure")
        tgt_is_struct = (loc_tgt["type"] == "Structure")
        
        # 1. LOCAL ONLY: Both structures are in the SAME settlement
        if src_is_struct and tgt_is_struct and parent_src and parent_tgt and parent_src["id"] == parent_tgt["id"]:
            dist, time_m = self.calculate_local_travel(
                loc_src["local_x"], loc_src["local_y"],
                loc_tgt["local_x"], loc_tgt["local_y"],
                mode=mode
            )
            return {
                "success": True,
                "same_settlement": True,
                "source": loc_src,
                "target": loc_tgt,
                "parent_settlement": parent_src,
                "mode": mode,
                "total_distance_meters": dist,
                "total_time_minutes": time_m,
                "total_time_hours": time_m / 60.0,
                "total_time_days": time_m / (60.0 * 24.0),
                "segments": [{
                    "type": "local",
                    "description": f"Walk within {parent_src['name']}",
                    "from_node": loc_src,
                    "to_node": loc_tgt,
                    "distance_meters": dist,
                    "time_minutes": time_m
                }]
            }
            
        # 2. HIERARCHICAL TRAVEL
        segments = []
        total_time_m = 0.0
        
        # Overworld anchor nodes
        ow_src_id = loc_src["id"]
        ow_tgt_id = loc_tgt["id"]
        
        # Segment 1: Local travel from source structure to settlement center
        if src_is_struct and parent_src:
            ow_src_id = parent_src["id"]
            p_node = self.locations[parent_src["id"]]
            size = self.get_settlement_size(p_node["name"], p_node["type"], self._kind_of(p_node))
            center_x, center_y = size / 2.0, size / 2.0
            
            dist_l1, time_l1 = self.calculate_local_travel(
                loc_src["local_x"], loc_src["local_y"],
                center_x, center_y,
                mode=mode
            )
            segments.append({
                "type": "local_outward",
                "description": f"Travel from {loc_src['name']} to gates of {parent_src['name']}",
                "from_node": loc_src,
                "to_node": p_node,
                "distance_meters": dist_l1,
                "time_minutes": time_l1
            })
            total_time_m += time_l1
            
        # Segment 3 (Pre-declared): Local travel from target settlement center to structure
        local_inward_segment = None
        if tgt_is_struct and parent_tgt:
            ow_tgt_id = parent_tgt["id"]
            p_node = self.locations[parent_tgt["id"]]
            size = self.get_settlement_size(p_node["name"], p_node["type"], self._kind_of(p_node))
            center_x, center_y = size / 2.0, size / 2.0
            
            dist_l2, time_l2 = self.calculate_local_travel(
                center_x, center_y,
                loc_tgt["local_x"], loc_tgt["local_y"],
                mode=mode
            )
            local_inward_segment = {
                "type": "local_inward",
                "description": f"Travel from gates of {parent_tgt['name']} to {loc_tgt['name']}",
                "from_node": p_node,
                "to_node": loc_tgt,
                "distance_meters": dist_l2,
                "time_minutes": time_l2
            }
            
        # Segment 2: Overworld travel from ow_src_id to ow_tgt_id
        if ow_src_id != ow_tgt_id:
            # Overworld speed parameters (for fallback straight-line)
            try:
                m_mult = max(0.25, min(2.5, float(mount_speed_mult or 1.0))) if mode == "mounted" else 1.0
            except (TypeError, ValueError):
                m_mult = 1.0
            SPEED_FOOT = 6.25
            SPEED_MOUNTED = 18.75 * m_mult
            SPEED_CARRIAGE = 12.5
            speed_ow = {"mounted": SPEED_MOUNTED, "carriage": SPEED_CARRIAGE}.get(mode, SPEED_FOOT)
            edge_div = m_mult if mode == "mounted" else 1.0

            # Let's search NetworkX graph for road path
            weight_attr = {
                "mounted": "time_mounted",
                "carriage": "time_carriage",
            }.get(mode, "time_foot")

            # A carriage cannot take the mountain pass: search a view of the
            # graph with those edges hidden. Everything else is unchanged.
            search_G = self.G
            if mode == "carriage" and self.mountain_edges:
                search_G = nx.restricted_view(self.G, [], self.mountain_edges)
            
            # Anchor off-network endpoints (castles, mines, lone structures)
            # to their NEAREST road node so everything is reachable by road,
            # with only a short off-road leg at either end.
            def _nearest_road_node(loc):
                best, best_d = None, float("inf")
                for nid in self.G.nodes:
                    n = self.locations.get(nid)
                    if not n:
                        continue
                    d = math.hypot((n["x"] or 0) - (loc["x"] or 0), (n["y"] or 0) - (loc["y"] or 0))
                    if d < best_d:
                        best, best_d = nid, d
                return best, best_d

            offroad_speed = (SPEED_MOUNTED if mode == "mounted" else SPEED_FOOT) * 0.2
            src_anchor, src_leg = ow_src_id, 0.0
            tgt_anchor, tgt_leg = ow_tgt_id, 0.0
            if ow_src_id not in self.G:
                a, d = _nearest_road_node(self.locations[ow_src_id])
                if a is not None and d < 250:
                    src_anchor, src_leg = a, d
            if ow_tgt_id not in self.G:
                a, d = _nearest_road_node(self.locations[ow_tgt_id])
                if a is not None and d < 250:
                    tgt_anchor, tgt_leg = a, d

            # "Safest": time inflated by county lawlessness, so the search
            # bends around bandit country when a quieter road exists.
            search_weight = weight_attr
            if prefer == "safest":
                def search_weight(u, v, d, _attr=weight_attr):
                    b = max(self.county_banditry(u), self.county_banditry(v))
                    return d[_attr] * (1.0 + b / 40.0)
            elif prefer == "thrifty":
                # "Spare the purse": a toll edge costs its pence a head in
                # riding hours as well, so a free road wins while it is no
                # more than that much longer.
                def search_weight(u, v, d, _attr=weight_attr, _div=edge_div):
                    return (d[_attr] / _div) + THRIFTY_HOURS_PER_PENNY * d.get("toll_per_head", 0)

            road_path = None
            if src_anchor in search_G and tgt_anchor in search_G:
                try:
                    road_path = nx.shortest_path(search_G, source=src_anchor, target=tgt_anchor, weight=search_weight)
                except nx.NetworkXNoPath:
                    pass

            if road_path:
                # Calculate road segments details
                ow_dist = 0.0
                ow_time_h = 0.0
                ow_cost = 0
                step_nodes = []
                path_points = []  # world-coordinate polyline for live journeys
                edge_spans = []   # per-edge timing/typing for itinerary building

                for i in range(len(road_path) - 1):
                    u = road_path[i]
                    v = road_path[i+1]
                    edge_data = self.G[u][v]
                    edge_h = edge_data[weight_attr] / edge_div
                    ow_dist += edge_data["distance"]
                    ow_time_h += edge_h
                    ow_cost += edge_data["travel_cost"]
                    step_nodes.append({
                        "from": self.locations[u]["name"],
                        "to": self.locations[v]["name"],
                        "road_type": "King's Road" if edge_data["travel_cost"] == 1 else "Local Road",
                        "distance_units": edge_data["distance"]
                    })
                    # Edge polylines are stored per-direction (reverse edges
                    # carry reversed paths), so plain concatenation stays
                    # correctly oriented. Fall back to node coordinates.
                    edge_path = edge_data.get("path") or [
                        [self.locations[u]["x"], self.locations[u]["y"]],
                        [self.locations[v]["x"], self.locations[v]["y"]],
                    ]
                    span_start = max(0, len(path_points) - 1)
                    for pt in edge_path:
                        if not path_points or (path_points[-1][0] != pt[0] or path_points[-1][1] != pt[1]):
                            path_points.append([float(pt[0]), float(pt[1])])
                    edge_spans.append({
                        "from": u,
                        "to": v,
                        "road": ("kings" if edge_data["travel_cost"] == 1
                                 else "mountain" if edge_data.get("mountain") else "local"),
                        "distance": edge_data["distance"],
                        "minutes": edge_h * 60.0,
                        "start_idx": span_start,
                        "end_idx": len(path_points) - 1,
                    })

                # Off-road legs to/from the road network (anchored endpoints).
                loc_src_ow = self.locations[ow_src_id]
                loc_tgt_ow = self.locations[ow_tgt_id]
                if src_leg > 0:
                    ow_time_h += src_leg / offroad_speed
                    ow_dist += src_leg
                    path_points.insert(0, [float(loc_src_ow["x"] or 0), float(loc_src_ow["y"] or 0)])
                    for sp in edge_spans:
                        sp["start_idx"] += 1
                        sp["end_idx"] += 1
                    edge_spans.insert(0, {
                        "from": ow_src_id, "to": src_anchor, "road": "offroad",
                        "distance": src_leg, "minutes": (src_leg / offroad_speed) * 60.0,
                        "start_idx": 0, "end_idx": 1,
                    })
                if tgt_leg > 0:
                    ow_time_h += tgt_leg / offroad_speed
                    ow_dist += tgt_leg
                    path_points.append([float(loc_tgt_ow["x"] or 0), float(loc_tgt_ow["y"] or 0)])
                    edge_spans.append({
                        "from": tgt_anchor, "to": ow_tgt_id, "road": "offroad",
                        "distance": tgt_leg, "minutes": (tgt_leg / offroad_speed) * 60.0,
                        "start_idx": len(path_points) - 2, "end_idx": len(path_points) - 1,
                    })
                if len(path_points) < 2:
                    path_points = [
                        [float(loc_src_ow["x"] or 0), float(loc_src_ow["y"] or 0)],
                        [float(loc_tgt_ow["x"] or 0), float(loc_tgt_ow["y"] or 0)],
                    ]
                    edge_spans = [{
                        "from": ow_src_id, "to": ow_tgt_id, "road": "offroad",
                        "distance": ow_dist, "minutes": ow_time_h * 60.0,
                        "start_idx": 0, "end_idx": 1,
                    }]

                ow_time_m = ow_time_h * 60.0
                # Take the roads only when they actually beat cross-country:
                # some pairs are near neighbours joined by a huge road loop.
                direct_alt = math.hypot(
                    (loc_tgt_ow["x"] or 0) - (loc_src_ow["x"] or 0),
                    (loc_tgt_ow["y"] or 0) - (loc_src_ow["y"] or 0),
                )
                if (direct_alt / offroad_speed) * 60.0 < ow_time_m:
                    road_path = None  # the wilderness shortcut wins
                else:
                    segments.append({
                        "type": "overworld_road",
                        "description": f"Travel via roads from {self.locations[ow_src_id]['name']} to {self.locations[ow_tgt_id]['name']}",
                        "from_node": self.locations[ow_src_id],
                        "to_node": self.locations[ow_tgt_id],
                        "distance_overworld_units": ow_dist,
                        "distance_km": ow_dist * 0.5,
                        "travel_cost": ow_cost,
                        "time_minutes": ow_time_m,
                        "time_hours": ow_time_h,
                        "path_nodes": [self.locations[n]["name"] for n in road_path],
                        "path_points": path_points,
                        "path_node_ids": list(road_path),
                        "edge_spans": edge_spans,
                        "steps": step_nodes
                    })
                    total_time_m += ow_time_m
            if not road_path:
                # Fallback: Straight line overworld off-road travel
                loc_u = self.locations[ow_src_id]
                loc_v = self.locations[ow_tgt_id]
                ow_dist = math.hypot(loc_v["x"] - loc_u["x"], loc_v["y"] - loc_u["y"])
                
                # Off-road penalty of 0.2x speed
                offroad_speed = speed_ow * 0.2
                ow_time_h = ow_dist / offroad_speed
                ow_time_m = ow_time_h * 60.0
                
                segments.append({
                    "type": "overworld_offroad",
                    "description": f"Off-road travel (wilderness) from {loc_u['name']} to {loc_v['name']}",
                    "from_node": loc_u,
                    "to_node": loc_v,
                    "distance_overworld_units": ow_dist,
                    "distance_km": ow_dist * 0.5,
                    "time_minutes": ow_time_m,
                    "time_hours": ow_time_h,
                    "path_points": [
                        [float(loc_u["x"]), float(loc_u["y"])],
                        [float(loc_v["x"]), float(loc_v["y"])],
                    ],
                    "edge_spans": [{
                        "from": ow_src_id, "to": ow_tgt_id, "road": "offroad",
                        "distance": ow_dist, "minutes": ow_time_m,
                        "start_idx": 0, "end_idx": 1,
                    }],
                    "warning": "No direct road path exists. Estimating off-road travel time with 5x speed penalty."
                })
                total_time_m += ow_time_m
                
        # Append Segment 3 if active
        if local_inward_segment:
            segments.append(local_inward_segment)
            total_time_m += local_inward_segment["time_minutes"]
            
        return {
            "success": True,
            "source": loc_src,
            "target": loc_tgt,
            "mode": mode,
            "total_time_minutes": total_time_m,
            "total_time_hours": total_time_m / 60.0,
            "total_time_days": total_time_m / (60.0 * 24.0),
            "segments": segments
        }

if __name__ == "__main__":
    # Test execution
    engine = RouteEngine()
    
    # Try searching for some sample nodes
    print("\n--- Route test 1: Local structures in same town ---")
    # Let's find two structures in the same settlement
    strucs = [n for n in engine.locations.values() if n["type"] == "Structure"]
    if len(strucs) >= 2:
        parent_map = {}
        for s in strucs:
            p = engine.get_parent_settlement(s["id"])
            if p:
                if p["id"] not in parent_map:
                    parent_map[p["id"]] = []
                parent_map[p["id"]].append(s)
                
        # Find a parent with at least 2 structures
        for pid, s_list in parent_map.items():
            if len(s_list) >= 2:
                s1, s2 = s_list[0], s_list[1]
                print(f"Routing between {s1['name']} and {s2['name']} in {engine.locations[pid]['name']}:")
                route = engine.get_route_between(s1["id"], s2["id"])
                print(json.dumps(route, indent=2))
                break

    print("\n--- Route test 2: Across overworld ---")
    settlements = [n for n in engine.locations.values() if n["type"] == "Settlement" or n["type"] == "Village"]
    if len(settlements) >= 2:
        s1, s2 = settlements[0], settlements[1]
        print(f"Routing between {s1['name']} and {s2['name']}:")
        route = engine.get_route_between(s1["id"], s2["id"])
        print(f"  * Mode: {route['mode']}")
        print(f"  * Time: {route['total_time_hours']:.2f} hours ({route['total_time_days']:.2f} days)")
        print(f"  * Segments: {len(route['segments'])}")
        for s in route["segments"]:
            print(f"    - {s['type']}: {s['description']} ({s['time_minutes']:.1f} mins)")
