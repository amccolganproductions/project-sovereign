import numpy as np
from scipy.stats import qmc
from scipy.cluster.vq import kmeans2
from scipy.spatial import Voronoi
import opensimplex
import random
import uuid
import zlib
import math
import json
from db.place_names import PlaceNames
from shapely.geometry import Polygon, MultiPolygon, box, Point
from shapely.ops import unary_union
from shapely.validation import make_valid

class MapNode:
    def __init__(self, node_id, x, y, elevation, node_type, name=""):
        self.id = node_id
        self.x = x
        self.y = y
        self.elevation = elevation
        self.node_type = node_type
        self.name = name
        self.parent_id = None
        self.polygon = None
        
    def to_dict(self):
        d = {
            "id": self.id,
            "x": self.x,
            "y": self.y,
            "elevation": self.elevation,
            "type": self.node_type,
            "name": self.name
        }
        if self.polygon:
            d["polygon"] = self.polygon
        return d

class MapGenerator:
    def __init__(self, width=1000, height=1000, num_counties=300, num_duchies=30, num_kingdoms=5, seed=None,
                 river_course_rule=None):
        from db.settlement_setting import RIVER_COURSE_RULE
        # (PLAN_RIVERS_I) the river course rule this forge runs under; None = the constant. Read by
        # export_terrain_data (R0: no trench under rule 2). Draws nothing from any rng.
        self.river_course_rule = int(RIVER_COURSE_RULE if river_course_rule is None else river_course_rule)
        self.mountain_threshold = None   # set by generate()
        self.upland_lake_sites = []      # populated under rule 2; [] under rule 1
        self.river_strokes_v2 = None     # populated under rule 2; None under rule 1
        self.width = width
        self.height = height
        self.num_counties = num_counties
        self.num_duchies = num_duchies
        self.num_kingdoms = num_kingdoms
        self.seed = seed if seed else random.randint(0, 1000000)
        opensimplex.seed(self.seed)
        random.seed(self.seed)
        np.random.seed(self.seed)
        
        self.nodes = {} 
        self.edges = [] 
        # This forge's place names (db/place_names.py): every county, duchy,
        # kingdom, sea, lake and mountain is issued here, no base name twice.
        self.names = PlaceNames()
        
        self.center_x = 0.5 + random.uniform(-0.1, 0.1)
        self.center_y = 0.5 + random.uniform(-0.1, 0.1)
        
    def _get_elevation(self, x, y):
        nx = x / self.width - self.center_x
        ny = y / self.height - self.center_y
        aspect = self.width / self.height
        cnx = nx * aspect
        cny = ny
        
        warp_x = opensimplex.noise2(1.5 * cnx, 1.5 * cny) * 0.25
        warp_y = opensimplex.noise2(1.5 * cnx + 100, 1.5 * cny + 100) * 0.25
        
        dist = np.sqrt((nx + warp_x)**2 + (ny + warp_y)**2)
        shape_noise = opensimplex.noise2(3.5 * cnx, 3.5 * cny) * 0.8
        mask = 1.0 - (dist * 2.5) + shape_noise
        
        e = (1.00 * opensimplex.noise2(2 * cnx, 2 * cny) + 
             0.50 * opensimplex.noise2(4 * cnx, 4 * cny) +
             0.25 * opensimplex.noise2(8 * cnx, 8 * cny))
        e = e / 1.75
        
        primary_ridge = 1.0 - abs(opensimplex.noise2(2 * cnx + 50, 2 * cny + 50))
        primary_mountains = (primary_ridge ** 4) * 0.6
        scattered_peaks = opensimplex.noise2(12 * cnx, 12 * cny)
        scattered_mountains = max(0, scattered_peaks - 0.7) * 2.0
        
        # Enforce a border of pure sea around the edge of the map
        edge_dist_x = min(x, self.width - x)
        edge_dist_y = min(y, self.height - y)
        edge_dist = min(edge_dist_x, edge_dist_y)
        
        edge_falloff = 0.0
        margin = 50.0 # Strict 50-pixel map margin
        if edge_dist < margin:
            normalized_dist = edge_dist / margin # 0.0 at edge, 1.0 at margin border
            edge_falloff = -2.0 * (1.0 - normalized_dist)**2
        
        return e + primary_mountains + scattered_mountains + mask + edge_falloff

    def _generate_name(self, node_type):
        # The draws are the legacy ones, UNCHANGED, so the forge's global random
        # stream (the map itself) is exactly what it always was; the registry
        # (db/place_names.py) takes the drawn base when it is free and otherwise
        # answers from its own crc32-keyed lexicon -- no two of the world's
        # counties, duchies, kingdoms, seas, lakes or mountains share a base.
        prefixes = ["North", "South", "East", "West", "Upper", "Lower", "Old", "New", "Great", "Lesser",
                    "High", "Deep", "Far", "Nether", "Over", "Mid"]
        roots = ["val", "dor", "gard", "ton", "burg", "wich", "ford", "mere", "wood", "hill", "mont", "sea", "bay", "isle",
                 "stead", "thorpe", "combe", "dale", "holm", "cliff", "beck", "crag", "fell", "garth",
                 "wold", "ness", "gate", "haven", "marsh", "moor", "shaw", "wick", "den", "field"]
        suffix = random.choice(roots).capitalize()
        if random.random() < 0.3:
            name = random.choice(prefixes) + " " + suffix
        else:
            name = random.choice(roots).capitalize() + random.choice(roots)
        return self.names.issue(node_type, preferred=name)

    def _kmeans_nonempty(self, coords, k, tries=5):
        # kmeans2 may leave clusters empty; retry so realm counts hold exactly.
        best = None
        best_filled = -1
        for _ in range(tries):
            centroids, labels = kmeans2(coords, k, minit='points')
            filled = int((np.bincount(labels, minlength=k) > 0).sum())
            if filled == k:
                return centroids, labels
            if filled > best_filled:
                best, best_filled = (centroids, labels), filled
        print(f"kmeans left {k - best_filled} of {k} clusters empty after retries.")
        return best

    def generate(self):
        print("Generating Pure Random Points for Voronoi Seeds (Diverse Sizes)...")

        # Randomize the threshold for what counts as a mountain (0.75 = lots of mountains, 0.95 = very few mountains)
        mountain_threshold = random.uniform(0.75, 0.95)
        # Kept for export_terrain_data: rule 2 makes Mountain height continuous with County here.
        self.mountain_threshold = mountain_threshold
        print(f"Mountain spawn threshold determined to be: {mountain_threshold:.2f}")

        # Cells whose polygons cross the 50px border strip flip to sea after
        # Voronoi, so the county yield undershoots the seed target by a
        # density-dependent fraction. Measure the yield and re-carve with a
        # compensated target so the requested county count is honoured.
        land_target = math.ceil(self.num_counties * 1.03)
        best = None
        for _ in range(4):
            # Every carve names its own cells afresh: a registry per carve, so
            # a discarded carve's names never sit in the kept world's registry.
            self.names = PlaceNames()
            counties, seas, mountains = self._carve_terrain(mountain_threshold, land_target)
            deficit = self.num_counties - len(counties)
            if best is None or abs(deficit) < abs(best[0]):
                best = (deficit, counties, seas, mountains, self.names)
            if abs(deficit) <= max(2, round(self.num_counties * 0.03)):
                break
            land_target = max(4, land_target + deficit)
        counties, seas, mountains = best[1], best[2], best[3]
        self.names = best[4]

        return self._assemble_realms(counties, seas, mountains)

    def _carve_terrain(self, mountain_threshold, land_target):
        # Pure random distribution allows counties to vary wildly in surface area.
        # Keep drawing seeds until land_target of them land on county-grade
        # terrain; every draw is kept (sea included) so ocean cell density stays
        # uniform. The hard cap bounds the O(n^2) borders pass on land-scarce
        # seeds. Re-seeding the RNG per carve means a re-carve with a higher
        # target redraws the same points and extends them.
        rng = np.random.RandomState(self.seed)
        max_points = self.num_counties * 6
        margin = 60.0
        kept = []
        land_count = 0
        while land_count < land_target and len(kept) < max_points:
            batch = rng.rand(256, 2)
            batch[:, 0] *= self.width
            batch[:, 1] *= self.height
            for x, y in batch:
                kept.append((x, y))
                if (margin < x < self.width - margin and margin < y < self.height - margin
                        and 0.0 <= self._get_elevation(x, y) <= mountain_threshold):
                    land_count += 1
                    if land_count >= land_target:
                        break
                if len(kept) >= max_points:
                    break
        points = np.array(kept)
        if land_count < land_target:
            print(f"Land is scarce this seed: only {land_count}/{land_target} county seeds in {len(kept)} points.")
        print(f"Sampled {len(kept)} Voronoi seeds carrying {land_count} county candidates.")
        
        bbox = box(0, 0, self.width, self.height)
        
        print("Skipping Lloyd's Relaxation to maintain irregular county shapes...")
        dummy_pts = np.array([
            [-self.width, -self.height], [self.width*2, -self.height], [self.width/2, -self.height],
            [-self.width, self.height*2], [self.width*2, self.height*2], [self.width/2, self.height*2],
            [-self.width, self.height/2], [self.width*2, self.height/2]
        ])

        print("Generating Organic Borders...")
        all_points = np.vstack([points, dummy_pts])
        vor = Voronoi(all_points)
        
        perturbed_edges = {}
        def get_perturbed_edge(v1_idx, v2_idx):
            if v1_idx == -1 or v2_idx == -1: return []
            key = tuple(sorted([v1_idx, v2_idx]))
            if key in perturbed_edges:
                pts = perturbed_edges[key]
                return pts if key[0] == v1_idx else pts[::-1]
                
            p1 = vor.vertices[key[0]]
            p2 = vor.vertices[key[1]]
            
            def perturb(p1, p2, depth, offset):
                if depth == 0: return [p1, p2]
                
                sp1, sp2 = sorted([p1, p2], key=lambda p: (p[0], p[1]))
                import hashlib
                seed_str = f"{sp1[0]:.3f}_{sp1[1]:.3f}_{sp2[0]:.3f}_{sp2[1]:.3f}_{depth}"
                h = int(hashlib.md5(seed_str.encode()).hexdigest()[:8], 16)
                rand_val = (h % 2000) / 1000.0 - 1.0
                
                mid = [(p1[0]+p2[0])/2.0, (p1[1]+p2[1])/2.0]
                
                sdx = sp2[0] - sp1[0]
                sdy = sp2[1] - sp1[1]
                slen = math.hypot(sdx, sdy)
                if slen > 0:
                    px, py = -sdy/slen, sdx/slen
                else:
                    px, py = 0, 0
                    
                actual_offset = min(offset, slen * 0.3)
                n = rand_val * actual_offset
                new_mid = [mid[0] + px * n, mid[1] + py * n]
                
                left = perturb(p1, new_mid, depth-1, offset/2.0)
                right = perturb(new_mid, p2, depth-1, offset/2.0)
                return left[:-1] + right
                
            pts = perturb(p1, p2, 2, self.width / 150.0)
            perturbed_edges[key] = pts
            return pts if key[0] == v1_idx else pts[::-1]

        node_polys = []
        for i in range(len(points)):
            region_idx = vor.point_region[i]
            region = vor.regions[region_idx]
            if -1 in region or len(region) == 0: continue
            
            poly_points = []
            for j in range(len(region)):
                v1 = region[j]
                v2 = region[(j+1)%len(region)]
                edge_pts = get_perturbed_edge(v1, v2)
                if len(edge_pts) > 0:
                    poly_points.extend(edge_pts[:-1])
            
            if len(poly_points) >= 3:
                poly = Polygon(poly_points)
                if not poly.is_valid:
                    poly = make_valid(poly)
                
                def extract_largest_polygon(geom):
                    if geom.geom_type == 'Polygon':
                        return geom
                    elif geom.geom_type in ['MultiPolygon', 'GeometryCollection']:
                        polys = [g for g in getattr(geom, 'geoms', []) if g.geom_type == 'Polygon']
                        if polys:
                            return max(polys, key=lambda a: a.area)
                    return None

                poly = extract_largest_polygon(poly)

                if poly and hasattr(poly, 'intersection'):
                    clipped = poly.intersection(bbox)
                    clipped = extract_largest_polygon(clipped)
                    if clipped and not clipped.is_empty:
                        node_polys.append((i, clipped))

        counties = []
        seas = []
        mountains = []
        
        for idx, poly in node_polys:
            pt = points[idx]
            elev = self._get_elevation(pt[0], pt[1])
            
            # Absolute foolproof border enforcement: if the polygon itself touches the 50-pixel margin, force it to be Sea
            minx, miny, maxx, maxy = poly.bounds
            if minx < 50.0 or miny < 50.0 or maxx > self.width - 50.0 or maxy > self.height - 50.0:
                # Instead of a uniform deep sea (-1.0), subtract 0.5 but cap at -0.1 (shallow water)
                # This ensures tiles that 'would' have been land become shallow coastal water instead!
                elev = min(-0.1, elev - 0.5)
            node_id = f"loc_{uuid.uuid4()}"
            coords = list(poly.exterior.coords)
            
            if elev < 0.0:
                n = MapNode(node_id, pt[0], pt[1], elev, "Sea", self._generate_name("Sea"))
                n.polygon = json.dumps([coords])
                n.shapely_poly = poly
                seas.append(n)
            elif elev > mountain_threshold:
                n = MapNode(node_id, pt[0], pt[1], elev, "Mountain", self._generate_name("Mountain"))
                n.polygon = json.dumps([coords])
                n.shapely_poly = poly
                mountains.append(n)
            else:
                minx, miny, maxx, maxy = poly.bounds
                rand_pt = pt
                for _ in range(50):
                    rx = random.uniform(minx, maxx)
                    ry = random.uniform(miny, maxy)
                    if poly.contains(Point(rx, ry)):
                        # Only apply partial randomization to keep it somewhat central but visibly offset
                        weight = random.uniform(0.3, 0.8)
                        rand_pt = [pt[0] * (1.0 - weight) + rx * weight, pt[1] * (1.0 - weight) + ry * weight]
                        break
                        
                n = MapNode(node_id, rand_pt[0], rand_pt[1], elev, "County", self._generate_name("County"))
                n.polygon = json.dumps([coords])
                n.shapely_poly = poly
                counties.append(n)


            
        print(f"Generated {len(counties)} Counties, {len(mountains)} Mountains, {len(seas)} Seas.")
        return counties, seas, mountains

    def _assemble_realms(self, counties, seas, mountains):
        print("Assigning Mountains to Counties...")
        for m in mountains:
            if not counties: break
            nearest = min(counties, key=lambda c: math.hypot(c.x - m.x, c.y - m.y))
            m.parent_id = nearest.id
            self.edges.append({"type": "CONTAINS", "from": nearest.id, "to": m.id})

        self.num_duchies = max(1, min(self.num_duchies, len(counties)))
        print(f"Clustering Counties into {self.num_duchies} Duchies...")
        county_coords = np.array([[c.x, c.y] for c in counties])
        duchy_centroids, duchy_labels = self._kmeans_nonempty(county_coords, self.num_duchies)

        duchy_to_counties = {i: [] for i in range(self.num_duchies)}
        for i, d_idx in enumerate(duchy_labels):
            duchy_to_counties[d_idx].append(i)

        # Size bounds follow the requested counties-per-duchy ratio
        mean_size = len(counties) / self.num_duchies
        max_size = max(2, math.ceil(mean_size * 1.5))
        min_size = max(1, math.floor(mean_size * 0.5))
        sorted_duchies = sorted(duchy_to_counties.keys(), key=lambda k: len(duchy_to_counties[k]), reverse=True)
        for d_idx in sorted_duchies:
            c_indices = duchy_to_counties[d_idx]
            while len(c_indices) > max_size:
                centroid = duchy_centroids[d_idx]
                furthest_c_idx = max(c_indices, key=lambda idx: math.hypot(counties[idx].x - centroid[0], counties[idx].y - centroid[1]))
                c_indices.remove(furthest_c_idx)
                best_neighbor_d = None
                best_dist = float('inf')
                for neighbor_d in duchy_to_counties:
                    if neighbor_d != d_idx and len(duchy_to_counties[neighbor_d]) < max_size:
                        n_centroid = duchy_centroids[neighbor_d]
                        dist = math.hypot(counties[furthest_c_idx].x - n_centroid[0], counties[furthest_c_idx].y - n_centroid[1])
                        if dist < best_dist:
                            best_dist = dist
                            best_neighbor_d = neighbor_d
                if best_neighbor_d is not None:
                    duchy_to_counties[best_neighbor_d].append(furthest_c_idx)
                else:
                    c_indices.append(furthest_c_idx)
                    break
        
        for d_idx in list(duchy_to_counties.keys()):
            c_indices = duchy_to_counties[d_idx]
            if not (0 < len(c_indices) < min_size):
                continue
            if sum(1 for v in duchy_to_counties.values() if v) <= self.num_duchies:
                break  # dissolving further would betray the requested duchy count
            new_homes = {}
            for c_idx in c_indices:
                best_neighbor_d = None
                best_dist = float('inf')
                for neighbor_d in duchy_to_counties:
                    if neighbor_d != d_idx and len(duchy_to_counties[neighbor_d]) < max_size:
                        n_centroid = duchy_centroids[neighbor_d]
                        dist = math.hypot(counties[c_idx].x - n_centroid[0], counties[c_idx].y - n_centroid[1])
                        if dist < best_dist:
                            best_dist = dist
                            best_neighbor_d = neighbor_d
                if best_neighbor_d is None:
                    new_homes = None
                    break
                new_homes[c_idx] = best_neighbor_d
            # Dissolve only when every member found a berth — a half-emptied
            # duchy would orphan the counties left behind.
            if new_homes is None:
                continue
            for c_idx, nd in new_homes.items():
                duchy_to_counties[nd].append(c_idx)
            duchy_to_counties[d_idx] = []
                
        active_duchies = [d_idx for d_idx, c_idx_list in duchy_to_counties.items() if len(c_idx_list) > 0]
        
        duchies = []
        for i, d_idx in enumerate(active_duchies):
            d_id = f"loc_duchy_{i}"
            member_indices = duchy_to_counties[d_idx]
            mx = sum(counties[idx].x for idx in member_indices) / len(member_indices)
            my = sum(counties[idx].y for idx in member_indices) / len(member_indices)
            
            # Snap to closest county center to guarantee it's on land
            center_c = min([counties[idx] for idx in member_indices], key=lambda c: math.hypot(c.x - mx, c.y - my))
            d = MapNode(d_id, center_c.x, center_c.y, 0.5, "Duchy", self._generate_name("Duchy"))
            
            poly_list = [counties[idx].shapely_poly for idx in member_indices if hasattr(counties[idx], 'shapely_poly')]
            
            # also merge mountains owned by these counties to fill gaps
            for m in mountains:
                if m.parent_id in [counties[idx].id for idx in member_indices] and hasattr(m, 'shapely_poly'):
                    poly_list.append(m.shapely_poly)

            if poly_list:
                # Add tiny buffer to fix floating point slivers between perfectly aligned polygons
                buffered_polys = [p.buffer(0.001) for p in poly_list]
                merged = unary_union(buffered_polys).buffer(-0.001)
                merged = merged.simplify(0.05, preserve_topology=True)
                d.shapely_poly = merged
                
                def extract_all_polygons(geom):
                    if geom.geom_type == 'Polygon':
                        return [geom]
                    elif geom.geom_type in ['MultiPolygon', 'GeometryCollection']:
                        return [g for g in getattr(geom, 'geoms', []) if g.geom_type == 'Polygon']
                    return []
                    
                polys = extract_all_polygons(merged)
                coords = [list(p.exterior.coords) for p in polys]
                d.polygon = json.dumps(coords)
            
            duchies.append(d)
            for c_idx in member_indices:
                c = counties[c_idx]
                c.parent_id = d_id
                self.edges.append({"type": "CONTAINS", "from": d_id, "to": c.id})
            
        self.num_kingdoms = max(1, min(self.num_kingdoms, len(duchies)))
        print(f"Clustering Duchies into {self.num_kingdoms} Kingdoms...")
        duchy_coords = np.array([[d.x, d.y] for d in duchies])
        k_centroids, k_labels = self._kmeans_nonempty(duchy_coords, self.num_kingdoms)

        kingdoms = []
        kingdom_by_cluster = {}
        k_duchy_lists = {i: [] for i in range(self.num_kingdoms)}
        for i, d in enumerate(duchies):
            k_idx = k_labels[i]
            k_duchy_lists[k_idx].append(d)

        for i, centroid in enumerate(k_centroids):
            k_id = f"loc_kingdom_{i}"

            k_duchies = k_duchy_lists.get(i, [])
            if not k_duchies: continue

            # Snap to closest duchy center to guarantee it's on land
            center_d = min(k_duchies, key=lambda d: math.hypot(d.x - centroid[0], d.y - centroid[1]))

            k = MapNode(k_id, center_d.x, center_d.y, 0.5, "Kingdom", self._generate_name("Kingdom"))
            kingdoms.append(k)
            kingdom_by_cluster[i] = k

        kingdom_poly_lists = {k.id: [] for k in kingdoms}
        for i, d in enumerate(duchies):
            k = kingdom_by_cluster[k_labels[i]]
            d.parent_id = k.id
            self.edges.append({"type": "CONTAINS", "from": k.id, "to": d.id})
            if hasattr(d, 'shapely_poly'):
                kingdom_poly_lists[k.id].append(d.shapely_poly)
                
        for k in kingdoms:
            poly_list = kingdom_poly_lists[k.id]
            if poly_list:
                buffered_polys = [p.buffer(0.001) for p in poly_list]
                merged = unary_union(buffered_polys).buffer(-0.001)
                merged = merged.simplify(0.05, preserve_topology=True)
                
                polys = extract_all_polygons(merged)
                coords = [list(p.exterior.coords) for p in polys]
                k.polygon = json.dumps(coords)

        print("Calculating Borders...")
        all_locations = counties + seas + mountains
        border_set = set()
        for i in range(len(all_locations)):
            for j in range(i+1, len(all_locations)):
                n1 = all_locations[i]
                n2 = all_locations[j]
                if hasattr(n1, 'shapely_poly') and hasattr(n2, 'shapely_poly'):
                    if n1.shapely_poly.touches(n2.shapely_poly) or n1.shapely_poly.distance(n2.shapely_poly) < 2.0:
                        self.edges.append({"type": "BORDERS", "from": n1.id, "to": n2.id})
                        self.edges.append({"type": "BORDERS", "from": n2.id, "to": n1.id})
                        border_set.add((n1.id, n2.id))
                        border_set.add((n2.id, n1.id))
                        
        print("Identifying Lakes...")
        lakes = []
        true_seas = set()
        sea_nodes = {s.id: s for s in seas}
        visited_seas = set()
        
        lake_components = []

        for s in seas:
            if s.id in visited_seas: continue
            
            component = []
            queue = [s.id]
            visited_seas.add(s.id)
            is_true_sea = False
            
            while queue:
                curr_id = queue.pop(0)
                curr_node = sea_nodes[curr_id]
                component.append(curr_node)
                
                minx, miny, maxx, maxy = curr_node.shapely_poly.bounds
                if minx < 55.0 or miny < 55.0 or maxx > self.width - 55.0 or maxy > self.height - 55.0:
                    is_true_sea = True
                    
                neighbors = [n for n in sea_nodes.keys() if (curr_id, n) in border_set and n not in visited_seas]
                for n in neighbors:
                    visited_seas.add(n)
                    queue.append(n)
                        
            if not is_true_sea:
                for ln in component:
                    ln.node_type = "Lake"
                    # the "<X> Sea" it was drawn as goes back to the registry
                    self.names.release(ln.name, "Sea")
                    ln.name = self._generate_name("Lake")
                lakes.extend(component)
                lake_components.append(component)
            else:
                for ts in component:
                    true_seas.add(ts.id)
                    
        # Filter True Sea to True Sea edges to save DB space
        filtered_edges = []
        for e in self.edges:
            if e["type"] == "BORDERS":
                f_type = self.nodes.get(e["from"], sea_nodes.get(e["from"])).node_type if self.nodes.get(e["from"]) else (sea_nodes.get(e["from"]).node_type if e["from"] in sea_nodes else None)
                t_type = self.nodes.get(e["to"], sea_nodes.get(e["to"])).node_type if self.nodes.get(e["to"]) else (sea_nodes.get(e["to"]).node_type if e["to"] in sea_nodes else None)
                # Wait, self.nodes is not populated yet. I can look up in all_locations
                pass
        # Actually we can just leave the BORDERS intact.

        print("Generating Rivers and Roads...")
        def generate_curved_path(p1, p2, offset=20.0):
            def perturb(pt1, pt2, depth, off):
                if depth == 0: return [pt1, pt2]
                mid = [(pt1[0]+pt2[0])/2.0, (pt1[1]+pt2[1])/2.0]
                dx = pt2[0] - pt1[0]
                dy = pt2[1] - pt1[1]
                length = math.hypot(dx, dy)
                if length > 0:
                    nx, ny = -dy/length, dx/length
                    n = random.uniform(-off, off)
                    mid[0] += nx * n
                    mid[1] += ny * n
                left = perturb(pt1, mid, depth-1, off/2.0)
                right = perturb(mid, pt2, depth-1, off/2.0)
                return left[:-1] + right
            return perturb([p1.x, p1.y], [p2.x, p2.y], 4, offset)

        def get_shared_border_midpoint(n1, n2):
            if hasattr(n1, 'shapely_poly') and hasattr(n2, 'shapely_poly'):
                try:
                    p1 = n1.shapely_poly.buffer(2.0)
                    p2 = n2.shapely_poly.buffer(2.0)
                    intersection = p1.intersection(p2)
                    if not intersection.is_empty:
                        centroid = intersection.centroid
                        class DummyDest: pass
                        mid = DummyDest()
                        mid.x = centroid.x
                        mid.y = centroid.y
                        return mid
                except:
                    pass
            class DummyDest: pass
            mid = DummyDest()
            mid.x = (n1.x + n2.x) / 2.0
            mid.y = (n1.y + n2.y) / 2.0
            return mid

        all_land = counties + mountains
        all_nodes = all_land + seas
        all_nodes_dict = {n.id: n for n in all_nodes}
        
        # --- RIVERS ---
        if self.river_course_rule >= 2:
            from db.river_routing_v2 import route_river_network
            from db.river_geometry_v2 import draw_river_network

            routed = route_river_network(
                all_locations=all_locations,
                true_seas=true_seas,
                width=self.width,
                height=self.height,
                border_set=border_set,
            )
            self.upland_lake_sites = routed["upland_lake_sites"]
            river_edges, river_strokes = draw_river_network(
                dag=routed["dag"],
                nodes_by_id=all_nodes_dict,
                node_ordinals=routed["node_ordinals"],
                shared_borders=routed["shared_borders"],
                elevation_fn=self._get_elevation,
                width=self.width,
                height=self.height,
                seed=self.seed,
            )
            self.edges.extend(river_edges)
            self.river_strokes_v2 = river_strokes
        else:
            springs = random.sample(mountains, min(10, len(mountains))) if mountains else random.sample(counties, 10)
            
            lake_outflows = []
            # Add exactly one outflow spring for each Lake component
            for lake_comp in lake_components:
                lake_ids = [n.id for n in lake_comp]  # a list: a set of uuid strings iterates in salted order
                bordering_counties = []
                for lake_id in lake_ids:
                    neighbors = [all_nodes_dict[n] for n in all_nodes_dict if (lake_id, n) in border_set]
                    for neighbor in neighbors:
                        if neighbor.node_type == "County":
                            bordering_counties.append((all_nodes_dict[lake_id], neighbor))
                if bordering_counties:
                    lake_outflows.append(random.choice(bordering_counties))
                
            river_tasks = [{"start_node": s, "is_lake_outflow": False, "lake_node": None} for s in springs]
            for lake_node, spring_county in lake_outflows:
                river_tasks.append({"start_node": spring_county, "is_lake_outflow": True, "lake_node": lake_node})
                
            river_edges_drawn = set()
            
            for task in river_tasks:
                spring = task["start_node"]
                is_lake_outflow = task["is_lake_outflow"]
                
                # Use Dijkstra's algorithm to find the entire best path to the True Sea or a Lake
                import heapq
                pq = []
                heapq.heappush(pq, (0.0, spring.id, [spring.id]))
                visited = set()
                found_path = None
                
                while pq:
                    cost, curr_pq_id, curr_path = heapq.heappop(pq)
                    if curr_pq_id in visited: continue
                    visited.add(curr_pq_id)
                    
                    curr_pq_node = all_nodes_dict[curr_pq_id]
                    
                    # Success condition: Hit Sea. Or, if it's a normal river, hit a Lake.
                    if curr_pq_node.node_type == "Sea" or (curr_pq_node.node_type == "Lake" and not is_lake_outflow):
                        found_path = curr_path
                        break
                        
                    for neighbor_id in [n for n in all_nodes_dict if (curr_pq_id, n) in border_set]:
                        if neighbor_id in visited: continue
                        neighbor_node = all_nodes_dict[neighbor_id]
                        
                        # Lake outflows cannot route through lakes
                        if is_lake_outflow and neighbor_node.node_type == "Lake": continue
                        
                        # Elevation cost calculation
                        elev_diff = neighbor_node.elevation - curr_pq_node.elevation
                        
                        # Add randomness to encourage meandering
                        # We use a deterministic hash of the edge so all rivers agree on the topography!
                        # (crc32 of the two cells' positions: str hash() is salted per process and the ids are uuid4)
                        _ek = sorted([(round(curr_pq_node.x, 3), round(curr_pq_node.y, 3)),
                                      (round(neighbor_node.x, 3), round(neighbor_node.y, 3))])
                        edge_hash = zlib.crc32(repr(_ek).encode())
                        meander_factor = 0.5 + ((abs(edge_hash) % 10000) / 10000.0) * 2.5
                        
                        if elev_diff <= 0:
                            step_cost = 1.0 * meander_factor # Downhill or flat
                        else:
                            step_cost = (10.0 + (elev_diff * 500.0)) * meander_factor # Heavy penalty for going uphill
                            
                        heapq.heappush(pq, (cost + step_cost, neighbor_id, curr_path + [neighbor_id]))
                
                if found_path and len(found_path) > 1:
                    if is_lake_outflow and task["lake_node"]:
                        # Prepend the lake to the path so the river properly draws from the lake's coastline
                        found_path = [task["lake_node"].id] + found_path
                        
                    # Precompute midpoints between all nodes in the path
                    midpoints = []
                    for i in range(len(found_path) - 1):
                        n1 = all_nodes_dict[found_path[i]]
                        n2 = all_nodes_dict[found_path[i+1]]
                        midpoints.append(get_shared_border_midpoint(n1, n2))
                        
                    # Draw the river along the found path
                    for i in range(len(found_path) - 1):
                        current_id = found_path[i]
                        next_id = found_path[i+1]
                        edge_key = tuple(sorted([current_id, next_id]))
                        
                        if i == 0:
                            if all_nodes_dict[current_id].node_type == "Lake":
                                # Start exactly at the coastline so we don't draw lines inside the lake
                                start_pt = midpoints[0]
                            else:
                                # Spring starts at its center
                                start_pt = all_nodes_dict[current_id]
                        else:
                            # Internal rivers bypass the region center and connect directly from the previous border
                            start_pt = midpoints[i-1]
                            
                        # River always exits the region at the next border midpoint
                        end_pt = midpoints[i]
                        
                        curved_path = generate_curved_path(start_pt, end_pt, offset=self.width/200.0)
                        self.edges.append({"type": "HAS_RIVER", "from": current_id, "to": next_id, "path": json.dumps(curved_path)})
                        
                        if edge_key in river_edges_drawn:
                            # This river just merged into an existing river at the border.
                            # We can stop here, because the rest of the path is already drawn!
                            break
                            
                        river_edges_drawn.add(edge_key)

        for n in kingdoms + duchies + counties + mountains + seas:
            if hasattr(n, 'shapely_poly'):
                del n.shapely_poly
            self.nodes[n.id] = n
            
        return [n.to_dict() for n in self.nodes.values()], self.edges
