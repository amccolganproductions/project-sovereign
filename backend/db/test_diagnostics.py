import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
#!/usr/bin/env python3
import numpy as np
import scipy.ndimage
import scipy.spatial
from shapely.geometry import Polygon, box, LineString
import random
import math
import os
import sys

from db.tier3_map_generator import Tier3MapGenerator
from db.test_tier3_voronoi import VoronoiLayoutGenerator, DISTRICT_BUILDINGS, BUILDING_CATALOG, bounded_voronoi

class DiagnosticLayoutGenerator(VoronoiLayoutGenerator):
    def _generate_roads_and_bridges(self):
        import heapq
        
        unique_edges = {}
        rounded_vertices = set()
        
        buildable_cell_indices = [idx for idx, cell in enumerate(self.cells) if cell["is_buildable"]]
        
        for cell_idx in buildable_cell_indices:
            cell = self.cells[cell_idx]
            poly = cell["polygon"]
            if poly is None or poly.is_empty:
                continue
            
            coords = list(poly.exterior.coords)
            for i in range(len(coords) - 1):
                p1 = coords[i]
                p2 = coords[i+1]
                
                v1 = (round(p1[0], 2), round(p1[1], 2))
                v2 = (round(p2[0], 2), round(p2[1], 2))
                if v1 == v2:
                    continue
                
                edge_key = tuple(sorted([v1, v2]))
                rounded_vertices.add(v1)
                rounded_vertices.add(v2)
                
                if edge_key not in unique_edges:
                    unique_edges[edge_key] = {
                        "cells": [],
                        "vertices": edge_key
                    }
                unique_edges[edge_key]["cells"].append(cell_idx)
                
        # Build adjacency list with water exclusion and steep penalties
        adj = {v: {} for v in rounded_vertices}
        
        for edge_key, info in unique_edges.items():
            v1, v2 = edge_key
            
            is_in_water = False
            for t in [0.25, 0.5, 0.75]:
                px = v1[0] + (v2[0] - v1[0]) * t
                py = v1[1] + (v2[1] - v1[1]) * t
                ipx = max(0, min(self.size - 1, int(px)))
                ipy = max(0, min(self.size - 1, int(py)))
                if self.water_mask[ipy, ipx]:
                    is_in_water = True
                    break
            if is_in_water:
                continue
                
            is_steep = False
            for t in [0.25, 0.5, 0.75]:
                px = v1[0] + (v2[0] - v1[0]) * t
                py = v1[1] + (v2[1] - v1[1]) * t
                ipx = max(0, min(self.size - 1, int(px)))
                ipy = max(0, min(self.size - 1, int(py)))
                if self.steep_mask[ipy, ipx]:
                    is_steep = True
                    break
            
            length = math.hypot(v1[0] - v2[0], v1[1] - v2[1])
            weight = length * 10.0 if is_steep else length
            
            adj[v1][v2] = {
                "weight": weight,
                "length": length,
                "type": "normal",
                "cells": info["cells"],
                "edge_key": edge_key
            }
            adj[v2][v1] = {
                "weight": weight,
                "length": length,
                "type": "normal",
                "cells": info["cells"],
                "edge_key": edge_key
            }
            
        print(f"      [Diag] Rounded vertices: {len(rounded_vertices)}")
        print(f"      [Diag] Normal edges in graph: {len(unique_edges)}")
        
        # Detect bridge and ferry candidate crossings
        bank_vertices = []
        if np.any(self.water_mask):
            for v in rounded_vertices:
                vx = max(0, min(self.size - 1, int(v[0])))
                vy = max(0, min(self.size - 1, int(v[1])))
                is_near_water = False
                for dx in range(-12, 13, 4):
                    for dy in range(-12, 13, 4):
                        nx = max(0, min(self.size - 1, vx + dx))
                        ny = max(0, min(self.size - 1, vy + dy))
                        if self.water_mask[ny, nx]:
                            is_near_water = True
                            break
                    if is_near_water:
                        break
                if is_near_water:
                    bank_vertices.append(v)
                    
        print(f"      [Diag] Bank vertices found: {len(bank_vertices)}")
        
        crossings = []
        for i in range(len(bank_vertices)):
            vA = bank_vertices[i]
            vAx = max(0, min(self.size - 1, int(vA[0])))
            vAy = max(0, min(self.size - 1, int(vA[1])))
            if self.water_mask[vAy, vAx]:
                continue
                
            for j in range(i + 1, len(bank_vertices)):
                vB = bank_vertices[j]
                vBx = max(0, min(self.size - 1, int(vB[0])))
                vBy = max(0, min(self.size - 1, int(vB[1])))
                if self.water_mask[vBy, vBx]:
                    continue
                    
                d = math.hypot(vA[0] - vB[0], vA[1] - vB[1])
                if 5.0 <= d <= 90.0:
                    mid_x = (vA[0] + vB[0]) / 2.0
                    mid_y = (vA[1] + vB[1]) / 2.0
                    im_x = max(0, min(self.size - 1, int(mid_x)))
                    im_y = max(0, min(self.size - 1, int(mid_y)))
                    
                    if self.water_mask[im_y, im_x]:
                        crossings.append((d, vA, vB))
                        
        print(f"      [Diag] Raw crossing candidates: {len(crossings)}")
        
        # Filter crossings
        crossings.sort()
        selected_crossings = []
        for d, vA, vB in crossings:
            too_close = False
            for _, sA, sB in selected_crossings:
                if math.hypot(vA[0] - sA[0], vA[1] - sA[1]) < 35.0 or \
                   math.hypot(vB[0] - sB[0], vB[1] - sB[1]) < 35.0 or \
                   math.hypot(vA[0] - sB[0], vA[1] - sB[1]) < 35.0 or \
                   math.hypot(vB[0] - sA[0], vB[1] - sA[1]) < 35.0:
                    too_close = True
                    break
            if not too_close:
                selected_crossings.append((d, vA, vB))
                
        print(f"      [Diag] Selected filtered crossings: {len(selected_crossings)}")
        for idx, (d, vA, vB) in enumerate(selected_crossings):
            c_type = "bridge" if d < 35.0 else "ferry"
            print(f"        Crossing {idx+1}: {c_type} of len {d:.2f} px from {vA} to {vB}")
            
        # Superclass call to perform actual generation
        super()._generate_roads_and_bridges()

if __name__ == "__main__":
    tests = [
        {"name": "voronoi_02_village_river",
         "size": 800,  "etype": "plains", "coast": False, "river": True,  "stype": "Village", "seed": 633499},
        {"name": "voronoi_03_village_hills_forest",
         "size": 800,  "etype": "hills",  "coast": False, "river": True,  "stype": "Village", "seed": 55299},
        {"name": "voronoi_05_town_river",
         "size": 1000, "etype": "plains", "coast": False, "river": True,  "stype": "Town", "seed": 928821},
        {"name": "voronoi_06_town_hills_river",
         "size": 1000, "etype": "hills",  "coast": False, "river": True,  "stype": "Town", "seed": 158864},
        {"name": "voronoi_08_city_coast_river",
         "size": 2000, "etype": "plains", "coast": True,  "river": True,  "stype": "City", "seed": 626673},
        {"name": "voronoi_09_city_hills_river",
         "size": 2000, "etype": "hills",  "coast": False, "river": True,  "stype": "City", "seed": 371216},
    ]

    for t in tests:
        print(f"\n--- Diagnostic: {t['name']} (Size: {t['size']}, Seed: {t['seed']}) ---")
        terrain = Tier3MapGenerator(
            size=t["size"],
            elevation_type=t["etype"],
            has_coast=t["coast"],
            has_river=t["river"],
            seed=t["seed"],
        )
        hmap = terrain.generate()
        
        layout = DiagnosticLayoutGenerator(
            heightmap=hmap,
            size=t["size"],
            settlement_type=t["stype"],
            has_coast=t["coast"],
            has_river=t["river"],
            elevation_type=t["etype"],
            seed=t["seed"],
        )
        # Run only up to the road network generation to speed it up
        layout._analyse_terrain()
        layout._place_anchors()
        layout._scatter_seeds()
        layout._tessellate()
        layout._process_cells()
        layout._generate_roads_and_bridges()
