#!/usr/bin/env python3
"""
Tier 3 Voronoi Shrink-Wrap Layout Test
=======================================
Generates 5 test PNG visualizations showing the Voronoi-based medieval
settlement layout algorithm overlaid on procedurally generated heightmaps.

Pipeline per map:
  1. Generate heightmap via Tier3MapGenerator
  2. Compute slope map; classify water / steep / buildable zones
  3. Place district key anchors on the flattest buildable terrain
  4. Gaussian-scatter building seeds around anchors (bell-curve density)
  5. Seed dense boundary points along water + steep edges
  6. Run bounded Voronoi tessellation
  7. Clip cells to water, round corners, shrink-wrap by 2 m
  8. Render everything as a coloured overlay on the terrain PNG

Usage:
    cd backend/db
    python test_tier3_voronoi.py

Output:
    test_outputs/voronoi_01_town_plains.png
    test_outputs/voronoi_02_town_river.png
    test_outputs/voronoi_03_town_hills_river.png
    test_outputs/voronoi_04_city_coast_river.png
    test_outputs/voronoi_05_city_hills_river.png
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves

import numpy as np
import scipy.ndimage
import scipy.spatial
from PIL import Image, ImageDraw
from shapely.geometry import Polygon, box, LineString
from shapely import affinity
from shapely.ops import unary_union
import random
import math
import os
import sys
import time

from db.tier3_map_generator import Tier3MapGenerator

# ── Colour palette (R, G, B) ──────────────────────────────────
DISTRICT_COLORS = {
    "Temple":      (170, 100, 210),
    "Commercial":  (220, 175,  50),
    "Industrial":  (165, 105,  55),
    "Port":        ( 50, 135, 200),
    "Residential": (100, 175,  90),
}

BUILDING_CATALOG = {
    # Key buildings
    'Cathedral':      (35, 65, 55, 110, 'cross'),
    'City Hall':      (25, 40, 40, 70,  'rect'),
    'Town Hall':      (15, 25, 25, 45,  'rect'),
    'Market':         (30, 30, 60, 60,  'rect'),
    'Guildhall':      (20, 35, 30, 55,  'rect'),
    'Academy':        (25, 35, 35, 60,  'rect'),
    'Great Tavern':   (15, 22, 22, 35,  'rect'),
    # Residential
    'Large Farm House': (10, 18, 15, 28,  'rect'),
    'Small House':    (5,  8,  7,  12,  'rect'),
    'Big House':      (10, 14, 15, 22,  'rect'),
    # Shops & Artisans
    'Blacksmith':     (8,  12, 12, 18,  'rect'),
    'Weaver':         (6,  10, 10, 16,  'rect'),
    'Alchemist':      (6,  10, 9,  14,  'rect'),
    'Tavern':         (8,  12, 12, 20,  'rect'),
    'Inn':            (12, 18, 18, 30,  'rect'),
    'Cooper':         (7,  10, 10, 15,  'rect'),
    'Carpenter':      (8,  12, 12, 20,  'rect'),
    'Tanner':         (12, 16, 18, 28,  'rect'),
    'Barber-Surgeon': (6,  9,  8,  13,  'rect'),
    'Jeweler':        (5,  8,  8,  12,  'rect'),
    'Tailor':         (6,  9,  9,  14,  'rect'),
    'Draper':         (7,  10, 10, 16,  'rect'),
    'Mercer':         (7,  10, 10, 16,  'rect'),
    'Scribe':         (6,  9,  8,  13,  'rect'),
    'Fletcher':       (6,  10, 8,  14,  'rect'),
    'Glassblower':    (8,  12, 12, 18,  'rect'),
    'Potter':         (7,  11, 10, 16,  'rect'),
    'Brothel':        (8,  14, 12, 22,  'rect'),
    # Food & Agriculture
    'Bakery':         (7,  10, 10, 15,  'rect'),
    'Brewery':        (12, 18, 18, 30,  'rect'),
    'Windmill':       (6,  6,  9,  9,   'rect'),
    'Watermill':      (8,  12, 12, 18,  'rect'),
    'Granary':        (8,  14, 14, 26,  'rect'),
    'Fisherman\'s Hut': (5,  8,  7,  11,  'rect'),
    'Fishing Pier':   (3,  8,  5,  16,  'rect'),
    'Fish Market':    (12, 18, 20, 35,  'rect'),
    'Apiary':         (6,  8,  10, 14,  'rect'),
    # Resource & Wilderness
    'Boathouse':      (6,  10, 10, 18,  'rect'),
    'Salt Pan':       (15, 15, 30, 30,  'rect'),
    'Stonecutter':    (7,  10, 10, 16,  'rect'),
    'Masonry':        (10, 15, 18, 28,  'rect'),
    'Shepherd\'s Hut':  (4,  6,  6,  9,   'rect'),
    'Woodcutter\'s Cabin': (5,  8,  7,  12,  'rect'),
    'Charcoal Kiln':  (6,  6,  10, 10,  'rect'),
    'Hunter\'s Cabin': (5,  7,  7,  10,  'rect'),
    # Infrastructure
    'Post House':     (10, 16, 15, 26,  'rect'),
    # The sheriff's county gaol (war epic M9) — a holding pen in the shire
    # town for captives awaiting ransom or trial, not a punishment house.
    'County Gaol':    (10, 16, 14, 24,  'rect'),
    'Storehouse':     (10, 15, 15, 25,  'rect'),
    'Stables':        (10, 18, 15, 32,  'rect'),
    'Docks':          (10, 20, 20, 45,  'rect'),
    'Port Authority': (12, 18, 18, 26,  'rect'),
    'Customs House':  (12, 20, 18, 28,  'rect'),
    'Dockyard':       (20, 30, 35, 55,  'rect'),
    'Lighthouse':     (6,  6,  10, 10,  'rect'),
    'Bank':           (14, 20, 20, 30,  'rect'),
    'Wellhouse':      (4,  4,  7,  7,   'rect'),
    'Bathhouse':      (16, 25, 25, 40,  'rect'),
    'Infirmary':      (12, 20, 18, 30,  'rect'),
    'Poorhouse':      (10, 18, 15, 28,  'rect'),
    'Prison':         (12, 20, 20, 35,  'rect'),
    # Military
    'Barracks':       (12, 22, 20, 40,  'rect'),
    'Gatehouse':      (15, 15, 25, 25,  'rect'),
    'Armory':         (10, 15, 15, 25,  'rect'),
    'Watchtower':     (5,  5,  8,  8,   'rect'),
    # Religious
    'Monastery':      (20, 30, 35, 60,  'rect'),
    'Church':         (14, 22, 20, 35,  'cross'),
    'Chapel':         (8,  12, 12, 18,  'rect'),
    'Shrine':         (3,  3,  5,  5,   'rect'),
}

DISTRICT_BUILDINGS = {
    'Commercial': [
        ('Tavern', 3), ('Inn', 2), ('Bakery', 3), ('Jeweler', 1),
        ('Tailor', 2), ('Draper', 1), ('Mercer', 1),
        ('Barber-Surgeon', 2), ('Bank', 1), ('Great Tavern', 1),
        ('Storehouse', 2), ('Brothel', 2), ('Bathhouse', 1),
        ('Stables', 1),
    ],
    'Temple': [
        ('Chapel', 3), ('Monastery', 1), ('Scribe', 2),
        ('Alchemist', 2), ('Infirmary', 1), ('Shrine', 2),
        ('Small House', 4), ('Big House', 1),  # Clergy housing
        ('Church', 2), ('Poorhouse', 1),
    ],
    'Industrial': [
        ('Blacksmith', 3), ('Tanner', 2), ('Weaver', 3), ('Cooper', 2),
        ('Carpenter', 3), ('Brewery', 2), ('Potter', 2), ('Glassblower', 1),
        ('Fletcher', 2), ('Storehouse', 2), ('Stables', 2), ('Barracks', 2),
        ('Armory', 1), ('Prison', 1), ('Granary', 2), ('Masonry', 1),
        ('Stonecutter', 1),
    ],
    'Port': [
        ('Fish Market', 2), ('Port Authority', 1), ('Customs House', 1),
        ('Boathouse', 3), ('Fisherman\'s Hut', 3), ('Dockyard', 1),
        ('Lighthouse', 1), ('Fishing Pier', 2), ('Salt Pan', 1),
    ],
    'Residential': [
        ('Small House', 10), ('Big House', 3), ('Large Farm House', 2),
        ('Wellhouse', 1), ('Tavern', 1), ('Bakery', 1), ('Weaver', 1),
        ('Windmill', 1), ('Watermill', 1), ('Woodcutter\'s Cabin', 1),
        ('Charcoal Kiln', 1), ('Hunter\'s Cabin', 1), ('Apiary', 1),
        ('Shepherd\'s Hut', 1),
    ],
}


# ── Utility functions ─────────────────────────────────────────

def heightmap_to_rgb(heightmap, size):
    """Convert a float heightmap to an RGB numpy array using terrain colours."""
    img = np.zeros((size, size, 3), dtype=np.uint8)
    e = heightmap

    # Deep water
    mask = e < -0.5
    img[mask] = [20, 60, 150]

    # Shallow water
    mask = (e >= -0.5) & (e < 0)
    t = np.clip(((e[mask] + 0.5) * 100).astype(int), 0, 50)
    img[mask, 0] = (40 + t).astype(np.uint8)
    img[mask, 1] = (100 + t).astype(np.uint8)
    img[mask, 2] = np.minimum(200 + t, 250).astype(np.uint8)

    # Sand / beach
    mask = (e >= 0) & (e < 0.1)
    img[mask] = [210, 200, 160]

    # Grass / plains
    mask = (e >= 0.1) & (e < 0.6)
    img[mask] = [80, 160, 80]

    # Hills / dirt
    mask = (e >= 0.6) & (e < 1.2)
    img[mask] = [120, 100, 60]

    # Mountain rock
    mask = (e >= 1.2) & (e < 1.8)
    img[mask] = [140, 140, 140]

    # Snow
    mask = e >= 1.8
    img[mask] = [240, 240, 240]
    return img


def _poly_xy(poly):
    """Shapely polygon -> list of (int x, int y) for PIL drawing."""
    if poly is None or poly.is_empty:
        return []
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    if poly.geom_type not in ("Polygon",):
        return []  # skip Point, LineString, etc.
    return [(int(x), int(y)) for x, y in poly.exterior.coords]


def bounded_voronoi(points, xmin, ymin, xmax, ymax):
    """
    Compute Voronoi tessellation bounded to [xmin,xmax] x [ymin,ymax].
    Uses point-mirroring to guarantee finite regions for all input seeds.
    Returns a list of Shapely Polygon (one per input point, or None).
    """
    pts = np.array(points, dtype=np.float64)
    n = len(pts)
    if n < 4:
        return [None] * n

    # Tiny jitter to avoid collinear / duplicate issues
    pts += np.random.uniform(-0.05, 0.05, pts.shape)

    # Mirror across all 4 bounding edges
    mirrored = np.vstack([
        pts,
        np.column_stack([2 * xmin - pts[:, 0], pts[:, 1]]),
        np.column_stack([2 * xmax - pts[:, 0], pts[:, 1]]),
        np.column_stack([pts[:, 0], 2 * ymin - pts[:, 1]]),
        np.column_stack([pts[:, 0], 2 * ymax - pts[:, 1]]),
    ])

    try:
        vor = scipy.spatial.Voronoi(mirrored)
    except scipy.spatial.QhullError:
        return [None] * n

    bbox = box(xmin, ymin, xmax, ymax)
    result = []
    for i in range(n):
        region_idx = vor.point_region[i]
        vert_indices = vor.regions[region_idx]
        if -1 in vert_indices or len(vert_indices) < 3:
            result.append(None)
            continue
        verts = [tuple(vor.vertices[v]) for v in vert_indices]
        try:
            poly = Polygon(verts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            clipped = poly.intersection(bbox)
            result.append(clipped if not clipped.is_empty else None)
        except Exception:
            result.append(None)
    return result


def get_building_tier(bname):
    """Categorize catalog buildings into size tiers to enforce matching exclusions."""
    large_bldgs = {'Cathedral', 'Monastery', 'Guildhall', 'Large Farm House', 'Market', 'Academy'}
    medium_bldgs = {
        'Church', 'Inn', 'Barracks', 'Stables', 'Tanner', 'Bathhouse', 'Prison', 'Dockyard',
        'Customs House', 'Port Authority', 'Town Hall', 'City Hall', 'Great Tavern',
        'Fish Market', 'Docks', 'Brewery', 'Weaver', 'Carpenter', 'Masonry', 'Storehouse',
        'Poorhouse', 'Gatehouse', 'Archery & Training Yard', 'Post House'
    }
    if bname in large_bldgs:
        return "large"
    elif bname in medium_bldgs:
        return "medium"
    else:
        return "small"


def roll_settlement_parameters(settlement_type, seed):
    rng = random.Random(seed + 999)
    if settlement_type == "Village":
        n_target = rng.randint(15, 60)
        # Scale size between 500 and 800 based on n_target (15 to 60)
        size = int(500 + (n_target - 15) * (300 / 45))
    elif settlement_type == "Town":
        n_target = rng.randint(100, 350)
        # Scale size between 700 and 1000 based on n_target (100 to 350)
        size = int(700 + (n_target - 100) * (300 / 250))
    elif settlement_type == "City":
        n_target = rng.randint(300, 800)
        # Scale size between 1200 and 1800 based on n_target (300 to 800)
        size = int(1200 + (n_target - 300) * (600 / 500))
    else:
        n_target = 30
        size = 800
    return n_target, size


# ── Main layout generator ─────────────────────────────────────

class VoronoiLayoutGenerator:
    def __init__(self, heightmap, size, settlement_type,
                 has_coast, has_river, elevation_type, seed, kings_road=None, n_target=None):
        self.heightmap = heightmap
        self.size = size
        self.settlement_type = settlement_type  # "Village", "Town", or "City"
        self.has_coast = has_coast
        self.has_river = has_river
        self.elevation_type = elevation_type    # "plains" or "hills"
        self.seed = seed
        self.kings_road = kings_road
        self.n_target = n_target

        random.seed(seed + 7777)
        np.random.seed(seed + 7777)

        # Terrain analysis results
        self.water_mask = None
        self.steep_mask = None
        self.elevated_mask = None   # terrain too high to build on
        self.buildable_mask = None
        self.slope_map = None
        self.water_poly = Polygon()
        self.impassable_poly = Polygon()  # steep + elevated terrain polygon

        # Shape deformation: random lobes for non-circular settlement outlines
        self._shape_lobes = None

        # Layout data
        self.anchors = []   # (x, y, name, district)
        self.seeds = []     # (x, y, seed_type, district)
        self.cells = []     # list of dicts
        self.road_edges = {}
        self.road_types = {}

    # ───────────────────────────────────────────────────────────
    def generate(self):
        t0 = time.time()
        print("  [1/7] Analysing terrain …")
        self._analyse_terrain()

        print("  [2/7] Placing district anchors …")
        self._place_anchors()

        print("  [3/7] Scattering building seeds …")
        self._scatter_seeds()

        # ── Anchor-first cell sizing loop ──
        # Tessellate → process → check anchors fit → if not, remove nearby
        # seeds and re-tessellate.  Max 4 retries.
        MAX_ANCHOR_RETRIES = 4
        for retry in range(MAX_ANCHOR_RETRIES + 1):
            n_seeds = len(self.seeds)
            if retry == 0:
                print(f"  [4/7] Tessellating {n_seeds} seeds …")
            else:
                print(f"    Anchor retry {retry}: re-tessellating {n_seeds} seeds …")
            self._tessellate()

            n_cells = len(self.cells)
            if retry == 0:
                print(f"  [5/7] Processing {n_cells} cells (clip / round / shrink) …")
            self._process_cells()

            # Check if all anchor footprints fit
            if retry < MAX_ANCHOR_RETRIES:
                removed = self._grow_anchor_cells()
                if removed == 0:
                    break  # All anchors fit (or Market-type that don't need fitting)
            # else: last retry, proceed regardless

        print("  [5.5/7] Assigning buildings to lots …")
        self._assign_buildings()

        print("  [6/7] Generating road network & bridges/ferries …")
        self._generate_roads_and_bridges()

        print("  [7/7] Fitting footprints …")
        rejected, total = self._fit_footprints()
        self._print_manifest()

        elapsed = time.time() - t0
        print(f"  Layout generated in {elapsed:.1f}s  |  Footprints: {total - rejected}/{total} fitted, {rejected} rejected")
        return self

    # ───────────────────────────────────────────────────────────
    def _grow_anchor_cells(self):
        """Check if anchor buildings fit in their lots at minimum dimensions.
        If not, remove the closest building seeds to grow the anchor cell.
        Returns the number of seeds removed (0 = all anchors fit)."""
        seeds_to_remove = set()  # indices into self.seeds

        for cell in self.cells:
            if cell.get("seed_type") != "anchor":
                continue
            anchor_idx_in_anchors = None
            # Map seed_idx back to anchor list
            si = cell.get("seed_idx", -1)
            if si < len(self.anchors):
                anchor_idx_in_anchors = si
            if anchor_idx_in_anchors is None:
                continue

            bname = self.anchors[anchor_idx_in_anchors][2]
            cat = BUILDING_CATALOG.get(bname)
            if cat is None or bname == "Market":
                continue  # Market uses lot shape, always fits

            lot = cell.get("lot")
            if lot is None or lot.is_empty:
                # No lot at all — definitely need to grow
                ax = self.anchors[anchor_idx_in_anchors][0]
                ay = self.anchors[anchor_idx_in_anchors][1]
                self._remove_closest_building_seeds(ax, ay, 5, seeds_to_remove)
                continue

            min_w, min_l = cat[0], cat[1]
            shape = cat[4]

            # Try fitting at min dims with multiple angles
            best_angle = self._lot_longest_axis_angle(lot)
            angles = [best_angle, best_angle + 90, best_angle + 45,
                      best_angle - 45, 0, 90]

            fits = False
            # Try in lot (shrunk polygon)
            for pos_x, pos_y in [(lot.centroid.x, lot.centroid.y)]:
                for angle in angles:
                    fp = self._make_footprint(pos_x, pos_y, min_w, min_l,
                                              shape, angle)
                    if lot.contains(fp):
                        fits = True
                        break
                if fits:
                    break

            # Also try in full polygon (pre-shrink)
            if not fits:
                full = cell.get("full_polygon", lot)
                for pos_x, pos_y in [(full.centroid.x, full.centroid.y)]:
                    for angle in angles:
                        fp = self._make_footprint(pos_x, pos_y, min_w, min_l,
                                                  shape, angle)
                        if full.contains(fp):
                            fits = True
                            break
                    if fits:
                        break

            if not fits:
                ax = self.anchors[anchor_idx_in_anchors][0]
                ay = self.anchors[anchor_idx_in_anchors][1]
                self._remove_closest_building_seeds(ax, ay, 3, seeds_to_remove)

        if seeds_to_remove:
            self.seeds = [s for i, s in enumerate(self.seeds)
                          if i not in seeds_to_remove]
            print(f"    Anchor growth: removed {len(seeds_to_remove)} seeds "
                  f"to enlarge anchor cells")
        return len(seeds_to_remove)

    def _remove_closest_building_seeds(self, ax, ay, n, exclude_set):
        """Find the n closest removable seeds to (ax,ay) and add their
        indices to exclude_set."""
        candidates = []
        for i, s in enumerate(self.seeds):
            if i in exclude_set:
                continue
            # Only remove building/filler seeds, not anchors or boundary
            if s[2] not in ("building", "filler"):
                continue
            d = math.hypot(s[0] - ax, s[1] - ay)
            candidates.append((d, i))
        candidates.sort()
        for _, idx in candidates[:n]:
            exclude_set.add(idx)

    # ---------------------------------------------------------------
    def _analyse_terrain(self):
        dy, dx = np.gradient(self.heightmap)
        self.slope_map = np.sqrt(dx ** 2 + dy ** 2)

        # Water: anything carved below the base noise floor
        self.water_mask = self.heightmap < 0.05

        # Elevation exclusion: brown hill terrain (elevation >= 0.55)
        # is visually "hilly" and should not have buildings placed on it.
        # This catches the gentle-gradient hilltops that slope alone misses.
        self.elevated_mask = self.heightmap > 0.55

        # Slope threshold – lowered to be more aggressive
        #   Plains: 0.003  (catches gentle rolling terrain)
        #   Hills:  0.008  (catches moderate hillside gradients)
        # River banks always exceed both (slope ~ 0.03+)
        if self.elevation_type == "hills":
            slope_thresh = 0.008
        else:
            slope_thresh = 0.003

        self.steep_mask = (self.slope_map > slope_thresh) | self.elevated_mask
        self.buildable_mask = ~self.water_mask & ~self.steep_mask

        # Build a Shapely polygon representing all water bodies
        self._build_water_poly()

        total = self.size * self.size
        n_build = np.count_nonzero(self.buildable_mask)
        n_water = np.count_nonzero(self.water_mask)
        n_elev  = np.count_nonzero(self.elevated_mask & ~self.water_mask)
        n_slope = np.count_nonzero((self.slope_map > slope_thresh) & ~self.water_mask & ~self.elevated_mask)
        print(f"    Buildable: {n_build/total*100:.1f}%  |  "
              f"Water: {n_water/total*100:.1f}%  |  "
              f"Elevated: {n_elev/total*100:.1f}%  |  "
              f"Steep-slope: {n_slope/total*100:.1f}%")
        print(f"    Slope range: {self.slope_map.min():.5f} - {self.slope_map.max():.5f}  "
              f"(threshold={slope_thresh})")

        # Generate random lobes for non-circular settlement shape
        n_lobes = random.randint(10, 14)
        angles = np.linspace(0, 2 * np.pi, n_lobes, endpoint=False)
        mults = [random.uniform(0.6, 1.4) for _ in range(n_lobes)]
        # Smooth by averaging neighbours
        smooth_mults = []
        for i in range(n_lobes):
            prev_i = (i - 1) % n_lobes
            next_i = (i + 1) % n_lobes
            smooth_mults.append(0.5 * mults[i] + 0.25 * mults[prev_i] + 0.25 * mults[next_i])
        self._shape_lobes = (angles, smooth_mults, n_lobes)

    def _build_water_poly(self):
        if not np.any(self.water_mask):
            return
        step = max(2, self.size // 200)
        ds = self.water_mask[::step, ::step]
        boxes = []
        for y in range(ds.shape[0]):
            for x in range(ds.shape[1]):
                if ds[y, x]:
                    boxes.append(box(x * step, y * step,
                                     (x + 1) * step, (y + 1) * step))
        if boxes:
            self.water_poly = unary_union(boxes).buffer(step * 1.5).simplify(step)

        # Also build impassable polygon from steep_mask (minus water)
        impass = self.steep_mask & ~self.water_mask
        if np.any(impass):
            step_i = max(2, self.size // 150)
            ds_i = impass[::step_i, ::step_i]
            iboxes = []
            for y in range(ds_i.shape[0]):
                for x in range(ds_i.shape[1]):
                    if ds_i[y, x]:
                        iboxes.append(box(x * step_i, y * step_i,
                                         (x + 1) * step_i, (y + 1) * step_i))
            if iboxes:
                self.impassable_poly = unary_union(iboxes).buffer(step_i).simplify(step_i)

    # ───────────────────────────────────────────────────────────
    def _find_flat_point(self, exclude_pts=None, min_dist=60, avoid_water=False):
        """Return (x, y) on the flattest buildable terrain."""
        kernel = max(30, self.size // 15)
        smoothed = scipy.ndimage.uniform_filter(
            self.slope_map.astype(np.float64), size=kernel
        )
        smoothed[~self.buildable_mask] = 999.0

        # Optional: avoid spawning close to water cells (e.g. for non-port key buildings)
        if avoid_water and np.any(self.water_mask):
            dist_px = avoid_water if isinstance(avoid_water, (int, float)) else 45
            dist_px = int(dist_px)
            # Try progressively smaller exclusion zones if the buildable area is too constrained
            for pct in [1.0, 0.6, 0.3, 0.1]:
                curr_dist = int(dist_px * pct)
                if curr_dist < 5:
                    break
                water_near = scipy.ndimage.binary_dilation(self.water_mask, iterations=curr_dist)
                if np.any(~water_near & self.buildable_mask):
                    smoothed[water_near] = 999.0
                    break

        # Gentle centre bias so settlements form toward the middle
        Y, X = np.ogrid[:self.size, :self.size]
        cdist = np.sqrt((X - self.size / 2.0) ** 2 +
                        (Y - self.size / 2.0) ** 2) / (self.size / 2.0)
        smoothed += cdist * 0.02

        # Enforce minimum distance from previously placed anchors
        if exclude_pts:
            for ex, ey in exclude_pts:
                d = np.sqrt((X - float(ex)) ** 2 + (Y - float(ey)) ** 2)
                smoothed[d < min_dist] += 999.0

        fy, fx = np.unravel_index(np.argmin(smoothed), smoothed.shape)
        return int(fx), int(fy)

    def _place_anchors(self):
        if self.settlement_type == "City":
            defs = [
                ("Market", "Commercial"),
                ("Cathedral", "Temple"),
                ("City Hall", "Commercial"),
                # The realm's mail moves through here (letters epic M4).
                ("Post House", "Commercial"),
                # The sheriff's gaol (war epic M9): captives, ransoms,
                # trial overflow — the shire's lockup, period-true.
                ("County Gaol", "Commercial"),
            ]
            spacing = random.randint(150, 300)
            extras = [("Guildhall", "Commercial", 0.5),
                      ("Academy", "Temple", 0.3)]
        elif self.settlement_type == "Town":
            defs = [
                ("Market", "Commercial"),
                ("Town Hall", "Commercial"),
                ("Post House", "Commercial"),
                ("County Gaol", "Commercial"),
            ]
            spacing = random.randint(80, 180)
            extras = [("Church", "Temple", 0.7)]
        else:  # Village
            # Villages are tiny and rural. They do not have Town Halls or Markets.
            # Their central anchor is a local Chapel or Tavern.
            defs = [
                ("Chapel", "Temple"),
            ]
            spacing = random.randint(50, 90)
            extras = [("Tavern", "Commercial", 0.6)]

        placed = []
        for name, district in defs:
            cat = BUILDING_CATALOG.get(name)
            avoid_dist = 45
            if cat:
                # Use maximum footprint length + safety buffer
                avoid_dist = cat[3] + 25
            x, y = self._find_flat_point(placed, spacing, avoid_water=avoid_dist)
            self.anchors.append((x, y, name, district))
            placed.append((x, y))

        for name, district, chance in extras:
            if random.random() < chance:
                cat = BUILDING_CATALOG.get(name)
                avoid_dist = 45
                if cat:
                    avoid_dist = cat[3] + 25
                x, y = self._find_flat_point(placed, spacing, avoid_water=avoid_dist)
                self.anchors.append((x, y, name, district))
                placed.append((x, y))

        # If we have water, add a Port anchor near the waterline
        if (self.has_coast or self.has_river) and np.any(self.water_mask):
            # Find buildable point closest to water
            water_edge = (scipy.ndimage.binary_dilation(self.water_mask, iterations=8)
                          & self.buildable_mask)
            edge_yx = np.argwhere(water_edge)
            if len(edge_yx) > 0:
                # Pick one near the centre of the water edge
                centre_y = np.mean(edge_yx[:, 0])
                centre_x = np.mean(edge_yx[:, 1])
                dists = np.sqrt((edge_yx[:, 1] - centre_x) ** 2 +
                                (edge_yx[:, 0] - centre_y) ** 2)
                best_idx = np.argmin(dists)
                px, py = int(edge_yx[best_idx, 1]), int(edge_yx[best_idx, 0])
                # Check minimum distance from existing anchors
                ok = all(math.hypot(px - ex, py - ey) > spacing * 0.6
                         for ex, ey in placed)
                if ok:
                    # For Village, place a small Boathouse instead of Docks
                    port_name = "Boathouse" if self.settlement_type == "Village" else "Docks"
                    self.anchors.append((px, py, port_name, "Port"))
                    placed.append((px, py))

        print(f"    Anchors placed: {[a[2] for a in self.anchors]}")

    # ───────────────────────────────────────────────────────────
    def _scatter_seeds(self):
        seeds = []

        # Target count and scatter area (sigma) based on settlement type
        if self.n_target is not None:
            n_target = self.n_target
        else:
            if self.settlement_type == "City":
                n_target = random.randint(500, 800)
            elif self.settlement_type == "Town":
                n_target = random.randint(200, 350)
            else: # Village
                n_target = random.randint(30, 60)

        # Store the actual target size
        self.n_target_actual = n_target

        if self.settlement_type == "City":
            sigma = self.size * 0.08
        elif self.settlement_type == "Town":
            sigma = self.size * 0.07
        else: # Village
            sigma = self.size * 0.12 # slightly wider spread relative to size

        gap_transition = sigma * 0.6

        # Anchor exclusion zones: auto-calculated from building diagonal.
        SAFETY_BUFFER = 12.0
        anchor_zones = []
        for ax, ay, name, district in self.anchors:
            cat = BUILDING_CATALOG.get(name)
            if cat is None or name == "Market":
                r = 20.0
            else:
                min_w, min_l = cat[0], cat[1]
                diag = math.sqrt(min_w ** 2 + min_l ** 2)
                r = diag * 0.55 + SAFETY_BUFFER
            anchor_zones.append((ax, ay, r))

        # Format of placed_seeds_info: (sx, sy, tier, radius)
        placed_seeds_info = []

        # Add anchors as the initial placed seeds
        for i, (ax, ay, name, district) in enumerate(self.anchors):
            r = anchor_zones[i][2]
            a_tier = "medium"
            if name in ('Cathedral', 'Monastery', 'Guildhall', 'Large Farm House', 'Market', 'Academy'):
                a_tier = "large"
            elif name in ('Church', 'Inn', 'Barracks', 'Stables', 'Tanner', 'Bathhouse', 'Prison', 'Dockyard', 
                          'Customs House', 'Port Authority', 'Town Hall', 'City Hall', 'Great Tavern', 
                          'Fish Market', 'Docks', 'Brewery', 'Weaver', 'Carpenter', 'Masonry', 'Storehouse', 
                          'Poorhouse', 'Gatehouse', 'Archery & Training Yard'):
                a_tier = "medium"
            else:
                a_tier = "small"
            seeds.append((float(ax), float(ay), "anchor", district, a_tier))
            placed_seeds_info.append((float(ax), float(ay), a_tier, r))

        # Per-anchor district radii with organic lobes
        ANCHOR_DISTRICT_RADIUS = {
            "Cathedral": 0.7,
            "Church":    0.35,
            "Market":    0.55,
            "City Hall": 0.55,
            "Guildhall": 0.45,
            "Academy":   0.4,
            "Docks":     0.5,
            "Town Hall": 0.5,
        }
        n_district_lobes = 8
        anchor_district_lobes = {}
        for i, (ax, ay, name, district) in enumerate(self.anchors):
            lobes = [random.uniform(0.6, 1.4) for _ in range(n_district_lobes)]
            smoothed = []
            for j in range(n_district_lobes):
                prev_j = (j - 1) % n_district_lobes
                next_j = (j + 1) % n_district_lobes
                smoothed.append(0.5 * lobes[j] + 0.25 * lobes[prev_j] + 0.25 * lobes[next_j])
            anchor_district_lobes[i] = smoothed

        def _district_radius_at_angle(anchor_idx, angle, anchor_name):
            mult = ANCHOR_DISTRICT_RADIUS.get(anchor_name, 0.5)
            r = sigma * mult
            a = angle % (2 * math.pi)
            frac = a / (2 * math.pi) * n_district_lobes
            i0 = int(frac) % n_district_lobes
            i1 = (i0 + 1) % n_district_lobes
            t = frac - int(frac)
            lobe_mult = anchor_district_lobes[anchor_idx][i0] * (1 - t) + anchor_district_lobes[anchor_idx][i1] * t
            return r * lobe_mult

        MIXING_CHANCE = 0.12
        MIX_OPTIONS = ["Temple", "Commercial", "Industrial"]

        lobe_angles, lobe_mults, n_lobes = self._shape_lobes

        def _get_sigma_at_angle(angle):
            a = angle % (2 * np.pi)
            frac = a / (2 * np.pi) * n_lobes
            i0 = int(frac) % n_lobes
            i1 = (i0 + 1) % n_lobes
            t = frac - int(frac)
            return lobe_mults[i0] * (1 - t) + lobe_mults[i1] * t

        # -- Gaussian scatter around anchors --
        attempts = 0
        n_placed = 0
        while n_placed < n_target and attempts < n_target * 30:
            attempts += 1
            anchor = random.choice(self.anchors)

            # Pick random direction and use lobe-deformed sigma
            angle = random.uniform(0, 2 * math.pi)
            sigma_here = sigma * _get_sigma_at_angle(angle)
            dist = abs(random.gauss(0, sigma_here))
            sx = anchor[0] + dist * math.cos(angle)
            sy = anchor[1] + dist * math.sin(angle)
            ix, iy = int(sx), int(sy)

            if ix < 3 or ix >= self.size - 3 or iy < 3 or iy >= self.size - 3:
                continue
            if not self.buildable_mask[iy, ix]:
                continue

            # Respect anchor exclusion zones first
            if any(math.hypot(sx - az[0], sy - az[1]) < az[2] for az in anchor_zones):
                continue

            # Determine the lot tier for this seed
            if self.settlement_type == "Village":
                tier = random.choices(["large", "medium", "small"], weights=[0.35, 0.10, 0.55], k=1)[0]
            else:
                tier = random.choices(["large", "medium", "small"], weights=[0.08, 0.17, 0.75], k=1)[0]

            # Assign seed spacing exclusion radius based on selected tier
            if tier == "large":
                r_new = random.uniform(40, 50)
            elif tier == "medium":
                r_new = random.uniform(25, 30)
            else:
                r_new = random.uniform(12, 18)

            # Larger cells for Villages (people have bigger gardens/yards, less density)
            if self.settlement_type == "Village":
                r_new *= 1.6

            # Distance-adaptive scaling: keep core tighter in towns/cities, leave villages fully spacious
            if self.settlement_type != "Village":
                d_to_center = min(math.hypot(sx - a[0], sy - a[1]) for a in self.anchors)
                t = min(1.0, d_to_center / gap_transition)
                r_new *= (0.85 + 0.3 * t)

            # Check symmetric exclusion distance against all placed seeds
            conflict = False
            for px, py, p_tier, p_radius in placed_seeds_info:
                dist = math.hypot(sx - px, sy - py)
                if dist < (r_new + p_radius) * 0.5:
                    conflict = True
                    break
            if conflict:
                continue

            # District assignment: check each anchor with its organic radius
            best_d = float("inf")
            best_anchor_dist = "Residential"
            in_district = False
            for ai, a in enumerate(self.anchors):
                d = math.hypot(sx - a[0], sy - a[1])
                angle_to_anchor = math.atan2(sy - a[1], sx - a[0])
                r = _district_radius_at_angle(ai, angle_to_anchor, a[2])
                if d < r and d < best_d:
                    best_d = d
                    best_anchor_dist = a[3]
                    in_district = True
            if in_district:
                district = best_anchor_dist
            else:
                district = "Residential"
                if random.random() < MIXING_CHANCE:
                    district = random.choice(MIX_OPTIONS)

            seeds.append((sx, sy, "building", district, tier))
            placed_seeds_info.append((sx, sy, tier, r_new))
            n_placed += 1

        # -- Thin out ~15% of core building seeds for larger lots in Towns/Cities --
        thinned_building_seeds = []
        n_thinned = 0
        if self.settlement_type != "Village":
            core_radius = sigma * 0.3
            for s in seeds[len(self.anchors):]:
                if s[2] == 'building':
                    d_to_anchor = min(math.hypot(s[0] - a[0], s[1] - a[1]) for a in self.anchors)
                    if d_to_anchor < core_radius and random.random() < 0.15:
                        n_thinned += 1
                        continue
                thinned_building_seeds.append(s)
            seeds = list(seeds[:len(self.anchors)]) + thinned_building_seeds
        else:
            thinned_building_seeds = list(seeds[len(self.anchors):])
            seeds = list(seeds[:len(self.anchors)]) + thinned_building_seeds

        # Rebuild placed coordinates list for filler gap checks
        placed = [(s[0], s[1]) for s in seeds]
        n_placed -= n_thinned
        if n_thinned > 0:
            print(f"    Core thinning: removed {n_thinned} seeds within {core_radius:.0f}px of anchors")

        # -- Filler seeds for outskirts --
        n_filler = 0
        filler_gap = 50.0 if self.settlement_type == "Village" else 30.0
        filler_target = n_target // 8 if self.settlement_type == "Village" else n_target // 6
        filler_attempts = 0
        while n_filler < filler_target and filler_attempts < filler_target * 20:
            filler_attempts += 1
            fx = random.uniform(20, self.size - 20)
            fy = random.uniform(20, self.size - 20)
            ifx, ify = int(fx), int(fy)
            if not self.buildable_mask[ify, ifx]:
                continue
            if any(math.hypot(fx - px, fy - py) < filler_gap for px, py in placed):
                continue
            seeds.append((fx, fy, "filler", "Filler", "small"))
            placed.append((fx, fy))
            n_filler += 1

        # -- Boundary seeds along water edge --
        n_water_boundary = 0
        if np.any(self.water_mask):
            edge = (scipy.ndimage.binary_dilation(self.water_mask, iterations=3) & ~self.water_mask)
            yx = np.argwhere(edge)
            if len(yx):
                step = max(1, len(yx) // 200)
                for idx in range(0, len(yx), step):
                    seeds.append((float(yx[idx, 1]), float(yx[idx, 0]), "boundary_water", "Water", "small"))
                    n_water_boundary += 1

        # -- Boundary seeds along steep edge --
        n_steep_boundary = 0
        if np.any(self.steep_mask):
            edge = (scipy.ndimage.binary_dilation(self.steep_mask, iterations=3)
                    & ~self.steep_mask
                    & scipy.ndimage.binary_dilation(self.buildable_mask, iterations=15))
            yx = np.argwhere(edge)
            if len(yx):
                step = max(1, len(yx) // 120)
                for idx in range(0, len(yx), step):
                    seeds.append((float(yx[idx, 1]), float(yx[idx, 0]), "boundary_steep", "Steep", "small"))
                    n_steep_boundary += 1

        # -- Sparse seeds inside water --
        n_water_inner = 0
        if np.any(self.water_mask):
            yx = np.argwhere(self.water_mask)
            n_w = min(40, max(5, len(yx) // 400))
            if n_w > 0 and len(yx) > n_w:
                idxs = np.random.choice(len(yx), n_w, replace=False)
                for idx in idxs:
                    seeds.append((float(yx[idx, 1]), float(yx[idx, 0]), "water", "Water", "small"))
                    n_water_inner += 1

        # -- Sparse seeds inside steep terrain --
        n_steep_inner = 0
        if np.any(self.steep_mask):
            yx = np.argwhere(self.steep_mask)
            n_s = min(30, max(3, len(yx) // 600))
            if n_s > 0 and len(yx) > n_s:
                idxs = np.random.choice(len(yx), n_s, replace=False)
                for idx in idxs:
                    seeds.append((float(yx[idx, 1]), float(yx[idx, 0]), "steep", "Steep", "small"))
                    n_steep_inner += 1

        self.seeds = seeds
        print(f"    Seeds: {len(seeds)} total  "
              f"({len(self.anchors)} anchors, {n_placed} buildings, "
              f"{n_filler} filler, "
              f"{n_water_boundary} water-bnd, {n_steep_boundary} steep-bnd, "
              f"{n_water_inner} water-inner, {n_steep_inner} steep-inner)")

    # ───────────────────────────────────────────────────────────
    def _tessellate(self):
        pts = [(s[0], s[1]) for s in self.seeds]
        polygons = bounded_voronoi(pts, 0, 0, self.size, self.size)

        self.cells = []
        for i, poly in enumerate(polygons):
            if poly is None:
                continue
            st = self.seeds[i][2]
            self.cells.append({
                "polygon": poly,
                "raw_polygon": poly,
                "seed_idx": i,
                "seed_type": st,
                "is_buildable": st in ("anchor", "building"),
                "district": self.seeds[i][3],
                "sx": self.seeds[i][0],
                "sy": self.seeds[i][1],
                "lot": None,
                "tier": self.seeds[i][4] if len(self.seeds[i]) > 4 else "small",
            })

    # ───────────────────────────────────────────────────────────
    def _process_cells(self):
        # Rounding radius scales with map size for organic look
        round_r = max(3.0, self.size * 0.004)
        n_ok = 0
        n_skip = 0

        # Precompute anchor centre for distance-adaptive road widths
        if self.anchors:
            cx = sum(a[0] for a in self.anchors) / len(self.anchors)
            cy = sum(a[1] for a in self.anchors) / len(self.anchors)
        else:
            cx, cy = self.size / 2, self.size / 2

        # Road-width transition: dense core = alleyways, outskirts = proper roads
        road_core = 1.5    # alleyway width in dense centre
        road_edge = 4.0    # full road width on outskirts
        road_transition = self.size * 0.12  # ~120m for 1000px town, 240m for city

        for cell in self.cells:
            poly = cell["polygon"]

            # 1. Clip against water polygon
            if not self.water_poly.is_empty:
                try:
                    poly = poly.difference(self.water_poly)
                except Exception:
                    pass

            # 1b. Clip against impassable (steep + elevated) polygon
            if not self.impassable_poly.is_empty:
                try:
                    poly = poly.difference(self.impassable_poly)
                except Exception:
                    pass

            # Take the largest fragment if MultiPolygon
            if poly and poly.geom_type == "MultiPolygon":
                poly = max(poly.geoms, key=lambda g: g.area)

            # Store the clipped polygon as both polygon and raw_polygon before buildable skip
            cell["polygon"] = poly
            cell["raw_polygon"] = poly

            if not cell["is_buildable"]:
                continue

            if poly is None or poly.is_empty:
                n_skip += 1
                continue

            # Skip degenerate geometries (Point, LineString, etc.)
            if poly.geom_type != "Polygon":
                n_skip += 1
                continue

            # 2. Round corners using buffer → debuffer (morphological closing)
            try:
                rounded = poly.buffer(round_r, resolution=8).buffer(-round_r, resolution=8)
                if not rounded.is_empty:
                    if rounded.geom_type == "MultiPolygon":
                        rounded = max(rounded.geoms, key=lambda g: g.area)
                    poly = rounded
            except Exception:
                pass

            cell["polygon"] = poly

            # 3. Shrink-wrap: distance-adaptive road corridor
            #    Dense core = narrow alleyways (1.5m), outskirts = full roads (4m)
            #    Anchor cells get ZERO shrink-wrap to maximize lot area for key buildings
            seed_type = cell.get("seed_type", "building")
            if seed_type == "anchor":
                road_width = 0.5  # minimal buffer for anchors — roads around them are wider naturally
            else:
                d_center = math.hypot(cell["sx"] - cx, cell["sy"] - cy)
                t = min(1.0, d_center / road_transition)
                road_width = road_core + (road_edge - road_core) * t

            # Store the full polygon before shrinking (for force-fit fallback)
            cell["full_polygon"] = poly

            try:
                lot = poly.buffer(-road_width, resolution=8)
                if lot.is_empty:
                    n_skip += 1
                    continue
                if lot.geom_type == "MultiPolygon":
                    lot = max(lot.geoms, key=lambda g: g.area)
                cell["lot"] = lot
                cell["road_width"] = road_width  # store for debug
                n_ok += 1
            except Exception:
                n_skip += 1

        print(f"    Buildable lots created: {n_ok}  |  Skipped (too small / water): {n_skip}")

    # ───────────────────────────────────────────────────────────
    def _generate_roads_and_bridges(self):
        """Extract cell boundaries, construct Candidate Road Graph, detect bridge/ferry crossings,
        run MST to connect anchors (Arterial Backbone), add dense streets in core,
        and run Dijkstra to connect remote outlying buildings (Tracks)."""
        import heapq
        
        unique_edges = {} # (v1, v2) -> { "cells": [cell_indices], "vertices": (v1, v2) }
        rounded_vertices = set()
        
        buildable_cell_indices = [idx for idx, cell in enumerate(self.cells) if cell["is_buildable"]]
        
        # Loop over ALL cells to construct the complete Candidate Road Graph across filler, boundary, and buildable cells
        for cell_idx, cell in enumerate(self.cells):
            poly = cell.get("raw_polygon", cell["polygon"])
            if poly is None or poly.is_empty:
                continue
            if poly.geom_type != "Polygon":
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
        adj_all = {v: {} for v in rounded_vertices}
        
        for edge_key, info in unique_edges.items():
            v1, v2 = edge_key
            
            # Water check (roads MUST avoid water)
            is_in_water = False
            for t in [0.25, 0.5, 0.75]:
                px = v1[0] + (v2[0] - v1[0]) * t
                py = v1[1] + (v2[1] - v1[1]) * t
                ipx = max(0, min(self.size - 1, int(px)))
                ipy = max(0, min(self.size - 1, int(py)))
                if self.water_mask[ipy, ipx]:
                    is_in_water = True
                    break
                
            # Steep slope penalty (hills as last resort)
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
            
            if not is_in_water:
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
            
            # Populate adj_all (roads that can cross water as bridges)
            weight_all = length * 30.0 if is_in_water else weight
            type_all = "bridge" if is_in_water else "normal"
            
            adj_all[v1][v2] = {
                "weight": weight_all,
                "length": length,
                "type": type_all,
                "cells": info["cells"],
                "edge_key": edge_key
            }
            adj_all[v2][v1] = {
                "weight": weight_all,
                "length": length,
                "type": type_all,
                "cells": info["cells"],
                "edge_key": edge_key
            }
            
        # ──────────────────────────────────────────────────────────────────
        # Water crossing detection — two-phase approach
        #
        # Phase 1 (Connectivity): Buildings in separate graph components
        #   are truly cut off by water. Add a crossing per cluster.
        #
        # Phase 2 (Shortcut): Buildings within the SAME component but on
        #   opposite sides of a river can technically reach each other by
        #   going the long way around the river endpoints. We detect this
        #   and add a shortcut crossing through the densest population.
        # ──────────────────────────────────────────────────────────────────
        from collections import deque
        from shapely.geometry import Point

        scale_fac = self.size / 1000.0
        # City bridges can be up to 100m, whereas smaller settlements use 80m
        bridge_limit_m = 100.0 if self.settlement_type == "City" else 80.0
        bridge_max = bridge_limit_m * scale_fac
        ferry_max = 300.0 * scale_fac
        step = max(2, self.size // 200)
        bank_threshold = max(80.0, step * 25.0)

        selected_crossings = []

        if not self.water_poly.is_empty:
            # Helper: collect bank vertices from a set of graph vertices
            def _collect_bank(vertex_set):
                bank = []
                for v in vertex_set:
                    vx = max(0, min(self.size - 1, int(v[0])))
                    vy = max(0, min(self.size - 1, int(v[1])))
                    if self.water_mask[vy, vx]:
                        continue
                    if self.water_poly.distance(Point(v)) < bank_threshold:
                        bank.append(v)
                return bank

            # Helper: find best crossing between two sets of bank vertices,
            # scored by proximity to buildings on each side
            def _find_best_crossing(bank_A, seeds_A, bank_B, seeds_B):
                best_score = float('inf')
                best = None
                for vA in bank_A:
                    dA = min(math.hypot(vA[0]-sx, vA[1]-sy) for sx, sy in seeds_A) if seeds_A else 0
                    for vB in bank_B:
                        d = math.hypot(vA[0]-vB[0], vA[1]-vB[1])
                        if d < 5.0 or d > ferry_max:
                            continue
                        line = LineString([vA, vB])
                        if not line.intersects(self.water_poly):
                            continue
                        dB = min(math.hypot(vB[0]-sx, vB[1]-sy) for sx, sy in seeds_B) if seeds_B else 0
                        score = d * 0.3 + 0.7 * (dA + dB)
                        if score < best_score:
                            best_score = score
                            best = (d, vA, vB)
                return best

            # ── Phase 1: Connectivity crossings ──
            comp_id = {}
            components = []
            for v in rounded_vertices:
                if v in comp_id:
                    continue
                comp = set()
                queue = deque([v])
                cid = len(components)
                comp_id[v] = cid
                while queue:
                    curr = queue.popleft()
                    comp.add(curr)
                    for neighbor in adj.get(curr, {}):
                        if neighbor not in comp_id:
                            comp_id[neighbor] = cid
                            queue.append(neighbor)
                components.append(comp)

            # Map components to building cells (must actually have a building assigned)
            comp_buildings = {}
            for cell_idx in buildable_cell_indices:
                cell = self.cells[cell_idx]
                if "building_name" not in cell:
                    continue
                poly = cell.get("raw_polygon", cell["polygon"])
                if poly is None or poly.is_empty or poly.geom_type != "Polygon":
                    continue
                coords = list(poly.exterior.coords)
                for p in coords:
                    v = (round(p[0], 2), round(p[1], 2))
                    if v in comp_id:
                        ci = comp_id[v]
                        if ci not in comp_buildings:
                            comp_buildings[ci] = set()
                        comp_buildings[ci].add(cell_idx)
                        break

            main_ci = max(comp_buildings, key=lambda ci: len(comp_buildings[ci])) if comp_buildings else (0 if components else -1)

            # Phase 1: Connect disconnected building clusters to main
            for other_ci, other_cells in comp_buildings.items():
                if other_ci == main_ci or not other_cells:
                    continue
                main_bank = _collect_bank(components[main_ci])
                other_bank = _collect_bank(components[other_ci])
                if not main_bank or not other_bank:
                    continue
                main_seeds = [(self.cells[ci]["sx"], self.cells[ci]["sy"]) for ci in comp_buildings.get(main_ci, set())]
                other_seeds = [(self.cells[ci]["sx"], self.cells[ci]["sy"]) for ci in other_cells]
                best = _find_best_crossing(main_bank, main_seeds, other_bank, other_seeds)
                if best:
                    selected_crossings.append(best)

            # ── Phase 2: Direct all-pairs bank vertex scan ──
            # Find the best pair of bank vertices whose connecting line
            # genuinely crosses water, scored by proximity to buildings.
            # Both endpoints must have buildings nearby to prevent phantom
            # crossings on coasts with no buildings on the water side.
            all_building_cells = set()
            for cells_set in comp_buildings.values():
                all_building_cells.update(cells_set)
            all_seeds = [(self.cells[ci]["sx"], self.cells[ci]["sy"]) for ci in all_building_cells]
            all_bank = _collect_bank(rounded_vertices)
            bldg_proximity_max = 150.0 * scale_fac  # both endpoints must be this close to a building

            if all_bank and all_seeds:
                best_score = float('inf')
                best_pair = None
                for i in range(len(all_bank)):
                    vA = all_bank[i]
                    dA = min(math.hypot(vA[0]-sx, vA[1]-sy) for sx, sy in all_seeds)
                    if dA > bldg_proximity_max:
                        continue  # no buildings near this endpoint
                    for j in range(i+1, len(all_bank)):
                        vB = all_bank[j]
                        d = math.hypot(vA[0]-vB[0], vA[1]-vB[1])
                        if d < 5.0 or d > ferry_max:
                            continue
                        line = LineString([vA, vB])
                        intersection = line.intersection(self.water_poly)
                        # Must genuinely cross water (not just clip a bend)
                        if intersection.is_empty or intersection.length < 10.0:
                            continue
                        dB = min(math.hypot(vB[0]-sx, vB[1]-sy) for sx, sy in all_seeds)
                        if dB > bldg_proximity_max:
                            continue  # no buildings near this endpoint
                        score = d * 0.3 + 0.7 * (dA + dB)
                        if score < best_score:
                            best_score = score
                            best_pair = (d, vA, vB)

                if best_pair:
                    # Avoid duplicating a Phase 1 crossing at the same spot
                    is_dup = False
                    for existing in selected_crossings:
                        mid_new = ((best_pair[1][0]+best_pair[2][0])/2, (best_pair[1][1]+best_pair[2][1])/2)
                        mid_old = ((existing[1][0]+existing[2][0])/2, (existing[1][1]+existing[2][1])/2)
                        if math.hypot(mid_new[0]-mid_old[0], mid_new[1]-mid_old[1]) < 80 * scale_fac:
                            is_dup = True
                            break
                    if not is_dup:
                        selected_crossings.append(best_pair)

        # ── Add selected crossings to adjacency list ──
        for d, vA, vB in selected_crossings:
            edge_key = tuple(sorted([vA, vB]))
            if d < bridge_max:
                c_type = "bridge"
                weight = d * 1.1
            else:
                c_type = "ferry"
                weight = d * 1.3

            if vA not in adj: adj[vA] = {}
            if vB not in adj: adj[vB] = {}
            if vA not in adj_all: adj_all[vA] = {}
            if vB not in adj_all: adj_all[vB] = {}

            pA = Point(vA)
            pB = Point(vB)
            cells_A = []
            cells_B = []
            for cell_idx, cell in enumerate(self.cells):
                poly = cell.get("raw_polygon", cell["polygon"])
                if poly:
                    if poly.distance(pA) < 0.5:
                        cells_A.append(cell_idx)
                    if poly.distance(pB) < 0.5:
                        cells_B.append(cell_idx)

            adj_crossing = {
                "weight": weight, "length": d, "type": c_type,
                "cells": list(set(cells_A + cells_B)), "edge_key": edge_key
            }
            adj[vA][vB] = adj_crossing
            adj[vB][vA] = adj_crossing
            adj_all[vA][vB] = adj_crossing
            adj_all[vB][vA] = adj_crossing
            
        # Dijkstra pathfinder
        def dijkstra(start_v, target_v=None, target_set=None, graph=None):
            if graph is None:
                graph = adj
            pq = []
            heapq.heappush(pq, (0.0, start_v))
            dist = {start_v: 0.0}
            parent = {start_v: None}
            
            found_v = None
            while pq:
                d, curr = heapq.heappop(pq)
                if d > dist.get(curr, float('inf')):
                    continue
                    
                if target_v and curr == target_v:
                    found_v = curr
                    break
                if target_set and curr in target_set:
                    found_v = curr
                    break
                    
                for neighbor, info in graph.get(curr, {}).items():
                    w = info["weight"]
                    new_d = d + w
                    if neighbor not in dist or new_d < dist[neighbor]:
                        dist[neighbor] = new_d
                        parent[neighbor] = (curr, info)
                        heapq.heappush(pq, (new_d, neighbor))
                        
            if found_v is None:
                return None, None, float('inf')
                
            path_vertices = []
            path_edges_info = []
            curr = found_v
            while curr != start_v:
                path_vertices.append(curr)
                prev, info = parent[curr]
                path_edges_info.append(info)
                curr = prev
            path_vertices.append(start_v)
            path_vertices.reverse()
            path_edges_info.reverse()
            return path_vertices, path_edges_info, dist[found_v]
            
        # Map anchors to nearest vertices in Candidate Graph
        anchor_vertices = []
        for ax, ay, name, district in self.anchors:
            best_v = None
            best_d = float('inf')
            for v in rounded_vertices:
                d = math.hypot(v[0] - ax, v[1] - ay)
                if d < best_d:
                    best_d = d
                    best_v = v
            anchor_vertices.append(best_v)
            
        # Arterial Backbone using Union-Find MST on all anchors
        parent_uf = {v: v for v in anchor_vertices}
        def find_uf(u):
            if parent_uf[u] == u:
                return u
            parent_uf[u] = find_uf(parent_uf[u])
            return parent_uf[u]
        def union_uf(u, v):
            root_u = find_uf(u)
            root_v = find_uf(v)
            if root_u != root_v:
                parent_uf[root_u] = root_v
                return True
            return False
            
        anchor_pairs = []
        for i in range(len(anchor_vertices)):
            for j in range(i + 1, len(anchor_vertices)):
                v1 = anchor_vertices[i]
                v2 = anchor_vertices[j]
                path_v, path_e, cost = dijkstra(v1, target_v=v2)
                if cost < float('inf'):
                    anchor_pairs.append((cost, v1, v2, path_e))
                    
        anchor_pairs.sort()
        active_road_edges = {}
        road_vertices = set()
        active_ferries = set()

        def disable_inactive_ferries():
            pass  # Crossings are placed optimally via component analysis; no penalty needed

        def activate_path(path_e, road_type_fallback="arterial"):
            for info in path_e:
                ek = info["edge_key"]
                if info["type"] == "ferry":
                    active_ferries.add(ek)
                    if len(active_ferries) >= 2:
                        disable_inactive_ferries()
                active_road_edges[ek] = {
                    "type": road_type_fallback if info["type"] == "normal" else info["type"],
                    "info": info
                }
                road_vertices.add(ek[0])
                road_vertices.add(ek[1])

        for cost, v1, v2, path_e in anchor_pairs:
            if find_uf(v1) != find_uf(v2):
                # Re-compute path using current active_ferries state to respect active ferry limit
                path_v, path_e, cost = dijkstra(v1, target_v=v2)
                if cost < float('inf'):
                    union_uf(v1, v2)
                    activate_path(path_e, "arterial")
                    
        # Ensure at least all anchor vertices are in the connected set
        for v in anchor_vertices:
            road_vertices.add(v)
            
        # Dense Core Grid
        if self.settlement_type == "City":
            D_dense = 100.0
        elif self.settlement_type == "Town":
            D_dense = 60.0
        else: # Village
            D_dense = 35.0
            
        for edge_key, info in unique_edges.items():
            if edge_key in active_road_edges:
                continue
                
            v1, v2 = edge_key
            if v2 not in adj.get(v1, {}):
                continue
                
            e_info = adj[v1][v2]
            if e_info["type"] != "normal":
                continue
                
            cells_sharing = info["cells"]
            if len(cells_sharing) >= 2:
                c1 = self.cells[cells_sharing[0]]
                c2 = self.cells[cells_sharing[1]]
                
                dist_1 = min(math.hypot(c1["sx"] - ax, c1["sy"] - ay) for ax, ay, _, _ in self.anchors)
                dist_2 = min(math.hypot(c2["sx"] - ax, c2["sy"] - ay) for ax, ay, _, _ in self.anchors)
                
                if dist_1 < D_dense and dist_2 < D_dense:
                    active_road_edges[edge_key] = {
                        "type": "street",
                        "info": e_info
                    }
                    road_vertices.add(v1)
                    road_vertices.add(v2)
                    
        # Outlier Connection (Dijkstra to Road Network)
        for cell_idx in buildable_cell_indices:
            cell = self.cells[cell_idx]
            # Only connect outliers that actually have an assigned building!
            if "building_name" not in cell:
                continue
            poly = cell.get("raw_polygon", cell["polygon"])
            if poly is None or poly.is_empty:
                continue
                
            coords = list(poly.exterior.coords)
            is_connected = False
            cell_edges = []
            for i in range(len(coords) - 1):
                v1 = (round(coords[i][0], 2), round(coords[i][1], 2))
                v2 = (round(coords[i+1][0], 2), round(coords[i+1][1], 2))
                if v1 == v2:
                    continue
                ek = tuple(sorted([v1, v2]))
                cell_edges.append((ek, v1, v2))
                if ek in active_road_edges:
                    is_connected = True
                    
            if is_connected:
                continue
                
            best_path_e = None
            best_cost = float('inf')
            
            cell_vertices = list(set([v1 for _, v1, _ in cell_edges] + [v2 for _, _, v2 in cell_edges]))
            
            for cv in cell_vertices:
                path_v, path_e, cost = dijkstra(cv, target_set=road_vertices)
                if cost < best_cost:
                    best_cost = cost
                    best_path_e = path_e
                    
            if best_path_e:
                activate_path(best_path_e, "track")

        # Shortcutting Phase (Branch Joining)
        # Identify adjacent cell boundaries that are physically bordering but topologically distant on active roads (> 5 steps)
        active_adj = {}
        for ek, r_info in active_road_edges.items():
            u, v = ek
            if u not in active_adj: active_adj[u] = set()
            if v not in active_adj: active_adj[v] = set()
            active_adj[u].add(v)
            active_adj[v].add(u)

        def get_active_path_edges_count(start, target):
            if start == target:
                return 0
            visited = {start}
            queue = [(start, 0)]
            head = 0
            while head < len(queue):
                curr, depth = queue[head]
                head += 1
                if curr == target:
                    return depth
                for nxt in active_adj.get(curr, []):
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append((nxt, depth + 1))
            return float('inf')

        # 1. Identify all adjacent cell pairs
        adjacent_pairs = set()
        for edge_key, info in unique_edges.items():
            cells = info["cells"]
            if len(cells) == 2:
                adjacent_pairs.add(tuple(sorted([cells[0], cells[1]])))

        # Helper to get all vertices of a cell raw polygon
        def get_cell_vertices(c_idx):
            cell = self.cells[c_idx]
            poly = cell.get("raw_polygon", cell["polygon"])
            if poly is None or poly.is_empty:
                return []
            coords = list(poly.exterior.coords)
            verts = []
            for p in coords:
                verts.append((round(p[0], 2), round(p[1], 2)))
            return list(set(verts))

        shortcuts_added = 0
        
        # 2. Check each pair of bordering cells
        for c1_idx, c2_idx in adjacent_pairs:
            # Both cells must be buildable
            if not self.cells[c1_idx]["is_buildable"] or not self.cells[c2_idx]["is_buildable"]:
                continue
                
            v_c1 = get_cell_vertices(c1_idx)
            v_c2 = get_cell_vertices(c2_idx)
            
            # Find active road vertices bordering each cell
            active_v_c1 = [v for v in v_c1 if v in road_vertices]
            active_v_c2 = [v for v in v_c2 if v in road_vertices]
            
            if not active_v_c1 or not active_v_c2:
                continue
                
            # Find shortest normal candidate path between them
            best_cand_path_e = None
            best_cand_len = float('inf')
            best_start_v = None
            best_end_v = None
            
            for sv in active_v_c1:
                path_v, path_e, cost = dijkstra(sv, target_set=set(active_v_c2))
                if path_e and len(path_e) < best_cand_len:
                    # Verify path contains only normal land edges (avoid shortcuts via water/cliffs)
                    if any(info["type"] != "normal" for info in path_e):
                        continue
                    best_cand_len = len(path_e)
                    best_cand_path_e = path_e
                    best_start_v = sv
                    best_end_v = path_v[-1]
                    
            if best_cand_path_e is None:
                continue
                
            # Check shortest active path steps
            active_steps = get_active_path_edges_count(best_start_v, best_end_v)
            if active_steps > 6:
                # We have a valid shortcut! Activate all inactive edges along this candidate path
                for info in best_cand_path_e:
                    ek = info["edge_key"]
                    if ek not in active_road_edges:
                        # Grade the road type
                        u_pt, v_pt = ek
                        has_urban = False
                        for nxt in active_adj.get(u_pt, []):
                            ek_check = tuple(sorted([u_pt, nxt]))
                            if active_road_edges.get(ek_check, {}).get("type") in ("arterial", "street"):
                                has_urban = True
                                break
                        if not has_urban:
                            for nxt in active_adj.get(v_pt, []):
                                ek_check = tuple(sorted([v_pt, nxt]))
                                if active_road_edges.get(ek_check, {}).get("type") in ("arterial", "street"):
                                    has_urban = True
                                    break
                        r_type = "street" if has_urban else "track"
                        
                        active_road_edges[ek] = {
                            "type": r_type,
                            "info": info
                        }
                        
                        # Update active_adj and road_vertices
                        if u_pt not in active_adj: active_adj[u_pt] = set()
                        if v_pt not in active_adj: active_adj[v_pt] = set()
                        active_adj[u_pt].add(v_pt)
                        active_adj[v_pt].add(u_pt)
                        
                        road_vertices.add(u_pt)
                        road_vertices.add(v_pt)
                        shortcuts_added += 1
                        
        if shortcuts_added > 0:
            print(f"      [Shortcuts] Added {shortcuts_added} shortcut paths to connect bordering cells.")
                    
        # ── King's Road Generation ──
        if self.kings_road in ("through", "ends"):
            print(f"    Adding King's Road ({self.kings_road}) ...")
            
            def find_best_edge_vertex(edge_name, size, vertices, water_mask, steep_mask):
                # Try 4 fallback strategies to guarantee finding an edge vertex:
                # 0: strict (water/steep check = True, margin = True)
                # 1: relax water/steep (water/steep check = False, margin = True)
                # 2: relax margin (water/steep check = True, margin = False)
                # 3: relax both (water/steep check = False, margin = False)
                for strategy in range(4):
                    check_water_steep = (strategy in (0, 2))
                    use_margin = (strategy in (0, 1))
                    margin = size * 0.15 if use_margin else 0.0
                    candidates = []
                    for v in vertices:
                        x, y = v
                        on_edge = False
                        dist_from_mid = 0
                        if edge_name == "left" and abs(x) <= 0.05 and margin <= y <= size - margin:
                            on_edge = True
                            dist_from_mid = abs(y - size / 2.0)
                        elif edge_name == "right" and abs(x - size) <= 0.05 and margin <= y <= size - margin:
                            on_edge = True
                            dist_from_mid = abs(y - size / 2.0)
                        elif edge_name == "top" and abs(y) <= 0.05 and margin <= x <= size - margin:
                            on_edge = True
                            dist_from_mid = abs(x - size / 2.0)
                        elif edge_name == "bottom" and abs(y - size) <= 0.05 and margin <= x <= size - margin:
                            on_edge = True
                            dist_from_mid = abs(x - size / 2.0)
                            
                        if on_edge:
                            if check_water_steep:
                                iy = max(0, min(size - 1, int(y)))
                                ix = max(0, min(size - 1, int(x)))
                                if water_mask[iy, ix] or steep_mask[iy, ix]:
                                    continue
                            candidates.append((dist_from_mid, v))
                    if candidates:
                        candidates.sort()
                        return candidates[0][1]
                return None

            # Get all arterial road vertices to connect to
            arterial_vertices = set()
            for ek, info in active_road_edges.items():
                if info["type"] == "arterial":
                    arterial_vertices.add(ek[0])
                    arterial_vertices.add(ek[1])
            if not arterial_vertices:
                arterial_vertices = road_vertices

            # Choose entry point (e.g. left)
            edges = ["left", "top", "bottom", "right"]
            entry_v = None
            entry_edge = None
            for edge in edges:
                v = find_best_edge_vertex(edge, self.size, rounded_vertices, self.water_mask, self.steep_mask)
                if v:
                    entry_v = v
                    entry_edge = edge
                    break

            if entry_v:
                # Find path from entry_v to arterial_vertices (route on adj_all which allows crossing water)
                path_v, path_e, cost = dijkstra(entry_v, target_set=arterial_vertices, graph=adj_all)
                if path_e:
                    print(f"      Connected King's Road entry ({entry_edge} edge {entry_v}) to arterial network (cost {cost:.1f})")
                    for info in path_e:
                        ek = info["edge_key"]
                        is_crossing = info["type"] in ("bridge", "ferry")
                        r_type = info["type"] if is_crossing else "kings_road"
                        active_road_edges[ek] = {
                            "type": r_type,
                            "info": info,
                            "is_kings_road": True
                        }
                        road_vertices.add(ek[0])
                        road_vertices.add(ek[1])
                        # Also add these vertices to target set for the exit path so they can join
                        arterial_vertices.add(ek[0])
                        arterial_vertices.add(ek[1])
                else:
                    print(f"      WARNING: Failed to route King's Road from {entry_v} to arterial network!")
            else:
                print("      WARNING: No valid entry point found for King's Road!")

            if self.kings_road == "through" and entry_edge:
                # Choose exit point (opposite edge preferred)
                opposite = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
                pref_exit = opposite[entry_edge]
                exit_v = find_best_edge_vertex(pref_exit, self.size, rounded_vertices, self.water_mask, self.steep_mask)
                exit_edge = pref_exit
                if not exit_v:
                    # Fallback to any other edge
                    for edge in edges:
                        if edge != entry_edge:
                            v = find_best_edge_vertex(edge, self.size, rounded_vertices, self.water_mask, self.steep_mask)
                            if v:
                                exit_v = v
                                exit_edge = edge
                                break

                if exit_v:
                    # Find path from exit_v to arterial_vertices (route on adj_all which allows crossing water)
                    path_v2, path_e2, cost2 = dijkstra(exit_v, target_set=arterial_vertices, graph=adj_all)
                    if path_e2:
                        print(f"      Connected King's Road exit ({exit_edge} edge {exit_v}) to arterial network (cost {cost2:.1f})")
                        for info in path_e2:
                            ek = info["edge_key"]
                            is_crossing = info["type"] in ("bridge", "ferry")
                            r_type = info["type"] if is_crossing else "kings_road"
                            active_road_edges[ek] = {
                                "type": r_type,
                                "info": info,
                                "is_kings_road": True
                            }
                            road_vertices.add(ek[0])
                            road_vertices.add(ek[1])
                    else:
                        print(f"      WARNING: Failed to route King's Road from {exit_v} to arterial network!")
                else:
                    print("      WARNING: No valid exit point found for King's Road!")

        # Post-process active_road_edges to split crossings at the waterline
        split_road_edges = {}
        for ek, info in active_road_edges.items():
            r_type = info["type"]
            if r_type in ("ferry", "bridge") and not self.water_poly.is_empty:
                v1, v2 = ek
                line = LineString([v1, v2])
                try:
                    intersection = line.intersection(self.water_poly)
                    if not intersection.is_empty:
                        if intersection.geom_type == "MultiLineString":
                            sub_line = max(intersection.geoms, key=lambda g: g.length)
                        else:
                            sub_line = intersection
                        
                        sub_coords = list(sub_line.coords)
                        if len(sub_coords) >= 2:
                            p_water_start = sub_coords[0]
                            p_water_end = sub_coords[-1]
                            
                            d_start = math.hypot(p_water_start[0]-v1[0], p_water_start[1]-v1[1])
                            d_end = math.hypot(p_water_end[0]-v1[0], p_water_end[1]-v1[1])
                            if d_start > d_end:
                                p_water_start, p_water_end = p_water_end, p_water_start
                            
                            p_water_start = (round(p_water_start[0], 2), round(p_water_start[1], 2))
                            p_water_end = (round(p_water_end[0], 2), round(p_water_end[1], 2))
                            
                            # 1. Land connection from v1 to water start
                            if math.hypot(v1[0]-p_water_start[0], v1[1]-p_water_start[1]) > 1.0:
                                land_ek = tuple(sorted([v1, p_water_start]))
                                land_type = "kings_road" if info.get("is_kings_road", False) else "street"
                                split_road_edges[land_ek] = {
                                    "type": land_type,
                                    "info": {
                                        "type": land_type,
                                        "edge_key": land_ek
                                    },
                                    "is_kings_road": info.get("is_kings_road", False)
                                }
                            
                            # 2. Water crossing from water start to water end
                            water_ek = tuple(sorted([p_water_start, p_water_end]))
                            split_road_edges[water_ek] = {
                                "type": r_type,
                                "info": {
                                    "type": r_type,
                                    "edge_key": water_ek
                                },
                                "is_kings_road": info.get("is_kings_road", False)
                            }
                            
                            # 3. Land connection from water end to v2
                            if math.hypot(p_water_end[0]-v2[0], p_water_end[1]-v2[1]) > 1.0:
                                land_ek = tuple(sorted([p_water_end, v2]))
                                land_type = "kings_road" if info.get("is_kings_road", False) else "street"
                                split_road_edges[land_ek] = {
                                    "type": land_type,
                                    "info": {
                                        "type": land_type,
                                        "edge_key": land_ek
                                    },
                                    "is_kings_road": info.get("is_kings_road", False)
                                }
                            continue
                except Exception as e:
                    print(f"Error splitting crossing: {e}")
            split_road_edges[ek] = info

        self.road_edges = split_road_edges
        self.road_types = {ek: info["type"] for ek, info in active_road_edges.items()}
        n_art = sum(1 for info in active_road_edges.values() if info["type"] == "arterial")
        n_str = sum(1 for info in active_road_edges.values() if info["type"] == "street")
        n_trk = sum(1 for info in active_road_edges.values() if info["type"] == "track")
        n_brg = sum(1 for info in active_road_edges.values() if info["type"] == "bridge")
        n_fer = sum(1 for info in active_road_edges.values() if info["type"] == "ferry")
        
        print(f"    Road network generated: {len(active_road_edges)} active edges "
              f"({n_art} arterial, {n_str} streets, {n_trk} tracks, {n_brg} bridges, {n_fer} ferries)")

    # ───────────────────────────────────────────────────────────
    def _assign_buildings(self):
        """Assign a building name and dimensions to each cell with a lot.
        Uses a charter-based quota system to control building mix."""
        # ── Build a budget based on settlement charter ranges ──
        if self.settlement_type == "City":
            n_target = getattr(self, "n_target_actual", 600)
            small_limit = max(100, int(n_target * random.uniform(0.4, 0.6)))
            big_limit = max(10, int(n_target * random.uniform(0.05, 0.12)))
            farm_limit = max(5, int(n_target * random.uniform(0.02, 0.05)))
            budget = {
                'Small House': small_limit,
                'Big House': big_limit,
                'Large Farm House': farm_limit,
                # Function buildings (doubled from charter)
                'Tavern': random.randint(6, 10),
                'Inn': random.randint(4, 8),
                'Bakery': random.randint(4, 8),
                'Blacksmith': random.randint(2, 6),
                'Brewery': random.randint(2, 4),
                'Weaver': random.randint(2, 6),
                'Carpenter': random.randint(2, 6),
                'Tanner': random.randint(2, 4),
                'Cooper': random.randint(2, 4),
                'Potter': random.randint(2, 4),
                'Glassblower': random.randint(2, 4),
                'Fletcher': random.randint(2, 4),
                'Barber-Surgeon': random.randint(2, 6),
                'Jeweler': random.randint(2, 4),
                'Tailor': random.randint(2, 4),
                'Draper': random.randint(1, 3),
                'Mercer': random.randint(1, 3),
                'Scribe': random.randint(2, 4),
                'Alchemist': random.randint(2, 4),
                'Storehouse': random.randint(4, 8),
                'Stables': random.randint(2, 6),
                'Granary': random.randint(2, 4),
                'Bank': random.randint(2, 4),
                'Wellhouse': random.randint(4, 10),
                'Bathhouse': random.randint(0, 2),
                'Infirmary': random.randint(0, 2),
                'Poorhouse': random.randint(0, 2),
                'Prison': random.randint(0, 2),
                'Great Tavern': random.randint(2, 4),
                'Brothel': random.randint(2, 4),
                # Religious
                'Church': random.randint(0, 2),
                'Chapel': random.randint(2, 6),
                'Monastery': random.randint(0, 2),
                'Shrine': random.randint(4, 10),
                # Military
                'Barracks': random.randint(0, 2),
                'Gatehouse': random.randint(0, 4),
                'Armory': random.randint(0, 2),
                'Watchtower': random.randint(0, 4),
                # Port
                'Fish Market': random.randint(0, 2),
                'Port Authority': random.randint(0, 2),
                'Customs House': random.randint(0, 2),
                'Boathouse': random.randint(2, 6),
                'Fisherman\'s Hut': random.randint(2, 6),
                'Dockyard': random.randint(0, 2),
            }
        elif self.settlement_type == "Town":
            n_target = getattr(self, "n_target_actual", 250)
            small_limit = max(40, int(n_target * random.uniform(0.45, 0.55)))
            big_limit = max(5, int(n_target * random.uniform(0.08, 0.15)))
            farm_limit = max(3, int(n_target * random.uniform(0.04, 0.08)))
            budget = {
                'Small House': small_limit,
                'Big House': big_limit,
                'Large Farm House': farm_limit,
                'Tavern': random.randint(2, 4),
                'Inn': random.randint(0, 2),
                'Bakery': random.randint(2, 4),
                'Blacksmith': random.randint(0, 2),
                'Brewery': random.randint(0, 2),
                'Weaver': random.randint(0, 2),
                'Carpenter': random.randint(0, 2),
                'Tanner': random.randint(0, 2),
                'Cooper': random.randint(0, 2),
                'Barber-Surgeon': random.randint(0, 2),
                'Jeweler': random.randint(0, 2),
                'Tailor': random.randint(1, 2),
                'Alchemist': random.randint(0, 2),
                'Storehouse': random.randint(2, 4),
                'Stables': random.randint(0, 4),
                'Granary': random.randint(0, 2),
                'Wellhouse': random.randint(2, 6),
                'Great Tavern': random.randint(0, 2),
                'Brothel': random.randint(0, 2),
                'Church': random.randint(0, 2),
                'Chapel': random.randint(0, 2),
                'Shrine': random.randint(2, 6),
                'Barracks': random.randint(0, 2),
                'Watchtower': random.randint(0, 2),
                'Fish Market': random.randint(0, 2),
                'Boathouse': random.randint(0, 2),
                'Fisherman\'s Hut': random.randint(0, 4),
            }
        else: # Village
            # Village has a small budget based on environment
            # Proportionally scaled up to fill the 15-60 target cells
            n_target = getattr(self, "n_target_actual", 30)
            farm_limit = max(5, int(n_target * random.uniform(0.40, 0.55)))
            small_limit = max(2, int(n_target * random.uniform(0.15, 0.25)))
            budget = {
                'Large Farm House': farm_limit,
                'Small House': small_limit,
                'Shrine': random.randint(1, 3),
                'Tavern': random.randint(1, 2),
                'Weaver': 1,        # a village weaver (Living Towns, buying clothes)
            }
            if self.has_river or self.has_coast:
                budget['Fisherman\'s Hut'] = random.randint(2, 5)
                budget['Boathouse'] = random.randint(1, 3)
                if self.has_river:
                    budget['Watermill'] = random.randint(1, 2)
                if self.has_coast:
                    budget['Fishing Pier'] = random.randint(1, 3)
                    budget['Salt Pan'] = random.randint(1, 2)
            if self.elevation_type == "hills":
                budget['Stonecutter'] = random.randint(1, 3)
                budget['Masonry'] = random.randint(1, 2)
                budget['Shepherd\'s Hut'] = random.randint(2, 4)
            if self.elevation_type == "hills" or random.random() < 0.5:
                budget['Woodcutter\'s Cabin'] = random.randint(2, 4)
                budget['Charcoal Kiln'] = random.randint(1, 3)
                budget['Hunter\'s Cabin'] = random.randint(1, 3)
            if self.elevation_type == "plains" or random.random() < 0.5:
                budget['Windmill'] = random.randint(1, 2)
                budget['Granary'] = random.randint(1, 3)
                budget['Apiary'] = random.randint(1, 3)

        placed_counts = {}  # Track how many of each type we've placed
        n_assigned = 0
        for cell in self.cells:
            lot = cell.get("lot")
            if lot is None or lot.is_empty:
                continue

            if cell["seed_type"] == "anchor":
                # Anchor cells: building name is the anchor name
                anchor_idx = cell["seed_idx"]
                anchor_name = self.anchors[anchor_idx][2] if anchor_idx < len(self.anchors) else None
                if anchor_name and anchor_name in BUILDING_CATALOG:
                    cat = BUILDING_CATALOG[anchor_name]
                    w = random.randint(cat[0], cat[2])
                    l = random.randint(cat[1], cat[3])
                    cell["building_name"] = anchor_name
                    cell["building_dims"] = (w, l)
                    n_assigned += 1

            elif cell["seed_type"] == "building":
                if "building_name" in cell:
                    placed_counts[cell["building_name"]] = placed_counts.get(cell["building_name"], 0) + 1
                    n_assigned += 1
                    continue
                district = cell["district"]
                options = DISTRICT_BUILDINGS.get(district)
                if not options:
                    continue
                # Filter to buildings whose minimum footprint fits in the lot bbox
                # Check BOTH orientations (normal and rotated 90°)
                lot_bounds = lot.bounds  # (minx, miny, maxx, maxy)
                lot_w = lot_bounds[2] - lot_bounds[0]
                lot_l = lot_bounds[3] - lot_bounds[1]
                lot_short = min(lot_w, lot_l)
                lot_long = max(lot_w, lot_l)

                viable = []
                cell_tier = cell.get("tier", "small")

                # Phase 1: Try to match size tier exactly
                for bname, weight in options:
                    # Budget check: skip if at quota
                    cur = placed_counts.get(bname, 0)
                    limit = budget.get(bname, 999)
                    if cur >= limit:
                        continue
                    if get_building_tier(bname) != cell_tier:
                        continue
                    cat = BUILDING_CATALOG.get(bname)
                    if cat is None:
                        continue
                    bmin_w, bmin_l = cat[0], cat[1]
                    fits_normal = (bmin_w <= lot_short and bmin_l <= lot_long)
                    fits_rotated = (bmin_l <= lot_short and bmin_w <= lot_long)
                    if fits_normal or fits_rotated:
                        viable.append((bname, weight))

                # Phase 2: Fallback if no exact tier matches
                if not viable:
                    for bname, weight in options:
                        cur = placed_counts.get(bname, 0)
                        limit = budget.get(bname, 999)
                        if cur >= limit:
                            continue
                        # If cell is small, don't place large/medium buildings in it
                        b_tier = get_building_tier(bname)
                        if cell_tier == "small" and b_tier in ("large", "medium"):
                            continue
                        if cell_tier == "medium" and b_tier == "large":
                            continue

                        cat = BUILDING_CATALOG.get(bname)
                        if cat is None:
                            continue
                        bmin_w, bmin_l = cat[0], cat[1]
                        fits_normal = (bmin_w <= lot_short and bmin_l <= lot_long)
                        fits_rotated = (bmin_l <= lot_short and bmin_w <= lot_long)
                        if fits_normal or fits_rotated:
                            viable.append((bname, weight))

                if not viable:
                    # Fallback: assign smallest possible building (Small House or Shrine)
                    fallback = 'Small House' if lot_short >= 5 else 'Shrine'
                    if fallback in BUILDING_CATALOG:
                        cur = placed_counts.get(fallback, 0)
                        limit = budget.get(fallback, 999)
                        if cur < limit:
                            cat = BUILDING_CATALOG[fallback]
                            cell["building_name"] = fallback
                            cell["building_dims"] = (cat[0], cat[1])
                            placed_counts[fallback] = cur + 1
                            n_assigned += 1
                    continue

                # Weighted random selection
                names = [v[0] for v in viable]
                weights = [v[1] for v in viable]
                chosen = random.choices(names, weights=weights, k=1)[0]
                cat = BUILDING_CATALOG[chosen]

                # Pick dimensions: start at minimum, scale up proportionally
                # to what the lot can actually accommodate
                bmin_w, bmin_l, bmax_w, bmax_l = cat[0], cat[1], cat[2], cat[3]
                w_room = max(0, lot_short - bmin_w) / max(1, bmax_w - bmin_w)
                l_room = max(0, lot_long - bmin_l) / max(1, bmax_l - bmin_l)
                scale = min(w_room, l_room, 1.0)
                w = int(bmin_w + (bmax_w - bmin_w) * scale * random.uniform(0.3, 1.0))
                l = int(bmin_l + (bmax_l - bmin_l) * scale * random.uniform(0.3, 1.0))
                w = max(bmin_w, min(w, bmax_w))
                l = max(bmin_l, min(l, bmax_l))

                cell["building_name"] = chosen
                cell["building_dims"] = (w, l)
                placed_counts[chosen] = placed_counts.get(chosen, 0) + 1
                n_assigned += 1

        # ── The guaranteed cloth shops (Living Towns, buying clothes) ──
        # `budget` only ever CAPS a name; a lazy layout (no SettlementCharter) could roll no
        # Weaver / Tailor / Draper / Mercer at all. After the whole draw (no random call here, so
        # the stream of a layout that already has them is untouched) a missing one takes the roomiest
        # house lot that fits its minimum footprint.
        n_assigned += self._ensure_cloth_shops()
        # ...and a coastal Town's / City's DOCKS LOT (take-ship): the charter guarantees every coastal
        # town and city its Docks (settlement_charter.ensure_docks), and a Docks with no lot of its own
        # takes ANY free one - an inland house plot, so a ship's passenger stepped off at the gate.
        n_assigned += self._ensure_docks_lot()
        print(f"    Buildings assigned: {n_assigned}")

    def _min_footprint_fits(self, lot, cat):
        """Does a building's MINIMUM footprint stand inside `lot` as _fit_footprints would place it?"""
        a0 = self._lot_longest_axis_angle(lot)
        rp = lot.representative_point()
        for px, py in ((lot.centroid.x, lot.centroid.y), (rp.x, rp.y)):
            for angle in (a0, a0 + 90, a0 + 45, a0 - 45, 0, 90):
                if lot.contains(self._make_footprint(px, py, cat[0], cat[1], 'rect', angle)):
                    return True
        return False

    def _ensure_docks_lot(self):
        """A coastal Town or City keeps a lot named "Docks" (the precedent: _ensure_cloth_shops, run
        after the whole draw with NO random call, so a layout that already has one is untouched and
        every other lot of an existing seed is unchanged). A missing one takes the house lot NEAREST
        THE WATER that fits the Docks' minimum footprint (ties: the roomiest, then the first).
        Returns the number of cells it newly named (0 or 1)."""
        if not self.has_coast or self.settlement_type not in ("Town", "City"):
            return 0
        if any(c.get("building_name") == "Docks" for c in self.cells):
            return 0
        cat = BUILDING_CATALOG.get("Docks")
        if cat is None or self.water_mask is None or not np.any(self.water_mask):
            return 0
        dist = scipy.ndimage.distance_transform_edt(~self.water_mask)
        best = None
        for idx, cell in enumerate(self.cells):
            lot = cell.get("lot")
            if lot is None or lot.is_empty or cell.get("seed_type") != "building":
                continue
            if cell.get("building_name") not in ("Small House", "Big House"):
                continue
            # The footprint must FIT the polygon (the test _fit_footprints will make: the minimum
            # rectangle at the centroid or the representative point, at the lot's own angles) - a
            # bounding box that is big enough says nothing of an irregular lot, and a Docks cell
            # whose footprint does not fit leaves no slot at all.
            if not self._min_footprint_fits(lot, cat):
                continue
            c = lot.centroid
            ix = max(0, min(self.size - 1, int(c.x)))
            iy = max(0, min(self.size - 1, int(c.y)))
            key = (float(dist[iy, ix]), -lot.area, idx)
            if best is None or key < best[0]:
                best = (key, cell)
        if best is None:
            return 0
        best[1]["building_name"] = "Docks"
        best[1]["building_dims"] = (cat[0], cat[1])
        return 1

    CLOTH_SHOPS_BY_TYPE = {"Village": ("Weaver",), "Town": ("Tailor",),
                           "City": ("Tailor", "Draper", "Mercer")}

    def _ensure_cloth_shops(self):
        """Give every cloth shop the settlement type must have at least one lot (see the call).
        Returns the number of cells it newly named (0 when nothing was missing)."""
        wanted = self.CLOTH_SHOPS_BY_TYPE.get(self.settlement_type, ())
        have = {c.get("building_name") for c in self.cells if c.get("building_name")}
        made = 0
        for bname in wanted:
            if bname in have:
                continue
            cat = BUILDING_CATALOG.get(bname)
            if cat is None:
                continue
            best = None
            for idx, cell in enumerate(self.cells):
                lot = cell.get("lot")
                if lot is None or lot.is_empty or cell.get("seed_type") != "building":
                    continue
                if cell.get("building_name") not in ("Small House", "Big House"):
                    continue
                b = lot.bounds
                lot_short, lot_long = min(b[2] - b[0], b[3] - b[1]), max(b[2] - b[0], b[3] - b[1])
                if not ((cat[0] <= lot_short and cat[1] <= lot_long)
                        or (cat[1] <= lot_short and cat[0] <= lot_long)):
                    continue
                key = (-lot.area, idx)
                if best is None or key < best[0]:
                    best = (key, cell)
            if best is None:
                continue
            best[1]["building_name"] = bname
            best[1]["building_dims"] = (cat[0], cat[1])
            have.add(bname)
            made += 1
        return made

    # ───────────────────────────────────────────────────────────
    def _make_footprint(self, cx, cy, w, l, shape, angle=0):
        """
        Create a Shapely polygon for a building footprint centred at (cx, cy).
        shape='rect': simple rectangle.
        shape='cross': cruciform (nave + transept).
        Rotated by *angle* degrees around the centre.
        """
        if shape == 'cross':
            # Nave: narrow and full length  (0.4*w wide, l tall)
            nw, nl = 0.4 * w, l
            nave = box(cx - nw / 2, cy - nl / 2, cx + nw / 2, cy + nl / 2)
            # Transept: full width, shorter  (w wide, 0.35*l tall)
            # Positioned at ~0.3 from the top of the nave
            tw, tl = w, 0.35 * l
            transept_cy = cy - nl / 2 + 0.3 * nl  # 30% down from top
            transept = box(cx - tw / 2, transept_cy - tl / 2,
                           cx + tw / 2, transept_cy + tl / 2)
            fp = nave.union(transept)
        else:
            # Simple rectangle
            fp = box(cx - w / 2, cy - l / 2, cx + w / 2, cy + l / 2)

        if angle != 0:
            fp = affinity.rotate(fp, angle, origin=(cx, cy))
        return fp

    # ───────────────────────────────────────────────────────────
    def _lot_longest_axis_angle(self, lot):
        """Return the angle (degrees) of the longest edge of the lot's minimum bounding rectangle."""
        try:
            mrr = lot.minimum_rotated_rectangle
            coords = list(mrr.exterior.coords)
            max_len = 0
            best_angle = 0
            for i in range(len(coords) - 1):
                dx = coords[i+1][0] - coords[i][0]
                dy = coords[i+1][1] - coords[i][1]
                length = math.hypot(dx, dy)
                if length > max_len:
                    max_len = length
                    best_angle = math.degrees(math.atan2(dy, dx))
            return best_angle
        except Exception:
            return 0

    # ───────────────────────────────────────────────────────────
    def _fit_footprints(self):
        """Try to fit building footprints inside their lot polygons."""
        total = 0
        fitted = 0
        rejected = 0

        for cell in self.cells:
            if "building_name" not in cell:
                continue
            lot = cell.get("lot")
            if lot is None or lot.is_empty:
                continue

            total += 1
            bname = cell["building_name"]
            w, l = cell["building_dims"]
            cat = BUILDING_CATALOG.get(bname)
            if cat is None:
                rejected += 1
                cell["fit"] = False
                continue
            shape = cat[4]
            seed_type = cell.get("seed_type", "building")

            # Special case: Market footprint IS the lot polygon itself
            if bname == "Market":
                cell["footprint"] = lot
                cell["fit"] = True
                fitted += 1
                continue

            # Compute angles to try: lot's longest axis first
            best_angle = self._lot_longest_axis_angle(lot)
            angles_to_try = [best_angle, best_angle + 90,
                             best_angle + 45, best_angle - 45,
                             0, 90]

            # Try placement at lot centroid
            centroid = lot.centroid
            cx, cy = centroid.x, centroid.y

            found = False
            # Phase 1: try with assigned (possibly random) dimensions
            for angle in angles_to_try:
                fp = self._make_footprint(cx, cy, w, l, shape, angle)
                if lot.contains(fp):
                    cell["footprint"] = fp
                    cell["fit"] = True
                    cell["building_angle"] = angle
                    found = True
                    break

            # Phase 1b: try shifting toward representative_point
            if not found:
                rp = lot.representative_point()
                rpx, rpy = rp.x, rp.y
                for shift_cx, shift_cy in [(rpx, rpy),
                                           ((cx + rpx) / 2, (cy + rpy) / 2)]:
                    if found:
                        break
                    for angle in angles_to_try:
                        fp = self._make_footprint(shift_cx, shift_cy, w, l, shape, angle)
                        if lot.contains(fp):
                            cell["footprint"] = fp
                            cell["fit"] = True
                            cell["building_angle"] = angle
                            found = True
                            break

            # Phase 2: progressively scale down dimensions
            if not found:
                min_w, min_l = cat[0], cat[1]
                # Build a list of progressively smaller dimension pairs
                n_steps = 4
                dim_pairs = []
                for step_i in range(n_steps + 1):
                    t = step_i / n_steps  # 0.0 .. 1.0
                    try_w = int(w - (w - min_w) * t)
                    try_l = int(l - (l - min_l) * t)
                    try_w = max(min_w, try_w)
                    try_l = max(min_l, try_l)
                    dim_pairs.append((try_w, try_l))
                # Deduplicate while preserving order
                seen = set()
                unique_dims = []
                for dp in dim_pairs:
                    if dp not in seen:
                        seen.add(dp)
                        unique_dims.append(dp)

                try_positions = [(cx, cy)]
                try:
                    rp = lot.representative_point()
                    rpx, rpy = rp.x, rp.y
                    try_positions.append((rpx, rpy))
                    try_positions.append(((cx + rpx) / 2, (cy + rpy) / 2))
                except Exception:
                    pass

                for dw, dl in unique_dims:
                    if found:
                        break
                    for try_cx, try_cy in try_positions:
                        if found:
                            break
                        for angle in angles_to_try:
                            fp = self._make_footprint(try_cx, try_cy, dw, dl, shape, angle)
                            if lot.contains(fp):
                                cell["footprint"] = fp
                                cell["building_dims"] = (dw, dl)
                                cell["fit"] = True
                                cell["building_angle"] = angle
                                found = True
                                break

            if found:
                fitted += 1
            else:
                # Anchor cells that still don't fit: try the FULL polygon
                # (pre-shrink) before truly forcing
                if seed_type == "anchor":
                    full_poly = cell.get("full_polygon", lot)
                    forced_w, forced_l = cat[0], cat[1]  # minimum dims
                    anchor_idx = cell.get("seed_idx", 0)
                    if anchor_idx < len(self.anchors):
                        ax, ay = self.anchors[anchor_idx][0], self.anchors[anchor_idx][1]
                    else:
                        ax, ay = cx, cy

                    # Try fitting in full polygon (no shrink-wrap) at multiple positions
                    full_cx, full_cy = full_poly.centroid.x, full_poly.centroid.y
                    force_positions = [(full_cx, full_cy), (ax, ay),
                                       ((full_cx + ax) / 2, (full_cy + ay) / 2)]
                    for f_cx, f_cy in force_positions:
                        if found:
                            break
                        for angle in angles_to_try:
                            fp = self._make_footprint(f_cx, f_cy, forced_w, forced_l,
                                                      shape, angle)
                            if full_poly.contains(fp):
                                cell["footprint"] = fp
                                cell["building_dims"] = (forced_w, forced_l)
                                cell["fit"] = True
                                cell["forced_fit"] = True
                                cell["building_angle"] = angle
                                found = True
                                fitted += 1
                                print(f"    ANCHOR-FIT: '{bname}' fitted in full cell polygon "
                                      f"({forced_w}x{forced_l}m)")
                                break

                    # Last resort: force-fit at anchor position.
                    # Key buildings MUST always spawn.  The anchor-first
                    # retry loop should have grown the cell enough, but if
                    # terrain (water/steep) still constrains it, we force.
                    if not found:
                        fp = self._make_footprint(ax, ay, forced_w, forced_l,
                                                  shape, best_angle)
                        cell["footprint"] = fp
                        cell["building_dims"] = (forced_w, forced_l)
                        cell["fit"] = True
                        cell["forced_fit"] = True
                        cell["building_angle"] = best_angle
                        fitted += 1
                        print(f"    FORCED: Anchor '{bname}' forced at min dims "
                              f"({forced_w}x{forced_l}m), lot area={lot.area:.0f}m²")
                else:
                    cell["fit"] = False
                    rejected += 1

        print(f"    Footprints: {fitted}/{total} fitted, {rejected} rejected")
        return rejected, total

    # ───────────────────────────────────────────────────────────
    def _print_manifest(self):
        """Print a full building manifest sorted by count."""
        from collections import Counter
        assigned = Counter()
        fitted_count = 0
        for cell in self.cells:
            bname = cell.get("building_name")
            if bname:
                assigned[bname] += 1
                if cell.get("fit"):
                    fitted_count += 1

        total_assigned = sum(assigned.values())
        if total_assigned == 0:
            print("    Building Manifest: (none)")
            return

        # Sort by count descending, then name ascending
        sorted_buildings = sorted(assigned.items(), key=lambda x: (-x[1], x[0]))
        max_name_len = max(len(name) for name, _ in sorted_buildings)
        max_count_len = len(str(max(c for _, c in sorted_buildings)))

        print("    Building Manifest:")
        for name, count in sorted_buildings:
            print(f"      {name:{max_name_len}s} : {count:>{max_count_len}d}")
        print(f"    Total: {total_assigned} buildings assigned, {fitted_count} fitted")

    # -----------------------------------------------------------
    def render(self, filename, for_game=False):
        print(f"  Rendering -> {filename} ... (for_game={for_game})")

        # -- 1. Background terrain --
        rgb = heightmap_to_rgb(self.heightmap, self.size)
        base = Image.fromarray(rgb, "RGB").convert("RGBA")
        
        # Scale up image for high resolution colormap in game
        scale = 4.0
        w_new, h_new = int(self.size * scale), int(self.size * scale)
        base = base.resize((w_new, h_new), Image.Resampling.BILINEAR)

        # -- 2. Red overlay for impassable (steep + elevated) terrain --
        if not for_game:
            impass_overlay = Image.new("RGBA", (w_new, h_new), (0, 0, 0, 0))
            mask_img = Image.fromarray(self.steep_mask & ~self.water_mask)
            mask_img = mask_img.resize((w_new, h_new), Image.Resampling.NEAREST)
            impass_pixels = np.array(mask_img)
            
            impass_arr = np.zeros((h_new, w_new, 4), dtype=np.uint8)
            impass_arr[impass_pixels] = [200, 50, 40, 70]  # semi-transparent red
            impass_overlay = Image.fromarray(impass_arr, "RGBA")
            base = Image.alpha_composite(base, impass_overlay)

        # -- 3. Cell overlay --
        overlay = Image.new("RGBA", (w_new, h_new), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Pass A: lot fills (building zones)
        for cell in self.cells:
            if not cell["is_buildable"]:
                continue
            lot = cell.get("lot")
            if lot is None or lot.is_empty:
                continue
            lc = _poly_xy(lot)
            if len(lc) < 3:
                continue
            lc_scaled = [(x * scale, y * scale) for x, y in lc]
            c = DISTRICT_COLORS.get(cell["district"], DISTRICT_COLORS["Residential"])
            draw.polygon(lc_scaled, fill=c + (85,))

        # Pass B: active road network (drawn on overlay)
        # 1. Draw normal roads (arterial, street, track)
        for edge_key, r_info in self.road_edges.items():
            r_type = r_info["type"]
            v1, v2 = edge_key
            if r_type in ("bridge", "ferry"):
                continue
            if r_type == "kings_road":
                color = (255, 30, 30, 255) # Bright red for King's Road
                width = 5
            elif r_type == "arterial":
                color = (135, 125, 110, 220)
                width = 6
            elif r_type == "street":
                color = (115, 105, 95, 200)
                width = 4
            else: # track
                color = (105, 95, 80, 160)
                width = 2
            v1_scaled = (v1[0] * scale, v1[1] * scale)
            v2_scaled = (v2[0] * scale, v2[1] * scale)
            draw.line([v1_scaled, v2_scaled], fill=color, width=int(width * scale))
            
        # 2. Draw ferries (dashed line in water)
        for edge_key, r_info in self.road_edges.items():
            r_type = r_info["type"]
            if r_type != "ferry":
                continue
            v1, v2 = edge_key
            v1_scaled = (v1[0] * scale, v1[1] * scale)
            v2_scaled = (v2[0] * scale, v2[1] * scale)
            dx = v2_scaled[0] - v1_scaled[0]
            dy = v2_scaled[1] - v1_scaled[1]
            length = math.hypot(dx, dy)
            if length > 0:
                num_dashes = max(2, int(length / (10.0 * scale)))
                ferry_color = (255, 100, 100, 220) if r_info.get("is_kings_road", False) else (230, 230, 255, 220)
                for i in range(num_dashes):
                    t_start = i / num_dashes
                    t_end = (i + 0.5) / num_dashes
                    p1 = (v1_scaled[0] + dx * t_start, v1_scaled[1] + dy * t_start)
                    p2 = (v1_scaled[0] + dx * t_end, v1_scaled[1] + dy * t_end)
                    draw.line([p1, p2], fill=ferry_color, width=int(2 * scale))
                
                # Draw high-fidelity wooden piers at both landing points extending 16px along the ferry route
                u_x = dx / length
                u_y = dy / length
                # Pier 1: extending from v1 into the water
                p1_end = (v1_scaled[0] + u_x * 16.0 * scale, v1_scaled[1] + u_y * 16.0 * scale)
                draw.line([v1_scaled, p1_end], fill=(95, 60, 25, 255), width=int(6 * scale))
                
                # Pier 2: extending from v2 into the water
                p2_end = (v2_scaled[0] - u_x * 16.0 * scale, v2_scaled[1] - u_y * 16.0 * scale)
                draw.line([v2_scaled, p2_end], fill=(95, 60, 25, 255), width=int(6 * scale))
                    
        # 3. Draw bridges (on top of roads and water)
        # Skip drawing 2D bridges for the game colormap since they are rendered as 3D geometry
        if not for_game:
            for edge_key, r_info in self.road_edges.items():
                r_type = r_info["type"]
                if r_type != "bridge":
                    continue
                v1, v2 = edge_key
                v1_scaled = (v1[0] * scale, v1[1] * scale)
                v2_scaled = (v2[0] * scale, v2[1] * scale)
                bridge_color = (255, 30, 30, 255) if r_info.get("is_kings_road", False) else (139, 90, 43, 255)
                draw.line([v1_scaled, v2_scaled], fill=bridge_color, width=int(6 * scale))
                
                # Draw handrails
                dx = v2_scaled[0] - v1_scaled[0]
                dy = v2_scaled[1] - v1_scaled[1]
                length = math.hypot(dx, dy)
                if length > 0:
                    px = -dy / length
                    py = dx / length
                    p1_l = (v1_scaled[0] + px * 3.5 * scale, v1_scaled[1] + py * 3.5 * scale)
                    p2_l = (v2_scaled[0] + px * 3.5 * scale, v2_scaled[1] + py * 3.5 * scale)
                    p1_r = (v1_scaled[0] - px * 3.5 * scale, v1_scaled[1] - py * 3.5 * scale)
                    p2_r = (v2_scaled[0] - px * 3.5 * scale, v2_scaled[1] - py * 3.5 * scale)
                    draw.line([p1_l, p2_l], fill=(50, 30, 15, 255), width=int(2 * scale))
                    draw.line([p1_r, p2_r], fill=(50, 30, 15, 255), width=int(2 * scale))

        # Pass C: lot outlines (building boundary) - DISABLED to visualize road network cleanly
        # for cell in self.cells:
        #     if not cell["is_buildable"]:
        #         continue
        #     lot = cell.get("lot")
        #     if lot is None or lot.is_empty:
        #         continue
        #     lc = _poly_xy(lot)
        #     if len(lc) < 3:
        #         continue
        #     draw.polygon(lc, outline=(25, 25, 25, 200))

        # Pass D: building footprints
        for cell in self.cells:
            fp = cell.get('footprint')
            if fp is None or fp.is_empty:
                continue
            coords = _poly_xy(fp)
            if len(coords) < 3:
                continue
            coords_scaled = [(x * scale, y * scale) for x, y in coords]
            if cell.get('fit'):
                # Successfully fitted - tint with district colour
                dc = DISTRICT_COLORS.get(cell.get('district', 'Residential'),
                                         DISTRICT_COLORS['Residential'])
                # Brighten the district colour for the footprint
                fp_color = tuple(min(255, int(c * 1.3)) for c in dc)
                draw.polygon(coords_scaled, fill=fp_color + (130,),
                             outline=(40, 40, 40, 200))
            else:
                # Failed to fit - draw in red
                draw.polygon(coords_scaled, fill=(255, 50, 50, 120), outline=(200, 30, 30, 220))

        # Pass E: non-buildable cell outlines (debug visibility) - DISABLED to visualize road network cleanly
        # for cell in self.cells:
        #     if cell["is_buildable"]:
        #         continue
        #     poly = cell["polygon"]
        #     if poly is None or poly.is_empty:
        #         continue
        #     coords = _poly_xy(poly)
        #     if len(coords) < 3:
        #         continue
        #     draw.polygon(coords, outline=(180, 60, 50, 120))

        # -- 3. Composite --
        result = Image.alpha_composite(base, overlay)

        if not for_game:
            # -- 4. Anchor markers (on top) --
            top = ImageDraw.Draw(result)
            r = int((8 if self.size >= 1500 else 6) * scale)
            for ax, ay, name, district in self.anchors:
                c = DISTRICT_COLORS.get(district, (255, 255, 255))
                ax_s = ax * scale
                ay_s = ay * scale
                top.ellipse([ax_s - r, ay_s - r, ax_s + r, ay_s + r],
                            fill=c + (255,), outline=(255, 255, 255), width=int(2 * scale))
                top.text((ax_s + r + 4, ay_s - 6), name, fill=(255, 255, 255))

            # -- 5. Legend --
            self._draw_legend(top)

        result.save(filename, "PNG")
        print(f"  OK: Saved {filename}")

    def _draw_legend(self, draw):
        x0, y0 = 10, 10
        lh = 18
        pad = 8
        items = [
            (f"{self.settlement_type} | {self.elevation_type}"
             f" | coast={self.has_coast} river={self.has_river}", None),
            (f"seed={self.seed}  |  {self.size}x{self.size}", None),
            (f"Seeds: {len(self.seeds)}  Cells: {len(self.cells)}", None),
            ("", None),
            ("IMPASSABLE (steep/elevated)", (200, 50, 40)),
            ("", None),
            ("Temple district", DISTRICT_COLORS["Temple"]),
            ("Commercial district", DISTRICT_COLORS["Commercial"]),
            ("Industrial district", DISTRICT_COLORS["Industrial"]),
            ("Port district", DISTRICT_COLORS["Port"]),
            ("Residential", DISTRICT_COLORS["Residential"]),
            ("", None),
            ("Red Line = King's Road", (255, 30, 30)),
            ("Thick Line = Arterial Road", (135, 125, 110)),
            ("Medium Line = Core Street", (115, 105, 95)),
            ("Thin Line = Outlier Track", (105, 95, 80)),
            ("Double Line = Bridge", (139, 90, 43)),
            ("Dashed Line = Ferry Crossing", (230, 230, 255)),
            ("", None),
            ("Lot fill = building zone", None),
        ]
        bw = 300
        bh = len(items) * lh + pad * 2
        draw.rectangle([x0, y0, x0 + bw, y0 + bh], fill=(0, 0, 0, 190))

        for i, (label, color) in enumerate(items):
            ty = y0 + pad + i * lh
            if color:
                draw.rectangle([x0 + pad, ty + 3, x0 + pad + 12, ty + 13],
                               fill=color + (255,))
                draw.text((x0 + pad + 16, ty), label, fill=(255, 255, 255))
            else:
                draw.text((x0 + pad, ty), label, fill=(210, 210, 210))


# ── Main ──────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    import random

    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "..", "test_outputs")
    os.makedirs(out_dir, exist_ok=True)

    use_random = False
    seed_offset = 0
    if len(sys.argv) > 1:
        if sys.argv[1] == "--random":
            use_random = True
            seed_offset = random.randint(1, 1000000)
            print(f"Generating NEW random maps with seed offset: {seed_offset}")
        else:
            try:
                seed_offset = int(sys.argv[1])
                use_random = True
                print(f"Generating NEW maps with seed offset: {seed_offset}")
            except ValueError:
                pass

    tests = [
        {"name": "voronoi_01_village_plains",
         "size": 800,  "etype": "plains", "coast": False, "river": False, "stype": "Village", "seed": 902387, "kings_road": None},
        {"name": "voronoi_02_village_river",
         "size": 800,  "etype": "plains", "coast": False, "river": True,  "stype": "Village", "seed": 141517, "kings_road": "ends"},
        {"name": "voronoi_03_village_hills_forest",
         "size": 800,  "etype": "hills",  "coast": False, "river": True,  "stype": "Village", "seed": 290334, "kings_road": None},
        {"name": "voronoi_04_town_plains",
         "size": 1000, "etype": "plains", "coast": False, "river": False, "stype": "Town", "seed": 718690, "kings_road": None},
        {"name": "voronoi_05_town_river",
         "size": 1000, "etype": "plains", "coast": False, "river": True,  "stype": "Town", "seed": 698004, "kings_road": "through"},
        {"name": "voronoi_06_town_hills_river",
         "size": 1000, "etype": "hills",  "coast": False, "river": True,  "stype": "Town", "seed": 942182, "kings_road": None},
        {"name": "voronoi_07_town_coast",
         "size": 1000, "etype": "plains", "coast": True,  "river": False, "stype": "Town", "seed": 806999, "kings_road": None},
        {"name": "voronoi_08_city_coast_river",
         "size": 2000, "etype": "plains", "coast": True,  "river": True,  "stype": "City", "seed": 587348, "kings_road": None},
        {"name": "voronoi_09_city_hills_river",
         "size": 2000, "etype": "hills",  "coast": False, "river": True,  "stype": "City", "seed": 931362, "kings_road": None},
        {"name": "voronoi_10_city_plains",
         "size": 1800, "etype": "plains", "coast": False, "river": False, "stype": "City", "seed": 360714, "kings_road": "through"},
    ]

    for t in tests:
        seed = t["seed"]
        if use_random:
            seed = (seed + seed_offset) % 1000000
        name = f"random_{t['name']}" if use_random else t["name"]
        print(f"\n{'=' * 64}")
        print(f"  {name}  (seed {seed})")
        print(f"{'=' * 64}")

        n_target, size = roll_settlement_parameters(t["stype"], seed)
        print(f"  Rolled parameters: n_target={n_target}, size={size}x{size}")

        terrain = Tier3MapGenerator(
            size=size,
            elevation_type=t["etype"],
            has_coast=t["coast"],
            has_river=t["river"],
            seed=seed,
        )
        hmap = terrain.generate()

        layout = VoronoiLayoutGenerator(
            heightmap=hmap,
            size=size,
            settlement_type=t["stype"],
            has_coast=t["coast"],
            has_river=t["river"],
            elevation_type=t["etype"],
            seed=seed,
            kings_road=t.get("kings_road"),
            n_target=n_target,
        )
        layout.generate()
        layout.render(os.path.join(out_dir, f"{name}.png"))

    print(f"\n{'=' * 64}")
    print(f"  All 10 test images saved in {out_dir}")
    print(f"{'=' * 64}")
