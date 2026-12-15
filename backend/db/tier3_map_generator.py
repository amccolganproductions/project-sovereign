import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import numpy as np
import scipy.ndimage
from PIL import Image
import random
import math
import heapq
import os

class Tier3MapGenerator:
    def __init__(self, size=1000, elevation_type="plains", has_coast=False, has_river=False, seed=None):
        self.size = size
        self.elevation_type = elevation_type
        self.has_coast = has_coast
        self.has_river = has_river
        self.seed = seed if seed is not None else random.randint(0, 100000)
        
        random.seed(self.seed)
        np.random.seed(self.seed)
        
        self.heightmap = np.zeros((self.size, self.size), dtype=np.float32)

    def generate(self):
        print(f"Generating {self.size}x{self.size} map ({self.elevation_type}, Coast: {self.has_coast}, River: {self.has_river}) with seed {self.seed}")
        self._generate_base_noise()
        
        if self.has_coast:
            self._apply_coastline()
            
        if self.has_river:
            self._carve_river()
            
        return self.heightmap

    def _generate_zoom_noise(self, grid_size, seed_offset):
        np.random.seed(self.seed + seed_offset)
        small_noise = np.random.rand(grid_size, grid_size) * 2.0 - 1.0
        zoom_factor = self.size / grid_size
        return scipy.ndimage.zoom(small_noise, zoom_factor, order=3)[:self.size, :self.size]

    def _generate_base_noise(self):
        # Randomize grid to allow a range from very flat to a bit bumpy
        # Increased minimum grid size to ensure the seeds produce visually distinct terrains
        grid_main = random.randint(3, max(5, int(self.size / 150.0)))
        grid_detail = random.randint(8, max(12, int(self.size / 50.0)))
        
        if self.elevation_type == "plains":
            amp_main = random.uniform(0.05, 0.15) # Significantly lowered
            amp_detail = random.uniform(0.02, 0.05)
        elif self.elevation_type == "hills":
            amp_main = random.uniform(0.6, 1.0) # Lowered to prevent white snow caps
            amp_detail = random.uniform(0.1, 0.2)
        elif self.elevation_type == "mountains":
            amp_main = random.uniform(2.5, 4.0)
            amp_detail = random.uniform(0.15, 0.3)
        else:
            amp_main = random.uniform(0.8, 1.2)
            amp_detail = random.uniform(0.05, 0.1)

        # Base rolling terrain
        noise_main = self._generate_zoom_noise(grid_main, 1) * amp_main
        
        # Detail terrain
        noise_detail = self._generate_zoom_noise(grid_detail, 2) * amp_detail
        
        self.heightmap = noise_main + noise_detail
        
        # Gradient with randomized direction and intensity so seeds look different
        grad_dir_x = random.choice([-1, 1]) * random.uniform(0.1, 0.4)
        grad_dir_y = random.choice([-1, 1]) * random.uniform(0.1, 0.4)
        gradient_x = (np.arange(self.size) / self.size - 0.5) * grad_dir_x
        gradient_y = (np.arange(self.size) / self.size - 0.5) * grad_dir_y
        
        self.heightmap += gradient_x[np.newaxis, :] + gradient_y[:, np.newaxis] + 0.4
        
        # Prevent random inland lakes by smoothly squashing anything below 0.15 (sand/grass)
        # We do this for ALL maps. The coastline and rivers will carve their own water later.
        mask = self.heightmap < 0.15
        self.heightmap[mask] = 0.15 - np.exp(-(0.15 - self.heightmap[mask])) * 0.05
        # Absolute hard floor just in case
        self.heightmap = np.maximum(self.heightmap, 0.1)

    def _apply_coastline(self):
        # Decide which edge is the coast (e.g. right edge x = size)
        # We will apply a gradient that drops the elevation below 0 (sea level) on that edge
        coast_edge = random.choice(["right", "left", "bottom", "top"])
        print(f"Applying coast on {coast_edge} edge")
        
        coast_influence = self.size * 0.3 # Coast affects 30% of the map
        
        # We need a 1D line that defines the coast shape.
        np.random.seed(self.seed + 20)
        coast_points = 200
        coast_noise_raw = np.random.rand(coast_points) * 2.0 - 1.0
        # Smooth the coast
        coast_noise = scipy.ndimage.gaussian_filter1d(coast_noise_raw, sigma=10.0)
        if np.max(np.abs(coast_noise)) > 0:
            coast_noise = coast_noise / np.max(np.abs(coast_noise))
        else:
            coast_noise = np.zeros(coast_points)
        
        # Amplitude of the coast wiggliness
        # 40% chance of a very straight coast, otherwise wiggly
        if random.random() < 0.4:
            coast_amp_multiplier = random.uniform(0.005, 0.03)
        else:
            coast_amp_multiplier = random.uniform(0.03, 0.15)
        coast_amp = self.size * coast_amp_multiplier
        
        coast_line = coast_noise * coast_amp
        
        x_coords = np.arange(self.size)
        y_coords = np.arange(self.size)
        
        # We want a noisy falloff, not a straight line
        noise_offset = self._generate_zoom_noise(max(4, int(self.size/50.0)), 3) * (self.size * 0.1)
        
        x_grid, y_grid = np.meshgrid(x_coords, y_coords)
        
        if coast_edge == "right":
            dist_to_coast = self.size - x_grid
        elif coast_edge == "left":
            dist_to_coast = x_grid
        elif coast_edge == "bottom":
            dist_to_coast = self.size - y_grid
        elif coast_edge == "top":
            dist_to_coast = y_grid
            
        effective_dist = dist_to_coast + noise_offset
        
        # Mask for area affected by coast
        mask = effective_dist < coast_influence
        
        # Falloff function, smoothly drops to -1.0
        falloff = np.zeros_like(self.heightmap)
        falloff[mask] = (coast_influence - effective_dist[mask]) / coast_influence
        
        # power of 2 for a beach shelf effect
        self.heightmap -= (falloff ** 2) * 2.0

    def _carve_river(self):
        # Edge to edge pathfinding (or edge to coast)
        # River flows downhill, but we force it to connect two edges
        print("Carving river...")
        
        margin = int(self.size * 0.15) # Keep river start/end at least 15% away from corners
        coast_edge = getattr(self, "coast_edge", None)
        
        if coast_edge:
            # End point is the lowest point on the coast edge
            if coast_edge == "right": end_pts = [(y, self.size-1) for y in range(margin, self.size-margin)]
            elif coast_edge == "left": end_pts = [(y, 0) for y in range(margin, self.size-margin)]
            elif coast_edge == "bottom": end_pts = [(self.size-1, x) for x in range(margin, self.size-margin)]
            else: end_pts = [(0, x) for x in range(margin, self.size-margin)]
            
            end_pts.sort(key=lambda pt: self.heightmap[pt[0], pt[1]])
            end_pt = end_pts[0]
            
            # Start point MUST be on the completely opposite edge to ensure a long river
            if coast_edge == "right": start_pts = [(y, 0) for y in range(margin, self.size-margin)]
            elif coast_edge == "left": start_pts = [(y, self.size-1) for y in range(margin, self.size-margin)]
            elif coast_edge == "bottom": start_pts = [(0, x) for x in range(margin, self.size-margin)]
            else: start_pts = [(self.size-1, x) for x in range(margin, self.size-margin)]
            
            start_pts.sort(key=lambda pt: self.heightmap[pt[0], pt[1]], reverse=True)
            start_pt = start_pts[0]
            
        else:
            # If no coast, pick two opposite edges randomly
            edges = ["top", "bottom", "left", "right"]
            start_edge = random.choice(edges)
            if start_edge == "top": end_edge = "bottom"
            elif start_edge == "bottom": end_edge = "top"
            elif start_edge == "left": end_edge = "right"
            else: end_edge = "left"
            
            def get_pts(edge):
                if edge == "top": return [(0, x) for x in range(margin, self.size-margin)]
                if edge == "bottom": return [(self.size-1, x) for x in range(margin, self.size-margin)]
                if edge == "left": return [(y, 0) for y in range(margin, self.size-margin)]
                if edge == "right": return [(y, self.size-1) for y in range(margin, self.size-margin)]
                
            start_pts = get_pts(start_edge)
            end_pts = get_pts(end_edge)
            
            start_pts.sort(key=lambda pt: self.heightmap[pt[0], pt[1]], reverse=True)
            start_pt = start_pts[0]
            end_pts.sort(key=lambda pt: self.heightmap[pt[0], pt[1]])
            end_pt = end_pts[0]
            
        print(f"River flows from {start_pt} to {end_pt}")

        # A* Pathfinding across the grid
        pq = []
        heapq.heappush(pq, (0, start_pt))
        
        came_from = {}
        cost_so_far = {}
        came_from[start_pt] = None
        cost_so_far[start_pt] = 0
        
        # To avoid straight lines, we add perlin noise to the pathing cost
        # We also heavily penalize going uphill
        
        # We use a downsampled grid for A* to make it reasonably fast, then upsample/interpolate
        step = max(1, self.size // 100) # Grid of ~100x100 for pathfinding
        
        start_node = (start_pt[0]//step, start_pt[1]//step)
        end_node = (end_pt[0]//step, end_pt[1]//step)
        
        # Pre-generate meander noise for the pathfinder.
        # Use a small grid so the noise features are large (hundreds of meters),
        # causing the pathfinder to take wide sweeping turns.
        meander_grid = self._generate_zoom_noise(max(4, self.size // 250), 10)
        
        pq = []
        heapq.heappush(pq, (0, start_node))
        came_from = {start_node: None}
        cost_so_far = {start_node: 0}
        
        iters = 0
        while pq:
            iters += 1
            if iters % 1000 == 0:
                print(f"A* iters: {iters}, pq size: {len(pq)}")
                
            current_prio, current = heapq.heappop(pq)
            
            if current_prio > cost_so_far[current]:
                continue
            
            if current == end_node:
                break
                
            for dy, dx in [(0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)]:
                next_node = (current[0] + dy, current[1] + dx)
                
                ny = next_node[0] * step
                nx = next_node[1] * step
                
                if 0 <= ny < self.size and 0 <= nx < self.size:
                    # Cost calculation
                    cy = current[0] * step
                    cx = current[1] * step
                    
                    e_curr = self.heightmap[cy, cx]
                    e_next = self.heightmap[ny, nx]
                    
                    # Distance cost
                    dist_cost = math.hypot(dy, dx)
                    
                    # Elevation cost
                    elev_diff = e_next - e_curr
                    if elev_diff > 0:
                        elev_cost = elev_diff * 50000.0 # Massive penalty for going uphill
                    else:
                        elev_cost = 0 # Downhill is free
                        
                    # Absolute elevation penalty (seek valleys)
                    abs_elev_cost = max(0, e_next) * 200.0
                        
                    # Meander cost (noise)
                    # Use a very high meander multiplier so the river actively avoids high meander noise regions, creating sweeping bends
                    meander_cost = max(0.0, meander_grid[ny, nx] + 1.5) * 300.0
                    
                    new_cost = cost_so_far[current] + dist_cost + elev_cost + abs_elev_cost + meander_cost
                    
                    # Adding a heavy penalty for getting close to the map edges to keep river central
                    edge_dist_y = min(cy, self.size - cy)
                    edge_dist_x = min(cx, self.size - cx)
                    edge_penalty = 0
                    if edge_dist_y < self.size * 0.1 or edge_dist_x < self.size * 0.1:
                        edge_penalty = 150.0
                        
                    # Remove edge penalty if we are getting close to the end point
                    if math.hypot(cy - end_pt[0], cx - end_pt[1]) < self.size * 0.15:
                        edge_penalty = 0
                    
                    new_cost += edge_penalty
                    
                    if next_node not in cost_so_far or new_cost < cost_so_far[next_node]:
                        cost_so_far[next_node] = new_cost
                        priority = new_cost # Pure Dijkstra
                        heapq.heappush(pq, (priority, next_node))
                        came_from[next_node] = current

        # Reconstruct path
        raw_path = []
        curr = end_node
        while curr != start_node:
            if curr not in came_from:
                print("Failed to find river path!")
                break
            raw_path.append((curr[0]*step, curr[1]*step))
            curr = came_from[curr]
        raw_path.append(start_pt)
        raw_path.reverse()
        
        if not raw_path:
            return

        # Smooth the river path using 1D Gaussian filter to eliminate grid zig-zags
        path_arr = np.array(raw_path, dtype=np.float32)
        # Sigma of 3-5 smooths over multiple grid steps (tens of meters) for wide sweeping curves
        path_arr[:, 0] = scipy.ndimage.gaussian_filter1d(path_arr[:, 0], sigma=4.0, mode='nearest')
        path_arr[:, 1] = scipy.ndimage.gaussian_filter1d(path_arr[:, 1], sigma=4.0, mode='nearest')
        
        # Interpolate the smoothed path so we have exactly 1 point per meter
        # This prevents the river from looking "blobby" when we draw circles
        path = []
        for i in range(len(path_arr) - 1):
            p1 = path_arr[i]
            p2 = path_arr[i+1]
            dist = math.hypot(p2[0]-p1[0], p2[1]-p1[1])
            num_steps = max(1, int(dist))
            for st in range(num_steps):
                frac = st / float(num_steps)
                path.append((p1[0] * (1-frac) + p2[0] * frac, p1[1] * (1-frac) + p2[1] * frac))
        path.append((path_arr[-1][0], path_arr[-1][1]))
        
        # Set river width bounds based on elevation type
        # The carving logic depth > 0.6 means visual water width is 80% of the mathematical width
        # We multiply by 1.25 so the final visual width exactly matches these bounds
        visual_scale = 1.25
        if self.elevation_type == "hills":
            # Hilly maps have narrow rivers
            start_w = random.uniform(10.0, 15.0)
            growth_factor = 1.1
            end_w = start_w * growth_factor
            
            start_w *= visual_scale
            end_w *= visual_scale
        else:
            # Plains maps can have massively wide or completely narrow rivers
            # Roll a starting width, and grow it by exactly 10%
            max_start = min(120.0, self.size * 0.06) # Cap width for small villages
            start_w = random.uniform(15.0, max_start)
            growth_factor = 1.1
            end_w = min(200.0, start_w * growth_factor)
            
            start_w *= visual_scale
            end_w *= visual_scale
            
        max_w = max(start_w, end_w)

        # Extrapolate start and end paths so the river clearly overlaps the map boundaries
        # Use a large extrapolation distance to counteract smoothing pulling the start inwards
        extrapolate_dist = int(self.size * 0.1) 
        
        p0 = path[0]
        p1 = path[min(10, len(path)-1)]
        dy = p0[0] - p1[0]
        dx = p0[1] - p1[1]
        length = math.hypot(dy, dx)
        if length > 0:
            dy, dx = dy/length, dx/length
            for i in range(1, extrapolate_dist):
                path.insert(0, (p0[0] + dy * i, p0[1] + dx * i))
                
        pn = path[-1]
        pn_minus_1 = path[max(0, len(path)-11)]
        dy = pn[0] - pn_minus_1[0]
        dx = pn[1] - pn_minus_1[1]
        length = math.hypot(dy, dx)
        if length > 0:
            dy, dx = dy/length, dx/length
            for i in range(1, extrapolate_dist):
                path.append((pn[0] + dy * i, pn[1] + dx * i))

        # Carve the river by applying a distance transform effect around the path
        # Simple method: iterate over path points, draw circles, and apply blur
        
        # Pre-generate 1D noise for small river width variation along the path
        np.random.seed(self.seed + 5)
        width_noise_raw = np.random.rand(len(path)) * 2.0 - 1.0
        width_noise = scipy.ndimage.gaussian_filter1d(width_noise_raw, sigma=len(path)/20.0)
        if np.max(np.abs(width_noise)) > 0:
            width_noise = width_noise / np.max(np.abs(width_noise))
        
        river_mask = np.zeros((self.size, self.size), dtype=np.float32)
        
        total_len = len(path)
        for idx, (py, px) in enumerate(path):
            # Calculate gradual widening
            progress = idx / float(total_len)
            base_width_at_point = start_w + (end_w - start_w) * progress
            
            # Add small natural noise variation (10% of width)
            river_width = base_width_at_point + width_noise[idx] * (base_width_at_point * 0.1)
            
            # For each point on the path, hollow out a circle
            r = int(river_width + 1)
            min_y = max(0, int(py - r))
            max_y = min(self.size, int(py + r))
            min_x = max(0, int(px - r))
            max_x = min(self.size, int(px + r))
            
            if max_y <= min_y or max_x <= min_x:
                continue
                
            Y, X = np.ogrid[min_y:max_y, min_x:max_x]
            dist = np.sqrt((Y - py)**2 + (X - px)**2)
            mask = dist < river_width
            
            if not np.any(mask):
                continue
                
            depth = (river_width - dist[mask]) / river_width
            
            sub_mask = river_mask[min_y:max_y, min_x:max_x]
            sub_mask[mask] = np.maximum(sub_mask[mask], depth)
                        
        print("Excavating wide river valley...")
        # Create a blurred version of the river mask to act as a massive, organic valley
        valley_sigma = self.size * 0.06  # 6% of map size = e.g., 60m radius on a 1000m map
        valley_mask = scipy.ndimage.gaussian_filter(river_mask, sigma=valley_sigma)
        if np.max(valley_mask) > 0:
            valley_mask = valley_mask / np.max(valley_mask)
            
        # The valley depth depends on the surrounding elevation (higher hills = deeper valley cut)
        valley_depth = np.clip(self.heightmap, 0.0, 3.0) * 0.8 + 0.2
        self.heightmap -= valley_mask * valley_depth
                        
        # Apply river mask to heightmap
        # We subtract elevation to create the steep river banks and water channel.
        for y in range(self.size):
            for x in range(self.size):
                if river_mask[y, x] > 0:
                    depth = river_mask[y, x]
                    self.heightmap[y, x] -= depth * 1.0
                    if depth > 0.6: # The actual water channel
                         self.heightmap[y, x] = min(self.heightmap[y, x], -0.2)

    def render_to_image(self, filename):
        print(f"Rendering image to {filename}...")
        
        # Vectorized color mapping
        img_array = np.zeros((self.size, self.size, 3), dtype=np.uint8)
        
        e = self.heightmap
        
        # Deep sea
        mask = e < -0.5
        img_array[mask] = [20, 60, 150]
        
        # Shallow water
        mask = (e >= -0.5) & (e < 0)
        intensity = ((e[mask] + 0.5) * 2 * 50).astype(np.uint8) # Max intensity 50
        img_array[mask, 0] = 40 + intensity # 40 to 90
        img_array[mask, 1] = 100 + intensity # 100 to 150
        img_array[mask, 2] = 200 + intensity # 200 to 250 (No overflow!)
        
        # Sand/Beach
        mask = (e >= 0) & (e < 0.1)
        img_array[mask] = [210, 200, 160]
        
        # Plains/Grass
        mask = (e >= 0.1) & (e < 0.6)
        img_array[mask] = [80, 160, 80]
        
        # Hills/Dirt
        mask = (e >= 0.6) & (e < 1.2)
        img_array[mask] = [120, 100, 60]
        
        # Mountain rock
        mask = (e >= 1.2) & (e < 1.8)
        img_array[mask] = [140, 140, 140]
        
        # Snow peak
        mask = e >= 1.8
        img_array[mask] = [240, 240, 240]
        
        img = Image.fromarray(img_array, 'RGB')
        img.save(filename)
        print(f"Saved {filename}")

if __name__ == "__main__":
    os.makedirs("test_outputs", exist_ok=True)
    
    variations = [
        {"name": "01_village_plains", "size": 500, "type": "plains", "coast": False, "river": False},
        {"name": "02_village_plains_river", "size": 500, "type": "plains", "coast": False, "river": True},
        {"name": "03_village_hills", "size": 500, "type": "hills", "coast": False, "river": False},
        {"name": "04_town_plains", "size": 1000, "type": "plains", "coast": False, "river": False},
        {"name": "05_town_plains_river", "size": 1000, "type": "plains", "coast": False, "river": True},
        {"name": "06_town_hills_river", "size": 1000, "type": "hills", "coast": False, "river": True},
        {"name": "07_town_plains_coast", "size": 1000, "type": "plains", "coast": True, "river": False},
        {"name": "08_city_plains_river", "size": 2000, "type": "plains", "coast": False, "river": True},
        {"name": "09_city_hills_river", "size": 2000, "type": "hills", "coast": False, "river": True},
        {"name": "10_city_plains_coast_river", "size": 2000, "type": "plains", "coast": True, "river": True},
    ]
    
    for v in variations:
        seed = random.randint(1, 999999)
        gen = Tier3MapGenerator(
            size=v["size"], 
            elevation_type=v["type"], 
            has_coast=v["coast"], 
            has_river=v["river"], 
            seed=seed
        )
        gen.generate()
        gen.render_to_image(f"test_outputs/{v['name']}.png")
