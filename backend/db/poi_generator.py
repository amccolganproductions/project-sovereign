import uuid
import random
import re
import networkx as nx
import math
import json
import os
import numpy as np
from shapely.geometry import Polygon, Point, LineString, box
from shapely.ops import unary_union, split
from shapely import affinity

from db import world_paths
from db import siting
from db import site_rarity
from db import sites
from db import venues
from db.place_names import PlaceNames
from db import tolls as tolls_mod

# ---------------------------------------------------------------------------
# Room styling — every room gets a style blob at creation so the client can
# dress floors/walls per room (planks in the solar, flagstones in the kitchen,
# dirt in the byre). Old rooms with empty blobs fall back to the same rules
# mirrored client-side, so nothing needs regeneration.
# ---------------------------------------------------------------------------

# Building-wide wall material by archetype.
_STONE_WALL_SUBS = (
    "keep", "castle", "gatehouse", "watchtower", "church", "chapel", "cathedral",
    "monastery", "prison", "bank", "town hall", "city hall", "guildhall",
    "bathhouse", "lighthouse", "shrine", "post house",
)
_TIMBER_WALL_SUBS = (
    "small house", "cottage", "longhouse", "farm", "stables", "kennel", "tavern",
    "inn", "tanner", "cooper", "carpenter", "woodcutter", "hunter", "shepherd",
    "byre", "apiary", "charcoal",
)

# (regex, kind, floor@z0, floor@z1+, wall override)
# MIRROR: castle grammar rooms (2026-09-20) — keep in sync with game/src/render/interiorStyles.ts
_ROOM_STYLE_RULES = (
    (re.compile(r"market|plaza|bazaar", re.I), "plaza", "dirt", "dirt", "timber"),
    (re.compile(r"courtyard|garth|\bcourt\b|bailey|pleasance|herber|\bgarden\b|leads\b", re.I), "courtyard", "stone", "stone", "stone"),
    (re.compile(r"stair", re.I), "stair", "stone", "planks", None),
    (re.compile(r"battlement|parapet|walk\b", re.I), "battlements", "stone", "stone", "stone"),
    (re.compile(r"kitchen|buttery|pantry|larder|servery|dairy|bakehouse|brewhouse|still room|scullery", re.I),
     "kitchen", "stone", "planks", "plaster"),
    (re.compile(r"undercroft|cellar|vault|storage|store|granary|loft|attic|lockup|treasury|muniment|cellar store", re.I),
     "storage", "dirt", "planks", None),
    (re.compile(r"sanctuary|chapel|nave|choir|transept|narthex|presbytery|lady|cloister|abbey"
                r"|prayer hall|mihrab|minbar|bimah|mikveh|musalla|hof\b|blót|kapishche|grove"
                r"|ovoo|shrine|idol|icon|oratory|chantry|crypt", re.I),
     "sacred", "stone", "stone", "stone"),
    (re.compile(r"guard|gaol|cell\b|cells|armor|winch|gateway|watch|porter|barracks|armour", re.I),
     "guard", "stone", "stone", "stone"),
    (re.compile(r"garderobe|privy|bathing|caldarium", re.I), "utility", "stone", "stone", "stone"),
    (re.compile(r"forge|smith|workshop|mill|byre|stall|kennel|stable", re.I),
     "workshop", "dirt", "planks", None),
    # BEFORE the bedroom rule, deliberately. "The Council Hall" happens to reach
    # the `hall$` rule further down and come out right, but "Council Chamber"
    # would hit `chamber` here and be floored like a bedroom — a council sitting
    # on floorboards laid for a bed. First match wins, so this settles it however
    # the room is named.
    (re.compile(r"council|war room", re.I), "hall", "stone", "planks", None),
    (re.compile(r"chamber|solar|bower|bed|quarters|dormit|study|\blodging\b|closet|nursery|\bbay\b|\boriel\b", re.I),
     "bedroom", "planks", "planks", None),
    (re.compile(r"\bgallery\b|passage|ante-?chamber|corridor|screens|narthex|wardrobe|landing|lobby|keep lobby|\bturn\b|\bpostern\b", re.I),
     "passage", "stone", "planks", None),
    (re.compile(r"great hall|hall$|taproom|mess|parlour|refectory|withdrawing|library|saloon|servants.? ?hall", re.I),
     "hall", "rushes", "planks", None),
)


# A castle plan room's ROLE decides before its name does, for the roles that
# are open air whatever they are called: the grammar's courts
# (castle_tier.OUTDOOR_ROLES). A yard named "Middle Ward" or "First Outer
# Ward" matched no court rule above and fell to the 'hall' default — the
# interior floored a bailey as a great room (look bench, 2026-09-24). By role,
# not by adding names. (kind, floor@z0, floor@z1+, wall override)
# MIRROR: game/src/render/interiorStyles.ts ROLE_RULES (the client applies it
# over a room's stored style too, so keeps already built are corrected).
_ROLE_STYLE_RULES = {
    "courtyard": ("courtyard", "stone", "stone", "stone"),
    "kitchen_court": ("courtyard", "stone", "stone", "stone"),
    "inner_court": ("courtyard", "stone", "stone", "stone"),
    "pleasance": ("courtyard", "stone", "stone", "stone"),
}


def room_style(room_name, subcategory, z_level, role=None):
    """{'floor','wall','kind'} for a room — from its name, or first from its
    plan `role` when that is an open-air one (_ROLE_STYLE_RULES)."""
    sub = (subcategory or "").lower()
    if any(s in sub for s in _STONE_WALL_SUBS):
        wall = "stone"
    elif any(s in sub for s in _TIMBER_WALL_SUBS):
        wall = "timber"
    else:
        wall = "plaster"

    by_role = _ROLE_STYLE_RULES.get(role) if isinstance(role, str) else None
    rules = ((None,) + by_role,) if by_role else _ROOM_STYLE_RULES
    for rx, kind, floor0, floor1, wall_override in rules:
        if rx is not None and not rx.search(room_name or ""):
            continue
        floor = floor0 if z_level <= 0 else floor1
        if wall == "stone" and floor == "dirt":
            floor = "stone"  # stone buildings floor their cellars
        return {"floor": floor, "wall": wall_override or wall, "kind": kind}
    return {"floor": "planks" if z_level > 0 or wall != "stone" else "stone",
            "wall": wall, "kind": "hall"}


# A POOR household lights itself with rushlights, never candles (the
# room-lighting epic: "you can favour more expensive lights in more rich
# places"). Peasant homes by their kind, and the humble trades by
# trade_catalog's own wealth class.
_POOR_HOUSEHOLD_RE = re.compile(
	r"cottage|longhouse|farmstead|farmhouse|large farm|\bhut\b|cabin|poorhouse|hovel", re.I)


from db.castle_envelope import CASTLE_FIT_MARGIN_M   # (PLAN_FIT D2)


def _town_fit_pre(cs, town_id):
    """(FIT-2) The PRE-JOINT of a fit_rule seat castle (PLAN_FIT D1): the castle's first build reads it
    as its town_joint. `reserved` is the ceiling square (grounds_m) less the fit margin, turned square
    to the gate's facing (the castle's gate faces the town: bearing + 180); junctions and gate are
    unknown until the town is fitted round the castle."""
    face = (float(cs["bearing_deg"]) + 180.0) % 360.0
    h = max(1.0, float(cs["grounds_m"]) / 2.0 - CASTLE_FIT_MARGIN_M)
    a = math.radians(face)
    d, r = (math.sin(a), -math.cos(a)), (math.cos(a), math.sin(a))     # compass: 0 = -z, 90 = +x
    pts = [[round(h * (sf * d[0] + sr * r[0]), 2), round(h * (sf * d[1] + sr * r[1]), 2)]
           for sf, sr in ((1, -1), (1, 1), (-1, 1), (-1, -1))]
    return {"v": 1, "seat_town_id": town_id, "fit": True, "centre": [0, 0], "facing_deg": round(face, 1),
            "reserved": pts, "junctions": [], "gate": None}


def poor_household(subcategory):
	"""True for a building whose household is poor (peasant homes, the humble
	trades): its candle stands are Rushlight Holders."""
	sub = subcategory or ""
	if _POOR_HOUSEHOLD_RE.search(sub):
		return True
	try:
		from db.trade_catalog import TRADE_WEALTH_CLASS
		return TRADE_WEALTH_CLASS.get(sub) == "humble"
	except Exception:
		return False


# The keywords of generate_house_interior's DEDICATED branches, in cascade order. ONE list:
# world_api._purpose_built reads it, so the county map's "built | generic" can never drift from the cascade.
# (The houses of worship -- shrine, chapel, church, cathedral, monastery -- are db/religious_plan.py's, bug batch
# 11-21 P10: dispatched before the cascade, but purpose-built all the same.)
DEDICATED_INTERIOR_BRANCHES = ("large farm", "farmstead", "small house", "big house", "cathedral",
                               "blacksmith", "barber-surgeon", "windmill", "watermill", "monastery",
                               "guildhall", "watchtower", "gatehouse", "kennel", "market",
                               "shrine", "chapel", "church")


def post_emit_graves(conn, fort_or_place_id):
	"""Additive post-emit hook (OI-2136): ensure keep crypt (z=-1) and church/chapel
	sexton without touching `castle_plan.py` or mutating map footprints."""
	from db import graves as _graves
	return _graves.ensure_crypt_and_sexton(conn, fort_or_place_id)


def generate_house_interior(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle, elevation, parent_id,
							venue_kind=None, hall_wealth=None, shop_lot=None, faith=None):
	"""
	Generates Room and Window nodes, CONTAINS and CONNECTS_TO relations in KuzuDB.
	Supports all 64 medieval and pre-industrial building archetypes with custom floor plans and props.
	`venue_kind` (an inn's stored grade, blob.venue_kind) only GRADES a subcategory venues.kind_for_subcategory
	already names a venue; it never turns another building into an inn.
	`faith` (a house of worship's own faith id: its blob's `faith`, else the county's; None where the caller cannot
	say yet) fits it out for that faith (db/religious_plan.py).
	"""
	# THE TOWN HALL (2026-11-11): a Town Hall or City Hall is laid out by its own planner on the POI interiors
	# engine (db/town_hall_plan.py: the hall with its dais, the counting room, the kitchen, the solar, the guest
	# chamber), tiled to this very lot with its street door at (0, -l/2) as below. Every raise of a town building
	# comes through here, so this one branch serves them all; a lot too small for the plan keeps the kit below.
	# `hall_wealth` (town_hall_plan.town_wealth, read by the caller that has the world) grades its furnishing.
	if subcategory in ("Town Hall", "City Hall"):
		from db import town_hall_plan
		if town_hall_plan.emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle,
							   elevation, parent_id, wealth=hall_wealth) is not None:
			return
	# THE TOWN SHOPS (2026-11-12): the smith, the baker, the tailor, the draper, the mercer, the weaver, the tanner,
	# the cooper, the carpenter, the apothecary and the goldsmith are laid out the same way (db/town_shop_plan.py: the
	# shop with its counter off the street door, the work room behind with the trade's fire or benches, the stairs and
	# the store, the keeper's rooms upstairs), tiled to the lot. `hall_wealth` (the caller's town_hall_plan.town_wealth
	# for a planned town building, the hall's or a shop's) grades the furnishing. Too small a lot keeps the kit below.
	from db import town_shop_plan
	if subcategory in town_shop_plan.SHOP_KINDS:
		# `shop_lot` (town_shop_plan.lot_context, a v2 town's raise) is the lot's corner and yard, and makes the
		# furnishing the house's own means (P8, 2026-11-14: the shop's FORM is chosen by its lot and its trade).
		if town_shop_plan.emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle,
							   elevation, parent_id, wealth=hall_wealth, lot=shop_lot) is not None:
			return
	# THE TOWN HOUSES (P8b, 2026-11-15): the Small House, the Big House and the Large Farm House take one of their
	# kind's FORMS by their lot (db/town_house_plan.py: the cot, the hall and chamber, the two-up house; the jettied
	# townhouse, the hall house, the house round a yard; the longhouse, the laithe, the farm round its yard), their
	# arrangement keyed on the town and the lot. `shop_lot` is the lot's row and yard here too (a v2 town's raise);
	# `hall_wealth` the town's tier. A lot out of the planner's range keeps the kit below.
	from db import town_house_plan
	if subcategory in town_house_plan.HOUSE_KINDS:
		if town_house_plan.emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle,
								elevation, parent_id, wealth=hall_wealth, lot=shop_lot) is not None:
			return
	# THE HOUSES OF WORSHIP (bug batch 11-21 P10, report 20261120-215446): the Shrine (a shop Workshop with a counter
	# below), the Chapel and the Church (the generic two-floor workshop), the Cathedral (overlapping transepts, five
	# props) and the Monastery (four props, no bed) are laid out by db/religious_plan.py, faith-native, at every lot
	# size: their old branches below are gone.
	from db import religious_plan
	if subcategory in religious_plan.RELIGIOUS_KINDS:
		if religious_plan.emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle,
							   elevation, parent_id, faith=faith, wealth=hall_wealth) is not None:
			return

	import uuid
	import json
	import random
	from shapely.geometry import box, Point
	from shapely import affinity

	# Per-room placement intelligence, all in the building's local (unrotated)
	# frame: rectangle bounds, door and window points, and every prop already
	# placed — so furniture never blocks a doorway or sits in the fireplace.
	room_bounds = {}
	room_doors = {}
	room_windows = {}
	placed = {}
	# (room name, storey, style kind) and the names placed, per room — the
	# light pass at the end reads them. A poor household's candle stands are
	# rushlights (poor_household), named so as each is placed.
	room_meta = {}
	placed_names = {}
	poor = poor_household(subcategory)

	def make_room_poly(x1, y1, x2, y2):
		r_box = box(x1, y1, x2, y2)
		rotated = affinity.rotate(r_box, angle, origin=(0, 0), use_radians=False)
		translated = affinity.translate(rotated, xoff=local_x, yoff=local_y)
		return translated

	def create_window(x1, y1, x2, y2, z_level):
		w_box = box(x1, y1, x2, y2)
		rotated = affinity.rotate(w_box, angle, origin=(0, 0), use_radians=False)
		translated = affinity.translate(rotated, xoff=local_x, yoff=local_y)
		w_centroid = translated.centroid
		w_id = f"loc_{uuid.uuid4()}"
		
		new_nodes.append({
			"id": w_id,
			"name": "Window",
			"type": "Window",
			"x": local_x * 0.015,
			"y": local_y * 0.015,
			"elevation": elevation,
			"local_x": float(w_centroid.x),
			"local_y": float(w_centroid.y),
			"width": 0.0,
			"height": 0.0,
			"z_level": z_level,
			"polygon": json.dumps([list(translated.exterior.coords)])
		})
		new_edges.append({"type": "CONTAINS", "from": structure_id, "to": w_id})

	def place_room_windows(x_min, y_min, x_max, y_max, z_level, doors=()):
		rx_mid = (x_min + x_max) / 2.0
		ry_mid = (y_min + y_max) / 2.0
		pts = []

		def _door_near(face_x, face_y, horiz):
			for dx, dy in doors:
				if horiz:
					if abs(dy - face_y) < 0.15 and abs(face_x - dx) < 1.35:
						return True
				else:
					if abs(dx - face_x) < 0.15 and abs(face_y - dy) < 1.35:
						return True
			return False

		# 80% chance to spawn a window on each exterior wall face, clear of any doorway
		if abs(y_min - (-l/2)) < 0.01 and rng.random() < 0.8 and not _door_near(rx_mid, -l/2, True): # Front
			create_window(rx_mid - 0.75, -l/2 - 0.12, rx_mid + 0.75, -l/2 + 0.12, z_level)
			pts.append((rx_mid, -l/2))
		if abs(y_max - (l/2)) < 0.01 and rng.random() < 0.8 and not _door_near(rx_mid, l/2, True): # Back
			create_window(rx_mid - 0.75, l/2 - 0.12, rx_mid + 0.75, l/2 + 0.12, z_level)
			pts.append((rx_mid, l/2))
		if abs(x_min - (-w/2)) < 0.01 and rng.random() < 0.8 and not _door_near(-w/2, ry_mid, False): # Left
			create_window(-w/2 - 0.12, ry_mid - 0.75, -w/2 + 0.12, ry_mid + 0.75, z_level)
			pts.append((-w/2, ry_mid))
		if abs(x_max - (w/2)) < 0.01 and rng.random() < 0.8 and not _door_near(w/2, ry_mid, False): # Right
			create_window(w/2 - 0.12, ry_mid - 0.75, w/2 + 0.12, ry_mid + 0.75, z_level)
			pts.append((w/2, ry_mid))
		return pts

	def create_room(room_name, x1, y1, x2, y2, z_level, windows=True, role=None):
		poly = make_room_poly(x1, y1, x2, y2)
		centroid = poly.centroid
		r_id = f"loc_{uuid.uuid4()}"

		style = room_style(room_name, subcategory, z_level, role)
		# Peasant halls vary their floors house to house.
		if style["kind"] == "hall" and style["wall"] == "timber" and z_level == 0:
			style = dict(style, floor=rng.choice(["rushes", "rushes", "planks", "dirt"]))

		# `role` gives a settlement room a canonical room_role (the castle
		# path writes these via castle_plan) — the post engine targets its
		# nooks by it (letters epic M4).
		blob = {"style": style, "room_role": role} if role else {"style": style}
		new_nodes.append({
			"id": r_id,
			"name": room_name,
			"type": "Room",
			"x": local_x * 0.015,
			"y": local_y * 0.015,
			"elevation": elevation,
			"local_x": float(centroid.x),
			"local_y": float(centroid.y),
			"width": 0.0,
			"height": 0.0,
			"z_level": z_level,
			"polygon": json.dumps([list(poly.exterior.coords)]),
			"blob": blob
		})
		new_edges.append({"type": "CONTAINS", "from": structure_id, "to": r_id})

		room_bounds[r_id] = (x1, y1, x2, y2)
		room_meta[r_id] = (room_name, z_level, style["kind"])
		# Ground-floor rooms on the front face own the entrance-door zone.
		if z_level == 0 and y1 <= -l/2 + 0.01 and x1 < 0.0 < x2:
			room_doors.setdefault(r_id, []).append((0.0, -l/2))
		if windows:
			room_windows[r_id] = place_room_windows(x1, y1, x2, y2, z_level, doors=room_doors.get(r_id, ()))
		return r_id, poly

	def connect_rooms(r_a, r_b):
		try:
			intersection = r_a["poly"].intersection(r_b["poly"])
			if not intersection.is_empty:
				centroid = intersection.centroid
				door_path = [[float(centroid.x), float(centroid.y)]]
				new_edges.append({
					"type": "CONNECTS_TO",
					"from": r_a["id"],
					"to": r_b["id"],
					"locked": False,
					"lock_dc": 0,
					"path": json.dumps(door_path)
				})
				new_edges.append({
					"type": "CONNECTS_TO",
					"from": r_b["id"],
					"to": r_a["id"],
					"locked": False,
					"lock_dc": 0,
					"path": json.dumps(door_path)
				})
				# The same doorway in the local frame — furniture keeps clear.
				ba, bb = room_bounds.get(r_a["id"]), room_bounds.get(r_b["id"])
				if ba and bb:
					ix1, iy1 = max(ba[0], bb[0]), max(ba[1], bb[1])
					ix2, iy2 = min(ba[2], bb[2]), min(ba[3], bb[3])
					if ix1 <= ix2 + 1e-6 and iy1 <= iy2 + 1e-6:
						dp = ((ix1 + ix2) / 2.0, (iy1 + iy2) / 2.0)
						room_doors.setdefault(r_a["id"], []).append(dp)
						room_doors.setdefault(r_b["id"], []).append(dp)
		except Exception as e:
			print(f"Error connecting rooms: {e}")

	def connect_stairs(r_a_id, r_b_id):
		new_edges.append({
			"type": "CONNECTS_TO",
			"from": r_a_id,
			"to": r_b_id,
			"locked": False,
			"lock_dc": 0,
			"path": None
		})
		new_edges.append({
			"type": "CONNECTS_TO",
			"from": r_b_id,
			"to": r_a_id,
			"locked": False,
			"lock_dc": 0,
			"path": None
		})

	def create_asset_point(asset_name, rx, ry, z_level, room_id, facing=None):
		pt = Point(rx, ry)
		rotated = affinity.rotate(pt, angle, origin=(0, 0), use_radians=False)
		translated = affinity.translate(rotated, xoff=local_x, yoff=local_y)
		ap_id = f"loc_{uuid.uuid4()}"
		shown = "Rushlight Holder" if (poor and asset_name == "Candle Stand") else asset_name
		node = {
			"id": ap_id,
			"name": shown,
			"type": "AssetPoint",
			"x": local_x * 0.015,
			"y": local_y * 0.015,
			"elevation": elevation,
			"local_x": float(translated.x),
			"local_y": float(translated.y),
			"width": 0.0,
			"height": 0.0,
			"z_level": z_level,
			"polygon": json.dumps([])
		}
		if facing is not None:
			# facing is a local-frame direction vector; persist it as a
			# layout-frame yaw in the client's own convention (atan2(dx, dz))
			# so the renderer can apply it verbatim.
			th = math.radians(angle)
			fdx = facing[0] * math.cos(th) - facing[1] * math.sin(th)
			fdy = facing[0] * math.sin(th) + facing[1] * math.cos(th)
			node["blob"] = {"yaw": math.atan2(fdx, fdy)}
		new_nodes.append(node)
		new_edges.append({"type": "CONTAINS", "from": room_id, "to": ap_id})
		# the footprint of the piece as ASKED for: a renamed candle keeps its
		# stand's radius, so nothing placed after it moves
		placed.setdefault(room_id, []).append((rx, ry, _radius(asset_name)))
		placed_names.setdefault(room_id, []).append(shown)
		return ap_id

	def to_layout(px, py):
		"""Local-frame point → layout-frame [x, y] — the frame door paths and
		asset positions are stored in."""
		p = affinity.translate(
			affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
			xoff=local_x, yoff=local_y)
		return [float(p.x), float(p.y)]

	# ---- variety & placement helpers -----------------------------------------
	# Deterministic per structure: the same house always regenerates the same,
	# but no two houses share a furniture layout.
	rng = random.Random(f"{structure_id}:{subcategory}")

	# The client renders walls ~0.17 m inside each room polygon edge (0.22 m
	# thick, centred 0.06 m in). WALL_CLEAR plus the prop's half-depth puts its
	# back flush against the visible wall face instead of floating in the room.
	WALL_CLEAR = 0.18
	_DEPTH = {
		"Bed": 1.0, "Lord's Bed": 1.25, "Bunk Bed": 1.0, "Bedstead": 1.0,
		"Infirmary Bed": 1.0, "High-density Bed": 1.0,
		"Shelf": 0.22, "Cupboard": 0.28, "Dresser": 0.31, "Chest": 0.33,
		"Hearth": 0.5, "Forge Hearth": 0.5, "Counter": 0.38, "Service Bar": 0.38,
		"Weapon Rack": 0.16, "Iron Rack": 0.16, "Tapestry": 0.06, "Banner": 0.06,
		"Loom": 0.08, "Bench": 0.2, "Barrel": 0.38, "Beer Barrel": 0.38,
		"Crate": 0.42, "Crate Stack": 0.5, "Sack Pile": 0.42, "Sack": 0.31,
		"Basket": 0.33, "Workbench": 0.43, "Writing Desk": 0.38,
		"Oven": 0.65, "Bread Oven": 0.65, "Furnace": 0.65, "Candle Stand": 0.2,
		"Spinning Wheel": 0.35, "Cattle Stall": 0.55, "Horse Stall": 0.55, "Horse": 0.55,
		"Washbasin": 0.31, "Hanging Herbs": 0.1, "Cradle": 0.5, "Stool": 0.21,
		"Grooming Chair": 0.35, "Operating Table": 0.48,
		"Kennel": 0.63, "Apothecary Cabinet": 0.22, "Cheese Press": 0.43,
		"Charcoal Bin": 0.42, "Notice Board": 0.1, "Altar": 0.4, "Stone Sarcophagus": 0.5,
		"Still": 0.35, "Alembics & Stills": 0.35, "Prison Cell Door": 0.08,
		"Ceremonial Throne": 0.45, "Throne": 0.45, "Guildmaster Desk": 0.38,
		"Guild Chest": 0.33, "Steam Box": 0.43, "Wall Sconce": 0.03,
		"Bedroll": 0.95,
		# the inn's (Living Inn): a stage stool is a stool, a hay rack and a cask rack stand
		# against a wall
		"Stage Stool": 0.21, "Hay Rack": 0.3, "Cask Rack": 0.4,
		# light fittings (room-lighting epic): a hung lantern is on the wall
		# like a sconce; a rushlight holder stands off it like a candle stand
		"Lantern": 0.03, "Rushlight Holder": 0.15,
		# the inn's own lights (Living Inn): hung on a wall like a sconce, a candelabrum stands
		"Torch Bracket": 0.03, "Hanging Lamp": 0.03, "Candelabrum": 0.3,
	}

	# Approximate half-footprint per prop, used for overlap rejection.
	_RADIUS = {
		"Chair": 0.35, "Grooming Chair": 0.4, "Stool": 0.3, "Bench": 0.85, "Table": 0.85,
		"Refectory Table": 1.3, "Boardroom Table": 1.3, "Operating Table": 0.9,
		"Apothecary Table": 0.85, "Bed": 1.05, "Lord's Bed": 1.3,
		"Bunk Bed": 1.05, "Bedstead": 1.05, "Infirmary Bed": 1.05,
		"High-density Bed": 1.05, "Bedroll": 0.95, "Chest": 0.5,
		"Cupboard": 0.62, "Dresser": 0.68, "Shelf": 0.55, "Hearth": 0.95,
		"Forge Hearth": 0.95, "Surgical Hearth": 0.95, "Oven": 0.8,
		"Bread Oven": 0.8, "Furnace": 0.8, "Counter": 1.15, "Service Bar": 1.15,
		"Workbench": 0.9, "Barrel": 0.4, "Beer Barrel": 0.4, "Crate": 0.42,
		"Crate Stack": 0.7, "Sack": 0.35, "Sack Pile": 0.5, "Basket": 0.35,
		"Candle Stand": 0.25, "Wall Sconce": 0.15, "Spinning Wheel": 0.6,
		"Loom": 0.8, "Cradle": 0.55, "Washbasin": 0.35, "Tapestry": 0.9,
		"Banner": 0.5, "Cattle Stall": 1.0, "Horse Stall": 1.0, "Horse": 0.9, "Kennel": 0.65,
		"Well Head": 0.8, "Hand Cart": 1.0, "Notice Board": 0.85, "Altar": 0.85, "Stone Sarcophagus": 0.9,
		"Pews Row": 1.05, "Hay Pile": 0.8, "Writing Desk": 0.7, "Anvil": 0.45,
		"Quench Tub": 0.55, "Brazier": 0.4, "Cauldron": 0.4,
		"Hanging Herbs": 0.2, "Weapon Rack": 0.7, "Iron Rack": 0.7,
		"Lantern": 0.15, "Rushlight Holder": 0.25,
		"Stage Stool": 0.3, "Hay Rack": 0.7, "Cask Rack": 0.8,
		"Torch Bracket": 0.15, "Hanging Lamp": 0.25, "Candelabrum": 0.4,
	}
	# Props too tall to stand in front of a window.
	_TALL = {"Shelf", "Cupboard", "Dresser", "Loom", "Iron Rack", "Weapon Rack",
			 "Tapestry", "Banner", "Hearth", "Forge Hearth", "Bunk Bed",
			 "Wall Sconce", "Oven", "Bread Oven", "Furnace", "Lantern",
			 "Torch Bracket", "Hanging Lamp"}

	def _radius(name):
		if "Market Stall" in name:
			return 1.3
		return _RADIUS.get(name, 0.5)

	def fits(room_id, name, rx, ry):
		"""Clear of doorways, of windows (for tall pieces), and of everything
		already placed in this room?"""
		r = _radius(name)
		for dx, dy in room_doors.get(room_id, ()):
			if math.hypot(rx - dx, ry - dy) < r + 0.85:
				return False
		if name in _TALL:
			for wx_, wy_ in room_windows.get(room_id, ()):
				if math.hypot(rx - wx_, ry - wy_) < r + 0.8:
					return False
		for px, py, pr in placed.get(room_id, ()):
			if math.hypot(rx - px, ry - py) < (r + pr) * 0.8:
				return False
		return True

	def snug(asset, bounds, side, t, z, room_id, force=False):
		"""Drop `asset` flush against a wall — or return None if the spot is
		taken/blocking a door. bounds=(x1,y1,x2,y2) room-local; side N/S/E/W
		(S = the front, toward -y); t = 0..1 along that wall."""
		x1, y1, x2, y2 = bounds
		off = WALL_CLEAR + _DEPTH.get(asset, 0.4)
		if side == "S":
			rx, ry, face = x1 + (x2 - x1) * t, y1 + off, (0.0, 1.0)
		elif side == "N":
			rx, ry, face = x1 + (x2 - x1) * t, y2 - off, (0.0, -1.0)
		elif side == "W":
			rx, ry, face = x1 + off, y1 + (y2 - y1) * t, (1.0, 0.0)
		else:
			rx, ry, face = x2 - off, y1 + (y2 - y1) * t, (-1.0, 0.0)
		if not force and not fits(room_id, asset, rx, ry):
			return None
		# A wall-snugged prop faces its wall's inward normal — into the room.
		return create_asset_point(asset, rx, ry, z, room_id, facing=face)

	def snug_must(asset, bounds, z, room_id, sides=("W", "E", "N"),
				  ts=(0.35, 0.65, 0.2, 0.8)):
		"""Wall-place a signature piece at the first clear slot; if every slot
		is blocked, force the least-obstructive candidate rather than vanish."""
		cands = [(s, t) for s in sides for t in ts]
		rng.shuffle(cands)
		for s, t in cands:
			ap = snug(asset, bounds, s, t, z, room_id)
			if ap:
				return ap
		x1, y1, x2, y2 = bounds
		off = WALL_CLEAR + _DEPTH.get(asset, 0.4)
		r_a = _radius(asset)
		doors = room_doors.get(room_id, ())
		pl = placed.get(room_id, ())

		def _score(st):
			s, t = st
			if s == "S":
				rx, ry = x1 + (x2 - x1) * t, y1 + off
			elif s == "N":
				rx, ry = x1 + (x2 - x1) * t, y2 - off
			elif s == "W":
				rx, ry = x1 + off, y1 + (y2 - y1) * t
			else:
				rx, ry = x2 - off, y1 + (y2 - y1) * t
			no_ov = int(all(math.hypot(rx - px, ry - py) >= (r_a + pr) * 0.8 for px, py, pr in pl))
			md = min((math.hypot(rx - dx, ry - dy) for dx, dy in doors), default=99.0)
			return (no_ov, min(md, 1.2))

		fb = [(s, t) for s in sides for t in (0.5, 0.35, 0.65, 0.2, 0.8, 0.15, 0.85)]
		s, t = max(fb, key=_score)
		return snug(asset, bounds, s, t, z, room_id, force=True)

	def place_gate(asset, gx, gy, wall_dir, z, room_id):
		"""Seat a gate/grille exactly in a doorway: at the door's path point on
		the shared wall, facing across it (bars span along the wall). Skips
		fits() deliberately — a gate belongs in the door gap."""
		ex, ey = wall_dir
		ln = math.hypot(ex, ey) or 1.0
		return create_asset_point(asset, gx, gy, z, room_id, facing=(ey / ln, -ex / ln))

	def try_free(asset, room_id, z, cx, cy, spread=0.8, attempts=6):
		"""Place freestanding near (cx, cy), jittering until clear.
		Returns the (rx, ry) actually used, or None."""
		for _ in range(attempts):
			rx = cx + rng.uniform(-spread, spread)
			ry = cy + rng.uniform(-spread, spread)
			if fits(room_id, asset, rx, ry):
				create_asset_point(asset, rx, ry, z, room_id)
				return (rx, ry)
		return None

	def maybe(asset, room_id, z, rx, ry):
		"""Place at an exact spot only if it is clear."""
		if fits(room_id, asset, rx, ry):
			return create_asset_point(asset, rx, ry, z, room_id)
		return None

	def wall_slots(sides=("N", "E", "W")):
		"""Shuffled wall positions, kept off wall centres so door gaps and
		windows stay clear."""
		slots = [(s, t) for s in sides for t in (0.18, 0.32, 0.68, 0.84)]
		rng.shuffle(slots)
		return slots

	def scatter(room_id, bounds, z, pool, count, slots=None):
		"""Snug up to `count` props from `pool` onto clear wall slots.
		Returns how many were actually placed."""
		slots = slots if slots is not None else wall_slots(("N", "E", "W", "S"))
		picks = list(pool)
		rng.shuffle(picks)
		n = 0
		for name in picks:
			if n >= count or not slots:
				break
			for i, (s, t) in enumerate(slots):
				if snug(name, bounds, s, t, z, room_id):
					slots.pop(i)
					n += 1
					break
		return n

	def furnish_hall(room_id, bounds, z, fancy=False, beds=0):
		"""A lived-in common room: side hearth, table and seats, varied decor."""
		x1, y1, x2, y2 = bounds
		cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
		hearth_side = rng.choice(["W", "E"])
		snug_must("Hearth", bounds, z, room_id,
				  sides=(hearth_side, {"W": "E", "E": "W"}[hearth_side]))
		spot = try_free("Refectory Table" if fancy else "Table", room_id, z, cx, cy, 0.7)
		if spot:
			tx, ty = spot
			maybe("Chair", room_id, z, tx + 1.0, ty + rng.uniform(-0.3, 0.3))
			maybe("Bench" if rng.random() < 0.5 else "Chair",
				  room_id, z, tx - 1.0, ty + rng.uniform(-0.3, 0.3))
			if rng.random() < 0.5:
				maybe("Stool", room_id, z, tx + rng.uniform(-0.5, 0.5), ty - 1.2)
		slots = wall_slots([s for s in ("N", "E", "W") if s != hearth_side])
		beds_placed = 0
		for _ in range(beds):
			for i, (s, t) in enumerate(slots):
				if snug("Bed", bounds, s, t, z, room_id):
					slots.pop(i)
					beds_placed += 1
					break
		if beds > 0 and beds_placed == 0 and slots:
			s, t = slots.pop()
			snug("Bed", bounds, s, t, z, room_id, force=True)
		decor = ["Shelf", "Cupboard", "Chest", "Dresser", "Candle Stand", "Basket",
				 "Spinning Wheel", "Hanging Herbs"]
		if fancy:
			decor += ["Tapestry", "Writing Desk"]
		scatter(room_id, bounds, z, decor, rng.randint(2, 4), slots)
		if rng.random() < 0.4:
			scatter(room_id, bounds, z, ["Wall Sconce"], 1, slots)
		if beds > 0 and rng.random() < 0.35:
			try_free("Cradle", room_id, z, cx + 1.6, cy, 0.7)

	def furnish_bedroom(room_id, bounds, z, beds=2, fancy=False):
		x1, y1, x2, y2 = bounds
		slots = wall_slots(("N", "E", "W"))
		grand = fancy
		beds_placed = 0
		for _ in range(beds):
			bed_name = "Lord's Bed" if grand else "Bed"
			for i, (s, t) in enumerate(slots):
				if snug(bed_name, bounds, s, t, z, room_id):
					slots.pop(i)
					beds_placed += 1
					grand = False  # one canopy bed is plenty
					break
		if beds > 0 and beds_placed == 0 and slots:
			s, t = slots.pop()
			snug("Lord's Bed" if fancy else "Bed", bounds, s, t, z, room_id, force=True)
		extras = ["Chest", "Cupboard", "Dresser", "Stool", "Washbasin", "Basket"]
		if fancy or rng.random() < 0.3:
			extras.append("Writing Desk")
		if fancy:
			extras.append("Tapestry")
		scatter(room_id, bounds, z, extras, rng.randint(2, 4), slots)
		# Nobody sleeps in the dark: a sconce on a free wall, else a candle.
		if scatter(room_id, bounds, z, ["Wall Sconce"], 1, slots) == 0:
			try_free("Candle Stand", room_id, z, (x1 + x2) / 2.0, (y1 + y2) / 2.0, 1.0)
		if not fancy and rng.random() < 0.25:
			try_free("Cradle", room_id, z, (x1 + x2) / 2.0, (y1 + y2) / 2.0, 0.9)

	def furnish_storage(room_id, bounds, z, extra=()):
		pool = ["Crate", "Barrel", "Crate Stack", "Sack Pile", "Sack", "Basket", "Shelf"] + list(extra)
		scatter(room_id, bounds, z, pool, rng.randint(3, 5))
		if rng.random() < 0.35:
			scatter(room_id, bounds, z, ["Wall Sconce"], 1)
		if rng.random() < 0.4:
			x1, y1, x2, y2 = bounds
			try_free("Sack", room_id, z, (x1 + x2) / 2.0, (y1 + y2) / 2.0, 0.7)

	rooms_info = []
	sub_lower = subcategory.lower()
	# A venue (venues.kind_for_subcategory: an EXACT lookup) takes the inn branch below; its
	# stored grade, when the caller has one, picks the kind of inn.
	inn_kind = None
	_named_kind = venues.kind_for_subcategory(subcategory)
	if _named_kind is not None:
		inn_kind = venue_kind if venue_kind in venues.PROFILES else _named_kind

	if "large farm" in sub_lower or "farmstead" in sub_lower:
		byre_w = rng.uniform(0.25, 0.35)
		pantry_w = rng.uniform(0.20, 0.30)
		y_byre_end = -l/2 + byre_w * l
		y_pant_start = l/2 - pantry_w * l
		
		r0_id, r0_poly = create_room("Byre", -w/2, -l/2, w/2, y_byre_end, 0)
		r1_id, r1_poly = create_room("Peasant Hall", -w/2, y_byre_end, w/2, y_pant_start, 0)
		r2_id, r2_poly = create_room("Dairy & Cheese Larder", -w/2, y_pant_start, w/2, l/2, 0)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 0},
			{"id": r2_id, "poly": r2_poly, "z": 0}
		]
		
		connect_rooms(rooms_info[1], rooms_info[0])
		connect_rooms(rooms_info[1], rooms_info[2])
		
		byre_b = (-w/2, -l/2, w/2, y_byre_end)
		hall_b = (-w/2, y_byre_end, w/2, y_pant_start)
		dairy_b = (-w/2, y_pant_start, w/2, l/2)
		snug_must("Cattle Stall", byre_b, 0, r0_id, sides=("W", "E"))
		if rng.random() < 0.7:
			snug("Cattle Stall", byre_b, "E", rng.uniform(0.3, 0.7), 0, r0_id)
		try_free("Hay Pile", r0_id, 0, 0.0, -l/2 + byre_w*l*0.5, w*0.15)
		furnish_hall(r1_id, hall_b, 0, beds=rng.randint(1, 2))
		snug_must("Cheese Press", dairy_b, 0, r2_id, sides=("N", "W", "E"))
		furnish_storage(r2_id, dairy_b, 0, extra=("Barrel",))

	elif "small house" in sub_lower:
		front_ratio = rng.uniform(0.40, 0.55)
		y_split = -l/2 + front_ratio * l
		
		# Define stair coordinates in back-right corner
		stair_w = w * 0.25
		stair_l = l * 0.3
		
		r0_id, r0_poly = create_room("Workshop", -w/2, -l/2, w/2, y_split, 0)
		r1_id, r1_poly = create_room("Living Hall", -w/2, y_split, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		loft_ratio = rng.uniform(0.35, 0.5)
		y_split_loft = -l/2 + loft_ratio * l
		r2_id, r2_poly = create_room("Storage Loft", -w/2, -l/2, w/2, y_split_loft, 1)
		r3_id, r3_poly = create_room("Sleeping Chamber", -w/2, y_split_loft, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r2_id, "poly": r2_poly, "z": 1},
			{"id": r3_id, "poly": r3_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[1], rooms_info[2])
		connect_rooms(rooms_info[3], rooms_info[4])
		connect_rooms(rooms_info[4], rooms_info[5])
		connect_stairs(stair0_id, stair1_id)
		
		shop_b = (-w/2, -l/2, w/2, y_split)
		hall_b = (-w/2, y_split, w/2 - stair_w, l/2)
		loft_b = (-w/2, -l/2, w/2, y_split_loft)
		cham_b = (-w/2, y_split_loft, w/2 - stair_w, l/2)
		side = rng.choice(["W", "E"])
		snug_must("Workbench", shop_b, 0, r0_id, sides=(side, {"W": "E", "E": "W"}[side]))
		scatter(r0_id, shop_b, 0, ["Shelf", "Crate", "Barrel", "Basket", "Sack"], rng.randint(2, 3))
		scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
		if rng.random() < 0.5:
			maybe(rng.choice(["Spinning Wheel", "Loom"]), r0_id, 0,
				  w*0.15 if side == "W" else -w*0.15,
				  -l/2 + front_ratio*l*rng.uniform(0.4, 0.7))
		furnish_hall(r1_id, hall_b, 0)
		furnish_storage(r2_id, loft_b, 1)
		furnish_bedroom(r3_id, cham_b, 1, beds=rng.randint(2, 3))

	elif "big house" in sub_lower:
		split_x = rng.uniform(-w*0.1, w*0.1)
		
		# Define stair coordinates in back-right corner
		stair_w = w * 0.20
		stair_l = l * 0.25
		
		# Z:0
		r2_id, r2_poly = create_room("Parlour", -w/2, -l/2, w/2, 0, 0)
		r0_id, r0_poly = create_room("Kitchen", -w/2, 0, split_x, l/2, 0)
		r1_id, r1_poly = create_room("Pantry & Buttery", split_x, 0, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		# Z:1
		split_y = rng.uniform(0.05*l, 0.18*l)
		r5_id, r5_poly = create_room("Great Hall", -w/2, -l/2, w/2, split_y, 1)
		r3_id, r3_poly = create_room("Solar Chamber", -w/2, split_y, split_x, l/2, 1)
		r4_id, r4_poly = create_room("Guest Bedchamber", split_x, split_y, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		# Z:2
		y_split_loft = 0.0
		r6_id, r6_poly = create_room("Servants' Quarters", -w/2, -l/2, w/2, y_split_loft, 2)
		r7_id, r7_poly = create_room("Storage Attic", -w/2, y_split_loft, w/2 - stair_w, l/2, 2)
		stair2_id, stair2_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 2)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},          # Kitchen
			{"id": r1_id, "poly": r1_poly, "z": 0},          # Pantry & Buttery
			{"id": r2_id, "poly": r2_poly, "z": 0},          # Parlour
			{"id": stair0_id, "poly": stair0_poly, "z": 0},     # Stairs Z:0
			
			{"id": r3_id, "poly": r3_poly, "z": 1},          # Solar Chamber
			{"id": r4_id, "poly": r4_poly, "z": 1},          # Guest Bedchamber
			{"id": r5_id, "poly": r5_poly, "z": 1},          # Great Hall
			{"id": stair1_id, "poly": stair1_poly, "z": 1},     # Stairs Z:1
			
			{"id": r6_id, "poly": r6_poly, "z": 2},          # Servants' Quarters
			{"id": r7_id, "poly": r7_poly, "z": 2},          # Storage Attic
			{"id": stair2_id, "poly": stair2_poly, "z": 2}      # Stairs Z:2
		]
		
		# Z:0 connections
		connect_rooms(rooms_info[2], rooms_info[0]) # Parlour <-> Kitchen
		connect_rooms(rooms_info[2], rooms_info[1]) # Parlour <-> Pantry & Buttery
		connect_rooms(rooms_info[0], rooms_info[1]) # Kitchen <-> Pantry & Buttery
		connect_rooms(rooms_info[1], rooms_info[3]) # Pantry & Buttery <-> Stairs Z:0
		
		# Z:1 connections
		connect_rooms(rooms_info[6], rooms_info[4]) # Great Hall <-> Solar Chamber
		connect_rooms(rooms_info[6], rooms_info[5]) # Great Hall <-> Guest Bedchamber
		connect_rooms(rooms_info[5], rooms_info[7]) # Guest Bedchamber <-> Stairs Z:1
		
		# Z:2 connections
		connect_rooms(rooms_info[8], rooms_info[9]) # Servants' <-> Storage Attic
		connect_rooms(rooms_info[9], rooms_info[10]) # Storage Attic <-> Stairs Z:2
		
		# Vertical stair connections
		connect_stairs(stair0_id, stair1_id)
		connect_stairs(stair1_id, stair2_id)
		
		parl_b = (-w/2, -l/2, w/2, 0)
		kitc_b = (-w/2, 0, split_x, l/2)
		pant_b = (split_x, 0, w/2 - stair_w, l/2)
		hall_b = (-w/2, -l/2, w/2, split_y)
		sola_b = (-w/2, split_y, split_x, l/2)
		gues_b = (split_x, split_y, w/2 - stair_w, l/2)
		serv_b = (-w/2, -l/2, w/2, y_split_loft)
		atti_b = (-w/2, y_split_loft, w/2 - stair_w, l/2)

		furnish_hall(r2_id, parl_b, 0, fancy=True)
		snug_must("Bread Oven", kitc_b, 0, r0_id, sides=("N", "W"))
		snug_must("Counter", kitc_b, 0, r0_id, sides=("W", "N"))
		scatter(r0_id, kitc_b, 0, ["Barrel", "Hanging Herbs", "Basket", "Shelf", "Cauldron"],
				rng.randint(2, 3))
		furnish_storage(r1_id, pant_b, 0, extra=("Beer Barrel",))
		snug("Tapestry", hall_b, "S", rng.choice([0.3, 0.7]), 1, r5_id)
		gh = try_free("Refectory Table", r5_id, 1, rng.uniform(-1.0, 1.0), -l*0.22, 0.6)
		if gh:
			gh_tx, gh_ty = gh
			maybe("Chair", r5_id, 1, gh_tx + 1.0, gh_ty + 0.5)
			maybe("Bench", r5_id, 1, gh_tx - 1.0, gh_ty - 0.5)
			if rng.random() < 0.6:
				maybe("Candle Stand", r5_id, 1, gh_tx + rng.uniform(-2.0, 2.0), gh_ty + 1.4)
		scatter(r5_id, hall_b, 1, ["Wall Sconce"], 1)
		furnish_bedroom(r3_id, sola_b, 1, beds=1, fancy=True)
		furnish_bedroom(r4_id, gues_b, 1, beds=1)
		snug_must("Bunk Bed", serv_b, 2, r6_id, sides=("W", "E"))
		snug("Bunk Bed", serv_b, "E", 0.3, 2, r6_id)
		scatter(r6_id, serv_b, 2, ["Chest", "Stool", "Basket", "Wall Sconce"], rng.randint(2, 3))
		furnish_storage(r7_id, atti_b, 2)

	elif "blacksmith" in sub_lower:
		y_split = 0.1*l
		r0_id, r0_poly = create_room("Forge Hall", -w/2, -l/2, w/2, y_split, 0)
		r1_id, r1_poly = create_room("Iron Stock Room", -w/2, y_split, 0, l/2, 0)
		r2_id, r2_poly = create_room("Charcoal Lockup", 0, y_split, w/2, l/2, 0)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 0},
			{"id": r2_id, "poly": r2_poly, "z": 0}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[0], rooms_info[2])
		
		forge_b = (-w/2, -l/2, w/2, y_split)
		stock_b = (-w/2, y_split, 0, l/2)
		coal_b = (0, y_split, w/2, l/2)
		forge_side = rng.choice(["W", "E"])
		snug_must("Forge Hearth", forge_b, 0, r0_id,
				  sides=(forge_side, {"W": "E", "E": "W"}[forge_side]))
		fx = (-w/2 + 1.6) if forge_side == "W" else (w/2 - 1.6)
		anvil = try_free("Anvil", r0_id, 0, fx, (-l/8 - l/4) / 2.0, 0.8)
		if anvil:
			maybe("Quench Tub", r0_id, 0, anvil[0] + rng.choice([-1.0, 1.0]), anvil[1] + 0.7)
		scatter(r0_id, forge_b, 0, ["Workbench", "Barrel", "Crate"], rng.randint(1, 2),
				wall_slots(("N", "S")))
		snug_must("Iron Rack", stock_b, 0, r1_id, sides=("W", "N"))
		furnish_storage(r1_id, stock_b, 0)
		snug_must("Charcoal Bin", coal_b, 0, r2_id, sides=("E", "N"))
		try_free("Sack Pile", r2_id, 0, w/4, y_split + (l/2 - y_split)*0.55, 0.7)

	elif "barber-surgeon" in sub_lower:
		y_split = 0.1*l
		x_split = 0.22*w
		r0_id, r0_poly = create_room("Grooming Hall", -w/2, -l/2, w/2, y_split, 0)
		r1_id, r1_poly = create_room("Surgical Chamber", -w/2, y_split, x_split, l/2, 0, windows=False)
		r2_id, r2_poly = create_room("Medical Supply Storage", x_split, y_split, w/2, l/2, 0, windows=False)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 0},
			{"id": r2_id, "poly": r2_poly, "z": 0}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[0], rooms_info[2])
		
		groom_b = (-w/2, -l/2, w/2, y_split)
		surg_b = (-w/2, y_split, x_split, l/2)
		suppl_b = (x_split, y_split, w/2, l/2)
		any(snug("Counter", groom_b, s_, t_, 0, r0_id)
			for s_ in ("E", "W") for t_ in (0.42, 0.45, 0.39, 0.46, 0.54, 0.35, 0.65))
		any(snug("Washbasin", groom_b, s_, t_, 0, r0_id)
			for s_, t_ in [(s, t) for s in ("W", "E", "N") for t in (0.18, 0.25, 0.5, 0.75)] + [("S", 0.15), ("S", 0.85)])
		snug_must("Grooming Chair", groom_b, 0, r0_id, sides=("W", "E", "N"))
		scatter(r0_id, groom_b, 0, ["Wall Sconce", "Candle Stand"], 2)
		if not any(snug("Hearth", surg_b, s_, t_, 0, r1_id) for s_, t_ in (("W", 0.72), ("N", 0.22), ("W", 0.78), ("N", 0.3))):
			snug_must("Hearth", surg_b, 0, r1_id, sides=("W", "N"))
		if not any(snug("Operating Table", surg_b, s_, t_, 0, r1_id) for s_, t_ in (("N", 0.78), ("E", 0.72), ("E", 0.68), ("N", 0.72))):
			try_free("Operating Table", r1_id, 0, 0.0, y_split + (l/2 - y_split)*0.6, 0.4)
		wx1 = x_split - 0.83
		if (x_split + w/2) >= 1.6 and rng.random() < 0.8 and all(
				math.hypot(wx1 - px, l/2 - py) >= 1.0
				for (px, py, _), nm in zip(placed.get(r1_id, ()), placed_names.get(r1_id, ())) if nm in _TALL):
			create_window(wx1 - 0.75, l/2 - 0.12, wx1 + 0.75, l/2 + 0.12, 0)
			room_windows.setdefault(r1_id, []).append((wx1, l/2))
		wy2 = (y_split + l/2) / 2.0
		if (l/2 - y_split) >= 1.6 and rng.random() < 0.8:
			create_window(w/2 - 0.12, wy2 - 0.75, w/2 + 0.12, wy2 + 0.75, 0)
			room_windows.setdefault(r2_id, []).append((w/2, wy2))
		scatter(r1_id, surg_b, 0, ["Wall Sconce", "Candle Stand"], 1)
		any(snug("Apothecary Cabinet", suppl_b, "E", t_, 0, r2_id) for t_ in (0.8, 0.75, 0.5, 0.25))
		scatter(r2_id, suppl_b, 0, ["Shelf", "Basket", "Candle Stand"], 2, wall_slots(("N", "E", "W")))

	elif "windmill" in sub_lower:
		stair_w = w * 0.25
		stair_l = l * 0.3
		
		r0_id, r0_poly = create_room("Flour Packing Room", -w/2, -l/2, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		r1_id, r1_poly = create_room("Millstone Room", -w/2, -l/2, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		r2_id, r2_poly = create_room("Drive Axle Platform", -w/2, -l/2, w/2 - stair_w, l/2, 2)
		stair2_id, stair2_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 2)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1},
			{"id": r2_id, "poly": r2_poly, "z": 2},
			{"id": stair2_id, "poly": stair2_poly, "z": 2}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[2], rooms_info[3])
		connect_rooms(rooms_info[4], rooms_info[5])
		connect_stairs(stair0_id, stair1_id)
		connect_stairs(stair1_id, stair2_id)
		
		create_asset_point("Packing Bins", 0.0, 0.0, 0, r0_id)
		create_asset_point("Runner Millstone", 0.0, 0.0, 1, r1_id)
		create_asset_point("Gearing Shaft", 0.0, 0.0, 2, r2_id)

	elif "watermill" in sub_lower:
		stair_w = w * 0.25
		stair_l = l * 0.3
		
		r0_id, r0_poly = create_room("Gear Room", -w/2, -l/2, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		r1_id, r1_poly = create_room("Milling Floor", -w/2, -l/2, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		r2_id, r2_poly = create_room("Grain Hopper Loft", -w/2, -l/2, w/2 - stair_w, l/2, 2)
		stair2_id, stair2_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 2)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1},
			{"id": r2_id, "poly": r2_poly, "z": 2},
			{"id": stair2_id, "poly": stair2_poly, "z": 2}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[2], rooms_info[3])
		connect_rooms(rooms_info[4], rooms_info[5])
		connect_stairs(stair0_id, stair1_id)
		connect_stairs(stair1_id, stair2_id)
		
		create_asset_point("Drive Axle", 0.0, 0.0, 0, r0_id)
		create_asset_point("Runner Millstone", 0.0, 0.0, 1, r1_id)
		create_asset_point("Grain Hopper", 0.0, 0.0, 2, r2_id)

	elif "guildhall" in sub_lower:
		stair_w = w * 0.20
		stair_l = l * 0.25
		
		r0_id, r0_poly = create_room("Ground Undercoft", -w/2, -l/2, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		split_x = 0.0
		r1_id, r1_poly = create_room("Grand Hall", -w/2, -l/2, split_x, l/2, 1)
		r2_id, r2_poly = create_room("Council Boardroom", split_x, -l/2, w/2 - stair_w, 0, 1)
		r3_id, r3_poly = create_room("Guildmaster Office", split_x, 0, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 1},
			{"id": r2_id, "poly": r2_poly, "z": 1},
			{"id": r3_id, "poly": r3_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[2], rooms_info[3])
		connect_rooms(rooms_info[2], rooms_info[4])
		connect_rooms(rooms_info[4], rooms_info[5])
		connect_stairs(stair0_id, stair1_id)
		
		under_b = (-w/2, -l/2, w/2 - stair_w, l/2)
		hallg_b = (-w/2, -l/2, 0.0, l/2)
		offic_b = (0.0, 0, w/2 - stair_w, l/2)
		snug("Guild Chest", under_b, rng.choice(["W", "E"]), rng.uniform(0.3, 0.7), 0, r0_id)
		furnish_storage(r0_id, under_b, 0)
		snug_must("Ceremonial Throne", hallg_b, 1, r1_id, sides=("W", "N"))
		snug("Banner", hallg_b, "N", 0.3, 1, r1_id)
		snug("Banner", hallg_b, "S", 0.3, 1, r1_id)
		scatter(r1_id, hallg_b, 1, ["Candle Stand", "Wall Sconce"], 2)
		bt = try_free("Boardroom Table", r2_id, 1, w/4, -l/4, 0.6)
		if bt:
			maybe("Chair", r2_id, 1, bt[0] + 1.2, bt[1] + 0.5)
			maybe("Chair", r2_id, 1, bt[0] - 1.2, bt[1] - 0.5)
		snug_must("Guildmaster Desk", offic_b, 1, r3_id, sides=("E", "N"))
		scatter(r3_id, offic_b, 1, ["Shelf", "Chest", "Candle Stand", "Wall Sconce"], 3)

	elif "watchtower" in sub_lower:
		stair_w = w * 0.3
		stair_l = l * 0.3
		
		r0_id, r0_poly = create_room("Supply Cell", -w/2, -l/2, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		r1_id, r1_poly = create_room("Guard Quarters", -w/2, -l/2, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		r2_id, r2_poly = create_room("Watch Platform", -w/2, -l/2, w/2 - stair_w, l/2, 2)
		stair2_id, stair2_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 2)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1},
			{"id": r2_id, "poly": r2_poly, "z": 2},
			{"id": stair2_id, "poly": stair2_poly, "z": 2}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[2], rooms_info[3])
		connect_rooms(rooms_info[4], rooms_info[5])
		connect_stairs(stair0_id, stair1_id)
		connect_stairs(stair1_id, stair2_id)
		
		tower_b = (-w/2, -l/2, w/2 - stair_w, l/2)
		furnish_storage(r0_id, tower_b, 0)
		snug_must("Bunk Bed", tower_b, 1, r1_id, sides=("W", "E", "N"))
		scatter(r1_id, tower_b, 1, ["Chest", "Weapon Rack", "Stool", "Wall Sconce"], 2)
		create_asset_point("Signal Brazier", 0.0, 0.0, 2, r2_id)
		create_asset_point("Firewood", 1.0, 0.6, 2, r2_id)

	elif "gatehouse" in sub_lower:
		stair_w = w * 0.25
		stair_l = l * 0.3
		
		r0_id, r0_poly = create_room("Gateway Passage", -w/2, -l/2, 0, l/2, 0)
		r1_id, r1_poly = create_room("Guard Room", 0, -l/2, w/2 - stair_w, l/2, 0)
		stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
		
		r2_id, r2_poly = create_room("Winch Chamber", -w/2, -l/2, w/2 - stair_w, l/2, 1)
		stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
		
		rooms_info = [
			{"id": r0_id, "poly": r0_poly, "z": 0},
			{"id": r1_id, "poly": r1_poly, "z": 0},
			{"id": stair0_id, "poly": stair0_poly, "z": 0},
			{"id": r2_id, "poly": r2_poly, "z": 1},
			{"id": stair1_id, "poly": stair1_poly, "z": 1}
		]
		
		connect_rooms(rooms_info[0], rooms_info[1])
		connect_rooms(rooms_info[1], rooms_info[2])
		connect_rooms(rooms_info[3], rooms_info[4])
		connect_stairs(stair0_id, stair1_id)
		
		create_asset_point("Weapon Rack", w/4, 0.0, 0, r1_id)
		create_asset_point("Portcullis Winch", 0.0, 0.0, 1, r2_id)

	elif sub_lower in ("keep", "castle"):
		# Norman tower keep (Rochester pattern): undercroft cellar BELOW the
		# entrance (z -1), the great hall at entry level (z 0), solar + chapel
		# above, battlements on the roof. A cross-wall splits every floor; a
		# corner stair turret links all four.
		yc = l * 0.056                # cross-wall line
		xs = w / 2 - w * 0.2          # stair turret west edge
		ys = l / 2 - l * 0.2          # stair turret south edge
		xw = -w * 0.18                # service-wing west split

		def _r(rid, poly):
			return {"id": rid, "poly": poly}

		# --- Z-1: undercroft (no windows — thick blind walls) --------------
		st_id, st_poly = create_room("Undercroft Stores", -w/2, -l/2, w/2, yc, -1, windows=False)
		wc_id, wc_poly = create_room("Well Chamber", -w/2, yc, 0, l/2, -1, windows=False)
		gr_id, gr_poly = create_room("Guard Room", 0, yc, xs, l/2, -1, windows=False)
		gl_id, gl_poly = create_room("Gaol", xs, yc, w/2, ys, -1, windows=False)
		s0_id, s0_poly = create_room("Stairs", xs, ys, w/2, l/2, -1, windows=False)
		connect_rooms(_r(st_id, st_poly), _r(wc_id, wc_poly))
		connect_rooms(_r(st_id, st_poly), _r(gr_id, gr_poly))
		connect_rooms(_r(gr_id, gr_poly), _r(s0_id, s0_poly))
		# The locked gaol doorway lives ON the shared Guard Room wall (x = xs);
		# its barred gate is seated IN that doorway, not adrift in the cell.
		gaol_door = to_layout(xs, (yc + ys) / 2.0)
		new_edges.append({"type": "CONNECTS_TO", "from": gr_id, "to": gl_id,
						  "locked": True, "lock_dc": 15, "path": json.dumps([gaol_door])})
		new_edges.append({"type": "CONNECTS_TO", "from": gl_id, "to": gr_id,
						  "locked": False, "lock_dc": 0, "path": json.dumps([gaol_door])})
		st_b = (-w/2, -l/2, w/2, yc)
		gr_b = (0, yc, xs, l/2)
		snug("Barrel", st_b, "W", 0.25, -1, st_id)
		snug("Barrel", st_b, "W", 0.38, -1, st_id)
		snug("Crate Stack", st_b, "S", rng.choice([0.3, 0.65]), -1, st_id)
		create_asset_point("Crate", w*0.32, -l*0.17, -1, st_id)
		create_asset_point("Sack Pile", rng.uniform(-w*0.1, w*0.1), -l*0.25, -1, st_id)
		create_asset_point("Well Head", -w*0.25, l*0.28, -1, wc_id)
		snug("Weapon Rack", gr_b, "N", 0.3, -1, gr_id)
		create_asset_point("Table", w*0.14, l*0.22, -1, gr_id)
		create_asset_point("Chair", w*0.14 + 0.9, l*0.22 + 0.5, -1, gr_id)
		create_asset_point("Brazier", w*0.05, l*0.12, -1, gr_id)
		place_gate("Prison Cell Door", xs, (yc + ys) / 2.0, (0.0, 1.0), -1, gl_id)
		cr_id, cr_poly = create_room("Family Crypt", -w * 0.25, -l / 2 - 4.5, w * 0.25, -l / 2, -1, windows=False, role="crypt")
		connect_rooms(_r(st_id, st_poly), _r(cr_id, cr_poly))
		create_asset_point("Stone Sarcophagus", -w * 0.12, -l / 2 - 2.25, -1, cr_id)
		create_asset_point("Stone Sarcophagus", w * 0.12, -l / 2 - 2.25, -1, cr_id)
		create_asset_point("Candle Stand", -w * 0.2, -l / 2 - 3.6, -1, cr_id)
		create_asset_point("Candle Stand", w * 0.2, -l / 2 - 1.0, -1, cr_id)

		# --- Z0: the great hall — the entrance floor ------------------------
		gh_id, gh_poly = create_room("Great Hall", -w/2, -l/2, w/2, yc, 0)
		bp_id, bp_poly = create_room("Buttery & Pantry", -w/2, yc, xw, l/2, 0)
		kt_id, kt_poly = create_room("Kitchen", xw, yc, xs, l/2, 0)
		sv_id, sv_poly = create_room("Servery", xs, yc, w/2, ys, 0)
		s1_id, s1_poly = create_room("Stairs", xs, ys, w/2, l/2, 0)
		connect_rooms(_r(gh_id, gh_poly), _r(bp_id, bp_poly))
		connect_rooms(_r(gh_id, gh_poly), _r(kt_id, kt_poly))
		connect_rooms(_r(gh_id, gh_poly), _r(sv_id, sv_poly))
		connect_rooms(_r(kt_id, kt_poly), _r(sv_id, sv_poly))
		connect_rooms(_r(kt_id, kt_poly), _r(s1_id, s1_poly))
		connect_rooms(_r(sv_id, sv_poly), _r(s1_id, s1_poly))
		create_asset_point("Dais", 0.0, -l*0.41, 0, gh_id)
		create_asset_point("Throne", 0.0, -l*0.43, 0, gh_id)
		create_asset_point("Banner", -w*0.14, -l*0.475, 0, gh_id)
		create_asset_point("Banner", w*0.14, -l*0.475, 0, gh_id)
		create_asset_point("Refectory Table", -w*0.14, -l*0.17, 0, gh_id)
		create_asset_point("Refectory Table", w*0.14, -l*0.17, 0, gh_id)
		create_asset_point("Chair", -w*0.14 - 1.0, -l*0.17 + 0.5, 0, gh_id)
		create_asset_point("Chair", -w*0.14 + 1.0, -l*0.17 - 0.5, 0, gh_id)
		create_asset_point("Chair", w*0.14 - 1.0, -l*0.17 + 0.5, 0, gh_id)
		create_asset_point("Chair", w*0.14 + 1.0, -l*0.17 - 0.5, 0, gh_id)
		create_asset_point("Hearth", -w*0.43, -l*0.17, 0, gh_id)
		create_asset_point("Brazier", w*0.39, -l*0.33, 0, gh_id)
		bp_b = (-w/2, yc, xw, l/2)
		kt_b = (xw, yc, xs, l/2)
		snug("Beer Barrel", bp_b, "W", 0.3, 0, bp_id)
		create_asset_point("Crate", -w*0.29, l*0.39, 0, bp_id)
		snug("Shelf", bp_b, "W", 0.6, 0, bp_id)
		snug("Bread Oven", kt_b, "N", 0.4, 0, kt_id)
		snug("Counter", kt_b, "W", 0.45, 0, kt_id)
		create_asset_point("Barrel", w*0.21, l*0.42, 0, kt_id)
		create_asset_point("Hanging Herbs", w*0.1, l*0.3, 0, kt_id)
		create_asset_point("Counter", w*0.4, l*0.17, 0, sv_id)

		# --- Z1: solar + chapel --------------------------------------------
		so_id, so_poly = create_room("Solar", -w/2, -l/2, 0, -yc, 1)
		ch_id, ch_poly = create_room("Chapel", 0, -l/2, w/2, -yc, 1)
		wd_id, wd_poly = create_room("Wardrobe", -w/2, -yc, xw, l*0.22, 1)
		gd_id, gd_poly = create_room("Garderobe", -w/2, l*0.22, -w*0.32, l/2, 1)
		mc_id, mc_poly = create_room("Maids' Chamber", -w*0.32, l*0.22, xw, l/2, 1)
		an_id, an_poly = create_room("Antechamber", xw, -yc, xs, l/2, 1)
		mp_id, mp_poly = create_room("Mural Passage", xs, -yc, w/2, ys, 1)
		s2_id, s2_poly = create_room("Stairs", xs, ys, w/2, l/2, 1)
		connect_rooms(_r(so_id, so_poly), _r(ch_id, ch_poly))
		connect_rooms(_r(so_id, so_poly), _r(wd_id, wd_poly))
		connect_rooms(_r(so_id, so_poly), _r(an_id, an_poly))
		connect_rooms(_r(wd_id, wd_poly), _r(gd_id, gd_poly))
		connect_rooms(_r(wd_id, wd_poly), _r(mc_id, mc_poly))
		connect_rooms(_r(an_id, an_poly), _r(mc_id, mc_poly))
		connect_rooms(_r(ch_id, ch_poly), _r(mp_id, mp_poly))
		connect_rooms(_r(mp_id, mp_poly), _r(s2_id, s2_poly))
		connect_rooms(_r(an_id, an_poly), _r(s2_id, s2_poly))
		so_b = (-w/2, -l/2, 0, -yc)
		snug("Lord's Bed", so_b, "W", 0.35, 1, so_id)
		snug("Chest", so_b, "W", 0.7, 1, so_id)
		snug("Writing Desk", so_b, "S", 0.3, 1, so_id)
		snug("Tapestry", so_b, "S", 0.72, 1, so_id)
		create_asset_point("Candle Stand", -w*0.1, -l*0.2, 1, so_id)
		create_asset_point("High Altar", w*0.25, -l*0.45, 1, ch_id)
		create_asset_point("Pews Row", w*0.25, -l*0.33, 1, ch_id)
		create_asset_point("Pews Row", w*0.25, -l*0.25, 1, ch_id)
		create_asset_point("Chest", w*0.43, -l*0.45, 1, ch_id)
		wd_b = (-w/2, -yc, xw, l*0.22)
		gd_b = (-w/2, l*0.22, -w*0.32, l/2)
		mc_b = (-w*0.32, l*0.22, xw, l/2)
		snug("Chest", wd_b, "W", 0.3, 1, wd_id)
		snug("Cupboard", wd_b, "W", 0.7, 1, wd_id)
		snug("Shelf", wd_b, "N", 0.35, 1, wd_id)
		snug("Washbasin", gd_b, "W", 0.5, 1, gd_id)
		snug("Bed", mc_b, "N", 0.28, 1, mc_id)
		snug("Bed", mc_b, "N", 0.72, 1, mc_id)
		create_asset_point("Table", 0.0, l*0.17, 1, an_id)
		create_asset_point("Chair", 0.9, l*0.17 + 0.5, 1, an_id)
		create_asset_point("Brazier", w*0.14, l*0.36, 1, an_id)
		create_asset_point("Banner", w*0.4, l*0.11, 1, mp_id)

		# --- Z2: battlements (open to the sky, parapet walls) --------------
		bw_id, bw_poly = create_room("Battlements Walk", -w/2, -l/2, w/2, ys, 2, windows=False)
		nw_id, nw_poly = create_room("North Walk", -w/2, ys, xs, l/2, 2, windows=False)
		s3_id, s3_poly = create_room("Stairs", xs, ys, w/2, l/2, 2, windows=False)
		connect_rooms(_r(bw_id, bw_poly), _r(nw_id, nw_poly))
		connect_rooms(_r(bw_id, bw_poly), _r(s3_id, s3_poly))
		connect_rooms(_r(nw_id, nw_poly), _r(s3_id, s3_poly))
		create_asset_point("Brazier", 0.0, -l*0.39, 2, bw_id)
		create_asset_point("Brazier", 0.0, l*0.17, 2, bw_id)
		create_asset_point("Banner", -w*0.45, -l*0.11, 2, bw_id)

		connect_stairs(s0_id, s1_id)
		connect_stairs(s1_id, s2_id)
		connect_stairs(s2_id, s3_id)

	elif "kennel" in sub_lower:
		kr_id, kr_poly = create_room("Kennel Run", -w/2, -l/2, w/2, l*0.2, 0)
		fs_id, fs_poly = create_room("Feed Store", -w/2, l*0.2, w/2, l/2, 0)
		connect_rooms({"id": kr_id, "poly": kr_poly}, {"id": fs_id, "poly": fs_poly})
		run_b = (-w/2, -l/2, w/2, l*0.2)
		feed_b = (-w/2, l*0.2, w/2, l/2)
		snug_must("Kennel", run_b, 0, kr_id, sides=("W", "E"))
		snug("Kennel", run_b, "E", 0.3, 0, kr_id)
		if rng.random() < 0.6:
			snug("Kennel", run_b, "W", 0.75, 0, kr_id)
		try_free("Hay Pile", kr_id, 0, 0.0, -l*0.05, 0.8)
		furnish_storage(fs_id, feed_b, 0)

	elif "market" in sub_lower:
		# Open-air market — no walls, no roof. One plaza 'room' spans the lot
		# (the client renders kind='plaza' rooms wall-less on a dirt ground);
		# stall rows under coloured canopies fill it, goods stacked between.
		# Fish Market is an ordinary enterable quay shop, NOT the open-air market square.
		is_fish = "fish" in sub_lower
		mk_id, mk_poly = create_room(
			"Fish Hall" if is_fish else "Market Ground",
			-w/2, -l/2, w/2, l/2, 0, windows=is_fish,
			role=(None if is_fish else "plaza"))
		rooms_info = [{"id": mk_id, "poly": mk_poly, "z": 0}]

		canopies = ["Market Stall (Red Canopy)", "Market Stall (Blue Canopy)",
					"Market Stall (Green Canopy)", "Market Stall (Striped Canopy)"]
		goods = ["Produce Crate", "Sack Pile", "Basket", "Barrel", "Crate", "Produce Crate"]
		if "fish" in sub_lower:
			canopies = ["Market Stall (Blue Canopy)", "Market Stall (Blue Canopy)",
						"Market Stall (Striped Canopy)"]
			goods = ["Fish Crate", "Fish Crate", "Barrel", "Basket"]

		# Even row/column counts keep the central crossing clear for the well.
		n_cols = 2 if w < 26 else 4
		n_rows = 2 if l < 30 else 4
		si = rng.randrange(len(canopies))
		for r in range(n_rows):
			for c in range(n_cols):
				sx = (c + 0.5 - n_cols / 2.0) * (w / n_cols) * 0.82 + rng.uniform(-0.5, 0.5)
				sy = (r + 0.5 - n_rows / 2.0) * (l / n_rows) * 0.82 + rng.uniform(-0.5, 0.5)
				create_asset_point(canopies[si % len(canopies)], sx, sy, 0, mk_id)
				si += 1
				if rng.random() < 0.65:
					create_asset_point(rng.choice(goods), sx + rng.uniform(1.5, 2.0),
									   sy + rng.uniform(-0.9, 0.9), 0, mk_id)
		create_asset_point("Well Head", rng.uniform(-0.5, 0.5), rng.uniform(-0.5, 0.5), 0, mk_id)
		# Evening light for the square, kept off the stall rows.
		maybe("Brazier", mk_id, 0, w*0.17, l*0.13)
		maybe("Brazier", mk_id, 0, -w*0.17, -l*0.13)
		for _ in range(4):
			bx = rng.uniform(-w*0.25, w*0.25)
			if maybe("Notice Board", mk_id, 0, bx, -l/2 + 1.0):
				break
		for _ in range(rng.randint(1, 2)):
			try_free("Hand Cart", mk_id, 0, rng.uniform(-w*0.3, w*0.3),
					 rng.choice([-1, 1]) * l * 0.37, 1.2)

	elif inn_kind is not None:
		# THE LIVING INN (Living Inn epic, phases A + B). venues.plan_inn lays the
		# building out (the rooms of a floor TILE the footprint, and the plan
		# degrades with it: no yard and a merged kitchen-and-store when the lot is
		# small, fewer guest chambers when the landing is short); this furnishes it.
		# Reached by an EXACT subcategory lookup (venues.kind_for_subcategory),
		# never `"inn" in sub_lower` ("skinner" has "inn" in it). A non-venue
		# subcategory falls through to the generic branch below, byte for byte.
		from db import light_state as _light_state
		_OPEN_KEYS = ("taproom", "kitchen", "store", "yard", "loft", "best")
		prof = venues.PROFILES[inn_kind]
		plan = venues.plan_inn(w, l, venues.guest_count(inn_kind, structure_id),
							   bool(prof["best_room"]), rng, loft=bool(prof["common_loft"]))
		made = {}
		for spec in plan["rooms"]:
			sx1, sy1, sx2, sy2 = spec["rect"]
			rm_id, rm_poly = create_room(spec["name"], sx1, sy1, sx2, sy2, spec["z"],
										 windows=spec["windows"], role=spec["role"])
			made[spec["key"]] = {"id": rm_id, "poly": rm_poly, "b": spec["rect"], "z": spec["z"]}
			if spec["key"] in _OPEN_KEYS or spec["key"].startswith("guest"):
				# THE HOUSE KEEPS THESE ROOMS LIT THROUGH ITS OPEN HOURS, not the household's:
				# no family lives in a taproom, a yard or a guest chamber, so the household's own
				# schedule (dark and the house up; a store never) left them black the moment the
				# keeper's people went to bed. `light_role` is the lighting model's own word for
				# the room (light_state._meta_from reads it before `room_role`, which the lodging
				# and sleep code key on and which must stay "guest_chamber"). The landing, the
				# stairs, the back passage and the keeper's chamber stay the household's.
				next(n for n in reversed(new_nodes) if n["id"] == rm_id)["blob"]["light_role"] = \
					_light_state.VENUE_OPEN_ROLE
			if spec["reserved"] or spec["kind"]:
				rm_node = next(n for n in reversed(new_nodes) if n["id"] == rm_id)
				if spec["reserved"]:
					# a guest chamber stands reserved: sleep_assign's round-robin never
					# deals the household into it (the castle guest chambers do the same)
					rm_node["blob"]["reserved"] = True
				if spec["kind"]:
					# "Common Loft" would read as storage (dirt-and-sacks, unlit, by the
					# name rules) and people sleep there: it takes the bedroom style
					rm_node["blob"]["style"] = dict(rm_node["blob"]["style"], kind=spec["kind"])
		rooms_info = [{"id": m["id"], "poly": m["poly"], "z": m["z"]} for m in made.values()]
		# Doors first, furniture after: connect_rooms records every doorway so
		# nothing is set down across one. It finds the door by intersecting the two
		# room polygons, and a pair that merely shares an edge can miss by a rounding
		# error once the building is turned (a rotated lot lost doors that way): the
		# polygons it is handed here are a hair (1e-6 m) fat.
		for ka, kb in plan["links"]:
			connect_rooms({"id": made[ka]["id"], "poly": made[ka]["poly"].buffer(1e-6, join_style=2)},
						  {"id": made[kb]["id"], "poly": made[kb]["poly"].buffer(1e-6, join_style=2)})
		connect_stairs(made["stairs0"]["id"], made["stairs1"]["id"])
		# A GUEST CHAMBER'S DOOR CARRIES A LOCK (inn-arrival W2a): the renter is
		# handed its key (db/keys.py) and door_locks turns it only while a lease
		# covers the room. Stamped on the edge INTO the chamber, the one-direction
		# convention of the castle and the gaol (door_locks reads it undirected).
		# keys.ensure_inn_chamber_locks stamps the same on an older world's inns.
		_guest_ids = {made[s_["key"]]["id"] for s_ in plan["rooms"]
					  if s_.get("role") == "guest_chamber" and s_["key"] in made}
		for e_ in new_edges:
			if e_.get("type") == "CONNECTS_TO" and e_.get("to") in _guest_ids \
					and e_.get("from") not in _guest_ids:
				e_["locked"] = True
				e_["lock_dc"] = 12

		# ---- the taproom -----------------------------------------------------
		tap_b, tap_id = made["taproom"]["b"], made["taproom"]["id"]
		bar_side = rng.choice(["W", "E"])
		snug_must("Service Bar", tap_b, 0, tap_id, sides=(bar_side,))
		snug_must("Hearth", tap_b, 0, tap_id, sides=({"W": "E", "E": "W"}[bar_side], "N"))
		# Tables with their benches and stools, clustered about the middle of the
		# room, until the profile's seats are filled (two of them are the stage
		# stools below). A table is 1.5 m along x and 0.95 deep; its benches (1.6 m
		# long) run parallel to it, 0.85 m off its centre.
		want_seats = max(0, prof["taproom_seats"] - 2)
		tx1, ty1, tx2, ty2 = tap_b
		mid_x, mid_y = (tx1 + tx2) / 2.0, (ty1 + ty2) / 2.0
		spots = []
		gx = tx1 + 1.15
		while gx <= tx2 - 1.15 + 1e-6:
			gy = ty1 + 1.55
			while gy <= ty2 - 1.55 + 1e-6:
				spots.append((gx, gy))
				gy += 0.5
			gx += 0.5
		if not spots:
			spots.append((mid_x, mid_y))
		spots.sort(key=lambda p: math.hypot(p[0] - mid_x, p[1] - mid_y) + rng.uniform(0.0, 0.8))
		group_at = []

		def table_group(gx_, gy_, seats):
			"""A Table and what seats `seats` (6 two benches, 5 a bench and two
			stools, 3 a bench, 2 two stools) around it; False when the spot is
			taken, near a door, or off the floor."""
			# the group is a 1.8 x 2.6 m rectangle about (gx_, gy_): keep it off every
			# doorway (the taproom's doors all sit on its front and back edges, so a
			# door's mouth runs along y) and a prop's footprint away from it
			for dx_, dy_ in room_doors.get(tap_id, ()):
				if abs(gx_ - dx_) < 1.5 and abs(gy_ - dy_) < 2.2:
					return False
			for px_, py_, pr_ in placed.get(tap_id, ()):
				near_ = math.hypot(max(abs(px_ - gx_) - 0.9, 0.0), max(abs(py_ - gy_) - 1.3, 0.0))
				if near_ < pr_ * 0.8 + 0.3:
					return False
			if not (tx1 + 1.15 <= gx_ <= tx2 - 1.15 and ty1 + 1.55 <= gy_ <= ty2 - 1.55):
				return False
			for ox_, oy_ in group_at:
				if abs(gx_ - ox_) < 2.5 and abs(gy_ - oy_) < 3.0:
					return False
			group_at.append((gx_, gy_))
			create_asset_point("Table", gx_, gy_, 0, tap_id)
			if seats >= 5:
				create_asset_point("Bench", gx_, gy_ - 0.85, 0, tap_id)
				if seats == 6:
					create_asset_point("Bench", gx_, gy_ + 0.85, 0, tap_id)
				else:
					create_asset_point("Stool", gx_ - 0.45, gy_ + 0.85, 0, tap_id)
					create_asset_point("Stool", gx_ + 0.45, gy_ + 0.85, 0, tap_id)
			elif seats >= 3:
				create_asset_point("Bench", gx_, gy_ - 0.85, 0, tap_id)
			else:
				create_asset_point("Stool", gx_ - 0.45, gy_ - 0.85, 0, tap_id)
				create_asset_point("Stool", gx_ + 0.45, gy_ + 0.85, 0, tap_id)
			return True

		seated = 0
		for gx_, gy_ in spots:
			if seated >= want_seats:
				break
			rem = want_seats - seated
			seats_ = 6 if rem >= 6 else 5 if rem == 5 else 3 if rem >= 3 else 2
			if table_group(gx_, gy_, seats_):
				seated += seats_
		# The musicians' corner: two Stage Stools by the front wall. An ordinary
		# SEAT (the stool stations match /stool/): posture is an act, not furniture,
		# so no station kind is added for it.
		for t_ in (0.08, 0.17, 0.92, 0.83):
			if sum(1 for nm_ in placed_names.get(tap_id, ()) if nm_ == "Stage Stool") >= 2:
				break
			snug("Stage Stool", tap_b, "S", t_, 0, tap_id)
		scatter(tap_id, tap_b, 0, ["Beer Barrel", "Beer Barrel", "Barrel", "Shelf", "Basket"],
				rng.randint(2, 3), wall_slots(("N", "E", "W")))

		# ---- the kitchen, the store and the yard ----------------------------
		kit_b, kit_id = made["kitchen"]["b"], made["kitchen"]["id"]
		snug_must("Hearth", kit_b, 0, kit_id, sides=("W", "E", "N"))
		try_free("Cook's Table", kit_id, 0, (kit_b[0] + kit_b[2]) / 2.0, (kit_b[1] + kit_b[3]) / 2.0, 0.6)
		scatter(kit_id, kit_b, 0, ["Cauldron", "Shelf", "Basket", "Barrel", "Sack Pile", "Bread Oven"],
				rng.randint(3, 4))
		scatter(kit_id, kit_b, 0, ["Wall Sconce"], 1)
		if "store" in made:
			sto_b, sto_id = made["store"]["b"], made["store"]["id"]
			snug_must("Cask Rack", sto_b, 0, sto_id, sides=("N", "W", "E"))
			furnish_storage(sto_id, sto_b, 0, extra=("Beer Barrel", "Beer Barrel"))
		else:
			furnish_storage(kit_id, kit_b, 0, extra=("Beer Barrel",))
		if "yard" in made:
			yd_b, yd_id = made["yard"]["b"], made["yard"]["id"]
			n_stalls = {"alehouse": 2, "inn": 2, "coaching_inn": 3, "great_tavern": 4}[inn_kind]
			snug_must("Horse Stall", yd_b, 0, yd_id, sides=("W",))
			placed_stalls = 1
			for side_, t_ in (("E", 0.3), ("W", 0.7), ("E", 0.7), ("W", 0.3)):
				if placed_stalls >= n_stalls:
					break
				if snug("Horse Stall", yd_b, side_, t_, 0, yd_id):
					placed_stalls += 1
			snug("Hay Rack", yd_b, "N", rng.choice([0.3, 0.7]), 0, yd_id)
			try_free("Hay Pile", yd_id, 0, (yd_b[0] + yd_b[2]) / 2.0, (yd_b[1] + yd_b[3]) / 2.0, 0.8)
			if n_stalls >= 3:
				snug("Stall Partition", yd_b, "N", 0.5, 0, yd_id)
			scatter(yd_id, yd_b, 0, ["Barrel"], 1)
		if "passage" in made:
			scatter(made["passage"]["id"], made["passage"]["b"], 0, ["Wall Sconce"], 1,
					wall_slots(("E", "W")))

		# ---- upstairs: the landing, the loft, the keeper, the guests ---------
		scatter(made["landing"]["id"], made["landing"]["b"], 1, ["Wall Sconce"], 1,
				wall_slots(("E", "W")))

		def furnish_guest(room_id, bounds, grand):
			"""A guest chamber: a bed, a chest and a stool; a Best Chamber has the
			canopied bed and a desk and hangings besides."""
			gcx, gcy = (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0
			snug_must("Lord's Bed" if grand else "Bed", bounds, 1, room_id, sides=("W", "E", "N"))
			slots_ = wall_slots(("N", "E", "W"))
			if scatter(room_id, bounds, 1, ["Chest"], 1, slots_) == 0:
				try_free("Chest", room_id, 1, gcx, gcy, 1.0)
			try_free("Stool", room_id, 1, gcx, gcy, 0.9)
			extras_ = ["Washbasin", "Cupboard", "Basket"]
			if grand:
				extras_ += ["Writing Desk", "Tapestry"]
			scatter(room_id, bounds, 1, extras_, 3 if grand else 2, slots_)
			if scatter(room_id, bounds, 1, ["Wall Sconce"], 1, slots_) == 0:
				try_free("Candle Stand", room_id, 1, gcx, gcy, 1.0)

		for key_, m_ in made.items():
			if key_.startswith("guest"):
				furnish_guest(m_["id"], m_["b"], False)
			elif key_ == "best":
				furnish_guest(m_["id"], m_["b"], True)
		if "keeper" in made:
			furnish_bedroom(made["keeper"]["id"], made["keeper"]["b"], 1, beds=1)
		if "loft" in made:
			loft_b, loft_id = made["loft"]["b"], made["loft"]["id"]
			loft_area = (loft_b[2] - loft_b[0]) * (loft_b[3] - loft_b[1])
			loft_beds = max(3, min(8, int(round(loft_area / 4.5))))
			laid = scatter(loft_id, loft_b, 1,
						   ["Bunk Bed", "Bunk Bed", "Bedroll", "Bedroll", "Bedroll", "Bedroll",
							"Bedroll", "Bedroll"],
						   loft_beds, wall_slots(("N", "E", "W", "S")))
			if laid == 0:
				snug_must("Bedroll", loft_b, 1, loft_id, sides=("W", "E", "N"))
			scatter(loft_id, loft_b, 1, ["Chest", "Basket", "Wall Sconce"], 2)

	else:
		# Generic shop / workshop layout configuration for other artisan/civic structures
		has_two_floors = w * l > 100.0 or subcategory in ["Inn", "Tavern", "Weaver", "Alchemist", "Cooper", "Carpenter", "Tanner", "Jeweler", "Tailor", "Draper", "Mercer", "Scribe", "Fletcher", "Glassblower", "Potter", "Brothel", "Bakery", "Brewery", "Stables", "Bathhouse", "Infirmary", "Poorhouse", "Prison", "Barracks", "Armory", "City Hall", "Town Hall", "Academy", "Great Tavern", "Market", "Bank", "Port Authority", "Customs House", "Storehouse", "Post House"]

		work_room = "Workshop"
		work_role = None
		if "inn" in sub_lower or "tavern" in sub_lower:
			work_room = "Taproom"
		elif "bathhouse" in sub_lower:
			work_room = "Bathing Hall"
		elif "infirmary" in sub_lower:
			work_room = "Ward"
		elif "prison" in sub_lower:
			work_room = "Cells Block"
		elif "city hall" in sub_lower or "town hall" in sub_lower or "port" in sub_lower or "custom" in sub_lower or "bank" in sub_lower:
			work_room = "Registry Hall"
		elif "barracks" in sub_lower:
			work_room = "Mess Hall"
		elif "storehouse" in sub_lower or "granary" in sub_lower:
			work_room = "Main Storage"
		elif "stables" in sub_lower:
			work_room = "Stables Corridor"
		elif "post house" in sub_lower:
			# The settlement's mail nook — the post engine finds it by role.
			work_room = "Sorting Hall"
			work_role = "post_hall"
		
		stair_w = w * 0.25
		stair_l = l * 0.3
		y_split = -l/10.0
		
		if not has_two_floors:
			r0_id, r0_poly = create_room(work_room, -w/2, -l/2, w/2, y_split, 0,
										 role=work_role)
			r1_id, r1_poly = create_room("Backroom & Storage", -w/2, y_split, w/2, l/2, 0)
			
			rooms_info = [
				{"id": r0_id, "poly": r0_poly, "z": 0},
				{"id": r1_id, "poly": r1_poly, "z": 0}
			]
			
			connect_rooms(rooms_info[0], rooms_info[1])

			shop_b = (-w/2, -l/2, w/2, y_split)
			back_b = (-w/2, y_split, w/2, l/2)
			shop_side = rng.choice(["W", "E"])
			# Spawn primary asset
			if "bakery" in sub_lower:
				snug_must("Oven", back_b, 0, r1_id, sides=("N", "W", "E"))
				snug_must("Counter", shop_b, 0, r0_id, sides=(shop_side,))
				scatter(r0_id, shop_b, 0, ["Shelf", "Basket", "Sack Pile"], 2)
			elif "alchemist" in sub_lower:
				snug_must("Still", back_b, 0, r1_id, sides=("N", "W", "E"))
				snug_must("Shelf", shop_b, 0, r0_id, sides=(shop_side,))
				scatter(r0_id, shop_b, 0, ["Candle Stand", "Basket", "Writing Desk"], 2)
			elif "carpenter" in sub_lower:
				snug_must("Workbench", shop_b, 0, r0_id, sides=(shop_side,))
				scatter(r0_id, shop_b, 0, ["Shelf", "Crate", "Sack", "Stool"], rng.randint(2, 3))
			elif "scribe" in sub_lower:
				snug_must("Writing Desk", shop_b, 0, r0_id, sides=(shop_side,))
				snug("Shelf", shop_b, "N", rng.choice([0.25, 0.75]), 0, r0_id)
				scatter(r0_id, shop_b, 0, ["Candle Stand", "Chest"], rng.randint(1, 2))
			elif "cooper" in sub_lower:
				snug_must("Steam Box", shop_b, 0, r0_id, sides=(shop_side,))
				scatter(r0_id, shop_b, 0, ["Barrel", "Barrel", "Crate"], rng.randint(2, 3))
			else:
				snug_must("Counter", shop_b, 0, r0_id, sides=(shop_side,))
				scatter(r0_id, shop_b, 0, ["Shelf", "Basket", "Crate", "Candle Stand"],
						rng.randint(2, 3))
			# The shop works evenings too, and every backroom earns its keep.
			scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			furnish_storage(r1_id, back_b, 0)
		else:
			# Z:0
			r0_id, r0_poly = create_room(work_room, -w/2, -l/2, w/2, y_split, 0,
										 role=work_role)
			r1_id, r1_poly = create_room("Storage Room", -w/2, y_split, w/2 - stair_w, l/2, 0)
			stair0_id, stair0_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 0)
			
			# Z:1
			y_split_loft = 0.0
			r2_id, r2_poly = create_room("Upper Living quarters", -w/2, -l/2, w/2, y_split_loft, 1)
			r3_id, r3_poly = create_room("Private Study", -w/2, y_split_loft, w/2 - stair_w, l/2, 1)
			stair1_id, stair1_poly = create_room("Stairs", w/2 - stair_w, l/2 - stair_l, w/2, l/2, 1)
			
			rooms_info = [
				{"id": r0_id, "poly": r0_poly, "z": 0},
				{"id": r1_id, "poly": r1_poly, "z": 0},
				{"id": stair0_id, "poly": stair0_poly, "z": 0},
				{"id": r2_id, "poly": r2_poly, "z": 1},
				{"id": r3_id, "poly": r3_poly, "z": 1},
				{"id": stair1_id, "poly": stair1_poly, "z": 1}
			]
			
			connect_rooms(rooms_info[0], rooms_info[1])
			connect_rooms(rooms_info[1], rooms_info[2])
			connect_rooms(rooms_info[3], rooms_info[4])
			connect_rooms(rooms_info[4], rooms_info[5])
			connect_stairs(stair0_id, stair1_id)
			
			shop_b = (-w/2, -l/2, w/2, y_split)
			stor_b = (-w/2, y_split, w/2 - stair_w, l/2)
			livi_b = (-w/2, -l/2, w/2, y_split_loft)
			stud_b = (-w/2, y_split_loft, w/2 - stair_w, l/2)
			stor_extra = ()

			# Spawn primary assets based on archetype
			if "inn" in sub_lower or "tavern" in sub_lower or "great" in sub_lower:
				bar_side = rng.choice(["W", "E"])
				snug_must("Service Bar", shop_b, 0, r0_id, sides=(bar_side,))
				snug_must("Hearth", shop_b, 0, r0_id,
						  sides=({"W": "E", "E": "W"}[bar_side], "N"))
				for _ in range(rng.randint(2, 3)):
					spot = try_free("Table", r0_id, 0,
									rng.uniform(-w*0.28, w*0.28),
									rng.uniform(-l*0.4, y_split - l*0.14), 0.6)
					if not spot:
						continue
					ttx, tty = spot
					maybe("Chair", r0_id, 0, ttx + 0.95, tty + 0.4)
					if rng.random() < 0.7:
						maybe("Stool" if rng.random() < 0.5 else "Bench",
							  r0_id, 0, ttx - 0.95, tty - 0.4)
				scatter(r0_id, shop_b, 0, ["Barrel", "Candle Stand", "Basket", "Wall Sconce"], 3,
						wall_slots(("N", "S")))
				stor_extra = ("Beer Barrel", "Beer Barrel")
			elif "bathhouse" in sub_lower:
				create_asset_point("Caldarium Pool", 0.0, -l/3, 0, r0_id)
				snug("Bench", shop_b, "W", rng.uniform(0.3, 0.5), 0, r0_id)
				snug("Bench", shop_b, "E", rng.uniform(0.5, 0.7), 0, r0_id)
				snug_must("Furnace", stor_b, 0, r1_id, sides=("N", "W", "E"))
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			elif "infirmary" in sub_lower:
				snug_must("Infirmary Bed", shop_b, 0, r0_id, sides=("W",))
				snug("Infirmary Bed", shop_b, "W", 0.62, 0, r0_id)
				if rng.random() < 0.6:
					snug("Infirmary Bed", shop_b, "E", 0.45, 0, r0_id)
				snug("Apothecary Cabinet", shop_b, "N", rng.choice([0.25, 0.75]), 0, r0_id)
				try_free("Apothecary Table", r1_id, 0, 0.0, y_split + 0.12*l, 0.7)
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			elif "prison" in sub_lower:
				snug_must("Prison Cell Door", shop_b, 0, r0_id, sides=("W",))
				snug("Prison Cell Door", shop_b, "W", 0.7, 0, r0_id)
				snug("Prison Cell Door", shop_b, "E", 0.3, 0, r0_id)
				gt = try_free("Table", r0_id, 0, w*0.15, -l*0.2, 0.6)
				if gt:
					maybe("Chair", r0_id, 0, gt[0] + 0.95, gt[1] + 0.4)
				snug("Weapon Rack", shop_b, "N", rng.choice([0.2, 0.8]), 0, r0_id)
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			elif "barracks" in sub_lower:
				snug_must("Weapon Rack", shop_b, 0, r0_id, sides=("W", "E"))
				mt = try_free("Table", r0_id, 0, 0.0, -l*0.22, 0.6)
				if mt:
					maybe("Bench", r0_id, 0, mt[0] - 1.0, mt[1] - 0.4)
					maybe("Bench", r0_id, 0, mt[0] + 1.0, mt[1] + 0.4)
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			elif "alchemist" in sub_lower:
				snug_must("Alembics & Stills", shop_b, 0, r0_id, sides=("W", "E"))
				snug("Shelf", shop_b, "N", rng.choice([0.25, 0.75]), 0, r0_id)
				scatter(r0_id, shop_b, 0, ["Candle Stand", "Writing Desk", "Basket"], 2)
			elif "stables" in sub_lower:
				snug_must("Horse Stall", shop_b, 0, r0_id, sides=("W",))
				snug("Horse", shop_b, "W", 0.3, 0, r0_id)
				snug("Horse Stall", shop_b, "W", 0.7, 0, r0_id)
				snug("Horse", shop_b, "W", 0.7, 0, r0_id)
				if rng.random() < 0.6:
					snug("Horse Stall", shop_b, "E", 0.5, 0, r0_id)
					snug("Horse", shop_b, "E", 0.5, 0, r0_id)
				try_free("Hay Pile", r0_id, 0, w*0.2, -l*0.3, 0.8)
				stor_extra = ("Sack Pile",)
			elif "post house" in sub_lower:
				# A counter for the window trade, the postmaster's desk (the
				# player can write letters here), pigeonhole shelves of mail.
				post_side = rng.choice(["W", "E"])
				snug_must("Counter", shop_b, 0, r0_id, sides=(post_side,))
				snug_must("Writing Desk", shop_b, 0, r0_id,
						  sides=({"W": "E", "E": "W"}[post_side],))
				snug("Shelf", shop_b, "N", 0.25, 0, r0_id)
				snug("Shelf", shop_b, "N", 0.75, 0, r0_id)
				scatter(r0_id, shop_b, 0, ["Chest", "Candle Stand", "Sack Pile"], 2)
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
				stor_extra = ("Sack Pile",)
			else:
				snug_must("Workbench", shop_b, 0, r0_id, sides=("W", "E"))
				snug("Shelf", shop_b, "N", rng.choice([0.25, 0.75]), 0, r0_id)
				scatter(r0_id, shop_b, 0, ["Crate", "Basket", "Stool", "Sack"], rng.randint(1, 3))
				scatter(r0_id, shop_b, 0, ["Wall Sconce"], 1)
			# Storage below, living above — the trades live over the shop.
			furnish_storage(r1_id, stor_b, 0, extra=stor_extra)
			if "barracks" in sub_lower:
				snug_must("High-density Bed", livi_b, 1, r2_id, sides=("W",))
				snug("High-density Bed", livi_b, "W", 0.7, 1, r2_id)
				snug("High-density Bed", livi_b, "E", 0.3, 1, r2_id)
				snug("High-density Bed", livi_b, "E", 0.7, 1, r2_id)
				scatter(r2_id, livi_b, 1, ["Chest", "Chest", "Weapon Rack", "Wall Sconce"], 3,
						wall_slots(("N", "S")))
				furnish_storage(r3_id, stud_b, 1)
			elif "inn" in sub_lower or "tavern" in sub_lower or "great" in sub_lower:
				furnish_bedroom(r2_id, livi_b, 1, beds=rng.randint(2, 3))
				furnish_bedroom(r3_id, stud_b, 1, beds=1)
			else:
				furnish_bedroom(r2_id, livi_b, 1, beds=rng.randint(1, 2))
				scatter(r3_id, stud_b, 1,
						["Writing Desk", "Shelf", "Chest", "Candle Stand", "Loom", "Spinning Wheel"],
						rng.randint(2, 3))

	# ---- light fittings (room-lighting epic, WP-FIT) --------------------------
	# Added LAST, after every piece above, and shuffled by a stream of their
	# own, never `rng`: not one roll above — nor the front door's lock roll
	# below — moves, so a building keeps every piece it had and only gains
	# its lights (plans/room-lighting-build.md section 4).
	_lit_re = re.compile(r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp", re.I)
	light_rng = random.Random(f"{structure_id}:{subcategory}:lights")

	def light_slots():
		slots = [(s, t) for s in ("N", "E", "W", "S") for t in (0.18, 0.32, 0.68, 0.84, 0.5)]
		light_rng.shuffle(slots)
		return slots

	# A tavern's or an inn's lantern, hung by the front door inside its entry
	# room: on the front wall, a stride to either side of the door.
	if "inn" in sub_lower or "tavern" in sub_lower or inn_kind is not None:
		for r_id in room_bounds:
			if room_meta[r_id][1] != 0 or (0.0, -l / 2) not in room_doors.get(r_id, ()):
				continue
			x1, y1, x2, y2 = room_bounds[r_id]
			for off in (1.2, -1.2, 1.5, -1.5, 1.9, -1.9, 2.4, -2.4, 3.0, -3.0):
				t = (off - x1) / max(x2 - x1, 0.5)
				if 0.06 <= t <= 0.94 and snug("Lantern", room_bounds[r_id], "S", t, 0, r_id):
					break
			break
	# Every hall has a light of its own (a hearth is a kept fire, banked at
	# night): a wall sconce — a poor household's a rushlight — else a candle.
	for r_id in room_bounds:
		name_, z_, kind_ = room_meta[r_id]
		if kind_ != "hall" or any(_lit_re.search(n) for n in placed_names.get(r_id, ())):
			continue
		b_ = room_bounds[r_id]
		done = False
		for want in (("Rushlight Holder",) if poor else ("Wall Sconce", "Candle Stand")):
			for s_, t_ in light_slots():
				if snug(want, b_, s_, t_, z_, r_id):
					done = True
					break
			if done:
				break
		if not done:
			cx_, cy_ = (b_[0] + b_[2]) / 2.0, (b_[1] + b_[3]) / 2.0
			stand = "Rushlight Holder" if poor else "Candle Stand"
			for _ in range(8):
				rx_ = cx_ + light_rng.uniform(-1.2, 1.2)
				ry_ = cy_ + light_rng.uniform(-1.2, 1.2)
				if fits(r_id, stand, rx_, ry_):
					create_asset_point(stand, rx_, ry_, z_, r_id)
					break

	# THE INN AT NIGHT MUST GLOW (Living Inn). The household-sized light the
	# generic pass above stands (a lantern by the door, a sconce here and
	# there) left a busy taproom black but for its hearth, and the yard, the
	# store and the guest chambers pitch dark: a castle's great hall reads lit
	# at supper because it holds three or four torch brackets, an inn's
	# taproom held one lantern. So an inn is given the lights of a house that
	# means to be seen from the road, room by room:
	#   taproom  torch brackets and hanging lamps spread round the walls, a
	#            candle at the end of every table, one at the counter's end
	#   kitchen  a light beside its hearth (always at least one)
	#   store    a torch bracket (the cellar is lit by it, not by a window), and
	#            a lantern besides when it is big enough for two
	#   yard     lanterns by the stalls (never a torch: it is full of hay)
	#   stairs   a sconce each
	#   chambers a candle by each guest bed (a candelabrum in the best
	#            chamber), a sconce in the loft
	# Added after every other piece, and by NO RNG AT ALL (the wall slot that
	# best covers the floor, so the lights spread, and fixed candidate spots
	# for the candles): not one roll above, nor the front door's lock roll below, moves,
	# and the lantern the entry room already has stays the ONE lantern the
	# entry room is allowed (venue_probe V6). Light fittings only: the
	# lighting model finds them by NAME (room_catalog.LIGHT_FITTINGS).
	if inn_kind is not None and "taproom" in made:
		_fire_re = re.compile(_lit_re.pattern + r"|hearth|brazier|oven|forge|furnace|fire ?pit", re.I)
		_candle_re = re.compile(r"candle|candelabr|rushlight|taper", re.I)
		_wall_ts = (0.1, 0.16, 0.22, 0.3, 0.38, 0.5, 0.62, 0.7, 0.78, 0.84, 0.9)

		def burning(room_id):
			"""Where every flame already in the room stands (hearths, ovens and
			lanterns too): [(x, y)]."""
			return [(px_, py_) for (px_, py_, _r), nm_ in
					zip(placed.get(room_id, ()), placed_names.get(room_id, ())) if _fire_re.search(nm_)]

		def light_weight(room_id):
			"""The room's light as the lighting model weighs it (light_state)."""
			return sum(_light_state.fitting_weight(nm_) for nm_ in placed_names.get(room_id, ())
					   if _light_state.is_lightable(nm_))

		def floor_samples(room_id):
			"""A metre grid over the room's floor, a wall's reach in from the
			walls (the points a light is judged by)."""
			x1_, y1_, x2_, y2_ = room_bounds[room_id]
			pts_ = []
			gx_ = x1_ + 0.8
			while gx_ <= x2_ - 0.8 + 1e-6:
				gy_ = y1_ + 0.8
				while gy_ <= y2_ - 0.8 + 1e-6:
					pts_.append((gx_, gy_))
					gy_ += 1.0
				gx_ += 1.0
			return pts_ or [((x1_ + x2_) / 2.0, (y1_ + y2_) / 2.0)]

		def hang(asset, room_id, want, sep=2.0, toward=None):
			"""Hang up to `want` of `asset` on the wall slots that fit, each at
			the slot that leaves the room's floor best covered: the one that
			shortens the floor's total distance to its nearest flame the most
			(a farthest-point rule pushed them into the corners, where they
			lit the corners). Never nearer another flame than `sep`. `toward`
			(x, y): instead the slot nearest that point. Returns how many hung."""
			x1_, y1_, x2_, y2_ = room_bounds[room_id]
			z_ = room_meta[room_id][1]
			off_ = WALL_CLEAR + _DEPTH.get(asset, 0.4)
			samples_ = floor_samples(room_id)
			n_ = 0
			while n_ < want:
				flames_ = burning(room_id)
				near_ = [min((math.hypot(sx_ - fx_, sy_ - fy_) for fx_, fy_ in flames_), default=99.0)
						 for sx_, sy_ in samples_]
				best_ = None
				for side_ in ("N", "E", "W", "S"):
					for t_ in _wall_ts:
						if side_ == "S":
							rx_, ry_, face_ = x1_ + (x2_ - x1_) * t_, y1_ + off_, (0.0, 1.0)
						elif side_ == "N":
							rx_, ry_, face_ = x1_ + (x2_ - x1_) * t_, y2_ - off_, (0.0, -1.0)
						elif side_ == "W":
							rx_, ry_, face_ = x1_ + off_, y1_ + (y2_ - y1_) * t_, (1.0, 0.0)
						else:
							rx_, ry_, face_ = x2_ - off_, y1_ + (y2_ - y1_) * t_, (-1.0, 0.0)
						if not fits(room_id, asset, rx_, ry_):
							continue
						if any(math.hypot(rx_ - fx_, ry_ - fy_) < sep for fx_, fy_ in flames_):
							continue
						if toward is not None:
							cover_ = math.hypot(rx_ - toward[0], ry_ - toward[1])
						else:
							cover_ = sum(min(nd_, math.hypot(sx_ - rx_, sy_ - ry_))
										 for nd_, (sx_, sy_) in zip(near_, samples_))
						if best_ is None or cover_ < best_[0] - 1e-9:
							best_ = (cover_, rx_, ry_, face_)
				if best_ is None:
					break
				create_asset_point(asset, best_[1], best_[2], z_, room_id, facing=best_[3])
				n_ += 1
			return n_

		def stand(asset, room_id, spots, margin=0.5):
			"""Stand one `asset` on the first of `spots` (x, y) that is clear of
			everything and `margin` off the walls. True when it stood."""
			x1_, y1_, x2_, y2_ = room_bounds[room_id]
			for rx_, ry_ in spots:
				if not (x1_ + margin <= rx_ <= x2_ - margin and y1_ + margin <= ry_ <= y2_ - margin):
					continue
				if fits(room_id, asset, rx_, ry_):
					create_asset_point(asset, rx_, ry_, room_meta[room_id][1], room_id)
					return True
			return False

		def centre_spots(room_id, rings=(0.0, 0.9, 1.6, 2.4)):
			"""Spots about the room's middle, nearest first (a fallback for a
			light that found no wall)."""
			x1_, y1_, x2_, y2_ = room_bounds[room_id]
			cx_, cy_ = (x1_ + x2_) / 2.0, (y1_ + y2_) / 2.0
			out_ = []
			for r_ in rings:
				for k_ in range(1 if r_ == 0.0 else 8):
					a_ = k_ * math.pi / 4.0
					out_.append((cx_ + r_ * math.cos(a_), cy_ + r_ * math.sin(a_)))
			return out_

		def has_light(room_id):
			return any(_lit_re.search(nm_) for nm_ in placed_names.get(room_id, ()))

		rich_ = inn_kind in ("coaching_inn", "great_tavern")
		# ---- the taproom ------------------------------------------------------
		tb_ = made["taproom"]["b"]
		area_ = (tb_[2] - tb_[0]) * (tb_[3] - tb_[1])
		n_torch_ = 2 if area_ < 100.0 else 3 if area_ < 190.0 else 4
		# the stage's own torch first: whoever plays is the one the room looks at
		stools_ = [(px_, py_) for (px_, py_, _r), nm_ in
				   zip(placed.get(tap_id, ()), placed_names.get(tap_id, ())) if nm_ == "Stage Stool"]
		if stools_ and hang("Torch Bracket", tap_id, 1, sep=2.0,
							toward=(sum(p_[0] for p_ in stools_) / len(stools_),
									sum(p_[1] for p_ in stools_) / len(stools_))):
			n_torch_ -= 1
		hang("Torch Bracket", tap_id, n_torch_, sep=2.4)
		hang("Hanging Lamp", tap_id, 1 if area_ < 100.0 else 2 if area_ < 190.0 else 3, sep=2.0)
		# a candle at the end of every table (a candelabrum in a rich house)
		for gx_, gy_ in sorted(group_at, key=lambda g_: math.hypot(g_[0] - (tb_[0] + tb_[2]) / 2.0,
																	 g_[1] - (tb_[1] + tb_[3]) / 2.0)):
			stand("Candelabrum" if rich_ else "Candle Stand", tap_id,
				  [(gx_ + 1.35, gy_), (gx_ - 1.35, gy_), (gx_ + 1.35, gy_ + 0.5), (gx_ - 1.35, gy_ - 0.5)])
		# one at the counter's end
		_names_t = placed_names.get(tap_id, [])
		if "Service Bar" in _names_t:
			bx_, by_, _br = placed[tap_id][_names_t.index("Service Bar")]
			wx_ = tb_[0] + WALL_CLEAR + _DEPTH["Candle Stand"] if bx_ < (tb_[0] + tb_[2]) / 2.0 \
				else tb_[2] - WALL_CLEAR - _DEPTH["Candle Stand"]
			stand("Candle Stand", tap_id, [(wx_, by_ + 1.5), (wx_, by_ - 1.5)], margin=0.3)
		# ---- the kitchen, the store, the yard -----------------------------------
		if not has_light(kit_id):
			if not hang("Wall Sconce", kit_id, 1, sep=0.0):
				stand("Candle Stand", kit_id, centre_spots(kit_id))
		if "store" in made and light_weight(sto_id) < 3.0:
			# a cellar has no window worth the name: a torch (the strongest
			# real light the kit has) and, when the room is big enough for two,
			# a lantern besides
			sb_ = made["store"]["b"]
			if hang("Torch Bracket", sto_id, 1, sep=0.0):
				if (sb_[2] - sb_[0]) * (sb_[3] - sb_[1]) >= 14.0:
					hang("Lantern", sto_id, 1, sep=2.0)
			elif not hang("Lantern", sto_id, 1, sep=0.0):
				if not hang("Wall Sconce", sto_id, 1, sep=0.0):
					stand("Candle Stand", sto_id, centre_spots(sto_id))
		if "yard" in made:
			yb_ = made["yard"]["b"]
			ya_ = (yb_[2] - yb_[0]) * (yb_[3] - yb_[1])
			# lanterns, never torches: a stable yard is full of hay
			hang("Lantern", yd_id, 3 if ya_ >= 40.0 else 2 if ya_ >= 25.0 else 1, sep=2.2)
			if not has_light(yd_id):
				stand("Candle Stand", yd_id, centre_spots(yd_id))
		# ---- the stairs (every guest climbs them in the dark) ----------------------
		for key_ in ("stairs0", "stairs1"):
			if key_ in made and not has_light(made[key_]["id"]):
				hang("Wall Sconce", made[key_]["id"], 1, sep=0.0)
		# ---- upstairs -----------------------------------------------------------
		for key_, m_ in made.items():
			if key_.startswith("guest") or key_ == "best":
				rid_ = m_["id"]
				_nm = placed_names.get(rid_, [])
				bed_nm = "Lord's Bed" if "Lord's Bed" in _nm else "Bed" if "Bed" in _nm else None
				spots_ = centre_spots(rid_)
				if bed_nm is not None:
					bx_, by_, br_ = placed[rid_][_nm.index(bed_nm)]
					spots_ = [(bx_ + (br_ + 0.45) * math.cos(a_ * math.pi / 4.0),
							   by_ + (br_ + 0.45) * math.sin(a_ * math.pi / 4.0)) for a_ in range(8)] + spots_
				if key_ == "best":
					if "Candelabrum" not in _nm:
						stand("Candelabrum", rid_, spots_)
				elif not any(_candle_re.search(nm_) for nm_ in _nm):
					stand("Candle Stand", rid_, spots_)
		if "loft" in made and not has_light(made["loft"]["id"]):
			if not hang("Wall Sconce", made["loft"]["id"], 1, sep=0.0):
				stand("Candle Stand", made["loft"]["id"], centre_spots(made["loft"]["id"]))

	# Locate the entrance room on the ground floor closest to the front of the structure
	ground_rooms = []
	for node in new_nodes:
		if node.get("type") == "Room" and node.get("z_level") == 0:
			is_child = False
			for edge in new_edges:
				if edge.get("type") == "CONTAINS" and edge.get("from") == structure_id and edge.get("to") == node["id"]:
					is_child = True
					break
			if is_child:
				ground_rooms.append(node)

	if ground_rooms:
		# Compute the physical front face coordinate on the settlement map
		from shapely.geometry import Point
		from shapely import affinity
		front_pt = Point(0.0, -l/2.0)
		rotated_front = affinity.rotate(front_pt, angle, origin=(0, 0), use_radians=False)
		translated_front = affinity.translate(rotated_front, xoff=local_x, yoff=local_y)
		fx, fy = translated_front.x, translated_front.y

		entrance_room = min(ground_rooms, key=lambda r: math.hypot(r["local_x"] - fx, r["local_y"] - fy))
		entrance_room_id = entrance_room["id"]

		# Determine if the building front door should be locked (residential only)
		is_locked = False
		lock_dc = 0
		res_subs = ["house", "cottage", "manor", "villa", "cot", "longhouse", "farmhouse", "residence", "palace"]
		sub_lower = subcategory.lower()
		if any(rs in sub_lower for rs in res_subs):
			if rng.random() < 0.2: # 20% lock chance
				is_locked = True
				lock_dc = rng.choice([10, 15, 20, 25])

		door_coords = [[float(fx), float(fy)]]

		# Create CONNECTS_TO relationships to/from parent settlement
		new_edges.append({
			"type": "CONNECTS_TO",
			"from": parent_id,
			"to": entrance_room_id,
			"locked": is_locked,
			"lock_dc": lock_dc,
			"path": json.dumps(door_coords)
		})
		new_edges.append({
			"type": "CONNECTS_TO",
			"from": entrance_room_id,
			"to": parent_id,
			"locked": False,
			"lock_dc": 0,
			"path": json.dumps(door_coords)
		})

def partition_polygon(poly, max_area):
    if poly.geom_type == 'MultiPolygon':
        res = []
        for p in poly.geoms:
            res.extend(partition_polygon(p, max_area))
        return res
        
    if poly.area <= max_area:
        return [poly]
        
    minx, miny, maxx, maxy = poly.bounds
    w = maxx - minx
    h = maxy - miny
    
    cx, cy = poly.centroid.x, poly.centroid.y
    jitter_x = random.uniform(-w*0.15, w*0.15)
    jitter_y = random.uniform(-h*0.15, h*0.15)
    
    # 20% chance to carve a corridor if room is large enough
    if random.random() < 0.2 and poly.area > 50.0:
        if w > h:
            corridor_w = 3.0
            split_line = LineString([(cx - corridor_w/2, miny - 10), (cx - corridor_w/2, maxy + 10)])
            split_line2 = LineString([(cx + corridor_w/2, miny - 10), (cx + corridor_w/2, maxy + 10)])
            parts = []
            for p1 in split(poly, split_line).geoms:
                for p2 in split(p1, split_line2).geoms:
                    parts.append(p2)
            rooms = []
            for geom in parts:
                if geom.area < 2.0: continue
                if geom.area < h * corridor_w + 5.0: 
                    rooms.append(geom)
                else:
                    rooms.extend(partition_polygon(geom, max_area))
            return rooms
        else:
            corridor_h = 3.0
            split_line = LineString([(minx - 10, cy - corridor_h/2), (maxx + 10, cy - corridor_h/2)])
            split_line2 = LineString([(minx - 10, cy + corridor_h/2), (maxx + 10, cy + corridor_h/2)])
            parts = []
            for p1 in split(poly, split_line).geoms:
                for p2 in split(p1, split_line2).geoms:
                    parts.append(p2)
            rooms = []
            for geom in parts:
                if geom.area < 2.0: continue
                if geom.area < w * corridor_h + 5.0:
                    rooms.append(geom)
                else:
                    rooms.extend(partition_polygon(geom, max_area))
            return rooms

    if w > h:
        split_line = LineString([(cx + jitter_x, miny - 10), (cx + jitter_x, maxy + 10)])
    else:
        split_line = LineString([(minx - 10, cy + jitter_y), (maxx + 10, cy + jitter_y)])
        
    rooms = []
    for geom in split(poly, split_line).geoms:
        if geom.area < 5.0:
            rooms.append(geom)
        else:
            rooms.extend(partition_polygon(geom, max_area))
            
    return rooms

BIOME_LOCATIONS = {
    "Forest": [("Logging Camp", 80), ("Hunter's Cabin", 70), ("Charcoal Burner's Kiln", 50), ("Ranger's Outpost", 30), ("Overgrown Ruins", 15), ("Bandit Hideout", 20), ("Hermitage", 12)],
    "Plains": [("Grazing Pasture", 90), ("Windmill", 60), ("Farmstead", 100), ("Nomad Camp", 30), ("Ancient Battlefield", 10), ("Scavenger's Tent", 25)],
    "Scrubland": [("Grazing Pasture", 90), ("Windmill", 60), ("Farmstead", 100), ("Nomad Camp", 30), ("Ancient Battlefield", 10), ("Scavenger's Tent", 25)],
    "Hills": [("Shepherd's Hut", 80), ("Burial Mound", 30), ("Watchtower Ruin", 40), ("Cave Entrance", 50), ("Quarry", 60), ("Hermitage", 12)],
    "Foothills": [("Shepherd's Hut", 80), ("Burial Mound", 30), ("Watchtower Ruin", 40), ("Cave Entrance", 50), ("Quarry", 60), ("Hermitage", 12)],
    "Mountainside": [("Mine Shaft", 70), ("Alpine Cabin", 40), ("Isolated Monastery", 15), ("Griffon's Peak", 5)],
    "Highland Pass": [("Mine Shaft", 70), ("Alpine Cabin", 40), ("Isolated Monastery", 15), ("Griffon's Peak", 5), ("Hermitage", 12)],
    "Riverbank": [("Fishing Shack", 80), ("Watermill", 50), ("Ferry Crossing", 40), ("Peat Bog", 30), ("Swamp Witch's Hut", 10)],
    "Wetlands": [("Fishing Shack", 80), ("Watermill", 50), ("Ferry Crossing", 40), ("Peat Bog", 30), ("Swamp Witch's Hut", 10)],
    "Coastline": [("Shipwreck", 25), ("Lighthouse", 30), ("Smuggler's Cove", 15), ("Salt Pans", 50), ("Pearl Diver's Camp", 20)],
    "Beach": [("Shipwreck", 25), ("Lighthouse", 30), ("Smuggler's Cove", 15), ("Salt Pans", 50), ("Pearl Diver's Camp", 20)],
    "Cliffs": [("Lighthouse", 30), ("Smuggler's Cove", 15)],
}

def get_weighted_random(choices):
    total = sum(weight for item, weight in choices)
    r = random.uniform(0, total)
    upto = 0
    for item, weight in choices:
        if upto + weight >= r:
            return item
        upto += weight
    return choices[0][0] if choices else None

def generate_blob_and_buildings(center_x, center_y, node_type, mult, river_paths, county_poly=None,
                                has_river=False, has_sea=False, has_mountain=False, has_forest=False, has_plains=False,
                                node_id=None, kings_road=None, is_detailed=True, on_hills=None):
    """The overworld blob of a town or village (rings, simple buildings,
    streets) and, when `is_detailed`, its tier-3 layout. `on_hills`
    (settlement-setting epic): the place's setting.on_hills, which picks the
    layout's elevation_type when the place has a setting; None (an old world,
    no setting) reads has_mountain as it always did."""
    from shapely.geometry import Point, LineString, Polygon
    import math, random, os, json
    import numpy as np

    # 1. GENERATE OVERWORLD SIMPLIFIED BUILDINGS (mock logic)
    # This keeps the overworld map simple and clean, and matches overworld scale coordinates.
    if node_type == "Settlement":
        if mult >= 2.0:
            num_bldgs = random.randint(20, 40)
            base_radius = random.uniform(5.5, 8.0)
        else:
            num_bldgs = random.randint(10, 20)
            base_radius = random.uniform(4.0, 5.5)
    else: # Village
        num_bldgs = random.randint(4, 10)
        base_radius = random.uniform(2.5, 3.5)

    local_rivers = []
    for rp in river_paths:
        ls = LineString(rp)
        if ls.distance(Point(center_x, center_y)) < base_radius + 2.0:
            local_rivers.append(ls)

    if local_rivers:
        base_radius *= 1.15

    num_points = random.randint(8, 12)
    angles = sorted([random.uniform(0, 2*math.pi) for _ in range(num_points)])
    blob_pts = []
    for a in angles:
        r = base_radius * random.uniform(0.7, 1.3)
        blob_pts.append((center_x + math.cos(a)*r, center_y + math.sin(a)*r))

    blob_poly = Polygon(blob_pts)
    valid_area = blob_poly
    
    if county_poly and not county_poly.is_empty:
        valid_area = valid_area.buffer(0).intersection(county_poly.buffer(0))

    for ls in local_rivers:
        valid_area = valid_area.difference(ls.buffer(1.5))

    roads = [] # list of LineString coords
    num_main_streets = random.randint(2, 4)
    main_angles = [i * (2*math.pi / num_main_streets) + random.uniform(-0.5, 0.5) for i in range(num_main_streets)]

    street_lines = []

    for a in main_angles:
        length = base_radius * random.uniform(0.6, 0.9)
        ex = center_x + math.cos(a) * length
        ey = center_y + math.sin(a) * length
        line = LineString([(center_x, center_y), (ex, ey)])
        street_lines.append(line)
        roads.append(list(line.coords))

        if length > 3.0 and random.random() < 0.6:
            dist = random.uniform(2.0, length - 1.0)
            cx = center_x + math.cos(a) * dist
            cy = center_y + math.sin(a) * dist
            cross_a = a + random.choice([math.pi/2, -math.pi/2])
            cross_len = random.uniform(2.0, 4.0)
            cex = cx + math.cos(cross_a) * cross_len
            cey = cy + math.sin(cross_a) * cross_len
            cross_line = LineString([(cx, cy), (cex, cey)])
            street_lines.append(cross_line)
            roads.append(list(cross_line.coords))

    buildings = []
    attempts = 0
    min_dist = random.uniform(0.5, 0.9)

    while len(buildings) < num_bldgs and attempts < num_bldgs * 20:
        attempts += 1
        if valid_area.is_empty:
            break

        street = random.choice(street_lines)
        if street.length < 1.0: continue

        dist_along = random.uniform(0.5, street.length - 0.5)
        pt = street.interpolate(dist_along)

        side = random.choice([1, -1])
        offset_dist = random.uniform(0.5, 1.2)

        pt_plus = street.interpolate(dist_along + 0.1)
        dx = pt_plus.x - pt.x
        dy = pt_plus.y - pt.y
        length = math.hypot(dx, dy)
        if length == 0: continue
        nx, ny = -dy/length, dx/length

        bx = pt.x + nx * offset_dist * side
        by = pt.y + ny * offset_dist * side

        b_pt = Point(bx, by)
        if valid_area.contains(b_pt):
            too_close = False
            for ex, ey, _, _ in buildings:
                if math.hypot(bx - ex, by - ey) < min_dist:
                    too_close = True
                    break
            if not too_close:
                angle = math.atan2(pt.y - by, pt.x - bx)
                buildings.append([bx, by, random.randint(0, 3), angle])

    rings = []
    if valid_area.geom_type == 'Polygon':
        rings.append(list(valid_area.exterior.coords))
    elif valid_area.geom_type == 'MultiPolygon':
        for poly in valid_area.geoms:
            rings.append(list(poly.exterior.coords))

    # 2. GENERATE DETAILED TIER 3 LOCAL MAP ASSETS
    layout_dict = None
    if node_id and is_detailed:
        from db.tier3_map_generator import Tier3MapGenerator
        from db.test_tier3_voronoi import VoronoiLayoutGenerator, roll_settlement_parameters

        # The two generators below seed the GLOBAL `random` and `np.random`
        # streams (Tier3MapGenerator.__init__, VoronoiLayoutGenerator.__init__)
        # and draw from them throughout. Their state is saved here and put back
        # once the layout is drawn: the layout comes out exactly as before (the
        # same seeds, the same streams), but the caller's streams -- the
        # forge's, after the active county -- are no longer hijacked by it
        # (settlement-setting epic, Gemini review 10-04 item 8).
        _py_state = random.getstate()
        _np_state = np.random.get_state()

        # Determine type
        if node_type == "Settlement":
            stype = "City" if mult >= 2.0 else "Town"
        else:
            stype = "Village"

        local_seed = int((center_x * 7919 + center_y * 5701) % 1000000)
        n_target, settlement_size = roll_settlement_parameters(stype, local_seed)

        # Sculpt heightmap. A place with a setting (new worlds) is on hills by
        # its own ground (setting.on_hills); an old one by has_mountain.
        elevation_type = "hills" if (on_hills if on_hills is not None else has_mountain) else "plains"
        mg = Tier3MapGenerator(
            size=settlement_size,
            elevation_type=elevation_type,
            has_coast=has_sea,
            has_river=has_river,
            seed=local_seed
        )
        hmap = mg.generate()

        # Build layout
        layout = VoronoiLayoutGenerator(
            heightmap=hmap,
            size=settlement_size,
            settlement_type=stype,
            has_coast=has_sea,
            has_river=has_river,
            elevation_type=elevation_type,
            seed=local_seed,
            n_target=n_target,
            kings_road=kings_road
        )
        layout.generate()

        # Export binary heightmap & colormap png to the world's tier3 assets
        out_dir = world_paths.tier3_dir()
        os.makedirs(out_dir, exist_ok=True)

        h_data = hmap * 30.0 # scale Y axis
        heightmap_path = os.path.join(out_dir, f"{node_id}_heightmap.bin")
        with open(heightmap_path, "wb") as f:
            f.write(h_data.astype(np.float32).tobytes())

        colormap_path = os.path.join(out_dir, f"{node_id}_colormap.png")
        layout.render(colormap_path, for_game=True)

        from db.test_tier3_voronoi import BUILDING_CATALOG

        # Prepare layout dict for structure ID matching later
        layout_dict = {
            "name": f"{stype}_{node_id}",
            "size": settlement_size,
            "elevation_type": elevation_type,
            "has_coast": has_sea,
            "has_river": has_river,
            "seed": local_seed,
            "buildings": [],
            "roads": []
        }

        for cell in layout.cells:
            if cell.get("fit") and "footprint" in cell:
                centroid = cell["footprint"].centroid
                w, l = cell.get("building_dims", (5.0, 5.0))
                angle = cell.get("building_angle", 0.0)
                name = cell.get("building_name", "House")
                shape = BUILDING_CATALOG.get(name, [0, 0, 0, 0, "rect"])[4]
                layout_dict["buildings"].append({
                    "x": float(centroid.x),
                    "z": float(centroid.y),
                    "name": name,
                    "district": cell.get("district", "Residential"),
                    "w": float(w),
                    "l": float(l),
                    "angle": float(angle),
                    "shape": shape,
                    "structure_id": ""
                })

        for (v1, v2), r_info in layout.road_edges.items():
            layout_dict["roads"].append({
                "x1": float(v1[0]), "z1": float(v1[1]),
                "x2": float(v2[0]), "z2": float(v2[1]),
                "type": r_info.get("type", "street")
            })

        random.setstate(_py_state)
        np.random.set_state(_np_state)

    return rings, buildings, roads, layout_dict


# THE MARKET IS THE MARKET (bug inbox 2026-11-09, Living Towns WP-D). The owner
# clicked the market of Deepford Town and stood in the Town Hall's Registry Hall:
# the cached layout's "Market" lot (slot 0, always the first anchor) was linked to
# the Town Hall, and the Market Square stood on the "Cathedral" lot. The forge's
# matcher took a slot by name, then by district, then THE FIRST EMPTY SLOT, and a
# "Key" building (Town Hall, Market) is in no district -- so a Town Hall with no
# lot of its name took the Market's, and residential overflow or any homeless
# Function building could do the same. The rules below keep the Market's lot for
# the market alone (and the market for its lot), the hall lots for the halls, and
# no building on a lot without a door. One matcher for the forge
# (_materialize_detailed) and the on-demand charter (generate_on_demand).
MARKET_SLOT = "Market"
HALL_SLOTS = ("Town Hall", "City Hall")
# Lots that are not buildings: no door, never a structure's home (world_api and
# generate_on_demand read this same set).
NON_ENTERABLE_SHAPES = {"wall", "tower", "well", "garden", "moat"}
CHARTER_DISTRICTS = {"Religious": "Temple", "Commercial": "Commercial",
                     "Industrial": "Industrial", "Residential": "Residential"}


def slot_kin(name):
    """A lot's kind: the two civic halls are one kind (a Town Hall may stand on a
    City Hall's lot and back); every other lot is its own name."""
    return "hall" if name in HALL_SLOTS else (name or "")


def slot_takes(slot_name, subcategory):
    """May a building of `subcategory` stand on a lot named `slot_name`? The
    Market's lot holds the market and nothing else, and the market stands on no
    other lot (its interior is the open Market Ground, sized to that lot); a hall
    lot holds a hall."""
    if (slot_name == MARKET_SLOT) != (subcategory == MARKET_SLOT):
        return False
    if slot_name in HALL_SLOTS and subcategory not in HALL_SLOTS:
        return False
    return True


def assign_charter_slots(layout_dict, buildings):
    """The layout lot each charter building stands on: a list, one entry per
    building (the slot dict, or None for a building with no lot). Writes nothing;
    the caller links each slot to the structure it raises.

    Every building first claims a free lot of its own name, ALL of them before
    any falls back, so a house the residential lots could not hold never takes
    a lot another building was drawn for; then a hall takes the other hall's
    lot; then a building takes a free lot of its district, else any free lot,
    never one `slot_takes` refuses (the houses fall back LAST, so a guaranteed shop is never left
    lotless by them). A market with no Market lot stands on none."""
    from db.town_layout import has_door
    slots = layout_dict.get("buildings", [])
    # a v2 layout's spare, fallen or burnt plot holds no building (town_layout.NO_DOOR_STATES;
    # a v1 lot has no plot_state and is free as it always was)
    free = [i for i, s in enumerate(slots)
            if not s.get("structure_id") and s.get("shape") not in NON_ENTERABLE_SHAPES
            and has_door(s)]
    taken = set()

    def claim(pred):
        for i in free:
            if i not in taken and pred(slots[i]):
                taken.add(i)
                return slots[i]
        return None

    out = [None] * len(buildings)
    for k, b in enumerate(buildings):
        sub = b.get("subcategory", "")
        out[k] = claim(lambda s, sub=sub: s.get("name") == sub)
    for k, b in enumerate(buildings):
        sub = b.get("subcategory", "")
        if out[k] is None and sub in HALL_SLOTS:
            out[k] = claim(lambda s: s.get("name") in HALL_SLOTS)
    # Residential LAST: the charters list their houses first and their guaranteed shops (the
    # cloth shops) at the tail, and a house taking "any free lot" ahead of a shop left the shop
    # with no lot and no door (Living Towns, review B1). A stable sort: the order within each
    # kind is the charter's, so nothing else moves.
    for k in sorted(range(len(buildings)),
                    key=lambda i: buildings[i].get("category", "") == "Residential"):
        b = buildings[k]
        sub = b.get("subcategory", "")
        if out[k] is not None or sub == MARKET_SLOT:
            continue
        dist = CHARTER_DISTRICTS.get(b.get("category", ""), "")
        if dist:
            out[k] = claim(lambda s, sub=sub, dist=dist:
                           s.get("district") == dist and slot_takes(s.get("name"), sub))
        if out[k] is None:
            out[k] = claim(lambda s, sub=sub: slot_takes(s.get("name"), sub))
    return out


def generate_tier3_layout(center_x, center_y, node_type, mult, has_sea, has_river, node_id,
                          kings_road=None, on_hills=None, has_mountain=False):
    """Only the tier-3 layout of a place (generate_blob_and_buildings with
    is_detailed): the forge's DEFERRED layouts, drawn once every road exists so
    they see the real King's Road (settlement-setting epic). The blob drawn on
    the way is thrown away, and the global streams it drew from are put back."""
    import numpy as np
    py_state = random.getstate()
    np_state = np.random.get_state()
    try:
        _r, _b, _rd, layout_dict = generate_blob_and_buildings(
            center_x, center_y, node_type, mult, [], None,
            has_river, has_sea, has_mountain, False, False, node_id, kings_road,
            is_detailed=True, on_hills=on_hills)
    finally:
        random.setstate(py_state)
        np.random.set_state(np_state)
    return layout_dict


WILD_BASE = 4.0
WILD_EXP = 0.85
WILD_MIN = 2
WILD_SPREAD = 1.0
SETTLE_EXP = 0.4
SETTLE_MIN = 1
SETTLE_MAX = 5
VILLAGE_MIN = 1
VILLAGE_MAX = 5
SEAT_ROAD_OFFSET_CAP = 0.15
CASTLE_ENVELOPE_VERSION = 2


def _round_seeded(val, key):
    """Round `val` >= 0 to the nearest int, breaking a .5 tie via `siting.unit(key)`."""
    lo = math.floor(val)
    frac = val - lo
    if abs(frac - 0.5) <= 1e-6:
        return int(lo + (1 if siting.unit(key) >= 0.5 else 0))
    return int(lo + (1 if frac > 0.5 else 0))


def _forge_site_roll(site_key, label):
    """Single seeded RNG entry point for P1 Phase C2 site flags and bog/vein rolls (no `random` shift)."""
    return siting.unit(f"{site_key}|p1c2|{label}")


def _wild_water_biome(w, num_wild, has_river, has_mountain, has_sea, base_biomes, site_key):
    """P1 Phase C3: wilderness biome for slot `w` in a river and/or coastal county.

    Guarantees at least `RIVER_POINT_MIN` river biome (`Riverbank` / `Wetlands`)
    when `has_river` and `num_wild >= RIVER_POINT_MIN_COUNT`, and at least
    `COAST_POINT_MIN` coast biome (`Coastline` / `Beach` / `Cliffs`) when
    `has_sea`; each further point rolls `RIVER_POINT_SHARE` (if `has_river`)
    and `COAST_POINT_SHARE` (if `has_sea`), leaving the remainder to mountain
    (50/50 when `has_mountain`) and `base_biomes`. Uses `siting.unit` under a
    dedicated `p1c3` label so legacy `random` draws do not shift.
    """
    def _pick(pool, tag):
        idx = int(siting.unit(f"{site_key}|p1c3|{tag}") * len(pool)) % len(pool)
        return pool[idx]

    n_river = (
        min(num_wild, site_rarity.RIVER_POINT_MIN)
        if (has_river and num_wild >= site_rarity.RIVER_POINT_MIN_COUNT)
        else 0
    )
    n_coast = (
        min(max(0, num_wild - n_river), site_rarity.COAST_POINT_MIN)
        if has_sea
        else 0
    )
    if w < n_river:
        return _pick(siting.RIVER_BIOMES, f"riv_min|{w}")
    if w < n_river + n_coast:
        return _pick(siting.COAST_BIOMES, f"cst_min|{w}")

    r_share = site_rarity.RIVER_POINT_SHARE if has_river else 0.0
    c_share = site_rarity.COAST_POINT_SHARE if has_sea else 0.0
    u = siting.unit(f"{site_key}|p1c3|share|{w}")
    if u < r_share:
        return _pick(siting.RIVER_BIOMES, f"riv|{w}")
    if u < r_share + c_share:
        return _pick(siting.COAST_BIOMES, f"cst|{w}")
    if has_mountain and siting.unit(f"{site_key}|p1c3|mtn|{w}") < 0.5:
        return _pick(siting.MOUNTAIN_BIOMES, f"mtn_pick|{w}")
    return _pick(base_biomes, f"base|{w}")


def _stamp_econ_site_flags(blob, share_key, site_key, label):
    """Stamp `hidden_at_forge` and `worked_at_birth` onto an economic site's blob."""
    share = site_rarity.hidden_share(share_key)
    hidden = bool(share > 0.0 and _forge_site_roll(site_key, label) < share)
    blob["hidden_at_forge"] = hidden
    blob["worked_at_birth"] = not hidden


def _forge_curved_path(site_key, label, p1_x, p1_y, p2_x, p2_y, offset=4.0, allowed_poly=None):
    """Seeded midpoint-perturbation road path (matches `generate_curved_path` without `random` draws)."""
    seq = [0]

    def perturb(pt1, pt2, depth, off):
        if depth == 0:
            return [pt1, pt2]
        mid = [(pt1[0] + pt2[0]) / 2.0, (pt1[1] + pt2[1]) / 2.0]
        dx = pt2[0] - pt1[0]
        dy = pt2[1] - pt1[1]
        length = math.hypot(dx, dy)
        if length > 0:
            nx_v, ny_v = -dy / length, dx / length
            seq[0] += 1
            u = _forge_site_roll(site_key, f"{label}|{seq[0]}")
            n = -off + 2.0 * off * u
            temp_mid_x = mid[0] + nx_v * n
            temp_mid_y = mid[1] + ny_v * n
            if allowed_poly:
                attempts = 0
                while not allowed_poly.contains(Point(temp_mid_x, temp_mid_y)) and attempts < 4:
                    n *= 0.5
                    temp_mid_x = mid[0] + nx_v * n
                    temp_mid_y = mid[1] + ny_v * n
                    attempts += 1
                if not allowed_poly.contains(Point(temp_mid_x, temp_mid_y)):
                    temp_mid_x, temp_mid_y = mid[0], mid[1]
            mid[0], mid[1] = temp_mid_x, temp_mid_y
        left = perturb(pt1, mid, depth - 1, off / 2.0)
        right = perturb(mid, pt2, depth - 1, off / 2.0)
        return left[:-1] + right

    return perturb([p1_x, p1_y], [p2_x, p2_y], 4, offset)


def _site_vein_mine(geo, terrain, c, site_key, occupied, avoid_feet, avoid_tight=None):
    """Site a hill-ore vein Mine on its county's hill ground (`siting.site_mountain_point`
    with `kind='Hills'` when on hill ground of a mountain county, else hill cells of the
    county's dry inset footprint-clear grid via `place_siting`, falling back to the
    county's top-20% highest ground when the county has no hill cells)."""
    from db import place_siting

    vein_key = f"{site_key}|vein_mine"
    if geo is not None:
        mpt = siting.site_mountain_point(
            geo, f"{vein_key}|Hills", occupied, kind="Hills", avoid=avoid_feet
        )
        if mpt is not None and (
            terrain is None
            or place_siting.has_hill_ground(terrain, mpt, has_mountain=False)
        ):
            return mpt

    zone = None
    if geo is not None:
        for inset_d in (siting.MOUNTAIN_INSET + 0.05, siting.MOUNTAIN_INSET, siting.LAND_INSET, 0.0):
            cand_z = geo.dry_inner(inset_d)
            if not cand_z.is_empty:
                zone = cand_z
                break
        if zone is None or zone.is_empty:
            zone = geo.inner(siting.MOUNTAIN_INSET)
    elif c.get("shapely_poly") is not None:
        zone = c["shapely_poly"].buffer(-(siting.MOUNTAIN_INSET + 0.05))
    if zone is None or zone.is_empty:
        return (float(c["x"]), float(c["y"]))

    work_zone = zone
    if avoid_feet is not None and not avoid_feet.is_empty:
        cand = zone.difference(avoid_feet)
        if not cand.is_empty and cand.area >= 0.5:
            work_zone = cand
        elif avoid_tight is not None and not avoid_tight.is_empty:
            cand2 = zone.difference(avoid_tight)
            if not cand2.is_empty:
                work_zone = cand2

    cx0, cy0 = float(c["x"]), float(c["y"])
    if terrain is not None:
        import numpy as np

        xs, ys = place_siting._grid(work_zone, 3.0)
        if len(xs) < 16:
            xs, ys = place_siting._grid(work_zone, place_siting.STEP)
        if len(xs) > 0:
            land_ok = terrain.is_land(xs, ys)
            if land_ok.any():
                xs, ys = xs[land_ok], ys[land_ok]
            off_centre = np.hypot(xs - cx0, ys - cy0) >= 0.6
            if off_centre.any():
                xs, ys = xs[off_centre], ys[off_centre]
        if len(xs) > 0:
            hs = terrain.px_heights(xs, ys)
            gs = terrain.grads(xs, ys)
            jit = place_siting._jitter(vein_key, xs, ys)
            h_span = max(1.0, float(hs.max() - hs.min()))
            g_span = max(0.1, float(gs.max() - gs.min()))
            hill_rank_score = (hs - float(hs.min())) / h_span + (gs - float(gs.min())) / g_span + 0.05 * jit
            order = np.argsort(-hill_rank_score, kind="stable")
            dists = place_siting._min_dist(xs, ys, list(occupied))
            for min_d in (siting.MIN_DIST, 2.0, 0.5):
                for idx in order:
                    i = int(idx)
                    if float(dists[i]) < min_d:
                        continue
                    pt_xy = (float(xs[i]), float(ys[i]))
                    if place_siting.has_hill_ground(terrain, pt_xy, has_mountain=False):
                        return pt_xy
            # County has no hill cells in work_zone: take its highest ground (top 20% of px_heights).
            high_cut = float(np.percentile(hs, 80))
            high_score = hs + 0.01 * jit
            for min_d in (siting.MIN_DIST, 2.0, 0.5, 0.0):
                mask = (dists >= min_d) & (hs >= high_cut - 1e-6)
                if mask.any():
                    sub = np.nonzero(mask)[0]
                    best = int(sub[int(np.argmax(high_score[sub]))])
                    return (float(xs[best]), float(ys[best]))
            best = int(np.argmax(high_score))
            return (float(xs[best]), float(ys[best]))

    minx, miny, maxx, maxy = work_zone.bounds
    for min_d in (siting.MIN_DIST, 2.0, 0.0):
        for i in range(80):
            px = minx + _forge_site_roll(site_key, f"vein_fb|{min_d}|x{i}") * (maxx - minx)
            py = miny + _forge_site_roll(site_key, f"vein_fb|{min_d}|y{i}") * (maxy - miny)
            if math.hypot(px - cx0, py - cy0) < 0.6:
                continue
            pt = Point(px, py)
            if work_zone.contains(pt) and siting._clear(px, py, occupied, min_d):
                return (float(px), float(py))
    rp = work_zone.representative_point()
    return (float(rp.x), float(rp.y))


class POIGenerator:
    def __init__(self, map_nodes, map_edges, state_religion="Catholicism", active_counties=None,
                 progress_cb=None, heightfield=None, river_course_rule=None, save_layouts=False):
        # save_layouts (first-pulse fix): the FORGE'S OWN generator keeps the town layouts it draws for
        # the county map (see _layout_save_state); every other constructor (probes, benches) writes nothing.
        self.save_layouts = bool(save_layouts)
        self.nodes = map_nodes
        self.edges = map_edges
        # (PLAN_RIVERS_I) the forge's river course rule; None = the constant.
        # Under rule >= 2, place_siting.river_features uses the arc-length bend test.
        from db.settlement_setting import RIVER_COURSE_RULE
        self.river_course_rule = int(RIVER_COURSE_RULE if river_course_rule is None else river_course_rule)
        # The exported overworld heightfield (export_terrain_data's array, rows
        # = y, cols = x; heightmap.bin), exported BEFORE this pass. The castle,
        # town and village siting and every place's setting read it
        # (db/place_siting.py, db/settlement_setting.py). None: they fall back
        # to the polygons alone.
        self.heightfield = heightfield
        self.state_religion = state_religion
        self.active_counties = active_counties if active_counties else set()
        # progress_cb(message, fraction 0..1) — POI generation dominates the
        # forge's wall-clock on big maps; without sub-progress it reads as
        # a hang from the generation screen.
        self.progress_cb = progress_cb

    def _layout_save_state(self, entry, active=None):
        """'ok' when the layout the forge draws for this place is kept on disk, else why not:
        'off' (save_layouts False), 'active' (the active county's are saved by _materialize_detailed),
        'pending' (a fit_rule seat is never cached: castle_fit.py:11-13, 145-153 -- a cached layout makes
        castle_fit.ensure skip the fit for ever), 'mismatch' (the lazy path draws another kind)."""
        from db import town_layout
        n = entry["node"]
        if not self.save_layouts:
            return "off"
        if entry["cid"] in (self.active_counties if active is None else active):
            return "active"
        if ((n["blob"].get("setting") or {}).get("castle") or {}).get("fit_rule"):
            return "pending"
        k = town_layout.kind_for(n["type"], n["blob"], n.get("name", ""))
        if k != entry["charter"]:
            print(f"[town_plan] kind mismatch, not cached: {n.get('name')} charter={entry['charter']} kind_for={k}")
            return "mismatch"
        return "ok"

    @staticmethod
    def save_forged_layout(n, layout, hf):
        """Keep a forged layout where the lazy draw would put it: heightmap, then the shared tail
        (Docks lot + layout file). True when saved; a failure leaves the place uncached (lazy path)."""
        try:
            from db import town_layout, generate_on_demand as god
            town_layout.write_heightmap(n["id"], hf)
            god.finish_and_save_layout(n["id"], layout)
            return True
        except Exception as exc:
            print(f"[town_plan] layout not cached for {n.get('name')}: {type(exc).__name__}: {exc}")
            return False

    def _report(self, message, frac):
        if self.progress_cb:
            try:
                self.progress_cb(message, frac)
            except Exception:
                pass

    def generate(self):
        new_nodes = []
        new_edges = []
        all_county_pois = {}
        
        for n in self.nodes:
            if "polygon" in n and n["polygon"]:
                coords = json.loads(n["polygon"])[0]
                n["shapely_poly"] = Polygon(coords)

        # This forge's place names (db/place_names.py): the map's names are
        # claimed first (the wizard's chosen capital name is on its county by
        # now), then every name this pass mints is issued from the registry --
        # no full place name repeats anywhere in the world.
        self.names = PlaceNames()
        self.names.reserve_nodes(self.nodes)

        def get_random_point_in_poly(poly, occupied_points, min_dist=6.0, dry=None):
            # `dry` (County Atlas, 10-04): the part of the polygon clear of the
            # water's margin (siting.CountyGeo.dry_inner). A wilderness point
            # keeps to it; when it leaves no room in 100 tries the old
            # anywhere-in-the-polygon draw runs as it always did.
            if not poly: return 0, 0
            minx, miny, maxx, maxy = poly.bounds
            for rounds in ((dry, None) if dry is not None else (None,)):
                for _ in range(100):
                    rx = random.uniform(minx, maxx)
                    ry = random.uniform(miny, maxy)
                    if poly.contains(Point(rx, ry)) and (rounds is None or rounds.contains(Point(rx, ry))):
                        too_close = False
                        for ox, oy in occupied_points:
                            if math.hypot(rx - ox, ry - oy) < min_dist:
                                too_close = True
                                break
                        if not too_close:
                            return rx, ry
            return poly.centroid.x, poly.centroid.y
            
        counties = [n for n in self.nodes if n["type"] == "County"]
        
        def generate_curved_path(p1_x, p1_y, p2_x, p2_y, offset=8.0, allowed_poly=None):
            def perturb(pt1, pt2, depth, off):
                if depth == 0: return [pt1, pt2]
                mid = [(pt1[0]+pt2[0])/2.0, (pt1[1]+pt2[1])/2.0]
                dx = pt2[0] - pt1[0]
                dy = pt2[1] - pt1[1]
                length = math.hypot(dx, dy)
                if length > 0:
                    nx, ny = -dy/length, dx/length
                    n = random.uniform(-off, off)
                    temp_mid_x = mid[0] + nx * n
                    temp_mid_y = mid[1] + ny * n
                    if allowed_poly:
                        attempts = 0
                        while not allowed_poly.contains(Point(temp_mid_x, temp_mid_y)) and attempts < 4:
                            n *= 0.5
                            temp_mid_x = mid[0] + nx * n
                            temp_mid_y = mid[1] + ny * n
                            attempts += 1
                        if not allowed_poly.contains(Point(temp_mid_x, temp_mid_y)):
                            temp_mid_x, temp_mid_y = mid[0], mid[1]
                    mid[0], mid[1] = temp_mid_x, temp_mid_y
                left = perturb(pt1, mid, depth-1, off/2.0)
                right = perturb(mid, pt2, depth-1, off/2.0)
                return left[:-1] + right
            return perturb([p1_x, p1_y], [p2_x, p2_y], 4, offset)
            
        def get_shared_border_midpoint(n1, n2):
            if "shapely_poly" in n1 and "shapely_poly" in n2:
                try:
                    p1 = n1["shapely_poly"].buffer(2.0)
                    p2 = n2["shapely_poly"].buffer(2.0)
                    intersection = p1.intersection(p2)
                    if not intersection.is_empty:
                        centroid = intersection.centroid
                        return centroid.x, centroid.y
                except:
                    pass
            return (n1["x"] + n2["x"]) / 2.0, (n1["y"] + n2["y"]) / 2.0
            
        # Determinism: node ids are uuid4 (random per forge), so never order or orient by the id
        # string, nor iterate a set of them; _ord is the node's place in the (deterministic) node list.
        _ord = {n["id"]: i for i, n in enumerate(self.nodes)}
        # 0. Identify Landmasses
        Land_G = nx.Graph()
        for n in self.nodes:
            if n["type"] in ["County", "Mountain"]:
                Land_G.add_node(n["id"])
                
        for e in self.edges:
            if e["type"] == "BORDERS":
                f_type = next((n["type"] for n in self.nodes if n["id"] == e["from"]), None)
                t_type = next((n["type"] for n in self.nodes if n["id"] == e["to"]), None)
                if f_type in ["County", "Mountain"] and t_type in ["County", "Mountain"]:
                    Land_G.add_edge(e["from"], e["to"])
                    
        components = list(nx.connected_components(Land_G))
        components.sort(key=len, reverse=True)
        
        for i, comp in enumerate(components):
            l_id = f"landmass_{uuid.uuid4()}"
            if i == 0:
                l_name = "Main Continent"
                l_type = "Continent"
            else:
                l_name = f"Island {i}"
                l_type = "Island"
                
            cx = 0.0
            cy = 0.0
            for node_id in sorted(comp, key=_ord.get):
                n = next((n for n in self.nodes if n["id"] == node_id), None)
                if n:
                    cx += n["x"]
                    cy += n["y"]
            if len(comp) > 0:
                cx /= len(comp)
                cy /= len(comp)
                
            self.names.reserve(l_name)
            new_nodes.append({"id": l_id, "name": l_name, "type": l_type, "x": cx, "y": cy})
            
            for node_id in sorted(comp, key=_ord.get):
                new_edges.append({"type": "PART_OF_LANDMASS", "from": node_id, "to": l_id})
        
        border_counts = {c["id"]: 0 for c in counties}
        for e in self.edges:
            if e["type"] == "BORDERS":
                if e["from"] in border_counts: border_counts[e["from"]] += 1
                if e["to"] in border_counts: border_counts[e["to"]] += 1

        # One sweep over the map edges replaces three per-county O(E×N)
        # scans (river/mountain/sea modifiers) — the PASS 1 hotspot.
        node_by_id = {n["id"]: n for n in self.nodes}
        county_id_set = {c["id"] for c in counties}
        river_counties = set()
        mountain_counties = set()
        sea_counties = set()
        for e in self.edges:
            et = e["type"]
            if et == "HAS_RIVER":
                if e["from"] in county_id_set: river_counties.add(e["from"])
                if e["to"] in county_id_set: river_counties.add(e["to"])
            elif et in ("BORDERS", "CONTAINS"):
                for a, b in ((e["from"], e["to"]), (e["to"], e["from"])):
                    if a in county_id_set:
                        other_type = node_by_id.get(b, {}).get("type")
                        if other_type == "Mountain":
                            mountain_counties.add(a)
                        elif other_type == "Sea" and et == "BORDERS":
                            sea_counties.add(a)

        # Per-county feature lookups, indexed ONCE (they read only the map's own
        # nodes and edges). Built before PASS 1 now: the castle is sited on its
        # county's geometry (settlement-setting epic), not dropped on the
        # centroid. No `random` draw.
        county_river_paths = {}
        for e in self.edges:
            if e["type"] == "HAS_RIVER" and e.get("path"):
                for endpoint in (e["from"], e["to"]):
                    if endpoint in county_id_set:
                        county_river_paths.setdefault(endpoint, []).append(json.loads(e["path"]))
        county_sea_neighbors = {}
        for e in self.edges:
            if e["type"] == "BORDERS":
                for a, b in ((e["from"], e["to"]), (e["to"], e["from"])):
                    if a in county_id_set and node_by_id.get(b, {}).get("type") == "Sea":
                        county_sea_neighbors.setdefault(a, []).append(node_by_id[b])
        # County Atlas phase 2 (db/siting.py): the Mountain neighbours (BORDERS
        # or CONTAINS, as Pass 1's mountain flag reads them) a county's
        # mountain-side landmarks are sited against.
        county_mountain_polys = {}
        for e in self.edges:
            if e["type"] not in ("BORDERS", "CONTAINS"):
                continue
            for a, b in ((e["from"], e["to"]), (e["to"], e["from"])):
                nb = node_by_id.get(b, {})
                nb_poly = nb.get("shapely_poly")
                if a not in county_id_set or nb_poly is None:
                    continue
                if nb.get("type") == "Mountain":
                    county_mountain_polys.setdefault(a, {})[b] = nb_poly

        # Every land polygon (county, mountain): a county's shore and water edge
        # are read off the land AROUND it (siting.land_near), not only its
        # BORDERS neighbours -- a coast runs round a neighbour's corner.
        land_items = [(n["id"], n["shapely_poly"]) for n in self.nodes
                      if n["type"] in ("County", "Mountain") and n.get("shapely_poly") is not None]
        _geo_cache = {}

        def geo_of(c):
            """The county's siting geometry (siting.CountyGeo), built once."""
            if c["id"] not in _geo_cache:
                g = None
                if c.get("shapely_poly") is not None:
                    g = siting.CountyGeo(
                        c["shapely_poly"],
                        sea_polys=[n["shapely_poly"] for n in county_sea_neighbors.get(c["id"], [])
                                   if n.get("shapely_poly") is not None],
                        land_polys=siting.land_near(c["shapely_poly"], land_items, own_id=c["id"]),
                        river_paths=county_river_paths.get(c["id"], []),
                        mountain_polys=list(county_mountain_polys.get(c["id"], {}).values()))
                _geo_cache[c["id"]] = g
            return _geo_cache[c["id"]]

        # The heightfield as the siting and the settings read it, and the
        # county's typical height (its own elevation scale is the county's).
        from db import place_siting, settlement_setting
        terrain = None
        if self.heightfield is not None:
            terrain = settlement_setting.Terrain(
                self.heightfield,
                lake_polys=[n["shapely_poly"] for n in self.nodes
                            if n["type"] == "Lake" and n.get("shapely_poly") is not None])
        # Every river that runs through a county (not only the HAS_RIVER edges
        # that END in it -- a river can cross a corner on its way between two
        # others): what a castle, a town or a village is sited beside.
        # (LineString is a local of generate(), imported in PASS 2: aliased here.)
        from shapely.geometry import LineString as _LineString
        _river_lines = [(p, _LineString(p)) for p in
                        (json.loads(e["path"]) for e in self.edges
                         if e["type"] == "HAS_RIVER" and e.get("path"))
                        if len(p) >= 2]
        _rivers_in = {}

        def rivers_in(c):
            if c["id"] not in _rivers_in:
                poly = c.get("shapely_poly")
                out = []
                if poly is not None:
                    bx0, by0, bx1, by1 = poly.bounds
                    for p, ln in _river_lines:
                        lx0, ly0, lx1, ly1 = ln.bounds
                        if lx1 < bx0 or lx0 > bx1 or ly1 < by0 or ly0 > by1:
                            continue
                        if ln.intersects(poly):
                            out.append(p)
                _rivers_in[c["id"]] = out
            return _rivers_in[c["id"]]

        def _county_height(c):
            """The median heightfield height over the county's own land."""
            if terrain is None or c.get("shapely_poly") is None:
                return None
            gx, gy = place_siting._grid(c["shapely_poly"], 2.0)
            if len(gx) == 0:
                return None
            hh = terrain.heights(gx, gy)
            hh = hh[hh > 0]
            return float(np.median(hh)) if len(hh) else None

        # ========================================================
        # PASS 1: KEEPS AND MODIFIERS (TINYKEEP ALGORITHM)
        # ========================================================
        self._report("Raising keeps and halls", 0.02)
        county_to_keep = {}
        # The castle's own spot (settlement-setting epic): sited defensibly
        # near the county's centre (place_siting.site_fortification). The
        # COUNTY keeps its centroid as its x/y -- its label point. Everything
        # that once read the county's x/y as the castle's reads this.
        fort_xy = {}
        fort_node_by_cid = {}
        for c in counties:
            cid = c["id"]
            mult = c.get("wealth_mult", 1.0)

            has_river = cid in river_counties
            has_mountain = cid in mountain_counties
            has_sea = cid in sea_counties

            c["has_river"] = has_river
            c["has_mountain"] = has_mountain
            c["has_sea"] = has_sea
            
            if has_sea: mult += 0.5
            if has_river: mult += 0.5
            if has_mountain: mult -= 0.2
            c["wealth_mult"] = mult
            
            # Determine Tier
            is_king = c.get("is_kingdom_capital", False)
            is_duke = c.get("is_duchy_capital", False)
            
            fort_id = f"loc_{uuid.uuid4()}"
            fort_name = "Castle" if mult >= 2.0 else "Keep"
            fx, fy = c["x"], c["y"]
            fort_elev = c["elevation"]
            c_geo = geo_of(c)
            if c_geo is not None:
                fx, fy = place_siting.site_fortification(
                    c_geo, terrain, (c["x"], c["y"]), siting.county_key(c["name"], c["x"], c["y"]),
                    features=place_siting.river_features(rivers_in(c), river_course_rule=self.river_course_rule),
                    mountains=c_geo.mountains,
                    # (user 11-17) a world whose forts are stamped crown_rule >= 2 (CT-12 flips the constant) sites
                    # each fort where its castle has ground it can level; older forges keep today's point
                    level=settlement_setting.CROWN_RULE >= 2)
                if terrain is not None:
                    # Its OWN elevation on the county scale (castle_style reads it).
                    fort_elev = settlement_setting.county_scale_elevation(
                        terrain.height(fx, fy), c["elevation"], _county_height(c))
            fort_xy[cid] = (fx, fy)
            # "<County> Castle/Keep" -- the county's base name is unique, so this
            # is too. blob.kind is what it IS ('Castle' | 'Keep'; a rich
            # county's Keep is promoted to a Castle below): the readers take it
            # first and fall back to the name's last word for an old world.
            self.names.reserve(f"{c['name']} {fort_name}")
            fort_node = {"id": fort_id, "name": f"{c['name']} {fort_name}", "type": "Fortification", "x": fx, "y": fy, "elevation": fort_elev, "local_x": 60.0, "local_y": 50.0, "width": 60.0, "height": 60.0, "z_level": 0,
                         "blob": {"kind": fort_name}}
            new_nodes.append(fort_node)
            fort_node_by_cid[cid] = fort_node
            new_edges.append({"type": "CONTAINS", "from": cid, "to": fort_id})
            county_to_keep[cid] = fort_id
            
            # Procedural Geometric Footprint Generation
            from shapely.geometry import box, Point
            from shapely.ops import unary_union
            from shapely import affinity
            
            shapes = []
            
            # 1. Base rectangle (Keep/Great Hall) - Long and narrow, larger
            is_horizontal = random.random() < 0.5
            l = random.uniform(20, 40) * 1.5
            w = random.uniform(6, 12) * 1.5
            if is_horizontal:
                bw, bh = l, w
            else:
                bw, bh = w, l
            shapes.append(box(-bw/2, -bh/2, bw/2, bh/2))
            
            # 2. Add 2 to 4 more big rectangles
            num_big = random.randint(2, 4)
            attempts = 0
            while len(shapes) < num_big + 1 and attempts < 15:
                attempts += 1
                nl = random.uniform(20, 35) * 1.5
                nw = random.uniform(6, 12) * 1.5
                
                target = random.choice(shapes)
                minx, miny, maxx, maxy = target.bounds
                
                side = random.choice(["N", "S", "E", "W"])
                
                new_box = box(0, 0, nw, nl) if side in ["N", "S"] else box(0, 0, nl, nw)
                
                if side in ["N", "S"]:
                    nbw, nbh = nw, nl
                    if random.random() < 0.8:
                        slide = minx if random.random() < 0.5 else maxx - nbw
                        slide += random.uniform(-2.0, 2.0)
                    else:
                        slide = random.uniform(minx - nbw/2, maxx - nbw/2)
                        
                    if side == "N":
                        new_box = affinity.translate(new_box, xoff=slide, yoff=maxy - nw)
                    else:
                        new_box = affinity.translate(new_box, xoff=slide, yoff=miny - nbh + nw)
                else:
                    nbw, nbh = nl, nw
                    if random.random() < 0.8:
                        slide = miny if random.random() < 0.5 else maxy - nbh
                        slide += random.uniform(-2.0, 2.0)
                    else:
                        slide = random.uniform(miny - nbh/2, maxy - nbh/2)
                        
                    if side == "E":
                        new_box = affinity.translate(new_box, xoff=maxx - nw, yoff=slide)
                    else:
                        new_box = affinity.translate(new_box, xoff=minx - nbw + nw, yoff=slide)
                        
                if random.random() < 0.1:
                    new_box = affinity.rotate(new_box, random.uniform(-10, 10))
                    
                test_merged = unary_union(shapes + [new_box])
                minx, miny, maxx, maxy = test_merged.bounds
                if maxx - minx > 75 or maxy - miny > 75:
                    continue
                    
                shapes.append(new_box)
                
            merged = unary_union(shapes)
            
            # 3. Add 3 to 5 small shapes (towers/barbicans)
            num_small = random.randint(3, 5)
            attempts = 0
            stair_geoms = []
            while len(shapes) < num_big + num_small + 1 and attempts < 15:
                attempts += 1
                exterior_ring = merged.exterior if merged.geom_type == 'Polygon' else merged.geoms[0].exterior
                dist = random.uniform(0, exterior_ring.length)
                pt = exterior_ring.interpolate(dist)
                
                is_circle = random.random() < 0.5
                r = random.uniform(3, 6)
                if is_circle:
                    small_shape = pt.buffer(r)
                    stair_shape = pt.buffer(1.5)
                else:
                    small_shape = box(pt.x - r, pt.y - r, pt.x + r, pt.y + r)
                    stair_shape = box(pt.x - 1.0, pt.y - 2.0, pt.x + 1.0, pt.y + 2.0)
                    if random.random() < 0.5:
                        rot = random.uniform(-45, 45)
                        small_shape = affinity.rotate(small_shape, rot)
                        stair_shape = affinity.rotate(stair_shape, rot)
                
                test_merged = unary_union([merged, small_shape])
                minx, miny, maxx, maxy = test_merged.bounds
                if maxx - minx > 75 or maxy - miny > 75:
                    continue
                    
                merged = test_merged
                shapes.append(small_shape)
                stair_geoms.append(stair_shape)
                
            # 4. Generate Inner Boundary
            # Buffer inwards by 1.0 to represent thick architectural walls
            inner = merged.buffer(-1.0)
            
            def extract_rings(geom):
                rings = []
                if geom.is_empty: return rings
                if geom.geom_type == 'Polygon':
                    rings.append(list(geom.exterior.coords))
                    for i in geom.interiors:
                        rings.append(list(i.coords))
                elif geom.geom_type == 'MultiPolygon':
                    for poly in geom.geoms:
                        rings.append(list(poly.exterior.coords))
                        for i in poly.interiors:
                            rings.append(list(i.coords))
                return rings

            outer_rings = extract_rings(merged)
            inner_rings = extract_rings(inner)
            
            new_nodes[-1]["footprint"] = json.dumps({
                "outer": outer_rings,
                "inner": inner_rings
            })
            # Partitioning of keep interior skipped to speed up generation

        # ========================================================
        # PASS 2: ROADS AND PATHFINDING
        # ========================================================
        self._report("Laying the roads", 0.30)
        node_type_map = {n["id"]: n["type"] for n in self.nodes}
        county_to_duchy = {}
        duchy_to_kingdom = {}
        for e in self.edges:
            if e["type"] == "CONTAINS":
                f_type = node_type_map.get(e["from"])
                t_type = node_type_map.get(e["to"])
                if f_type == "Duchy" and t_type == "County":
                    county_to_duchy[e["to"]] = e["from"]
                elif f_type == "Kingdom" and t_type == "Duchy":
                    duchy_to_kingdom[e["to"]] = e["from"]
                    
        kingdom_capitals = []
        k_cap_map = {}
        duchy_capitals = []
        
        for c in counties:
            if c.get("is_kingdom_capital"):
                kingdom_capitals.append(c["id"])
                d_id = county_to_duchy.get(c["id"])
                k_id = duchy_to_kingdom.get(d_id)
                if k_id:
                    k_cap_map[k_id] = c["id"]
            elif c.get("is_duchy_capital"):
                duchy_capitals.append(c["id"])
                
        def dist(u, v):
            nu = node_by_id[u]
            nv = node_by_id[v]
            return math.hypot(nu["x"] - nv["x"], nu["y"] - nv["y"])

        from shapely.geometry import LineString
        G = nx.Graph()
        for c in counties:
            G.add_node(c["id"])
        for e in self.edges:
            if e["type"] == "BORDERS":
                if e["from"] in county_to_keep and e["to"] in county_to_keep:
                    nu = node_by_id.get(e["from"])
                    nv = node_by_id.get(e["to"])

                    if nu and nv and "shapely_poly" in nu and "shapely_poly" in nv:
                        line = LineString([(nu["x"], nu["y"]), (nv["x"], nv["y"])])
                        union_poly = nu["shapely_poly"].union(nv["shapely_poly"])
                        intersection = line.intersection(union_poly)
                        if intersection.length >= line.length * 0.90:
                            G.add_edge(e["from"], e["to"], weight=dist(e["from"], e["to"]))
                    else:
                        G.add_edge(e["from"], e["to"], weight=dist(e["from"], e["to"]))
                    
        road_edges = set()
        
        if len(kingdom_capitals) > 1:
            K_G = nx.Graph()
            for k in kingdom_capitals:
                K_G.add_node(k)
            for i in range(len(kingdom_capitals)):
                for j in range(i+1, len(kingdom_capitals)):
                    u = kingdom_capitals[i]
                    v = kingdom_capitals[j]
                    try:
                        length = nx.shortest_path_length(G, source=u, target=v, weight='weight')
                        K_G.add_edge(u, v, weight=length)
                    except nx.NetworkXNoPath:
                        pass
            
            mst = nx.minimum_spanning_tree(K_G, weight='weight')
            for u, v in mst.edges():
                path = nx.shortest_path(G, source=u, target=v, weight='weight')
                for p in range(len(path)-1):
                    n1, n2 = path[p], path[p+1]
                    if _ord[n1] < _ord[n2]: road_edges.add((n1, n2))
                    else: road_edges.add((n2, n1))
                    
        for dc in duchy_capitals:
            d_id = county_to_duchy.get(dc)
            k_id = duchy_to_kingdom.get(d_id)
            target_kc = k_cap_map.get(k_id)
            if target_kc and target_kc != dc:
                try:
                    path = nx.shortest_path(G, source=dc, target=target_kc, weight='weight')
                    for p in range(len(path)-1):
                        n1, n2 = path[p], path[p+1]
                        if _ord[n1] < _ord[n2]: road_edges.add((n1, n2))
                        else: road_edges.add((n2, n1))
                except nx.NetworkXNoPath:
                    pass
                    
        for u, v in sorted(road_edges, key=lambda e_: (_ord[e_[0]], _ord[e_[1]])):
            set_u = county_to_keep[u]
            set_v = county_to_keep[v]
            nu = node_by_id[u]
            nv = node_by_id[v]
            mid_x, mid_y = get_shared_border_midpoint(nu, nv)
            # The King's Road runs castle to castle: from each Fortification's
            # own spot (fort_xy), no longer the county centroid.
            ux, uy = fort_xy[u]
            vx, vy = fort_xy[v]
            path1 = generate_curved_path(ux, uy, mid_x, mid_y)
            path2 = generate_curved_path(mid_x, mid_y, vx, vy)
            curved_path = path1[:-1] + path2
            new_edges.append({"type": "HAS_ROAD", "from": set_u, "to": set_v, "travel_cost": 1, "path": json.dumps(curved_path)})
            new_edges.append({"type": "HAS_ROAD", "from": set_v, "to": set_u, "travel_cost": 1, "path": json.dumps(curved_path[::-1])})
            
        counties_with_roads = set()
        for u, v in sorted(road_edges, key=lambda e_: (_ord[e_[0]], _ord[e_[1]])):
            counties_with_roads.add(u)
            counties_with_roads.add(v)
            
        overworld_connected_pairs = set()
        for u, v in sorted(road_edges, key=lambda e_: (_ord[e_[0]], _ord[e_[1]])):
            if _ord[u] < _ord[v]:
                overworld_connected_pairs.add((u, v))
            else:
                overworld_connected_pairs.add((v, u))
            
        # Mountain King's Road
        mountains = [n for n in self.nodes if n["type"] == "Mountain"]
        counties_with_roads_list = sorted(counties_with_roads, key=_ord.get)
        
        M_G = nx.Graph()
        G_around = nx.Graph()
        for e in self.edges:
            if e["type"] == "BORDERS":
                f_type = next((n["type"] for n in self.nodes if n["id"] == e["from"]), None)
                t_type = next((n["type"] for n in self.nodes if n["id"] == e["to"]), None)
                
                if f_type in ["County", "Mountain"] and t_type in ["County", "Mountain"]:
                    M_G.add_edge(e["from"], e["to"])
                if f_type == "County" and t_type == "County":
                    G_around.add_edge(e["from"], e["to"])
                    
        mountain_ids = [m["id"] for m in mountains]
        
        potential_pairs = []
        for i in range(len(counties_with_roads_list)):
            for j in range(i+1, len(counties_with_roads_list)):
                c1 = counties_with_roads_list[i]
                c2 = counties_with_roads_list[j]
                
                sub_nodes = mountain_ids + [c1, c2]
                sub_G = M_G.subgraph(sub_nodes)
                
                if nx.has_path(sub_G, c1, c2):
                    path = nx.shortest_path(sub_G, c1, c2)
                    hops_through = len(path) - 1
                    
                    if hops_through >= 3:
                        try:
                            hops_around = nx.shortest_path_length(G_around, c1, c2)
                        except (nx.NetworkXNoPath, nx.NodeNotFound):
                            hops_around = 9999
                            
                        time_saved = hops_around - hops_through
                        if time_saved > 0:
                            potential_pairs.append((c1, c2, path, time_saved))
                        
        potential_pairs.sort(key=lambda x: x[3], reverse=True)
        
        mountain_roads_created = 0
        used_mountains = set()
        used_counties = set()
        
        for p in potential_pairs:
            if mountain_roads_created >= 1: break
            c1, c2, path, dist = p
            if c1 in used_counties or c2 in used_counties: continue
            path_mountains = path[1:-1]
            if any(m in used_mountains for m in path_mountains): continue
            
            c1_node = next(n for n in self.nodes if n["id"] == c1)
            c2_node = next(n for n in self.nodes if n["id"] == c2)
            
            hp1_id = f"loc_{uuid.uuid4()}"
            mx1, my1 = get_random_point_in_poly(c1_node.get("shapely_poly"), [fort_xy[c1]], 6.0)
            new_nodes.append({"id": hp1_id, "name": f"{c1_node['name']} Highland Pass", "type": "Highland Pass", "x": mx1, "y": my1, "elevation": c1_node["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 40.0, "height": 40.0, "z_level": 0})
            new_edges.append({"type": "CONTAINS", "from": c1, "to": hp1_id})
            
            tg1_id = f"loc_{uuid.uuid4()}"
            tg1_name = f"{c1_node['name']} {tolls_mod.PASS_GATE_NAME}"
            self.names.reserve(f"{c1_node['name']} Highland Pass")
            self.names.reserve(tg1_name)
            new_nodes.append({"id": tg1_id, "name": tg1_name, "type": "Structure", "x": mx1, "y": my1, "elevation": c1_node["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
                              "blob": tolls_mod.pass_gate_blob(c1)})
            new_edges.append({"type": "CONTAINS", "from": hp1_id, "to": tg1_id})
            
            hp2_id = f"loc_{uuid.uuid4()}"
            mx2, my2 = get_random_point_in_poly(c2_node.get("shapely_poly"), [fort_xy[c2]], 6.0)
            new_nodes.append({"id": hp2_id, "name": f"{c2_node['name']} Highland Pass", "type": "Highland Pass", "x": mx2, "y": my2, "elevation": c2_node["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 40.0, "height": 40.0, "z_level": 0})
            new_edges.append({"type": "CONTAINS", "from": c2, "to": hp2_id})
            
            tg2_id = f"loc_{uuid.uuid4()}"
            tg2_name = f"{c2_node['name']} {tolls_mod.PASS_GATE_NAME}"
            self.names.reserve(f"{c2_node['name']} Highland Pass")
            self.names.reserve(tg2_name)
            new_nodes.append({"id": tg2_id, "name": tg2_name, "type": "Structure", "x": mx2, "y": my2, "elevation": c2_node["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
                              "blob": tolls_mod.pass_gate_blob(c2)})
            new_edges.append({"type": "CONTAINS", "from": hp2_id, "to": tg2_id})
            
            c1_node["wealth_mult"] = c1_node.get("wealth_mult", 1.0) + 1.0
            c2_node["wealth_mult"] = c2_node.get("wealth_mult", 1.0) + 1.0
            
            for k in range(len(path)-1):
                u = path[k]
                v = path[k+1]
                set_u = county_to_keep.get(u, u)
                set_v = county_to_keep.get(v, v)
                nu = next(n for n in self.nodes if n["id"] == u)
                nv = next(n for n in self.nodes if n["id"] == v)
                mid_x, mid_y = get_shared_border_midpoint(nu, nv)
                # A county end of the pass road is its castle (fort_xy); a
                # mountain end is the mountain's own centre, as before.
                ux, uy = fort_xy.get(u, (nu["x"], nu["y"]))
                vx, vy = fort_xy.get(v, (nv["x"], nv["y"]))
                path1 = generate_curved_path(ux, uy, mid_x, mid_y)
                path2 = generate_curved_path(mid_x, mid_y, vx, vy)
                curved_path = path1[:-1] + path2
                new_edges.append({"type": "HAS_ROAD", "from": set_u, "to": set_v, "travel_cost": 2, "path": json.dumps(curved_path)})
                new_edges.append({"type": "HAS_ROAD", "from": set_v, "to": set_u, "travel_cost": 2, "path": json.dumps(curved_path[::-1])})
                
            used_counties.add(c1)
            used_counties.add(c2)
            used_mountains.update(path_mountains)
            mountain_roads_created += 1
            if c1 < c2:
                overworld_connected_pairs.add((c1, c2))
            else:
                overworld_connected_pairs.add((c2, c1))

        # ========================================================
        # PASS 3: TOWNS, VILLAGES, MINES, INNS, WILDERNESS
        # ========================================================
        # Per-county feature lookups, indexed ONCE. The old per-county scans
        # over new_edges/self.edges were O(counties × edges) and dominated
        # PASS 3 on big maps. Snapshot equivalence: PASS 3 itself only adds
        # intra-county roads, which the old scan never saw for its own county
        # at lookup time and which never touch another county's keep.
        keep_road_paths = {}
        for e in new_edges:
            if e["type"] == "HAS_ROAD" and e.get("path"):
                for endpoint in (e["from"], e["to"]):
                    keep_road_paths.setdefault(endpoint, []).append(json.loads(e["path"]))
        # (county_river_paths, county_sea_neighbors, county_mountain_polys and
        # land_items are indexed before PASS 1, with the counties' geo_of.)
        siting_resited = [0, 0]   # structures, mines moved out of a town's footprint
        all_town_feet = []        # the town and village footprints, as each county's are placed
        # Every county's castle disk, known up front: it reaches over the border
        # into the next county. At the castle's OWN spot (fort_xy).
        castle_feet = [siting.footprint(fort_xy[cc["id"]][0], fort_xy[cc["id"]][1], "Fortification", margin=0.0)
                       for cc in counties]
        all_wild_structs = []     # (node, parent (x, y), key, county geo) of every wilderness structure
        all_forts = [fort_xy[cc["id"]] for cc in counties]
        # The towns and villages, for their settings once every road exists, and
        # the active county's places whose tier-3 layouts wait for them.
        placed_towns = []         # {node, cid, mult, kind}
        # What each county's DERIVED names (db/place_names.py) are made of,
        # named once every place stands where it will: the wilderness points,
        # the structures (kind, node), the mine and the inn, and the base names
        # a place is "<named> <Kind>" for -- the county's own (at its town and
        # its castle) and each village's (at the village).
        naming = {}
        county_site_ctx = {}
        county_areas = {}
        for c in counties:
            g = geo_of(c)
            if g is not None:
                c_area = float(g.area)
            elif c.get("shapely_poly") is not None:
                c_area = float(siting._one_polygon(c["shapely_poly"]).area)
            else:
                c_area = 0.0
            county_areas[c["id"]] = c_area
            c_blob = c.get("blob") if isinstance(c.get("blob"), dict) else {}
            c_blob["area"] = round(c_area, 2)
            c["blob"] = c_blob
        sorted_areas = sorted(a for a in county_areas.values() if a > 0.0)
        if not sorted_areas:
            median_area = 1.0
        else:
            mid_i = len(sorted_areas) // 2
            if len(sorted_areas) % 2 == 1:
                median_area = sorted_areas[mid_i]
            else:
                median_area = 0.5 * (sorted_areas[mid_i - 1] + sorted_areas[mid_i])

        for county_idx, c in enumerate(counties):
            self._report(f"Founding towns — county {county_idx + 1}/{len(counties)}",
                         0.40 + 0.55 * county_idx / max(1, len(counties)))
            cid = c["id"]
            mult = c["wealth_mult"]
            occupied_points = [fort_xy[cid]]  # the castle

            road_paths = keep_road_paths.get(county_to_keep[cid], [])

            river_paths = county_river_paths.get(cid, [])

            geo = geo_of(c)
            c_area = county_areas.get(cid, 0.0)
            area_factor = (c_area / median_area) if (c_area > 0.0 and median_area > 0.0) else 1.0
            # The TRUE shore (place_siting.shore_points: the heightfield's water,
            # lakes too, beside the county's dry ground). The old coast_coords --
            # polygon vertices within 12 of a Sea node's CENTROID -- were empty in
            # 183 of 191 sea counties. Only the fallback snaps below read it.
            _coast = []

            def coast_coords_now():
                if not _coast and geo is not None and (c["has_sea"] or terrain is not None):
                    _coast.extend(place_siting.shore_points(geo, terrain) or [(None, None)])
                return [p for p in _coast if p[0] is not None]

            def get_snapped_point(chance, pref="ANY", dry=None):
                if random.random() < chance:
                    candidates = []
                    if pref in ["ANY", "ROAD", "RIVER"] and road_paths:
                        for path in road_paths:
                            for pt in path:
                                if c.get("shapely_poly", Polygon()).contains(Point(pt[0], pt[1])):
                                    candidates.append((pt[0], pt[1]))
                    if pref in ["ANY", "RIVER", "ROAD"] and river_paths:
                        for path in river_paths:
                            for pt in path:
                                if c.get("shapely_poly", Polygon()).contains(Point(pt[0], pt[1])):
                                    candidates.append((pt[0], pt[1]))
                    if pref in ["ANY", "COAST"] and coast_coords_now():
                        candidates.extend(coast_coords_now())
                        
                    if candidates:
                        random.shuffle(candidates)
                        for cx, cy in candidates:
                            too_close = any(math.hypot(cx - ox, cy - oy) < 6.0 for ox, oy in occupied_points)
                            if not too_close:
                                return cx, cy
                return get_random_point_in_poly(c.get("shapely_poly"), occupied_points, 6.0, dry)

            county_naming = naming[cid] = {"points": [], "structs": [], "mine": None, "inn": None, "bases": []}
            site_key = siting.county_key(c["name"], c["x"], c["y"])
            # The county's dry ground: the polygon less the margin export_terrain
            # drowns along any edge that faces water -- a sea, a lake, a gap.
            # Every wilderness point (and its structures) keeps to it.
            dry_zone = geo.dry_inner(0.0) if geo is not None else None

            # Pass 3 placement order within each county (Package P1):
            # 1. Seat castle (placed in Pass 1: fort_xy[cid]),
            # 2. Settlements (seat town/city, then extra Towns),
            # 3. Villages,
            # 4. Wilderness points & child structures,
            # 5. Mine,
            # 6. Inn,
            # so more wilderness points never crowd out a town or village.
            base_settlements = max(1, min(3, int(1 + math.floor(mult))))
            num_settlements = max(
                SETTLE_MIN,
                min(SETTLE_MAX, _round_seeded(base_settlements * (area_factor ** SETTLE_EXP),
                                              f"{site_key}|settle_count")),
            )
            settlement_id = f"loc_{uuid.uuid4()}"
            settlement_name = "City" if mult >= 2.0 else "Town"

            sx, sy = None, None
            town_kind = None
            seat_form = "separate"
            if geo is not None:
                spt, town_kind, seat_form = place_siting.site_seat_town(
                    geo, terrain, fort_xy[cid], site_key, road_paths, rivers_in(c),
                    occupied_points, all_forts, mult >= 2.0,
                    has_mountain=bool(c.get("has_mountain", False)),
                    area_factor=area_factor)
                if spt is not None:
                    sx, sy = spt
            if sx is None or sy is None:
                # No dry ground anywhere near the castle: the old snap.
                town_kind = "fallback"
                seat_form = "separate"
                if road_paths or river_paths:
                    sx, sy = get_snapped_point(1.0, "ANY")
                else:
                    sx, sy = get_snapped_point(0.0)

            occupied_points.append((sx, sy))
            seat_dist = round(float(math.hypot(sx - fort_xy[cid][0], sy - fort_xy[cid][1])), 2)

            rings, bldgs, roads, _no_layout = generate_blob_and_buildings(
                sx, sy, "Settlement", mult, river_paths, c.get("shapely_poly"),
                node_id=settlement_id, is_detailed=False)
            # What the county map covers with the town: the structures and the
            # mine are kept out of it (and of every castle) once all are placed.
            town_feet = [siting.footprint(sx, sy, "Settlement", rings)]

            # has_river/has_sea/has_mountain/has_forest/has_plains and `setting`
            # are added once every road exists (settlement_setting).
            # A town of its own name, issued bare from the registry the way a
            # village's is (unique world-wide, unrelated to the county's or the
            # castle's); blob.kind is what it IS ('Town' | 'City'), and every
            # reader takes the kind from there, never from the name.
            s_blob = {
                "boundary_rings": rings,
                "kind": settlement_name,
                "seat": True,
                "seat_form": seat_form,
                "seat_dist": seat_dist,
                "seat_fort_id": county_to_keep[cid],
            }
            fort_node = fort_node_by_cid.get(cid)
            if fort_node is not None:
                f_blob = fort_node.get("blob") if isinstance(fort_node.get("blob"), dict) else {}
                f_blob["seat_form"] = seat_form
                f_blob["seat_dist"] = seat_dist
                f_blob["seat_town_id"] = settlement_id
                f_blob["envelope"] = {
                    "county_wealth": round(float(mult), 2),
                    "v": CASTLE_ENVELOPE_VERSION,
                }
                fort_node["blob"] = f_blob

            seat_name = self.names.issue(settlement_name, key=f"{site_key}|seat")
            s_node = {"id": settlement_id, "name": seat_name, "type": "Settlement", "x": sx, "y": sy, "elevation": c["elevation"], "local_x": 40.0, "local_y": 50.0, "width": 40.0, "height": 40.0, "z_level": 0, "blob": s_blob, "visual_buildings": bldgs, "visual_roads": roads}
            new_nodes.append(s_node)
            # the county's own base name stands at its castle; the town's own
            # name stands at the town (a landmark by it is "<Town> Inn")
            county_naming["bases"].append((c["name"], [fort_xy[cid]]))
            county_naming["bases"].append((seat_name, [(sx, sy)]))
            new_edges.append({"type": "CONTAINS", "from": cid, "to": settlement_id})
            placed_towns.append({"node": s_node, "cid": cid, "mult": mult, "site": town_kind,
                                 "charter": settlement_name, "elevation": c["elevation"]})

            # Further settlements (Towns)
            county_settlements = [(settlement_id, sx, sy)]
            for s_idx in range(1, num_settlements):
                extra_spt = None
                extra_town_kind = None
                if geo is not None:
                    extra_spt, extra_town_kind = place_siting.site_town(
                        geo, terrain, fort_xy[cid], f"{site_key}|town{s_idx}", road_paths, rivers_in(c),
                        occupied_points, all_forts, False,
                        settlements=[(s_[1], s_[2]) for s_ in county_settlements],
                        area_factor=area_factor)
                if extra_spt is None:
                    break
                extra_sx, extra_sy = extra_spt
                occupied_points.append((extra_sx, extra_sy))

                extra_settlement_id = f"loc_{uuid.uuid4()}"
                # A further town is a TOWN whatever the county's wealth: its map
                # blob is drawn town-sized (1.0), as its tier-3 layout is laid out
                # by its charter's kind and not by the county's mult (WP-D: a rich
                # county's towns were drawn and laid out as cities).
                extra_rings, extra_bldgs, extra_roads, _no_layout = generate_blob_and_buildings(
                    extra_sx, extra_sy, "Settlement", 1.0, river_paths, c.get("shapely_poly"),
                    node_id=extra_settlement_id, is_detailed=False)
                town_feet.append(siting.footprint(extra_sx, extra_sy, "Settlement", extra_rings))

                extra_blob = {
                    "boundary_rings": extra_rings,
                    "kind": "Town",
                    "seat": False,
                }

                extra_name = self.names.issue("Town", key=f"{site_key}|town{s_idx}")
                extra_node = {
                    "id": extra_settlement_id, "name": extra_name, "type": "Settlement",
                    "x": extra_sx, "y": extra_sy, "elevation": c["elevation"],
                    "local_x": 40.0, "local_y": 50.0, "width": 40.0, "height": 40.0,
                    "z_level": 0, "blob": extra_blob, "visual_buildings": extra_bldgs,
                    "visual_roads": extra_roads
                }
                new_nodes.append(extra_node)
                county_naming["bases"].append((extra_name, [(extra_sx, extra_sy)]))
                new_edges.append({"type": "CONTAINS", "from": cid, "to": extra_settlement_id})
                placed_towns.append({"node": extra_node, "cid": cid, "mult": mult, "site": extra_town_kind,
                                     "charter": "Town", "elevation": c["elevation"]})
                county_settlements.append((extra_settlement_id, extra_sx, extra_sy))

            # Spawn Villages -- SITED (settlement-setting epic,
            # place_siting.site_villages): scaled sublinearly by county area
            # (1-5), on a line that exists by now (the Pass 2 roads, a river),
            # else open flat ground; VILLAGE_RING (widened in large counties)
            # from the town; >= 12 apart (12 -> 9 -> 6, then fewer villages);
            # never on a castle; dry. Placed before wilderness points so points
            # never crowd out a village.
            village_ids = []
            base_villages = random.randint(1, 3)
            num_villages = max(
                VILLAGE_MIN,
                min(VILLAGE_MAX, _round_seeded(base_villages * (area_factor ** SETTLE_EXP),
                                               f"{site_key}|village_count")),
            )
            v_sites = []
            if geo is not None:
                v_sites = place_siting.site_villages(
                    geo, terrain, (sx, sy), all_forts, site_key, num_villages,
                    road_paths, rivers_in(c), occupied_points, (),
                    area_factor=area_factor)
            else:
                for _v in range(num_villages):
                    v_sites.append((get_snapped_point(0.5, "ANY"), "fallback"))
            for v, ((vx, vy), v_kind) in enumerate(v_sites):
                vid = f"loc_{uuid.uuid4()}"
                occupied_points.append((vx, vy))

                v_rings, v_bldgs, v_roads, _no_layout = generate_blob_and_buildings(
                    vx, vy, "Village", mult, river_paths, c.get("shapely_poly"),
                    node_id=vid, is_detailed=False)
                town_feet.append(siting.footprint(vx, vy, "Village", v_rings))

                v_blob = {
                    "boundary_rings": v_rings,
                    "kind": "Village",
                }

                # Each village is named for itself -- its own base name, unique
                # in the world (it was "<County> Village", three alike in a
                # county) -- from the registry's crc32-keyed lexicon, no draw
                # from `random`.
                v_name = self.names.issue("Village", key=f"{site_key}|village{v}")
                county_naming["bases"].append((v_name, [(vx, vy)]))
                v_node = {"id": vid, "name": v_name, "type": "Village", "x": vx, "y": vy, "elevation": c["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 25.0, "height": 25.0, "z_level": 0, "blob": v_blob, "visual_buildings": v_bldgs, "visual_roads": v_roads}
                new_nodes.append(v_node)
                new_edges.append({"type": "CONTAINS", "from": cid, "to": vid})
                village_ids.append(vid)
                placed_towns.append({"node": v_node, "cid": cid, "mult": mult, "site": v_kind,
                                     "charter": "Village", "elevation": c["elevation"]})

            all_town_feet.extend(town_feet)

            # Wilderness Nodes -- scaled by county area (Package P1) and sited
            # after settlements and villages so they never crowd out a town.
            wild_nodes_info = []
            wild_spread = siting._between((-WILD_SPREAD, WILD_SPREAD), f"{site_key}|wild_spread")
            num_wild = max(WILD_MIN, int(round(WILD_BASE * (area_factor ** WILD_EXP) + wild_spread)))
            base_biomes = ["Forest", "Plains", "Hills", "Scrubland"]
            geo_biomes = []
            if c["has_river"]: geo_biomes.extend(["Wetlands", "Riverbank"])
            if c["has_mountain"]: geo_biomes.extend(["Foothills", "Mountainside"])
            if c["has_sea"]: geo_biomes.extend(["Coastline", "Beach", "Cliffs"])

            # County Atlas phase 2: a point is SITED by its biome (db/siting.py)
            # -- the biome is drawn first, with the same two draws as ever, and
            # the point follows it: a Beach on the shore, a Riverbank beside the
            # river, Foothills and mines on the mountain side. What the county
            # cannot supply falls back to a base biome. Keyed on the county's
            # name and centre (ids are uuid4, minted afresh on every forge),
            # never on `random`. (`geo` is the county's geo_of, above.)
            for w in range(num_wild):
                wild_id = f"loc_{uuid.uuid4()}"

                if geo_biomes and random.random() < 0.5:
                    biome = random.choice(geo_biomes)
                else:
                    biome = random.choice(base_biomes)
                if c["has_river"] or c["has_sea"]:
                    biome = _wild_water_biome(
                        w,
                        num_wild,
                        c["has_river"],
                        c["has_mountain"],
                        c["has_sea"],
                        base_biomes,
                        site_key,
                    )

                wpt = None
                if geo is not None:
                    biome, wpt = siting.site_wild(geo, biome, f"{site_key}|wild{w}",
                                                  occupied_points, base_biomes)
                wx, wy = wpt if wpt is not None else get_snapped_point(0.0, dry=dry_zone)
                occupied_points.append((wx, wy))

                # The name is "<nearest base> <Biome>", given in the naming pass
                # below (this is the old "<County> <Biome>" until then).
                wild_node = {"id": wild_id, "name": f"{c['name']} {biome}", "type": biome, "x": wx, "y": wy, "elevation": c["elevation"], "is_spacious": True, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0}
                new_nodes.append(wild_node)
                county_naming["points"].append((biome, wild_node))
                new_edges.append({"type": "CONTAINS", "from": cid, "to": wild_id})
                wild_nodes_info.append({"id": wild_id, "biome": biome, "x": wx, "y": wy})

            structs_wild = []
            for w_idx, w_info in enumerate(wild_nodes_info):
                if random.random() < 0.8:
                    biome = w_info["biome"]
                    choices = BIOME_LOCATIONS.get(biome)
                    if choices:
                        struct_name = get_weighted_random(site_rarity.scale_biome_choices(choices))
                        if struct_name == "Ferry Crossing" and settlement_setting.CROSSING_RULE >= 2:
                            # (PLAN_CT2 X1) a ferry stands where a road meets a river too wide to bridge (raised
                            # with the toll houses, below), never on a biome's draw: the draw kept, its result swapped
                            from db import crossings as _cx
                            struct_name = _cx.swap_drawn(site_rarity.scale_biome_choices(choices),
                                                         f"{site_key}|struct{w_idx}")
                        structs_wild.append({"name": struct_name, "parent": w_info["id"],
                                             "w_idx": w_idx,
                                             "key": f"{site_key}|struct{w_idx}|{struct_name}"})

            for s in structs_wild:
                sid = f"loc_{uuid.uuid4()}"
                parent_node = next((n for n in new_nodes if n["id"] == s["parent"]), None)
                lx = parent_node["local_x"] + random.uniform(-5, 5) if parent_node and "local_x" in parent_node else 50.0
                ly = parent_node["local_y"] + random.uniform(-5, 5) if parent_node and "local_y" in parent_node else 50.0
                # County Atlas phase 2: beside its PARENT point, not on the
                # castle at the county centre where every one of these stood.
                if parent_node is not None and geo is not None:
                    stx, sty = siting.site_child_point(geo, (parent_node["x"], parent_node["y"]), s["key"])
                elif parent_node is not None:
                    stx, sty = parent_node["x"], parent_node["y"]
                else:
                    stx, sty = c["x"], c["y"]
                # A landmark is "<nearest base> <Kind>" (the naming pass, below)
                # and stores the kind it IS -- the BIOME_LOCATIONS name, the one
                # its keeper's trade (placeholder_generator.OCCUPATIONS) and its
                # interior (generate_house_interior) and its model on the
                # county map key on, so no reader parses the name any more.
                s_blob = {"kind": s["name"], "charter_subcategory": s["name"]}
                if s["name"] in sites.ECON_KINDS:
                    _stamp_econ_site_flags(
                        s_blob, s["name"], site_key, f"hidden|struct{s['w_idx']}|{s['name']}"
                    )
                struct_node = {"id": sid, "name": f"{c['name']} {s['name']}", "type": "Structure", "x": stx, "y": sty, "elevation": c["elevation"], "local_x": lx, "local_y": ly, "width": 10.0, "height": 10.0, "z_level": 0,
                               "blob": s_blob}
                new_nodes.append(struct_node)
                county_naming["structs"].append((s["name"], struct_node))
                new_edges.append({"type": "CONTAINS", "from": s["parent"], "to": sid})
                if parent_node is not None and geo is not None:
                    all_wild_structs.append((struct_node, (parent_node["x"], parent_node["y"]), s["key"], geo))

            # Spawn Mines
            county_mine = None
            if c["has_mountain"] and random.random() < site_rarity.mine_chance(area_factor):
                mine_types = [
                    ("Iron Mine", 0.1), ("Copper Mine", 0.1), ("Silver Mine", 0.2), ("Gold Mine", 0.4), ("Gemstone Mine", 0.5)
                ]
                mine_choices = [
                    ((m_name, m_boost), site_rarity.ORE_WEIGHTS[m_name.rsplit(" ", 1)[0]])
                    for m_name, m_boost in mine_types
                ]
                mine_name, mine_boost = get_weighted_random(mine_choices)
                mine_id = f"loc_{uuid.uuid4()}"
                # County Atlas phase 2: a mine goes where the hills are -- the
                # county's mountain side, inset 2 -- not anywhere in the polygon.
                mpt = siting.site_mine_point(geo, f"{site_key}|mine", occupied_points) if geo is not None else None
                mx, my = mpt if mpt is not None else get_snapped_point(0.0, dry=dry_zone)
                occupied_points.append((mx, my))
                # The rolled boost was thrown away; kept now as the mine's
                # richness (settlement-setting epic). econ_catalog.seed_industries
                # copies it onto the county's level-0 mine row (scarcity v2.4), where
                # mine_yield_mult and finance_works.render_adders read it.
                # Named "<nearest base> <Ore> Mine" in the naming pass; it is a
                # 'Mine' (blob.kind) of this ore.
                m_ore = mine_name.rsplit(" ", 1)[0]
                m_blob = {"kind": "Mine", "ore": m_ore, "richness": mine_boost}
                _stamp_econ_site_flags(m_blob, f"mine:{m_ore}", site_key, f"hidden|mine|{m_ore}")
                county_mine = {"id": mine_id, "name": f"{c['name']} {mine_name}", "type": "Mine", "x": mx, "y": my, "elevation": c["elevation"], "local_x": 50.0, "local_y": 50.0, "width": 20.0, "height": 20.0, "z_level": 0,
                               "blob": m_blob}
                new_nodes.append(county_mine)
                county_naming["mine"] = (mine_name, county_mine)
                new_edges.append({"type": "CONTAINS", "from": cid, "to": mine_id})
                if geo is not None and siting.keep_mine_out_of_towns(
                        geo, all_town_feet + castle_feet, county_mine, f"{site_key}|mine", occupied_points):
                    siting_resited[1] += 1

            # Spawn Inns
            if cid in counties_with_roads and random.random() < 0.6:
                inn_id = f"loc_{uuid.uuid4()}"
                ix, iy = get_snapped_point(1.0, "ROAD")
                occupied_points.append((ix, iy))
                # "<nearest base> Inn" (the naming pass); blob.kind is 'Inn'.
                inn_node = {
                    "id": inn_id, "name": f"{c['name']} Inn", "type": "Traveler's Inn",
                    "x": ix, "y": iy, "elevation": c["elevation"],
                    "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0, "z_level": 0,
                    "blob": {"kind": "Inn"}
                }
                new_nodes.append(inn_node)
                county_naming["inn"] = inn_node
                # County Atlas phase 2: an inn stands IN its county, as the
                # mine does. It was minted with no CONTAINS edge at all.
                new_edges.append({"type": "CONTAINS", "from": cid, "to": inn_id})

            # ========================================================
            # LOCAL COUNTY ROAD GENERATION
            # ========================================================
            # 1. Helper to detect if a point is already snapped to the King's Road
            def is_on_road(px, py, paths, threshold=0.01):
                for path in paths:
                    for rx, ry in path:
                        if math.hypot(px - rx, py - ry) < threshold:
                            return True
                return False

            local_pois = []

            # Seat Settlement and Keep/Castle first (the primary pair), followed
            # by any extra settlements -- all priority 0.
            seat_id, seat_x, seat_y = county_settlements[0]
            local_pois.append({
                "id": seat_id,
                "x": seat_x,
                "y": seat_y,
                "type": "Settlement",
                "priority": 0
            })
            local_pois.append({
                "id": county_to_keep[cid],
                "x": fort_xy[cid][0],
                "y": fort_xy[cid][1],
                "type": "Fortification",
                "priority": 0
            })
            for s_id, s_x, s_y in county_settlements[1:]:
                local_pois.append({
                    "id": s_id,
                    "x": s_x,
                    "y": s_y,
                    "type": "Settlement",
                    "priority": 0
                })

            # Villages
            for vid in village_ids:
                v_node = next((n for n in new_nodes if n["id"] == vid), None)
                if v_node:
                    local_pois.append({
                        "id": vid,
                        "x": v_node["x"],
                        "y": v_node["y"],
                        "type": "Village",
                        "priority": 1
                    })

            # Mines — the county's own (created this iteration, if any); the
            # old any()-scan over all nodes×edges could only ever find it.
            if county_mine is not None:
                local_pois.append({
                    "id": county_mine["id"],
                    "x": county_mine["x"],
                    "y": county_mine["y"],
                    "type": "Mine",
                    "priority": 3
                })

            # Wilderness POIs
            for w in wild_nodes_info:
                local_pois.append({
                    "id": w["id"],
                    "x": w["x"],
                    "y": w["y"],
                    "type": w["biome"],
                    "priority": 4
                })

            allowed_county_poly = c.get("shapely_poly").buffer(0.5) if c.get("shapely_poly") else None

            # Grow the local road network
            connected = []
            unconnected = []
            county_roads = []

            for p in local_pois:
                if is_on_road(p["x"], p["y"], road_paths):
                    connected.append(p)
                else:
                    unconnected.append(p)

            keep_id = county_to_keep[cid]
            seat_keep_pair = {seat_id, keep_id}

            def _anchor_road_offset(p_a, p_b):
                if seat_form in ("joined", "citadel") and {p_a["id"], p_b["id"]} == seat_keep_pair:
                    d_ab = math.hypot(p_a["x"] - p_b["x"], p_a["y"] - p_b["y"])
                    return min(4.0, SEAT_ROAD_OFFSET_CAP * d_ab)
                return 4.0

            # If Settlement & Fortification aren't on road, and not already connected, connect them
            sf_connected = [p for p in connected if p["priority"] == 0]
            sf_unconnected = [p for p in unconnected if p["priority"] == 0]

            # Ensure all primary anchors (Seat, Castle, and extra Settlements) join connected
            for p in sf_unconnected:
                unconnected.remove(p)

            seat_keep_linked = False
            for p in sf_unconnected:
                if not sf_connected:
                    sf_connected.append(p)
                    connected.append(p)
                    continue
                partner = None
                if p["id"] == seat_id:
                    partner = next((q for q in sf_connected if q["id"] == keep_id), None)
                elif p["id"] == keep_id:
                    partner = next((q for q in sf_connected if q["id"] == seat_id), None)
                target = partner if partner is not None else min(
                    sf_connected, key=lambda c_poi: math.hypot(p["x"] - c_poi["x"], p["y"] - c_poi["y"])
                )
                off = _anchor_road_offset(p, target)
                road_path = generate_curved_path(p["x"], p["y"], target["x"], target["y"], offset=off, allowed_poly=allowed_county_poly)
                new_edges.append({
                    "type": "HAS_ROAD",
                    "from": p["id"],
                    "to": target["id"],
                    "travel_cost": 1,
                    "path": json.dumps(road_path)
                })
                new_edges.append({
                    "type": "HAS_ROAD",
                    "from": target["id"],
                    "to": p["id"],
                    "travel_cost": 1,
                    "path": json.dumps(road_path[::-1])
                })
                sf_connected.append(p)
                connected.append(p)
                if {p["id"], target["id"]} == seat_keep_pair:
                    seat_keep_linked = True
                    if seat_form == "separate":
                        county_roads.append({"from": p["id"], "to": target["id"], "path": road_path})
                else:
                    county_roads.append({"from": p["id"], "to": target["id"], "path": road_path})

            if not seat_keep_linked and seat_form in ("joined", "citadel"):
                seat_poi = local_pois[0]
                keep_poi = local_pois[1]
                off = _anchor_road_offset(seat_poi, keep_poi)
                road_path = generate_curved_path(seat_poi["x"], seat_poi["y"], keep_poi["x"], keep_poi["y"],
                                                 offset=off, allowed_poly=allowed_county_poly)
                new_edges.append({
                    "type": "HAS_ROAD",
                    "from": seat_poi["id"],
                    "to": keep_poi["id"],
                    "travel_cost": 1,
                    "path": json.dumps(road_path)
                })
                new_edges.append({
                    "type": "HAS_ROAD",
                    "from": keep_poi["id"],
                    "to": seat_poi["id"],
                    "travel_cost": 1,
                    "path": json.dumps(road_path[::-1])
                })

            # Sort other POIs by priority (Villages first, then Mines, then Wilderness)
            unconnected.sort(key=lambda p: p["priority"])

            for p in unconnected:
                if not connected:
                    connected.append(p)
                    continue

                # Find the closest connected POI center
                best_center_target = min(connected, key=lambda c_poi: math.hypot(p["x"] - c_poi["x"], p["y"] - c_poi["y"]))
                d_center = math.hypot(p["x"] - best_center_target["x"], p["y"] - best_center_target["y"])
                
                # Find the closest vertex on any already generated road path
                best_road = None
                best_vertex_idx = -1
                min_road_dist = float('inf')
                
                for r in county_roads:
                    path = r["path"]
                    for idx, pt in enumerate(path):
                        d = math.hypot(p["x"] - pt[0], p["y"] - pt[1])
                        if d < min_road_dist:
                            min_road_dist = d
                            best_road = r
                            best_vertex_idx = idx
                
                # Check if we should fork (i.e. if the road is closer than any POI center)
                # We enforce that the road has at least 5 vertices and the fork point is not extremely close to the ends
                # (so we don't fork right at the gates of the town/castle, which would look redundant)
                should_fork = False
                if best_road and min_road_dist < d_center:
                    path_len = len(best_road["path"])
                    if path_len >= 5 and 2 <= best_vertex_idx <= path_len - 3:
                        should_fork = True
                        
                if should_fork:
                    path = best_road["path"]
                    rx, ry = path[best_vertex_idx]
                    path_len = len(path)
                    
                    # Connect to whichever endpoint is closer along the road vertices
                    if best_vertex_idx < path_len // 2:
                        target_node_id = best_road["from"]
                        branch = generate_curved_path(p["x"], p["y"], rx, ry, offset=3.0, allowed_poly=allowed_county_poly)
                        rest = path[best_vertex_idx-1::-1] if best_vertex_idx > 0 else []
                        road_path = branch + rest
                    else:
                        target_node_id = best_road["to"]
                        branch = generate_curved_path(p["x"], p["y"], rx, ry, offset=3.0, allowed_poly=allowed_county_poly)
                        rest = path[best_vertex_idx+1:] if best_vertex_idx < path_len - 1 else []
                        road_path = branch + rest
                        
                    cost = 1 if p["priority"] <= 2 else 2
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": p["id"],
                        "to": target_node_id,
                        "travel_cost": cost,
                        "path": json.dumps(road_path)
                    })
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": target_node_id,
                        "to": p["id"],
                        "travel_cost": cost,
                        "path": json.dumps(road_path[::-1])
                    })
                    
                    connected.append(p)
                    county_roads.append({"from": p["id"], "to": target_node_id, "path": road_path})
                else:
                    # Connect directly to the closest POI center
                    road_path = generate_curved_path(p["x"], p["y"], best_center_target["x"], best_center_target["y"], offset=4.0, allowed_poly=allowed_county_poly)
                    cost = 1 if p["priority"] <= 2 else 2
                    
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": p["id"],
                        "to": best_center_target["id"],
                        "travel_cost": cost,
                        "path": json.dumps(road_path)
                    })
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": best_center_target["id"],
                        "to": p["id"],
                        "travel_cost": cost,
                        "path": json.dumps(road_path[::-1])
                    })
                    
                    connected.append(p)
                    county_roads.append({"from": p["id"], "to": best_center_target["id"], "path": road_path})

            all_county_pois[cid] = local_pois
            county_site_ctx[cid] = {
                "site_key": site_key,
                "geo": geo,
                "occupied": occupied_points,
                "wild_nodes_info": wild_nodes_info,
                "wild_with_struct": {s["parent"] for s in structs_wild},
                "county_mine": county_mine,
                "local_pois": local_pois,
                "allowed_county_poly": allowed_county_poly,
            }

        # The structures, once every county's footprints are known: a town's disk
        # or a castle's can reach over a county border, so this is not a county's
        # own pass. No `random` draw; nothing has read a structure's x/y yet (the
        # roads use the wilderness POINTS, the border roads the all_county_pois).
        siting_resited[0] = siting.keep_structs_out_of_towns(all_wild_structs, all_town_feet + castle_feet)
        print(f"[siting] {siting_resited[0]} wilderness structure(s) and {siting_resited[1]} mine(s) "
              f"moved out of a town's, village's or castle's footprint")

        # Connect bordering counties that do not have any overworld road connecting them.
        # The road must stay on LAND. Two counties that BORDER may touch only at
        # a corner across a strait, or share a coast around a bay, and the old
        # straight chord between their two nearest POIs then ran over open sea:
        # the planned route from Wraithmoor to Valisle rode its yellow band
        # across the water (Wraithmoor Cliffs to Moorbeck Coastline, 24 units
        # wet). The third-party trespass test never caught it because the sea
        # is nobody's county. Every candidate is now checked against the land
        # (every county and mountain) and the nearest POI pair whose road stays
        # ashore wins. When the nearest pair already stays ashore the road is
        # drawn from the same number of random draws as before.
        #
        # "Ashore" is judged against the land ERODED by BORDER_ROAD_COAST, not
        # the raw polygons: export_terrain blurs the land mask (sigma 1.5) and
        # sinks everything past it, so the drawn coast sits about a unit and a
        # half inside the polygon edge, and a road that hugged the polygon
        # coast, or crossed where two counties touch only at a drowned corner,
        # still rode over painted water. A POI may stand right on the coast,
        # so the first and last BORDER_ROAD_STUB units of a road are exempt.
        #
        # A pair with no dry road is left unjoined -- unless that would cut a
        # county off from the rest of the road network it was part of before
        # this rule, in which case its least-wet road is kept and named in the
        # log (a real ferry or ford would be the proper answer there).
        county_ids = {c["id"] for c in counties}
        border_roads_count = 0
        border_roads_refused = {}   # pair -> (u, v, least-wet (wet, p1, p2, path) or None)
        BORDER_ROAD_TRIES = 16
        BORDER_ROAD_COAST = 1.5     # map units of polygon edge the terrain drowns
        BORDER_ROAD_STUB = 3.0      # map units at each end a coastal POI may use
        BORDER_ROAD_WET_TOL = 0.5   # map units of water a whole road may touch
        from shapely.geometry import LineString, Point
        from shapely.ops import nearest_points
        land_core = None
        try:
            land_core = unary_union([
                n["shapely_poly"].buffer(0) for n in self.nodes
                if n["type"] in ("County", "Mountain") and n.get("shapely_poly") is not None
            ]).buffer(-BORDER_ROAD_COAST)
            if land_core.is_empty:
                land_core = None
        except Exception:
            land_core = None

        def _wet(pts):
            """Length of the road off the eroded land, its end stubs exempt."""
            if land_core is None:
                return 0.0
            try:
                off = LineString(pts).difference(land_core)
                for end in (pts[0], pts[-1]):
                    off = off.difference(Point(end).buffer(BORDER_ROAD_STUB))
                return off.length
            except Exception:
                return 0.0

        def _add_border_road(p1, p2, road_path, pair):
            new_edges.append({
                "type": "HAS_ROAD",
                "from": p1["id"],
                "to": p2["id"],
                "travel_cost": 2,
                "path": json.dumps(road_path)
            })
            new_edges.append({
                "type": "HAS_ROAD",
                "from": p2["id"],
                "to": p1["id"],
                "travel_cost": 2,
                "path": json.dumps(road_path[::-1])
            })
            overworld_connected_pairs.add(pair)

        for e in self.edges:
            if e["type"] == "BORDERS":
                u, v = e["from"], e["to"]
                if u in county_ids and v in county_ids:
                    pair = (u, v) if _ord[u] < _ord[v] else (v, u)
                    if pair not in overworld_connected_pairs and pair not in border_roads_refused:
                        pois_u = all_county_pois.get(u, [])
                        pois_v = all_county_pois.get(v, [])
                        if pois_u and pois_v:
                            nu = node_by_id[u]
                            nv = node_by_id[v]
                            u_poly = nu.get("shapely_poly")
                            v_poly = nv.get("shapely_poly")

                            # Nearest pair first (a stable sort keeps the old
                            # tie-break), then the next nearest while the road
                            # between them would cross water.
                            candidates = sorted(
                                ((math.hypot(p1["x"] - p2["x"], p1["y"] - p2["y"]), i1, i2)
                                 for i1, p1 in enumerate(pois_u) for i2, p2 in enumerate(pois_v)),
                                key=lambda t: t[0])[:BORDER_ROAD_TRIES]

                            best_p1 = best_p2 = road_path = None
                            least_wet = None
                            for _d, i1, i2 in candidates:
                                p1, p2 = pois_u[i1], pois_v[i2]
                                # Check for trespass on third-party county territory
                                trespasses = False
                                road_line = LineString([(p1["x"], p1["y"]), (p2["x"], p2["y"])])

                                for c_node in counties:
                                    if c_node["id"] != u and c_node["id"] != v:
                                        poly = c_node.get("shapely_poly")
                                        if poly and road_line.intersects(poly):
                                            inter = road_line.intersection(poly)
                                            if inter.length > 0.1:
                                                trespasses = True
                                                break

                                # A chord that leaves the land goes through
                                # their shared border as a trespass does,
                                # never straight over the sea.
                                if trespasses or _wet(list(road_line.coords)) > BORDER_ROAD_WET_TOL:
                                    # Route through the closest point on the shared boundary
                                    # that is solid ground: a border that meets
                                    # only on the drowned fringe offers no crossing.
                                    crossing_x, crossing_y = None, None
                                    if u_poly and v_poly:
                                        try:
                                            shared_boundary = u_poly.intersection(v_poly)
                                            if land_core is not None:
                                                shared_boundary = shared_boundary.intersection(land_core)
                                            if not shared_boundary.is_empty:
                                                mid_pt = Point((p1["x"] + p2["x"])/2.0, (p1["y"] + p2["y"])/2.0)
                                                pt_border, _ = nearest_points(shared_boundary, mid_pt)
                                                crossing_x, crossing_y = pt_border.x, pt_border.y
                                        except:
                                            pass

                                    if crossing_x is None or crossing_y is None:
                                        if land_core is not None:
                                            continue  # no dry crossing for this pair
                                        # Fallback to shared border midpoint
                                        crossing_x, crossing_y = get_shared_border_midpoint(nu, nv)

                                    path1 = generate_curved_path(p1["x"], p1["y"], crossing_x, crossing_y, offset=2.0, allowed_poly=land_core)
                                    path2 = generate_curved_path(crossing_x, crossing_y, p2["x"], p2["y"], offset=2.0, allowed_poly=land_core)
                                    cand_path = path1[:-1] + path2
                                else:
                                    # Direct path between POIs
                                    cand_path = generate_curved_path(p1["x"], p1["y"], p2["x"], p2["y"], offset=4.0, allowed_poly=land_core)

                                wet = _wet(cand_path)
                                if wet <= BORDER_ROAD_WET_TOL:
                                    best_p1, best_p2, road_path = p1, p2, cand_path
                                    break
                                if least_wet is None or wet < least_wet[0]:
                                    least_wet = (wet, p1, p2, cand_path)

                            if road_path is None:
                                border_roads_refused[pair] = (u, v, least_wet)
                                continue

                            if best_p1 and best_p2:
                                _add_border_road(best_p1, best_p2, road_path, pair)
                                border_roads_count += 1

        if border_roads_refused:
            # Would leaving these pairs unjoined split the network the old
            # rule built? Join counties through every overworld link that
            # stands (intra-county roads already join a county's own POIs),
            # then keep, least wet first, only the water roads that still
            # join two otherwise separate pieces.
            county_root = {}

            def _root(c):
                county_root.setdefault(c, c)
                while county_root[c] != c:
                    county_root[c] = county_root[county_root[c]]
                    c = county_root[c]
                return c

            for a, b in overworld_connected_pairs:
                county_root[_root(a)] = _root(b)
            kept, refused = [], []
            ordered = sorted(border_roads_refused.items(),
                             key=lambda kv: (kv[1][2][0] if kv[1][2] else float("inf")))
            for pair, (u, v, least_wet) in ordered:
                name = f"{node_by_id[u].get('name')}|{node_by_id[v].get('name')}"
                if _root(u) == _root(v):
                    refused.append(name)
                    continue
                if least_wet is not None:
                    _wet_len, p1, p2, cand_path = least_wet
                else:
                    # Every candidate lacked a dry crossing: the old nearest-pair chord.
                    _d, i1, i2 = min(
                        ((math.hypot(q1["x"] - q2["x"], q1["y"] - q2["y"]), i1, i2)
                         for i1, q1 in enumerate(all_county_pois[u])
                         for i2, q2 in enumerate(all_county_pois[v])),
                        key=lambda t: t[0])
                    p1, p2 = all_county_pois[u][i1], all_county_pois[v][i2]
                    cand_path = generate_curved_path(p1["x"], p1["y"], p2["x"], p2["y"], offset=4.0)
                _add_border_road(p1, p2, cand_path, pair)
                border_roads_count += 1
                county_root[_root(u)] = _root(v)
                kept.append(name)
            if refused:
                print(f"[roads] {len(refused)} bordering county pair(s) left without a border road, "
                      f"every road between them crossed water: {', '.join(sorted(refused))}")
            if kept:
                print(f"[roads] {len(kept)} water-crossing border road(s) KEPT, the only link "
                      f"between their two pieces of the network: {', '.join(kept)}")

        # Promote the seats of rich counties. Indexed by CONTAINS edge first —
        # the old any()-scan was O(counties x nodes x edges) and dominated
        # big-map generation for no reason.
        self._report("Charters for the great cities", 0.97)
        county_ids = {c["id"] for c in counties if c.get("wealth_mult", 1.0) >= 2.0}
        contained_by = {}
        for e in new_edges:
            if e["type"] == "CONTAINS" and e["from"] in county_ids:
                contained_by.setdefault(e["to"], e["from"])
        # Decided by the place's TYPE and its stored kind (not by a "Town" or
        # "Keep" found anywhere in its name); the name keeps its county and
        # swaps its last word, and the kind and the registry follow.
        def _promote(n, old, new):
            blob = n.get("blob") if isinstance(n.get("blob"), dict) else None
            if blob is not None:
                if blob.get("kind") != old:
                    return
            elif not n["name"].endswith(f" {old}"):
                return                    # no kind and no suffix: not ours to promote
            was = n["name"]
            if n["type"] == "Settlement":
                # a town has a name of its own now: only its stored kind changes
                # (an old-form "<County> Town" still has its last word swapped)
                if was.endswith(f" {old}"):
                    n["name"] = was[: -len(old)] + new
            else:
                n["name"] = was[: -len(old)] + new if was.endswith(f" {old}") else was.replace(old, new)
            if blob is not None:
                blob["kind"] = new
            if n["name"] != was:
                self.names.release(was)
                self.names.reserve(n["name"])

        for n in new_nodes:
            if n["id"] not in contained_by:
                continue
            if n["type"] == "Settlement" and (n.get("blob", {}).get("seat", True) if isinstance(n.get("blob"), dict) else True):
                _promote(n, "Town", "City")
            elif n["type"] == "Fortification":
                _promote(n, "Keep", "Castle")

        # Toll houses (Atlas epic, phase 4): at some bridges and on the King's
        # Road where it crosses a duchy or kingdom border — every road and
        # river exists by now. db/tolls.py plans them from crc32 keys alone,
        # so no draw from `random` moves anywhere in the forge. Each stands
        # in a Crossing node under its county (County -> Crossing -> house,
        # the pass gate's shape), with its rate and road edge on its blob.
        from db import tolls as _tolls
        self._report("Raising the toll houses", 0.98)
        node_county = {}
        for e in new_edges:
            if e["type"] == "CONTAINS" and e["from"] in county_id_set:
                node_county.setdefault(e["to"], e["from"])
        toll_node_type = {n["id"]: n["type"] for n in self.nodes}
        toll_node_type.update({n["id"]: n["type"] for n in new_nodes})
        _toll_tokens = {n["id"]: f"{n.get('x', 0.0):.2f},{n.get('y', 0.0):.2f}" for n in self.nodes + new_nodes}
        # (PLAN_CT2 X1) the one crossing rule: the river's width where each road meets it says what stands there
        _x_rivers = settlement_setting.Rivers([e for e in self.edges if e["type"] == "HAS_RIVER"])
        toll_nodes, toll_edges = _tolls.plan_toll_sites(
            [e for e in new_edges if e["type"] == "HAS_ROAD"],
            [e["path"] for e in self.edges if e["type"] == "HAS_RIVER" and e.get("path")],
            [{"id": c["id"], "name": c["name"], "wealth": c.get("wealth_mult", 1.0),
              "polygon": c.get("shapely_poly"), "elevation": c.get("elevation", 0.0)}
             for c in counties],
            node_county, toll_node_type, county_to_duchy, duchy_to_kingdom,
            registry=self.names, tokens=_toll_tokens,
            river_net=_x_rivers, crossing_rule=settlement_setting.CROSSING_RULE)
        new_nodes.extend(toll_nodes)
        new_edges.extend(toll_edges)
        _houses = [n for n in toll_nodes if n["type"] == "Structure"]
        _bridges = sum(1 for n in _houses if n["blob"]["toll"]["kind"] == "bridge")
        _ferries = sum(1 for n in _houses if n["blob"]["toll"]["kind"] == "ferry")
        print(f"[tolls] {len(_houses)} toll house(s): {_bridges} at bridges, {_ferries} at ferries, "
              f"{len(_houses) - _bridges - _ferries} on the King's Road marches; rates "
              f"{sorted(n['blob']['toll']['per_head'] for n in _houses)}")
        if settlement_setting.CROSSING_RULE >= 2:
            # (X1) THE FERRY CROSSINGS: where a local road meets a river too wide to bridge, a landing on a
            # Riverbank point of its own (its scene setting is forged below like every point's), the river's own
            # width and flow on the landmark's blob for its scene (wild_map). crc32-keyed, no `random` draw.
            from db import crossings as _cx
            _x_roads = settlement_setting.Roads([e for e in new_edges if e["type"] == "HAS_ROAD"],
                                                toll_node_type, node_county)
            _x_found = _cx.world_crossings(_x_roads, _x_rivers)
            _x_feet = [f_ for f_ in all_town_feet + castle_feet if f_ is not None and not f_.is_empty]
            _x_cpoly = [(c["id"], c.get("shapely_poly")) for c in counties]

            def _x_dry(x_, y_):
                # a landing keeps out of the water's margin like every wilderness point (siting.WATER_INSET)
                p_ = Point(x_, y_)
                for ci_, cp_ in _x_cpoly:
                    if cp_ is not None and cp_.contains(p_):
                        g_ = geo_of(next(c for c in counties if c["id"] == ci_))
                        return g_ is None or g_.is_dry(p_)
                return True

            _x_sites = _cx.ferry_sites(_x_found, _x_roads, _x_rivers, _toll_tokens,
                                       unary_union(_x_feet) if _x_feet else None, dry=_x_dry)
            for fs in _x_sites:
                cid = next((ci for ci, cp in _x_cpoly if cp is not None and cp.contains(Point(fs["x"], fs["y"]))),
                           node_county.get(fs["edge"][0]))
                if cid not in naming:
                    continue
                pid = f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, 'sovereign/ferry-point|' + fs['key'])}"
                fid = f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, 'sovereign/ferry|' + fs['key'])}"
                _cn = next(c for c in counties if c["id"] == cid)
                pnode = {"id": pid, "name": f"{_cn['name']} Riverbank", "type": "Riverbank", "x": fs["x"],
                         "y": fs["y"], "elevation": _cn.get("elevation", 0.0), "is_spacious": True, "local_x": 50.0,
                         "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0}
                fnode = {"id": fid, "name": f"{_cn['name']} Ferry Crossing", "type": "Structure", "x": fs["x"],
                         "y": fs["y"], "elevation": _cn.get("elevation", 0.0), "local_x": 50.0, "local_y": 50.0,
                         "width": 10.0, "height": 10.0, "z_level": 0,
                         "blob": {"kind": "Ferry Crossing", "charter_subcategory": "Ferry Crossing",
                                  "angle": fs["angle"],
                                  "crossing": {"rule": int(settlement_setting.CROSSING_RULE), "kind": "ferry",
                                               "width_m": fs["width_m"], "flow_deg": fs["flow"],
                                               "edge": fs["edge"]}}}
                new_nodes.extend([pnode, fnode])
                new_edges.append({"type": "CONTAINS", "from": cid, "to": pid})
                new_edges.append({"type": "CONTAINS", "from": pid, "to": fid})
                naming[cid]["points"].append(("Riverbank", pnode))
                naming[cid]["structs"].append(("Ferry Crossing", fnode))
            print(f"[crossings] {len(_x_found)} road x river crossings: "
                  + ", ".join(f"{k} {sum(1 for c in _x_found if c['kind'] == k)}" for k in _cx.KINDS)
                  + f"; {len(_x_sites)} Ferry Crossing landing(s) raised")

        # ========================================================
        # THE DERIVED NAMES (db/place_names.py)
        # ========================================================
        # Every place now stands where it will (the structures and the mines
        # are re-sited, the villages named), so each wilderness point, landmark,
        # mine and inn is "<nearest base name> <Kind>": the county's own name
        # (at its town and its castle) or a village's, whichever stands nearest
        # IN ITS COUNTY; on a collision the next-nearest; only when all of them
        # are taken a plain qualifier (North/South/East/West/Upper/...). Every
        # name ends with the place's canonical kind. The toll houses' names are
        # already claimed (above), so they never give way to these. crc32-keyed,
        # no draw from `random`.
        self._report("Naming the wild places", 0.984)
        for c in counties:
            cn = naming.get(c["id"])
            if not cn:
                continue
            nkey = f"{siting.county_key(c['name'], c['x'], c['y'])}|name"

            def _bases_near(x, y, cn=cn):
                out = []
                for bname, pts in cn["bases"]:
                    d, px, py = min((math.hypot(x - qx, y - qy), qx, qy) for qx, qy in pts)
                    out.append((d, bname, px, py))
                out.sort()
                return [(bname, px, py) for _d, bname, px, py in out]

            for i, (biome, node) in enumerate(cn["points"]):
                node["name"] = self.names.derive(_bases_near(node["x"], node["y"]), biome,
                                                 f"{nkey}|point{i}", (node["x"], node["y"]))
            for i, (kind, node) in enumerate(cn["structs"]):
                node["name"] = self.names.derive(_bases_near(node["x"], node["y"]), kind,
                                                 f"{nkey}|struct{i}", (node["x"], node["y"]))
            if cn["mine"] is not None:
                mine_kind, node = cn["mine"]
                node["name"] = self.names.derive(_bases_near(node["x"], node["y"]), mine_kind,
                                                 f"{nkey}|mine", (node["x"], node["y"]))
            if cn["inn"] is not None:
                node = cn["inn"]
                node["name"] = self.names.derive(_bases_near(node["x"], node["y"]), "Inn",
                                                 f"{nkey}|inn", (node["x"], node["y"]))
        _ps = self.names.stats
        print(f"[names] {len(self.names)} place names in the world; this pass issued {_ps['bases']} village "
              f"names ({_ps['scanned']} needed a lexicon scan) and derived {_ps['derived']} "
              f"({_ps['next_nearest']} took a next-nearest base, {_ps['qualified']} a qualifier, "
              f"{_ps['numeral']} a numeral)")

        # ========================================================
        # THE SETTING (settlement-setting epic, db/settlement_setting.py)
        # ========================================================
        # Every road, river and wilderness point now exists, so each town and
        # village gets its setting record -- the coast, the river, the ground,
        # the woods, the mountains (topographic) and the roads that reach its
        # map with the King's Road status DERIVED from them (network) -- and the
        # five has_* flags every old reader keeps reading are derived from it.
        # This is before every reader of those flags at forge time: the active
        # county's charters and tier-3 layouts, below. No `random` draw.
        self._report("Reading the lie of the land", 0.985)
        rivers_net = settlement_setting.Rivers([e for e in self.edges if e["type"] == "HAS_RIVER"])
        woods = settlement_setting.Woods([(n["x"], n["y"], n["type"]) for n in new_nodes
                                          if n["type"] in settlement_setting.WOODS_POINTS])
        from shapely.strtree import STRtree as _STRtree
        mountain_polys = [n["shapely_poly"] for n in self.nodes
                          if n["type"] == "Mountain" and n.get("shapely_poly") is not None]
        mountain_tree = _STRtree(mountain_polys) if mountain_polys else None
        water = terrain if terrain is not None else settlement_setting.VectorWater(
            [p for _i, p in land_items],
            [n["shapely_poly"] for n in self.nodes if n["type"] == "Lake" and n.get("shapely_poly") is not None])
        coast_points = [(n["x"], n["y"], n["type"]) for n in new_nodes if n["type"] in ("Cliffs", "Beach")]

        _placed_topo = []
        _setts_by_cid = {}
        _county_by_cid = {c["id"]: c for c in counties}
        for entry in placed_towns:
            n = entry["node"]
            kind = n["blob"].get("kind")
            rad_mult = (2.0 if kind == "City" else 1.0) if kind in ("City", "Town") else entry["mult"]
            rad = settlement_setting.map_radius(n["type"], rad_mult, n["x"], n["y"])
            _seat = bool(n["blob"].get("seat"))
            st = settlement_setting.topographic_setting(
                n["x"], n["y"], rad, water, terrain, rivers_net, woods, mountain_tree, mountain_polys,
                coast_points, v2=True)
            st["site"] = entry["site"]
            st["seat"] = _seat
            # P4a: a joined or citadel seat town carries its real castle into its plan (the
            # stored record, so the lazy path draws the same town)
            _cs = settlement_setting.castle_setting(
                n["blob"], n["x"], n["y"], fort_node_by_cid.get(entry["cid"]),
                _county_by_cid.get(entry["cid"]),
                player_seat=entry["cid"] in self.active_counties) if _seat else None
            if _cs is not None:
                st["castle"] = _cs
                _fnode = fort_node_by_cid.get(entry["cid"])
                # (PLAN_CT D9) a rule-2 seat gets its pre-joint after plan_v2 (castle_fit.forge_stamp), not the square
                if 0 < int(_cs.get("fit_rule") or 0) < 2 and isinstance(_fnode, dict) and isinstance(_fnode.get("blob"), dict):
                    _fnode["blob"]["town_fit_pre"] = _town_fit_pre(_cs, n["id"])
            n["blob"].update(settlement_setting.legacy_flags(st))
            n["blob"]["setting"] = st
            _placed_topo.append((entry, rad, _seat, st))
            _setts_by_cid.setdefault(entry["cid"], []).append(n)

        # ========================================================
        # BOG IRON AND HILL VEINS AS REAL SITES (Package P1, Phase C2)
        # ========================================================
        # Same county eligibility and chances (0.70 bog, elif 0.35 vein) as
        # econ_catalog.seed_industries used to roll by hash, rolled here via
        # _forge_site_roll after all existing `random` draws have completed.
        _new_node_by_id = {n["id"]: n for n in new_nodes}
        _all_feet_list = [f for f in (all_town_feet + castle_feet) if f is not None and not f.is_empty]
        _avoid_feet = unary_union(_all_feet_list) if _all_feet_list else None
        _avoid_tight = _avoid_feet.buffer(-0.9) if _avoid_feet is not None else None

        def _bases_near_for(cn, x, y):
            out = []
            for bname, pts in cn["bases"]:
                d, px, py = min((math.hypot(x - qx, y - qy), qx, qy) for qx, qy in pts)
                out.append((d, bname, px, py))
            out.sort()
            return [(bname, px, py) for _d, bname, px, py in out]

        for c in counties:
            cid = c["id"]
            ctx = county_site_ctx.get(cid)
            if not ctx:
                continue
            cm = ctx["county_mine"]
            if cm is not None and (cm.get("blob") or {}).get("ore") in ("Iron", "Copper"):
                continue
            c_setts = _setts_by_cid.get(cid, ())
            river_elig = any(bool((s.get("blob") or {}).get("has_river")) for s in c_setts)
            hill_elig = any(
                bool((s.get("blob") or {}).get("has_mountain"))
                or bool(((s.get("blob") or {}).get("setting") or {}).get("on_hills"))
                for s in c_setts
            )
            site_key = ctx["site_key"]
            geo = ctx["geo"]
            cn = naming.get(cid)
            nkey = f"{site_key}|name"

            spawn_bog = False
            spawn_vein = False
            if river_elig and _forge_site_roll(site_key, "bog_spawn") < site_rarity.BOG_IRON_CHANCE:
                spawn_bog = True
            elif hill_elig and _forge_site_roll(site_key, "vein_spawn") < site_rarity.VEIN_IRON_CHANCE:
                spawn_vein = True

            if spawn_bog and ctx["wild_nodes_info"]:
                wild_list = ctx["wild_nodes_info"]
                rw_pts = [
                    (idx, w) for idx, w in enumerate(wild_list)
                    if w["biome"] in ("Riverbank", "Wetlands")
                ]
                if rw_pts:
                    free_rw = [(idx, w) for idx, w in rw_pts if w["id"] not in ctx["wild_with_struct"]]
                    pool = free_rw if free_rw else rw_pts
                    pick_i = int(_forge_site_roll(site_key, "bog_parent") * len(pool)) % len(pool)
                    w_idx_chosen, parent_w = pool[pick_i]
                else:
                    # County has no Riverbank/Wetlands wilderness point: place under
                    # the county's wilderness point nearest to any river polyline.
                    def _river_dist_key(item):
                        idx, w = item
                        pt_w = Point(w["x"], w["y"])
                        d_r = min(
                            (it["line"].distance(pt_w) for it in rivers_net.items),
                            default=float("inf"),
                        )
                        return (d_r, idx)

                    w_idx_chosen, parent_w = min(enumerate(wild_list), key=_river_dist_key)

                parent_node = _new_node_by_id.get(parent_w["id"])
                base_lx = parent_node["local_x"] if parent_node and "local_x" in parent_node else 50.0
                base_ly = parent_node["local_y"] if parent_node and "local_y" in parent_node else 50.0
                lx = base_lx + (_forge_site_roll(site_key, "bog_lx") * 10.0 - 5.0)
                ly = base_ly + (_forge_site_roll(site_key, "bog_ly") * 10.0 - 5.0)
                bog_key = f"{site_key}|iron_bog|{w_idx_chosen}"
                if parent_node is not None and geo is not None:
                    stx, sty = siting.site_child_point(geo, (parent_node["x"], parent_node["y"]), bog_key)
                elif parent_node is not None:
                    stx, sty = parent_node["x"], parent_node["y"]
                else:
                    stx, sty = c["x"], c["y"]

                bog_blob = {"kind": "Iron Bog", "charter_subcategory": "Iron Bog"}
                _stamp_econ_site_flags(bog_blob, "Iron Bog", site_key, "hidden|iron_bog")
                bog_id = f"loc_{uuid.uuid4()}"
                bog_node = {
                    "id": bog_id,
                    "name": f"{c['name']} Iron Bog",
                    "type": "Structure",
                    "x": stx,
                    "y": sty,
                    "elevation": c["elevation"],
                    "local_x": lx,
                    "local_y": ly,
                    "width": 10.0,
                    "height": 10.0,
                    "z_level": 0,
                    "blob": bog_blob,
                }
                if parent_node is not None and geo is not None:
                    siting_resited[0] += siting.keep_structs_out_of_towns(
                        [(bog_node, (parent_node["x"], parent_node["y"]), bog_key, geo)],
                        _all_feet_list,
                    )
                if cn is not None:
                    bog_node["name"] = self.names.derive(
                        _bases_near_for(cn, bog_node["x"], bog_node["y"]),
                        "Iron Bog",
                        f"{nkey}|iron_bog",
                        (bog_node["x"], bog_node["y"]),
                    )
                new_nodes.append(bog_node)
                new_edges.append({"type": "CONTAINS", "from": parent_w["id"], "to": bog_id})
                ctx["wild_with_struct"].add(parent_w["id"])

            elif spawn_vein:
                mx, my = _site_vein_mine(
                    geo, terrain, c, site_key, ctx["occupied"], _avoid_feet, _avoid_tight
                )
                ctx["occupied"].append((mx, my))

                vein_blob = {
                    "kind": "Mine",
                    "ore": "Iron",
                    "richness": 0.1,
                    "vein": True,
                }
                _stamp_econ_site_flags(vein_blob, "mine:Iron", site_key, "hidden|vein_mine")
                vein_id = f"loc_{uuid.uuid4()}"
                vein_node = {
                    "id": vein_id,
                    "name": f"{c['name']} Iron Mine",
                    "type": "Mine",
                    "x": mx,
                    "y": my,
                    "elevation": c["elevation"],
                    "local_x": 50.0,
                    "local_y": 50.0,
                    "width": 20.0,
                    "height": 20.0,
                    "z_level": 0,
                    "blob": vein_blob,
                }
                if cn is not None:
                    vein_node["name"] = self.names.derive(
                        _bases_near_for(cn, vein_node["x"], vein_node["y"]),
                        "Iron Mine",
                        f"{nkey}|vein_mine",
                        (vein_node["x"], vein_node["y"]),
                    )
                new_nodes.append(vein_node)
                new_edges.append({"type": "CONTAINS", "from": cid, "to": vein_id})

                if ctx["local_pois"]:
                    target_poi = min(
                        ctx["local_pois"],
                        key=lambda p: math.hypot(vein_node["x"] - p["x"], vein_node["y"] - p["y"]),
                    )
                    road_path = _forge_curved_path(
                        site_key,
                        "vein_road",
                        vein_node["x"],
                        vein_node["y"],
                        target_poi["x"],
                        target_poi["y"],
                        offset=4.0,
                        allowed_poly=ctx["allowed_county_poly"],
                    )
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": vein_id,
                        "to": target_poi["id"],
                        "travel_cost": 2,
                        "path": json.dumps(road_path),
                    })
                    new_edges.append({
                        "type": "HAS_ROAD",
                        "from": target_poi["id"],
                        "to": vein_id,
                        "travel_cost": 2,
                        "path": json.dumps(road_path[::-1]),
                    })

        # Southern-slope Vineyard forged sites (exact Iron Bog pattern, NOT in BIOME_LOCATIONS)
        from db import econ_catalog as _ec_vine
        _c_ys = [float(c["y"]) for c in counties if c.get("y") is not None]
        _vy_min, _vy_max = (min(_c_ys), max(_c_ys)) if _c_ys else (0.0, 1000.0)
        _vy_span = max(1.0, _vy_max - _vy_min)
        for c in counties:
            cid = c["id"]
            ctx = county_site_ctx.get(cid)
            if not ctx or not ctx["wild_nodes_info"]:
                continue
            _vclim = {
                "north_frac": max(0.0, min(1.0, (_vy_max - float(c["y"])) / _vy_span)),
                "elevation": float(c.get("elevation") or 0.0),
            }
            if not _ec_vine.vine_land(_vclim, cid):
                continue
            v_pts = [(idx, w) for idx, w in enumerate(ctx["wild_nodes_info"])
                     if w["biome"] in ("Hills", "Foothills", "Riverbank", "Plains")]
            if not v_pts:
                continue
            site_key, geo, cn = ctx["site_key"], ctx["geo"], naming.get(cid)
            free_v = [(idx, w) for idx, w in v_pts if w["id"] not in ctx["wild_with_struct"]]
            pool = free_v if free_v else v_pts
            w_idx_chosen, parent_w = pool[int(_forge_site_roll(site_key, "vineyard_parent") * len(pool)) % len(pool)]
            parent_node = _new_node_by_id.get(parent_w["id"])
            lx = (parent_node["local_x"] if parent_node and "local_x" in parent_node else 50.0) + (_forge_site_roll(site_key, "vine_lx") * 10.0 - 5.0)
            ly = (parent_node["local_y"] if parent_node and "local_y" in parent_node else 50.0) + (_forge_site_roll(site_key, "vine_ly") * 10.0 - 5.0)
            v_key = f"{site_key}|vineyard|{w_idx_chosen}"
            if parent_node is not None and geo is not None:
                stx, sty = siting.site_child_point(geo, (parent_node["x"], parent_node["y"]), v_key)
            else:
                stx, sty = (parent_node["x"], parent_node["y"]) if parent_node is not None else (c["x"], c["y"])
            v_blob = {"kind": "Vineyard", "charter_subcategory": "Vineyard"}
            _stamp_econ_site_flags(v_blob, "Vineyard", site_key, "hidden|vineyard")
            v_id = f"loc_{uuid.uuid4()}"
            v_node = {
                "id": v_id, "name": f"{c['name']} Vineyard", "type": "Structure",
                "x": stx, "y": sty, "elevation": c["elevation"],
                "local_x": lx, "local_y": ly, "width": 10.0, "height": 10.0, "z_level": 0, "blob": v_blob,
            }
            if parent_node is not None and geo is not None:
                siting_resited[0] += siting.keep_structs_out_of_towns(
                    [(v_node, (parent_node["x"], parent_node["y"]), v_key, geo)], _all_feet_list,
                )
            if cn is not None:
                v_node["name"] = self.names.derive(
                    _bases_near_for(cn, v_node["x"], v_node["y"]),
                    "Vineyard", f"{site_key}|name|vineyard", (v_node["x"], v_node["y"]),
                )
            new_nodes.append(v_node)
            new_edges.append({"type": "CONTAINS", "from": parent_w["id"], "to": v_id})
            ctx["wild_with_struct"].add(parent_w["id"])

        _types_all = {n["id"]: n["type"] for n in self.nodes}
        _types_all.update({n["id"]: n["type"] for n in new_nodes})
        _county_of_all = {}
        for e in new_edges:
            if e["type"] == "CONTAINS" and e["from"] in county_id_set:
                _county_of_all.setdefault(e["to"], e["from"])
        roads_net = settlement_setting.Roads([e for e in new_edges if e["type"] == "HAS_ROAD"],
                                             _types_all, _county_of_all)
        from db import town_layout
        _t_plan = 0.0
        _kept = {"ok": 0, "failed": 0, "mismatch": 0, "pending": 0}
        for _pi, (entry, rad, _seat, st) in enumerate(_placed_topo):
            if _pi % 20 == 0:
                self._report(f"Laying out the towns {_pi}/{len(_placed_topo)}",
                             0.986 + 0.013 * _pi / max(1, len(_placed_topo)))
            n = entry["node"]
            # setting v 2 (town-layout B2): the plan's inputs -- river width in metres and its
            # bearing, crossings upstream -> downstream, each road's far end and the seat's castle
            # road, the roads ending inside the map -- every v 1 key unchanged
            st.update(settlement_setting.network_setting(roads_net, n["x"], n["y"], rad,
                                                         place_id=n["id"], seat=_seat, v2=True))
            n["blob"]["setting"] = st
            # THE LAYOUT VERSION (db/town_layout): a new world's towns and villages are laid out
            # by db/town_plan; a place without the stamp (every old world's) stays v1 for good.
            n["blob"]["layout_version"] = town_layout.NEW_WORLD_LAYOUT_VERSION
            if town_layout.is_v2(n["blob"]):
                # THE MAP AND THE TOWN AGREE: the county map's miniature is the plan's own
                # buildings and streets (the scatter drawn when the town was sited stays only in
                # its boundary rings, which the keep-outs were cut from). The plan is pure and
                # seeded by the place's id: the lazy path draws the identical layout later.
                import time as _time
                _t0 = _time.perf_counter()
                try:
                    _st = self._layout_save_state(entry)
                    _hf = None
                    if _st == "ok":
                        _lay, _hf = town_layout.plan_v2(n["id"], entry["charter"], n["blob"], heightfield=True)
                    else:
                        _lay = town_layout.plan_v2(n["id"], entry["charter"], n["blob"])
                    # P4a fix F6: the castle's place in its seat town, for the castle plan
                    # (PLAN_P4C A9), on the fort's blob whichever is visited first
                    from db import town_plan as _town_plan
                    _tj = _town_plan.town_joint(_lay)
                    _fn = fort_node_by_cid.get(entry["cid"]) if _tj else None
                    # FIT-2: a fit_rule castle gets no square town_joint at forge (its pre-joint
                    # town_fit_pre stands in; the fitted joint comes at the first need, FIT-3)
                    _csr = (n["blob"].get("setting") or {}).get("castle", {})
                    if _csr.get("fit_rule"):
                        _fn = None
                    if int(_csr.get("fit_rule") or 0) >= 2:
                        # (PLAN_CT CT-4, D9) the stamp AFTER plan_v2 (roads, network and the fort's envelope exist now);
                        # a plan that throws strips the rule: the seat draws today's square, logged
                        from db import castle_fit as _castle_fit
                        _fb = (fort_node_by_cid.get(entry["cid"]) or {}).get("blob")
                        try:
                            if not isinstance(_fb, dict):
                                raise ValueError("no fort blob")
                            _castle_fit.forge_stamp(n["blob"], _fb, _lay, _csr.get("tier") or 1)
                            _fb["town_fit_pre"]["seat_town_id"] = n["id"]
                        except Exception as exc:
                            print(f"[castle_fit] rule 2 stripped from {n.get('name')}: {type(exc).__name__}: {exc}")
                            _csr.pop("fit_rule", None), _csr.pop("spot", None)
                            if isinstance(_fb, dict):
                                _fb.pop("town_fit_pre", None), _fb.pop("seat_stand", None)
                                (_fb.get("envelope") or {}).pop("ground", None)
                            _st = self._layout_save_state(entry)
                            if _st == "ok":
                                _lay, _hf = town_layout.plan_v2(n["id"], entry["charter"], n["blob"], heightfield=True)
                            else:
                                _lay = town_layout.plan_v2(n["id"], entry["charter"], n["blob"])
                            _tj = _town_plan.town_joint(_lay)
                            _fn = fort_node_by_cid.get(entry["cid"]) if _tj else None
                    if _fn is not None and isinstance(_fn.get("blob"), dict):
                        _fn["blob"]["town_joint"] = dict(_tj, seat_town_id=n["id"])
                    _vb, _vr = town_layout.miniature(_lay, n["x"], n["y"])
                    if _vb:
                        n["visual_buildings"] = _vb
                    if _vr:
                        n["visual_roads"] = _vr
                    # (first-pulse fix) keep the layout just drawn: the lazy path would draw the same one
                    # at the first month's growth pass (~374 draws, a 70 s freeze of the first click)
                    if _st == "ok" and _hf is not None:
                        _kept["ok" if self.save_forged_layout(n, _lay, _hf) else "failed"] += 1
                    elif _st in _kept:
                        _kept[_st] += 1
                except Exception as exc:
                    print(f"[town_plan] no plan miniature for {n.get('name')}: {exc}")
                _t_plan += _time.perf_counter() - _t0
        if placed_towns:
            print(f"[town_plan] {len(placed_towns)} places planned for the county map in {_t_plan:.1f}s; "
                  f"{_kept['ok']} layouts cached ({_kept['failed']} failed, {_kept['mismatch']} kind mismatch, "
                  f"{_kept['pending']} pending seats left lazy)")

        # The wilderness points get a setting of their own, scene-sized (db/open_country.py:
        # the water's side, the woods, the relief), for the open-air scene each is entered
        # as. The same heightfield, rivers and woods as the towns' above; no `random` draw.
        # A point that cannot be read keeps no setting and the scene reads its biome alone
        # (an old world's points have none either).
        from db import open_country
        for n in new_nodes:
            if n["type"] not in open_country.BIOMES or n.get("blob"):
                continue
            try:
                n["blob"] = {"setting": open_country.forge_setting(
                    n["x"], n["y"], water, terrain, rivers_net, woods, mountain_tree, mountain_polys,
                    coast_points)}
            except Exception as exc:
                print(f"[setting] no scene setting for {n['name']}: {exc}")
                continue
            # A SHORE THE LAND SAYS IS CLIFF IS CALLED CLIFFS (bug inbox 10-29:
            # the county map said "Coastline" where the scene stood a cliff).
            # The biome was drawn from Coastline/Beach/Cliffs at random; the
            # setting read the real height, so its word wins - type and name.
            _ck = ((n["blob"].get("setting") or {}).get("coast") or {}).get("kind")
            if _ck == "cliff" and n["type"] in ("Coastline", "Beach"):
                _was = n["type"]
                n["type"] = "Cliffs"
                if n.get("name", "").endswith(_was):
                    # through the registry: a bare swap of the last word made a second "<Stem> Cliffs"
                    # where a Cliffs of that stem already stood (name_probe: no full name repeats)
                    _stem = n["name"][: -len(_was)].strip()
                    self.names.release(n["name"])
                    n["name"] = self.names.derive([(_stem, n["x"], n["y"])], "Cliffs",
                                                  key=f"{n.get('id', _stem)}|cliffs",
                                                  at=(n["x"], n["y"]))

        # The county's wealth as this pass reckoned it (sea, river, mountain,
        # the pass) — it chose Castle or Keep and City or Town, and was then
        # thrown away. Kept now as blob.wealth for the tolls and whoever needs
        # it next. blob.wealth_mult (the capital multiplier finance reads)
        # is NOT touched. Run BEFORE _materialize_detailed so active-county
        # villages already see blob["manor_of"] and county wealth during raise.
        _forts_by_cid = {}
        for n in new_nodes:
            if n.get("type") == "Fortification":
                fcid = _county_of_all.get(n["id"])
                if fcid is not None:
                    _forts_by_cid.setdefault(fcid, []).append(n)

        from db import estate as _estate
        _vills_by_cid, _mv_claimed = {}, set()
        _road_pairs = [(i["a"], i["b"]) for i in roads_net.items]

        def _mv_blocked(fx, fy, vx, vy, road):
            # water between fort and village: the sea or a lake on the line, or (no road) a river crossing it
            if hasattr(water, "water_at"):
                for k in range(1, 12):
                    t = k / 12.0
                    w = water.water_at(fx + (vx - fx) * t, fy + (vy - fy) * t)
                    if w and w[0] is not None and w[0] <= 0.0:
                        return True
            if not road:
                from shapely.geometry import LineString
                seg = LineString([(fx, fy), (vx, vy)])
                return any(it["line"].intersects(seg) for it in rivers_net.items)
            return False

        for n in new_nodes:
            if n.get("type") == "Village" and _county_of_all.get(n["id"]) is not None:
                _vills_by_cid.setdefault(_county_of_all[n["id"]], []).append(n)

        for c in counties:
            blob = c.get("blob") if isinstance(c.get("blob"), dict) else {}
            county_wealth = round(float(c.get("wealth_mult", 1.0)), 2)
            blob["wealth"] = county_wealth
            c["blob"] = blob
            c_forts = list(_forts_by_cid.get(c["id"], ()))
            seat_fort = fort_node_by_cid.get(c["id"])
            if seat_fort is not None and all(f is not seat_fort for f in c_forts):
                c_forts.append(seat_fort)
            for fort_node in c_forts:
                f_blob = fort_node.get("blob") if isinstance(fort_node.get("blob"), dict) else {}
                f_env = dict(f_blob.get("envelope")) if isinstance(f_blob.get("envelope"), dict) else {}
                f_env["county_wealth"] = county_wealth
                f_env["v"] = CASTLE_ENVELOPE_VERSION
                f_blob["envelope"] = f_env
                # P4c C1: the fort reads its own ground (nothing reads it yet; no rng, never a
                # placed town); the seat fort is the player's seat in an active county
                _fst = settlement_setting.fort_setting(
                    fort_node, c, fort_node is seat_fort and c["id"] in self.active_counties,
                    water, terrain, rivers_net, woods, mountain_tree, mountain_polys,
                    coast_points, roads_net,
                    # (PLAN_ESTATES: a lone fort; E1 review: a joined or citadel seat's fort is its town's even when its
                    # town's plan_v2 failed and stamped no joint)
                    lone=not (f_blob.get("town_joint") or f_blob.get("town_fit_pre")
                              or f_blob.get("seat_form") in ("joined", "citadel")))
                if _fst is not None:
                    f_blob["setting"] = _fst
                    if int(_fst.get("estate_rule") or 0) >= 2:
                        # (PLAN_ESTATES E8) a REAL village of the fort's OWN county near the estate's rim is the manor's
                        # village, one fort each (first come in forge order, the estate's own order); no rng, never invented
                        _vs = [v for v in _vills_by_cid.get(c["id"], ()) if v["id"] not in _mv_claimed]
                        _hl = _estate.manor_village_link(fort_node, _fst, _vs, _road_pairs, _mv_blocked)
                        if _hl:
                            _fst["manor_village"] = _hl
                            _mv_claimed.add(_hl["village_id"])
                            _vb = next(v for v in _vs if v["id"] == _hl["village_id"])
                            _vbl = _vb.get("blob") if isinstance(_vb.get("blob"), dict) else {}
                            _vbl["manor_of"] = {"fort_id": fort_node["id"], "rim_gap_m": _hl["rim_gap_m"]}
                            _vb["blob"] = _vbl
                fort_node["blob"] = f_blob
                if _fst is not None and int(_fst.get("estate_rule") or 0) >= 2 and terrain is not None:
                    self._raise_estate_mill(fort_node, c, _fst, rivers_net, terrain, water, woods, mountain_tree,
                                            mountain_polys, coast_points, _all_feet_list, naming.get(c["id"]),
                                            _bases_near_for, new_nodes, new_edges)

        # The active county's tier-3 layouts, charters and interiors -- deferred
        # to here so the layout draws the REAL King's Road and every charter
        # reads the corrected flags (including village blob["manor_of"] above).
        # (PLAN_FIT F0-2) a fit-rule joined/citadel seat town is NOT raised here: its castle must be
        # built first and needs its household; the birth doctor `households` raises it after its fit
        # (world_doctors._raise_fit_seats finds it by `fit_birth_raise`)
        for entry in placed_towns:
            if entry["cid"] in self.active_counties:
                if ((entry["node"]["blob"].get("setting") or {}).get("castle") or {}).get("fit_rule"):
                    entry["node"]["blob"]["fit_birth_raise"] = 1
                    continue
                self._materialize_detailed(entry, new_nodes, new_edges)

        return new_nodes, new_edges

    @staticmethod
    def _estate_streams(fort, st, fx, fy):
        """(E7a2, E7fix) The running water of the estate's OWN ground (db/estate.ground: the very plan the estate is
        later built on; an in-process LRU, nothing stamped) for estate_mill.forge_site, plan metres about the fort ->
        world units: (sources, wet, keep). The plan river first (its scene line, width and levels: the mill agrees
        with the scene), then the NATURAL brooks only: a tributary, or the moated site's rim-to-rim brook
        (_castle_water 'moat', which the moat later feeds from as a mill-stream would) - never a cut channel (a fen
        ring, a spit's creek, an island's side arms). `wet` the plan's water. `keep` (a castle water site) the moated
        site and its moat ring (estate_mill.MOAT_CLEAR_M): the works keep off it. The moat's feed and overflow are laid
        later, from the seat the search finds: town_castle._leat never takes off inside the mill's reach nor
        crosses its works (_mill_works), so the moat takes its water above the mill's head or below its tail race,
        where the mill has taken none. ([], None, None) when the plan fails."""
        from db import estate, estate_mill, town_castle as tcs
        try:
            P = estate.ground(str(fort["id"]), st)
        except Exception as exc:
            print(f"[estate_mill] estate ground failed for streams: {exc}")
            return [], None, None
        cx, cz, M = float(P.C[0]), float(P.C[1]), 0.015
        hf, top = P.hf_m, int(P.size) - 1

        def tw(g):
            return affinity.affine_transform(g, [M, 0.0, 0.0, M, fx - cx * M, fy - cz * M])

        def hm(x, y):
            return float(hf[min(top, max(0, int(round((y - fy) / M + cz)))), min(top, max(0, int(round((x - fx) / M + cx))))])

        out, rv = [], P.river
        if rv is not None and "levels" in rv:
            cum, lev = np.asarray(rv["cum"], dtype=float), np.asarray(rv["levels"], dtype=float)
            # cum/lev bound NOW: the tributary loop below rebinds `lev`, and a late-bound closure paired the river's cum
            # with a tributary's levels (ValueError at the estate mill, a forge crash on estates with both; 11-20)
            out.append((tw(LineString(rv["line"])), float(rv["W"]),
                        lambda s, cum=cum, lev=lev: float(np.interp(s / M, cum, lev)), hm, False))
        for t in P.tribs:
            ln = LineString(t["line"])
            if t.get("castle") in (None, "moat") and ln.length > 0:
                ss = np.linspace(0.0, ln.length, max(2, int(math.ceil(ln.length / 2.0)) + 1))
                lev = tcs._stream_levels(hf, ln, float(t["W"]), ss)
                if (len(ss) > 2 and np.polyfit(ss, lev, 1)[0] > 0) or (len(ss) == 2 and lev[0] < lev[-1]):
                    ln, lev = LineString(list(ln.coords)[::-1]), lev[::-1]
                out.append((tw(ln), float(t["W"]), lambda s, ss=ss, lev=lev: float(np.interp(s / M, ss, lev)), hm, True))
        wet = tw(P.water_all) if P.water_all is not None else None
        cw = getattr(P, "castle_water", None)
        keep = tw(Point(cw["site"]).buffer(float(cw["r"]) + estate_mill.MOAT_CLEAR_M + float(cw["W"]))) if cw else None
        return out, wet, keep

    def _raise_estate_mill(self, fort, county, st, rivers, terrain, water, woods, mtn_tree, mtn_polys, coast_pts,
                           feet, cn, bases_near, new_nodes, new_edges):
        """(PLAN_ESTATES E7a) An ESTATE fort's real Watermill: a Riverbank point under the county and a Watermill
        Structure under it (the wild landmark's own shape, so econ / sites / works / mill_counter count it), on the
        estate's river where a leat fits, else undershot on the bank (db/estate_mill). Its record rides the fort's
        setting as `estate_mill` (E1's seat search treats the reach as taken). Keyed on the fort's place, never `random`."""
        from db import estate_mill, open_country
        from db.settlement_setting import bearing
        fx, fy = float(fort["x"]), float(fort["y"])
        key = f"estate_mill|{round(fx, 3)}|{round(fy, 3)}"
        if cn is None:
            return
        here, rad = Point(fx, fy), float(st["estate_m"]) * 0.015 / 2.0
        own = siting.footprint(fx, fy, "Fortification", margin=0.0)
        # (E7fix B3) every OTHER place's feet near the estate (the fort's own map disk, 5.8 units, covers the whole
        # estate: left out, never cut from a union - that punched holes in a neighbour's), and the mills already raised
        taken = self.__dict__.setdefault("_estate_mill_works", [])
        near = [f for f in feet if f.distance(here) <= rad and not f.equals_exact(own, 1e-9)]
        near += [g for g in taken if g.distance(here) <= rad]
        avoid = unary_union(near) if near else None
        sources, wet, keep = self._estate_streams(fort, st, fx, fy)
        rec = estate_mill.forge_site(fx, fy, float(st["estate_m"]), lambda lab: siting.unit(f"{key}|{lab}"), avoid,
                                     sources, wet, keep)
        poly = county.get("shapely_poly")
        if rec is None or (poly is not None and not poly.contains(Point(rec["x"], rec["y"]))):
            return
        cid, mx, my = county["id"], rec["x"], rec["y"]
        pid = f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, 'sovereign/estate-mill-point|' + key)}"
        mid = f"loc_{uuid.uuid5(uuid.NAMESPACE_URL, 'sovereign/estate-mill|' + key)}"
        rx, ry = mx, my                      # the point stands on the bank beside the wheel
        pnode = {"id": pid, "name": f"{county['name']} Riverbank", "type": "Riverbank", "x": rx, "y": ry,
                 "elevation": county.get("elevation", 0.0), "is_spacious": True, "local_x": 50.0, "local_y": 50.0,
                 "width": 30.0, "height": 30.0, "z_level": 0}
        try:
            pnode["blob"] = {"setting": open_country.forge_setting(rx, ry, water, terrain, rivers, woods, mtn_tree,
                                                                    mtn_polys, coast_pts), "estate_of": fort["id"]}
        except Exception as exc:
            print(f"[estate_mill] no scene setting for the mill's bank: {exc}")
            return
        # (E7fix B4) the scene's water is the mill's own: the estate ground's river or brook beside the wheel, its
        # bearing, flow and width (a brook has no atlas river: forge_setting gave None and the scene invented one)
        sr = pnode["blob"]["setting"].get("river")
        sr = dict(sr) if isinstance(sr, dict) else {"through": False, "crossings": [], "estate_water": True}
        wx, wy = rec["river_xy"]
        sr.update({"dist": round(math.hypot(wx - rx, wy - ry), 4), "dist_m": round(math.hypot(wx - rx, wy - ry) / 0.015, 1),
                   "bearing_deg": round(bearing(rx, ry, wx, wy), 1),
                   "flow_bearing_deg": rec["flow_deg"], "width_m": rec["river_w_m"]})
        if sr.get("estate_water"):     # (no atlas river record: the width is the ground's own)
            sr["width"] = round(rec["river_w_m"] * 0.015, 4)
        pnode["blob"]["setting"]["river"] = sr
        mblob = {"kind": "Watermill", "charter_subcategory": "Watermill", "hidden_at_forge": False,
                 "worked_at_birth": True, "estate_of": fort["id"], "estate_mill": rec["mode"]}
        mnode = {"id": mid, "name": f"{county['name']} Watermill", "type": "Structure", "x": mx, "y": my,
                 "elevation": county.get("elevation", 0.0), "local_x": 50.0, "local_y": 50.0, "width": 10.0,
                 "height": 10.0, "z_level": 0, "blob": mblob}
        pnode["name"] = self.names.derive(bases_near(cn, rx, ry), "Riverbank", f"{key}|point", (rx, ry))
        mnode["name"] = self.names.derive(bases_near(cn, mx, my), "Watermill", f"{key}|mill", (mx, my))
        new_nodes.extend([pnode, mnode])
        new_edges.append({"type": "CONTAINS", "from": cid, "to": pid})
        new_edges.append({"type": "CONTAINS", "from": pid, "to": mid})
        # (E7fix: roads USED, not painted) the estate's own way to its mill: routable (travel_routing's straight
        # line), never a painted map road (routes.ts and landcover skip an empty path)
        new_edges.append({"type": "HAS_ROAD", "from": pid, "to": fort["id"], "travel_cost": 2, "path": ""})
        new_edges.append({"type": "HAS_ROAD", "from": fort["id"], "to": pid, "travel_cost": 2, "path": ""})
        works = [(fx + a * 0.015, fy + b * 0.015) for a, b in rec["leat"] + rec["tail"][1:]] or [(mx, my)]
        taken.append((LineString(works) if len(works) > 1 else Point(works[0])).buffer(estate_mill.REACH_M * 0.015))
        rec["point_id"], rec["mill_id"] = pid, mid
        st["estate_mill"] = rec

    def _materialize_detailed(self, entry, new_nodes, new_edges):
        """A detailed (active-county) town or village: its tier-3 layout (with
        its setting's King's Road and ground), the charter's buildings matched
        into the layout's slots, their interiors, and the layout JSON. The
        forge used to do this inside the county loop, from rolled flags."""
        from db.settlement_charter import SettlementCharter
        n = entry["node"]
        pid, px, py = n["id"], n["x"], n["y"]
        blob = n["blob"]
        st = blob.get("setting") or {}
        is_village = n["type"] == "Village"
        # THE LAYOUT IS DRAWN FOR THE CHARTER'S KIND (WP-D). entry["mult"] is the
        # COUNTY's wealth, and a rich county's further towns (charter "Town") were
        # laid out as Cities (mult >= 2.0: Market, Cathedral, City Hall lots) --
        # so their Town Hall found no lot of its name and took the Market's. The
        # same rule as generate_on_demand._generate_layout_geometry (City by
        # kind), so a lost layout regenerates to this same geometry.
        layout_mult = 2.0 if entry["charter"] == "City" else 1.0
        from db import town_layout
        # THE ONE BRANCH (db/town_layout.draw), the same door the lazy path goes through: a
        # place stamped layout_version 2 is drawn by db/town_plan; any other by the call below.
        layout_dict = town_layout.draw(
            pid, n["type"], blob,
            lambda: generate_tier3_layout(
                px, py, n["type"], layout_mult, blob.get("has_sea", False), blob.get("has_river", False),
                pid, st.get("kings_road"), on_hills=st.get("on_hills"),
                has_mountain=blob.get("has_mountain", False)),
            name=n.get("name", ""))
        if not layout_dict:
            return
        v2 = town_layout.is_v2(blob) and town_layout.is_v2_layout(layout_dict)
        hall_wealth = None
        if v2:
            from db import religion, religion_catalog, town_hall_plan, town_house_plan, town_shop_plan
            # THE roster (town_layout.charter_roster): the one the plan placed and the lazy raise
            # draws. The county's faith is not known yet: the holy buildings keep the default
            # names, as the v1 forge's did.
            charter_buildings = town_layout.charter_roster(pid, entry["charter"],
                                                           town_layout.flags_of(blob))
            # the hall's and the shops' furnishing by the county's wealth, as the lazy raise grades it
            # (generate_on_demand._hall_wealth -> town_hall_plan.town_wealth reads the County blob's
            # `wealth`, which this pass writes as round(wealth_mult, 2) - entry["mult"] is that
            # wealth_mult) (fix round L5, P8-B)
            if any(b["subcategory"] in town_hall_plan.HALL_KINDS or b["subcategory"] in town_shop_plan.SHOP_KINDS
                   or b["subcategory"] in town_house_plan.HOUSE_KINDS for b in charter_buildings):
                hall_wealth = town_hall_plan.wealth_tier(round(float(entry["mult"]), 2))
        else:
            charter = SettlementCharter(entry["charter"], has_river=blob.get("has_river", False),
                                        has_sea=blob.get("has_sea", False),
                                        has_mountain=blob.get("has_mountain", False),
                                        has_forest=blob.get("has_forest", False),
                                        has_plains=blob.get("has_plains", False))
            charter_buildings = charter.generate_buildings()
        elevation = entry["elevation"]
        from db.generate_on_demand import _shop_lot
        # Each building's lot (THE MARKET IS THE MARKET, assign_charter_slots). A v2 plan
        # placed each one itself.
        if v2:
            lots = town_layout.slots_by_roster(layout_dict, charter_buildings)
        else:
            lots = assign_charter_slots(layout_dict, charter_buildings)
        for b_idx, b in enumerate(charter_buildings):
            # v2: the lazy raise's id (stable per place and charter index), so the forge and
            # the lazy path name the same building alike
            sid = town_layout.charter_structure_id(pid, b_idx) if v2 else f"loc_{uuid.uuid4()}"
            local_x = 0.0
            local_y = 0.0
            bw = 5.0
            bl = 5.0
            b_angle = 0.0

            matched_slot = lots[b_idx]
            if matched_slot:
                matched_slot["structure_id"] = sid
                # 1 local unit is 0.015 overworld units, about the layout's centre.
                local_x = matched_slot["x"]
                local_y = matched_slot["z"]
                bw = matched_slot["w"]
                bl = matched_slot["l"]
                b_angle = matched_slot["angle"]
                size = layout_dict.get("size", 800 if is_village else 1000)
                bx = px + (local_x - size / 2.0) * 0.015
                by = py + (local_y - size / 2.0) * 0.015
            elif v2:
                # the plan could not seat it: a keyed offset (no draw from `random`), the lazy
                # raise's very reach (generate_on_demand._materialize_structures: 1.5 for every
                # kind), so the building stands where the lazy path would put it (fix round L5)
                ox, oy = town_layout.unplaced_offset(pid, b_idx, 1.5)
                bx, by = px + ox, py + oy
            elif is_village:
                # Fallback: round the centre
                angle = b_idx * (2 * math.pi / len(charter_buildings)) + random.uniform(-0.5, 0.5)
                dist = random.uniform(1.0, 3.0)
                bx = px + math.cos(angle) * dist
                by = py + math.sin(angle) * dist
            else:
                # Fallback random offset close to center
                bx = px + random.uniform(-1.5, 1.5)
                by = py + random.uniform(-1.5, 1.5)

            b_blob = {
                "charter_category": b["category"],
                "charter_subcategory": b["subcategory"],
                "parent_settlement_id": pid,
                "local_x": local_x,
                "local_y": local_y
            }
            if v2:
                b_blob["charter_index"] = b_idx   # its slot's roster_index (re-linking)
                # THE LAZY RAISE'S BLOB (fix round L5; generate_on_demand._materialize_structures):
                # the lot's angle (InteriorTier steps out of the door by it), and a building that
                # carries its OWN faith (the Jewish quarter's Synagogue: faith_override) carries
                # it on its blob - its priest, its holy days and its motif are that faith's - and
                # population_engine's county-faith rename leaves it alone. A building of the
                # county's faith gets none here: the county's faith is not known at the forge,
                # and every reader falls back to it (placeholder_generator, holy_day).
                b_blob["angle"] = b_angle
                if b.get("faith_override"):
                    b_blob["faith"] = b["faith_override"]
                    if b["subcategory"] in religion.RELIGIOUS_SUBCATS:
                        _motif = religion_catalog.get(b_blob["faith"])["motif"]
                        b_blob["motif"] = _motif
                        if matched_slot is not None:
                            matched_slot["motif"] = _motif
            # A tavern or inn keeps its grade from the day it is raised (the charter
            # NAME is the only place it is said). crc32 only: no draw from `random`.
            b_blob.update(venues.blob_fields(sid, b["subcategory"], b["name"], entry["charter"], entry["mult"]))
            shop_lot = _shop_lot(matched_slot, layout_dict, b["subcategory"]) if matched_slot else None
            if shop_lot is not None:
                b_blob["shop_lot"] = shop_lot
            new_nodes.append({
                "id": sid,
                "name": b["name"],
                "type": "Structure",
                "x": bx,
                "y": by,
                "elevation": elevation,
                "local_x": float(local_x),
                "local_y": float(local_y),
                "width": float(bw),
                "height": float(bl),
                "z_level": 0,
                "blob": b_blob
            })
            new_edges.append({"type": "CONTAINS", "from": pid, "to": sid})
            # Generate rooms for this structure! Into lists of its own: the
            # entrance-room search scans every Room against every edge it is
            # handed (O(rooms x edges)), and by now the forge's lists hold the
            # whole world -- 50 s on an 80-county map. Everything it reads it
            # made itself, so the result is the same.
            sub_nodes, sub_edges = [], []
            generate_house_interior(sub_nodes, sub_edges, sid, b["subcategory"], local_x, local_y, bw, bl, b_angle, elevation, pid,
                                    venue_kind=b_blob.get("venue_kind"), hall_wealth=hall_wealth, shop_lot=shop_lot,
                                    faith=b_blob.get("faith"))
            new_nodes.extend(sub_nodes)
            new_edges.extend(sub_edges)

        # Save finalized layout JSON with matching structure IDs
        out_dir = world_paths.tier3_dir()
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, f"{pid}_layout.json"), "w", encoding="utf-8") as f_out:
            json.dump(layout_dict, f_out, indent=2)
