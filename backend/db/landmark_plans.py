"""LANDMARK PLANS (Living Places, epic 2 "Open Country", phase 4, 2026-10-05): the PURPOSE-BUILT
insides of the twelve "built" wilderness landmarks (db/open_country.py KINDS, mode "built").

A landmark (a Structure whose parent is a wilderness point and whose `blob.kind` is a BIOME_LOCATIONS
kind) used to fall into the generic cascade of poi_generator.generate_house_interior and come out a walled
two-room Workshop. The twelve kinds below get a layout of their own, in the pattern of venues.plan_inn:

  plan_landmark(kind, key, ...) -> {"rooms": [...], "links": [(key, key), ...], ...}
      PURE geometry and a dressing list. Rooms carry {key, name, rect (x1, y1, x2, y2), z, role, reserved,
      kind (a style kind), windows, style, light_role, dress}; `links` are the doors (same floor: the two
      rects share a wall) and the stairs (the two storeys share one rect). `entrance` says which ground-floor
      room the front door opens into, on the -y face. Local frame, as plan_inn: x in [-w/2, w/2], y in
      [-l/2, l/2], the front door on the -y face. Deterministic: every choice (mirror, floor) is crc32-keyed
      on the structure id (db.siting.unit), never `random`.
  emit_landmark_interior(plan, new_nodes, new_edges, structure_id, local_x, local_y, angle, elevation,
                         parent_id)
      Turns the plan into the Room / Window / AssetPoint nodes and the CONTAINS / CONNECTS_TO edges, the exact
      shapes generate_on_demand._insert_nodes_edges persists and the client renders (castle_plan.emit_interior
      and poi_generator's inn branch are the models), then furnishes it: a small furnisher keeps every piece off
      the doorways and off every piece already standing, every room is given a light, and the windows are
      cut last, on the exterior faces, round the tall pieces.
  ensure_landmark_interior(conn, structure_id, ...)
      The call generate_on_demand.ensure_structure_interior makes BEFORE its cascade for a "built" kind:
      plan, emit, persist (one transaction), and the Structure's footprint set to the plan's.

THE MILLS (the machine slice, 2026-11-01): the Watermill and the Windmill are planned here too (PLANNERS, MILL_KINDS)
although their table mode stays "branch". A mill's plan carries `machine_parts` (CONTRACT section 2: the gear train, in
the plan's frame, emitted as the `machine` descriptor and NEVER as AssetPoints), `mill` (kit, pairs of stones, which
side the stream is on, the wheel or the tower and sails: what exterior_of draws) and, on each room, `keep` (the circles
of floor the machine takes: the furnisher keeps them clear). What the world decided at the mint (county wealth ->
kit, mill level -> pairs, water bearing + the lot's angle -> stream side) is stamped on the Structure's blob as
`landmark_plan` and handed back as `opts`, so a re-plan reproduces the minted rooms exactly; an unstamped mill (an old
world's, minted by poi_generator) is never re-planned: everything new routes on the stamp.

THE TWELVE, v1 AND v2 (POI interiors P1, 2026-11-01). The twelve built kinds were laid out by the planners below before P1;
those are FROZEN as `_V1_PLANNERS` and serve every landmark minted then (rooms with `plan_key`, no `landmark_plan`
stamp of version 2) forever, exterior and rooms (`plan_landmark(..., opts={"version": 1})`, `replan`; the digests in
landmark_v1_golden.json prove it). A NEW mint is laid out by the v2 planners (`_v2_plan`): the same rooms and rects
(except the Alpine Cabin's z1 log loft), a wall KIT in the style (`log wattle drystone turf cob plank timber_frame`,
seeded on the structure id, the county's wealth and the point's biome), `plan_version` 2 on every Room blob, and a
`zones` program per room that db/landmark_zones.py lays out (hearth on an exterior wall, windows, the table under the
best window, beds == headcount, the trade's vignettes, the keeper's trait marks) in place of the v1 `dress` furnisher.
After the commit the Structure is stamped `landmark_plan {kind, version 2, kit, mirror, angle}`; the stamp routes it
to v2 in every path and `repair_landmark_stamp` restores a lost one. The lighthouse's round rooms keep the ring
furnisher (v1 dress), as the mills' rooms keep theirs. `landmark_roofs_for` serves the roofs seen from inside.

THE IDS ARE DETERMINISTIC (`{structure}_{room key}`, `..._a007`, `{structure}_w003`), unlike the castle's
uuid4s: a second emission of the same plan collides on the primary key instead of quietly duplicating
every room, and a room's lights keep one rank (light_state ranks a room's fittings by asset id).

THE DOORS ARE COMPUTED IN THE LOCAL FRAME, from the two rects' shared edge, and the one point is rotated
into the layout. poi_generator.connect_rooms intersects the two ROTATED polygons instead, and a pair that
merely shares an edge can miss by a rounding error once a lot is turned (a rotated lot lost doors that
way; its inn branch fattens the polygons by 1e-6 to cope). Nothing here intersects a polygon.
(ROUND ROOMS, 2026-10-05: the lighthouse's rooms carry a `poly` ring -- the drum's own shape -- and `rect` is
then its bounding box. Their doors come from _shared_wall, which intersects the two RINGS, but still in the local
frame before any rotation, so the turned-lot miss above cannot happen to them either.)

BELOW-GROUND ROOMS ARE SUPPORTED: a z_level of -1 is the castle's undercroft, the client calls the storey
a Cellar (InteriorTier storeyLabel) and light_state.room_aperture gives it no daylight. The Mine Shaft's
gallery and ore face are at -1, reached by a stair pair.

LIGHT. A room's class comes from `light_role`, then its style kind (light_state.schedule_class). A style
kind of 'storage' is class "none": its fittings are NEVER lit by the schedule, so a storeroom that needs a
light carries a role. Two roles are used, both words light_state already knows:
  DARK_ROLE   "mural_passage": no window, no daylight, class passage (lit while the house is up, and the
              first fitting all night). The mine, the sea cave's store, a stair going down.
  WATCH_ROLE  "guard_room": class watch, lit whenever it is dark. The lighthouse's lamp room, the outpost's
              watch platform.
Neither is a `room_role` (which the lodging, sleep and post code key on): only light_state reads `light_role`.

THE PROPS are AssetPoint names the client maps by regex (interiorProps.specKeyFor). MAPPED_NAMES are the
ones it already draws; NEW_ASSET_NAMES are plain names that fall back to a crate until a mesh is added.
"""
import json
import math
import re

from db import room_catalog as rc
from db.siting import unit as _unit
from db.sleep_assign import BED_CAPACITY

DARK_ROLE = "mural_passage"
WATCH_ROLE = "guard_room"

# ---------------------------------------------------------------------------
# What may stand where: sizes (half width across the facing, half depth along it) and how big a circle
# each piece keeps to itself. The castle's table first, then the pieces this module adds.
# ---------------------------------------------------------------------------
SIZE = dict(rc.FOOTPRINT)
SIZE.update({
    "Bedroll": (0.45, 0.95), "Log Bench": (0.8, 0.25), "Campfire": (0.6, 0.6), "Hay Rack": (0.7, 0.3),
    "Cattle Stall": (1.0, 0.55), "Cheese Press": (0.7, 0.45), "Sack": (0.3, 0.3), "Broom": (0.15, 0.15),
    "Winch": (0.7, 0.7), "Ore Barrow": (0.5, 0.9), "Rowing Boat": (0.8, 1.8), "Drying Rack": (0.8, 0.3),
    "Woodpile": (0.9, 0.7), "Log Stack": (0.9, 0.7), "Charcoal Kiln": (1.7, 1.7), "Great Lamp": (0.45, 0.45),
    "Pit Prop": (0.2, 0.2), "Rope Coil": (0.4, 0.4), "Fishing Net": (0.9, 0.08), "Stretched Hide": (0.6, 0.08),
    "Antler Trophy": (0.4, 0.1), "Hurdle Pen": (1.1, 0.12), "Tool Rack": (0.7, 0.16), "Net Rack": (0.7, 0.16),
    "Crook Rack": (0.5, 0.16), "Fish Crate": (0.45, 0.35), "Oil Cask": (0.4, 0.4), "Cask Rack": (0.8, 0.4),
    "Still": (0.4, 0.35), "Stones": (0.4, 0.4), "Boulder": (0.7, 0.7), "Charcoal Bin": (0.42, 0.42),
    "Log Desk": (0.6, 0.38),        # the lighthouse keeper's (P1; a round room's ring furnisher reads this table)
    "Bloomery": (1.1, 0.8), "Ore Heap": (0.8, 0.7), "Bog Pit": (2.0, 1.6), "Plank Walk": (0.5, 2.2),   # the Iron Bog's
    "Altar": (0.8, 0.45),
})
# The half-depth a wall piece stands off the wall by, where the castle's table (ASSET_DEPTH) has no entry
# (it falls back on the footprint's own half-depth).
DEPTH = {"Hanging Herbs": 0.1, "Fishing Net": 0.08, "Stretched Hide": 0.08, "Antler Trophy": 0.1,
         "Hay Rack": 0.3, "Cattle Stall": 0.55, "Bedroll": 0.95, "Cask Rack": 0.4, "Drying Rack": 0.3,
         "Hurdle Pen": 0.12, "Tool Rack": 0.16, "Net Rack": 0.16, "Crook Rack": 0.16, "Barrel": 0.38,
         "Hearth": 0.5, "Cauldron": 0.4, "Still": 0.35, "Shelf": 0.22}
# A piece HUNG on a wall (or flat against it) takes the wall, not the floor: it conflicts only with the
# tall pieces that rise to its height. The castle's wall fittings, and the flat hangings this module adds.
HUNG = set(rc.WALL_MOUNTED) | {"Fishing Net", "Stretched Hide", "Antler Trophy", "Hanging Herbs"}
# The circle a hung piece keeps to itself (its width along the wall), smaller than its footprint says.
RADIUS = {"Fishing Net": 0.5, "Stretched Hide": 0.4, "Antler Trophy": 0.3, "Hanging Herbs": 0.25}

_LIGHTABLE = re.compile(r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset", re.I)

# The names the client already draws (interiorProps NAME_MAP, render/wildProps WILD_NAME_MAP), and the
# stand-in it draws for the ones that are new.
MAPPED_NAMES = frozenset({
    "Hearth", "Table", "Bench", "Stool", "Bed", "Bunk Bed", "Bedroll", "Straw Pallet", "Chest", "Shelf", "Cupboard",
    "Cauldron", "Hanging Herbs", "Weapon Rack", "Tool Rack", "Net Rack", "Crook Rack", "Barrel", "Crate",
    "Crate Stack", "Sack", "Sack Pile", "Basket", "Washbasin", "Wash Tub", "Butcher Block", "Rushlight Holder",
    "Lantern", "Torch Bracket", "Cresset", "Wall Sconce", "Candle Stand", "Brazier", "Campfire", "Log Bench",
    "Hay Pile", "Hay Rack", "Cattle Stall", "Horse Stall", "Cheese Press", "Winch", "Watch Post", "Still",
    "Broom", "Cask Rack", "Oil Cask", "Fish Crate", "Ore Barrow", "Drying Rack", "Rowing Boat", "Woodpile",
    "Log Stack", "Stones", "Boulder", "Charcoal Bin", "Great Lamp",
    # P1 (2026-11-01): names the client already draws by its regex rows (interiorProps NAME_MAP): a cot, the old gods'
    # post and a niche for the Abrahamic faiths (the keeper's shrine), a beer barrel, and the three trade surfaces that
    # draw as a bench / a desk (posture.py reads them as WORK stations, not seats)
    "Cot", "Idol Post", "Prayer Niche", "Beer Barrel", "Skinning Bench", "Fletching Bench", "Log Desk",
    # P1 bench fixes (2026-11-01): the herbs hung flat on a wall under a ceiling (the herbs spec's own regex), the
    # fisher's salting tub (the wash-tub row's regex) and the milker's pail (the bucket row's)
    "Herb Bundle", "Salting Tub", "Water Bucket", "Altar",
})
NEW_ASSET_NAMES = {
    "Fishing Net": "a net hung from a wall peg: a dark grey-green mesh about 1.8 m wide and 1.4 m tall, with a "
                   "few cork floats along its top edge",
    "Stretched Hide": "an animal skin laced taut to a square wooden frame leaning on a wall: about 1.2 m wide, "
                      "1.4 m tall, tan, with a darker rim of lacing",
    "Antler Trophy": "a pair of antlers (and the skull plate) fixed to a board on a wall: about 0.8 m across, "
                     "0.5 m tall, pale bone on dark wood",
    "Hurdle Pen": "a woven hazel hurdle panel standing on its edge as a fence section: 2.2 m long, 1.0 m high, "
                  "thin (0.1 m), straw brown",
    "Rope Coil": "a flat coil of thick rope on the floor: 0.8 m across, 0.3 m high, hemp tan",
    "Pit Prop": "a mine timber: a rough upright post 0.25 m across and 2.1 m tall, with a flat capping "
                "board across its head",
    "Charcoal Kiln": "a charcoal clamp: a domed mound of turf-covered logs 3.4 m across and 1.7 m high, dark "
                     "earth, a smoking vent hole in the crown and a few ground-level air holes",
    "Great Lamp": "the lighthouse beacon: a bronze lantern about 0.9 m across on a stone pedestal, a bright "
                  "flame behind a ring of thick glass panes and a polished reflector; it is a LIGHT "
                  "(the lighting model weighs it as a lamp). Today it draws as the plain hanging lamp",
    # ---- POI interiors P1 (CONTRACT section 3): the ten new specs the client draws -----------------------------
    "Hung Ham": "a smoked ham hung from a rafter hook on a short cord: 0.35 m long, dark red-brown; RAFTER-HUNG",
    "Hung Pelts": "two or three pelts hung by the neck from a rafter pole, hairy side out: 0.8 m wide, 1.0 m long; "
                  "RAFTER-HUNG",
    "Hung Traps": "a cluster of iron gin traps and snares on a loop of cord: 0.5 m across; RAFTER-HUNG",
    "Stretched Pelt Frame": "a pelt laced taut to a wooden hoop frame leaning on a wall: 1.1 m wide, 1.2 m tall, "
                            "a darker rim of lacing",
    "Cheese Rack": "a slatted wall rack of three shelves holding round cheeses, 1.2 m wide, 1.5 m tall, pale rinds",
    "Butter Churn": "a tall wooden churn, 0.5 m across and 0.9 m high, with a plunger staff through its lid",
    "Grindstone": "a round sandstone wheel, 0.7 m across, on a wooden trestle with a treadle: 0.9 m long, 0.9 m high",
    "Cloak Pegs": "a plank on a wall with five wooden pegs, cloaks and a hood hung from them: 1.0 m wide, 1.6 m up",
    "Tally Board": "a board on a wall scored with rows of notches and a few hung tally sticks: 1.0 m wide, 0.8 m tall",
    "Water Butt": "a stave butt for rain water, 0.7 m across and 0.9 m high, iron hoops, a wooden lid",
    # ---- the Iron Bog's works (2026-11-15; drawn by render/wildProps) --------------------------------------------
    "Bloomery": "a bog-iron furnace: a squat tapering clay shaft 1.1 m across and 1.6 m high on a stone footing, a "
                "glowing tapping arch at its foot, a leather bellows on a frame beside it",
    "Ore Heap": "bog ore heaped to dry and weather: a low rust-brown heap of lumpy limonite 1.6 m across",
    "Bog Pit": "a shallow pit dug in the bog margin for the ore: dark standing water in a ragged hole 2 m across, "
               "its spoil of peat and rusty mud heaped on one side, a spade stuck in it",
    "Plank Walk": "a length of plank walkway laid over wet ground: boards 1 m wide and 4.4 m long on sunk sleepers",
}
# (Great Lamp is drawn today by the /lamp/ row's hanging lamp, so MAPPED_NAMES has it too; it is listed as
# new because it wants a mesh of its own.)


def _r(name):
    if name in RADIUS:
        return RADIUS[name]
    hw, hd = SIZE.get(name, rc.FOOTPRINT_DEFAULT)
    return max(hw, hd)


def _depth(name):
    # This module's own DEPTH first: rc.ASSET_DEPTH now holds every FOOTPRINT
    # name (2026-10-18), and a landmark's Barrel (0.38) and Hanging Herbs (0.1)
    # must keep standing where they stood. (Shelf, the one name in both before,
    # is 0.22 in each.)
    if name in DEPTH:
        return DEPTH[name]
    if name in rc.ASSET_DEPTH:
        return rc.ASSET_DEPTH[name]
    return SIZE.get(name, rc.FOOTPRINT_DEFAULT)[1]


def _u(key, tag):
    return _unit(f"{key}|{tag}")


def _pick(seq, key, tag):
    return seq[int(_u(key, tag) * len(seq)) % len(seq)]


# ---------------------------------------------------------------------------
# The dressing ops. A room's `dress` is a list of these, run in order by the furnisher. Everything is in
# the room's OWN rect (fractions or sides), so a plan can be turned about without being re-dressed.
#   wall    flush against wall `side` (W x1, E x2, S y1 = the front, N y2) at t along it, slid along it until
#           clear; `must` tries the other walls and then forces it rather than lose a signature piece
#   free    at (fx, fy) of the rect, nudged until clear
#   near    `dx, dy` metres from the first `ref` stood in this room (a bench at its table)
#   beds    n of a bed, wall by wall; always n (the last are forced)
#   scatter up to n of the names on the clear wall slots, in a keyed order
# ---------------------------------------------------------------------------
def _wall(name, side, t=0.5, must=False):
    return {"op": "wall", "name": name, "side": side, "t": t, "must": must}


def _free(name, fx=0.5, fy=0.5, must=False, face=None):
    return {"op": "free", "name": name, "fx": fx, "fy": fy, "must": must, "face": face}


def _near(name, ref, dx, dy, must=False, face=None):
    return {"op": "near", "name": name, "ref": ref, "dx": dx, "dy": dy, "must": must, "face": face}


def _beds(name, n, sides=("W", "E", "N", "S")):
    return {"op": "beds", "name": name, "n": int(n), "sides": tuple(sides)}


def _scatter(names, n, sides=("N", "E", "W", "S")):
    return {"op": "scatter", "names": tuple(names), "n": int(n), "sides": tuple(sides)}


_SWAP = {"W": "E", "E": "W", "N": "N", "S": "S"}


def _mirrored_dress(d):
    d = dict(d)
    op = d["op"]
    if op == "wall":
        if d["side"] in ("N", "S"):
            d["t"] = 1.0 - d["t"]
        d["side"] = _SWAP[d["side"]]
    elif op == "free":
        d["fx"] = 1.0 - d["fx"]
    elif op == "near":
        d["dx"] = -d["dx"]
    elif op in ("beds", "scatter"):
        d["sides"] = tuple(_SWAP[s] for s in d["sides"])
    if d.get("face") is not None:
        d["face"] = (-d["face"][0], d["face"][1])
    return d


def _style(kind, floor, wall):
    return {"floor": floor, "wall": wall, "kind": kind}


# ---------------------------------------------------------------------------
# The plan builder
# ---------------------------------------------------------------------------
class _P:
    def __init__(self, kind, key, headcount):
        self.kind, self.key, self.headcount = kind, key, int(headcount)
        self.rooms, self.links, self.door_opts = [], [], {}
        self._entrance = None
        self._entrance_x = None           # a round room's front door, at a plan x (entrance(x=...))
        # THE MILLS (the machine slice, 2026-11-01): the machine's parts, in the plan's raw frame until finish()
        self.parts = []
        self._tx = (0.0, 0.0, False)      # finish()'s centring and mirror, for tx()

    def part(self, pid, part, x, y, z, h, axis=(0.0, 0.0, 1.0), r=0.0, length=0.0, teeth=0, frm=None):
        """One part of the machine descriptor (CONTRACT section 2), in the raw frame; finish() centres and mirrors
        it with the rooms. NO AssetPoint is emitted for a part: the client draws it from the descriptor."""
        self.parts.append({"id": pid, "part": part, "x": float(x), "y": float(y), "z_level": int(z), "h": float(h),
                           "axis": tuple(float(v) for v in axis), "r": float(r), "len": float(length),
                           "teeth": int(teeth), "from": frm})

    def keep(self, rkey, x, y, r):
        """Reserve a circle of the room's floor (raw frame): nothing is stood through a machine part."""
        room = next(rm for rm in self.rooms if rm["key"] == rkey)
        room.setdefault("keep", []).append((float(x), float(y), float(r)))

    def nowin(self, rkey, x, y0, y1):
        """Reserve a stretch of a room's N-S wall (at raw x, from y0 to y1): no window is cut there (the outside
        wheel stands against it). Taken through finish() like `keep`."""
        room = next(rm for rm in self.rooms if rm["key"] == rkey)
        room.setdefault("nowin", []).append((float(x), float(y0), float(y1)))

    def tx(self, x, y):
        """A raw-frame point in the FINISHED plan's frame (after finish(): centred, mirrored)."""
        cx, cy, mirror = self._tx
        x, y = x - cx, y - cy
        return (-x if mirror else x), y

    def room(self, rkey, name, rect, z=0, kind="hall", floor="planks", wall="timber", windows=True,
             light_role=None, dress=(), poly=None, core=None, stair_kind=None, kit=None):
        if poly is not None:
            # a ROUND room (the lighthouse): the ring IS the room; `rect` is its bounding box, which the
            # centring, the footprint and the dressing's fractions read
            poly = [(float(x), float(y)) for x, y in poly]
            rect = (min(x for x, _y in poly), min(y for _x, y in poly), max(x for x, _y in poly),
                    max(y for _x, y in poly))
        r = {
            "key": rkey, "name": name, "rect": tuple(float(v) for v in rect), "z": int(z),
            "role": None, "reserved": False, "kind": kind, "windows": windows,
            "style": _style(kind, floor, wall), "light_role": light_role, "dress": list(dress)}
        # the round-room keys are added only when given, so a rect room's dict (and every rect plan) is unchanged
        if poly is not None:
            r["poly"] = poly
        if core is not None:
            # a spiral stair's CORE: the one ring every storey's stair contains (validate_plan's stair rule)
            r["core"] = [(float(x), float(y)) for x, y in core]
        if stair_kind:
            r["stair_kind"] = stair_kind
        if kit:
            # the wall kit (CONTRACT section 1): beside the legacy floor/wall tokens, which stay valid
            r["style"]["kit"] = kit
        self.rooms.append(r)

    def link(self, a, b, locked=False, dc=0, door=None):
        self.links.append((a, b))
        if locked or door:
            self.door_opts[(a, b)] = {"locked": bool(locked), "lock_dc": int(dc), "kind": door}

    def entrance(self, room, fx=0.5, x=None):
        self._entrance = (room, fx)
        # a round room's door is placed at a plan x (before the centring), not a fraction of its bbox
        self._entrance_x = x

    def finish(self, mirror):
        xs = [v for r in self.rooms for v in (r["rect"][0], r["rect"][2])]
        ys = [v for r in self.rooms for v in (r["rect"][1], r["rect"][3])]
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
        w, l = max(xs) - min(xs), max(ys) - min(ys)
        rooms = []
        for r in self.rooms:
            x1, y1, x2, y2 = r["rect"]
            x1, x2, y1, y2 = x1 - cx, x2 - cx, y1 - cy, y2 - cy
            if mirror:
                x1, x2 = -x2, -x1
            out = dict(r, rect=(x1, y1, x2, y2), dress=[_mirrored_dress(d) if mirror else d for d in r["dress"]])
            # a round room's ring (and a spiral's core) take the same shift, and the mirror (x -> -x, the ring
            # reversed so it keeps its winding)
            for g in ("poly", "core"):
                if g in r:
                    ring = [(x - cx, y - cy) for x, y in r[g]]
                    out[g] = [(-x, y) for x, y in reversed(ring)] if mirror else ring
            if r.get("keep"):
                # the machine's reserved circles take the same shift and mirror
                out["keep"] = [((-(kx - cx) if mirror else kx - cx), ky - cy, kr) for kx, ky, kr in r["keep"]]
            if r.get("nowin"):
                out["nowin"] = [((-(nx - cx) if mirror else nx - cx), y0 - cy, y1 - cy) for nx, y0, y1 in r["nowin"]]
            rooms.append(out)
        self._tx = (cx, cy, bool(mirror))
        room_key, fx = self._entrance
        er = next(r for r in rooms if r["key"] == room_key)
        if self.headcount > 0:
            # THE COMMON ROOM. presence_seed._house_room_for stands a household in "the common room (hall-role,
            # else the first ground-floor room by id)" by day, and these rooms' ids are their keys, so without the
            # role the shepherd would spend the day in his byre, the fisher in his net store and the miners in the
            # adit (the first key alphabetically). The room the front door opens into is the living room in
            # every peopled plan. Only presence_seed reads the word `hall` here: light_state falls through to the
            # style kind, the client's ROLE_RULES and tall-room test have no such role.
            er["role"] = "hall"
        # fx is a fraction of the entrance room's width, counted from its LEFT edge before any mirror
        ex =er["rect"][0] + (er["rect"][2] - er["rect"][0]) * ((1.0 - fx) if mirror else fx)
        if self._entrance_x is not None:
            # a round room's door at its plan x (the lighthouse's: on the drum's south facet), shifted and mirrored
            ex = -(self._entrance_x - cx) if mirror else self._entrance_x - cx
        capacity = 0
        for r in rooms:
            for d in r["dress"]:
                if d["op"] == "beds":
                    capacity += BED_CAPACITY.get(d["name"], 1) * d["n"]
        plan = {"kind": self.kind, "key": self.key, "w": w, "l": l, "rooms": rooms,
                "links": list(self.links), "door_opts": dict(self.door_opts),
                "entrance": {"room": room_key, "x": ex, "y": er["rect"][1]},
                "capacity": capacity, "headcount": self.headcount, "mirrored": bool(mirror)}
        if self.parts:
            # (added only when there is a machine, so every other kind's plan dict is unchanged)
            plan["machine_parts"] = [
                dict(pt, x=(-(pt["x"] - cx) if mirror else pt["x"] - cx), y=pt["y"] - cy,
                     axis=((-pt["axis"][0] if mirror else pt["axis"][0]), pt["axis"][1], pt["axis"][2]))
                for pt in self.parts]
        return plan


def _nbeds(headcount, spare=1):
    return max(1, int(headcount)) + spare


def _table_set(fx=0.55, fy=0.5, benches=True):
    out = [_free("Table", fx, fy, must=True)]
    if benches:
        out += [_near("Bench", "Table", 0.0, -0.85, face=(0.0, 1.0)),
                _near("Bench", "Table", 0.0, 0.85, face=(0.0, -1.0))]
    return out


# ---------------------------------------------------------------------------
# The twelve plans. Rects are (x1, y1, x2, y2); the front is -y. Each tiles its footprint (no gaps) so every
# link has a wall to put its door on; the builder centres the plan on (0, 0).
# ---------------------------------------------------------------------------
def _hunters_cabin(key, headcount, bearing):
    p = _P("Hunter's Cabin", key, headcount)
    floor = _pick(("rushes", "planks", "dirt"), key, "hallfloor")
    p.room("hall", "Hall & Kitchen", (-6, -4.5, 1.5, 2.0), kind="hall", floor=floor, dress=[
        _wall("Hearth", "W", 0.5, must=True), *_table_set(),
        _wall("Cauldron", "W", 0.18), _wall("Weapon Rack", "E", 0.85), _wall("Shelf", "N", 0.9),
        _wall("Hanging Herbs", "S", 0.85), _wall("Lantern", "S", 0.72), _wall("Rushlight Holder", "W", 0.82),
        _scatter(("Barrel", "Basket", "Chest", "Sack"), 3)])
    p.room("stairs0", "Stairs", (-6, 2.0, -3.5, 4.5), kind="stair", floor="stone", windows=False)
    p.room("larder", "Larder", (-3.5, 2.0, 1.5, 4.5), kind="storage", floor="dirt", dress=[
        _wall("Shelf", "N", 0.3), _wall("Barrel", "N", 0.75), _scatter(("Sack Pile", "Basket", "Barrel", "Crate"), 3)])
    p.room("shed", "Skinning Shed", (1.5, -4.5, 6, 4.5), kind="workshop", floor="dirt", dress=[
        _wall("Drying Rack", "E", 0.28), _wall("Drying Rack", "E", 0.7),
        _wall("Antler Trophy", "N", 0.5), _wall("Stretched Hide", "N", 0.18), _wall("Stretched Hide", "N", 0.84),
        _free("Butcher Block", 0.42, 0.62), _free("Wash Tub", 0.45, 0.3), _wall("Barrel", "S", 0.8),
        _wall("Tool Rack", "S", 0.3), _wall("Rushlight Holder", "S", 0.75)])
    p.room("loft", "Sleeping Loft", (-6, -4.5, 1.5, 2.0), z=1, kind="bedroom", floor="planks", dress=[
        _beds("Bed", _nbeds(headcount)), _scatter(("Chest", "Chest", "Basket", "Washbasin"), 3),
        _free("Stool", 0.5, 0.5), _wall("Rushlight Holder", "S", 0.5)])
    p.room("stairs1", "Stairs", (-6, 2.0, -3.5, 4.5), z=1, kind="stair", floor="planks", windows=False)
    for a, b in (("hall", "stairs0"), ("hall", "larder"), ("hall", "shed"), ("stairs0", "stairs1"),
                 ("stairs1", "loft")):
        p.link(a, b)
    p.entrance("hall", 0.3)
    return p.finish(_u(key, "mirror") < 0.5)


def _shepherds_hut(key, headcount, bearing):
    # THE LOOK SPIKE (S7, 2026-10-05): ONE room under a turf roof. The fold is NOT a room: it is a pen of
    # hurdles on the open ground beside the hut (EXTERIORS' `pens`, stood in the host's wild room by
    # open_country.ensure_landmark_host), where the shepherd works by day.
    p = _P("Shepherd's Hut", key, headcount)
    n = _nbeds(headcount, 0)
    p.room("hut", "Hut", (-2.75, -3.25, 2.75, 3.25), kind="hall", floor="dirt", wall="stone", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), _beds("Straw Pallet", 1),
        _free("Table", 0.6, 0.45), _near("Stool", "Table", 0.0, -0.8), _near("Stool", "Table", 0.0, 0.8),
        _wall("Crook Rack", "N", 0.7), _wall("Shelf", "S", 0.8), _wall("Lantern", "S", 0.3),
        _wall("Rushlight Holder", "W", 0.88), _scatter(("Chest", "Sack", "Basket", "Cauldron"), 3)])
    p.entrance("hut", 0.4)
    return p.finish(_u(key, "mirror") < 0.5)


def _alpine_cabin(key, headcount, bearing):
    p = _P("Alpine Cabin", key, headcount)
    n = _nbeds(headcount)
    p.room("cabin", "Cabin", (-5, -3.25, 1, 3.25), kind="hall", floor="stone", wall="stone", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), *_table_set(0.62, 0.45),
        _wall("Cheese Press", "N", 0.7), _wall("Crook Rack", "S", 0.85), _wall("Shelf", "W", 0.15),
        _wall("Lantern", "S", 0.3), _wall("Rushlight Holder", "W", 0.85),
        _scatter(("Chest", "Barrel", "Sack", "Cauldron"), 3)])
    p.room("byre", "Byre", (1, -3.25, 5, 3.25), kind="workshop", floor="dirt", wall="stone", dress=[
        _wall("Cattle Stall", "E", 0.3), _wall("Cattle Stall", "E", 0.72), _free("Hay Pile", 0.4, 0.5),
        _wall("Hay Rack", "N", 0.4), _wall("Rushlight Holder", "S", 0.5)])
    p.link("cabin", "byre")
    p.entrance("cabin", 0.4)
    return p.finish(_u(key, "mirror") < 0.5)


def _fishing_shack(key, headcount, bearing):
    p = _P("Fishing Shack", key, headcount)
    n = _nbeds(headcount, 0)
    p.room("shack", "Shack", (-4.5, -2.75, 1, 2.75), kind="hall", floor="dirt", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), _beds("Straw Pallet", 1),
        _free("Table", 0.6, 0.45), _near("Stool", "Table", 0.0, -0.8), _near("Stool", "Table", 0.0, 0.8),
        _wall("Fishing Net", "S", 0.8), _wall("Shelf", "N", 0.7), _wall("Lantern", "S", 0.3),
        _wall("Rushlight Holder", "W", 0.88), _scatter(("Fish Crate", "Barrel", "Chest", "Basket"), 3)])
    p.room("nets", "Net Store", (1, -2.75, 4.5, 2.75), kind="storage", floor="dirt", dress=[
        _wall("Net Rack", "E", 0.3), _wall("Net Rack", "E", 0.72), _wall("Fishing Net", "N", 0.5),
        _wall("Fishing Net", "S", 0.6), _free("Rope Coil", 0.4, 0.5), _wall("Fish Crate", "N", 0.2),
        _wall("Barrel", "N", 0.86), _wall("Rushlight Holder", "S", 0.2)])
    p.link("shack", "nets")
    p.entrance("shack", 0.4)
    # the net store (and its door to the water) stands on the water's side
    return p.finish(_water_mirror(key, bearing))


def _ferry_crossing(key, headcount, bearing):
    p = _P("Ferry Crossing", key, headcount)
    n = _nbeds(headcount)
    p.room("house", "Ferryman's House", (-6.5, -3.5, 0, 3.5), kind="hall", floor="planks", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), *_table_set(0.6, 0.5),
        _wall("Cauldron", "W", 0.15), _wall("Shelf", "N", 0.7), _wall("Chest", "S", 0.85),
        _free("Rope Coil", 0.8, 0.8), _wall("Lantern", "S", 0.3), _wall("Rushlight Holder", "N", 0.2)])
    p.room("landing", "Landing", (0, -3.5, 6.5, 3.5), kind="workshop", floor="planks", dress=[
        _free("Rowing Boat", 0.65, 0.5, must=True), _free("Rope Coil", 0.2, 0.2), _free("Rope Coil", 0.2, 0.8),
        _wall("Tool Rack", "N", 0.3), _wall("Barrel", "S", 0.25), _wall("Crate", "S", 0.45),
        _wall("Lantern", "N", 0.62), _wall("Lantern", "S", 0.62)])
    p.link("house", "landing")
    p.entrance("house", 0.35)
    return p.finish(_water_mirror(key, bearing))


def _charcoal_kiln(key, headcount, bearing):
    p = _P("Charcoal Burner's Kiln", key, headcount)
    n = _nbeds(headcount)
    p.room("hut", "Burner's Hut", (-6, -4.25, -0.5, 1.25), kind="hall", floor="dirt", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), *_table_set(0.62, 0.5, benches=False),
        _near("Stool", "Table", 0.0, -0.8), _wall("Shelf", "N", 0.75), _wall("Lantern", "S", 0.75),
        _wall("Rushlight Holder", "W", 0.88), _scatter(("Chest", "Sack", "Basket", "Washbasin"), 3)])
    p.room("shed", "Charcoal Shed", (-6, 1.25, -0.5, 4.25), kind="storage", floor="dirt", dress=[
        _wall("Charcoal Bin", "W", 0.3), _wall("Charcoal Bin", "N", 0.5), _wall("Sack Pile", "W", 0.78),
        _wall("Tool Rack", "N", 0.2), _wall("Rushlight Holder", "N", 0.8)])
    p.room("yard", "Kiln Yard", (-0.5, -4.25, 6, 4.25), kind="courtyard", floor="dirt", wall="timber",
           windows=False, dress=[
        _free("Charcoal Kiln", 0.5, 0.45, must=True), _wall("Log Stack", "E", 0.2), _wall("Log Stack", "E", 0.78),
        _wall("Woodpile", "N", 0.7), _wall("Sack Pile", "S", 0.4), _free("Campfire", 0.5, 0.88),
        _near("Log Bench", "Campfire", 0.0, -1.4, face=(0.0, 1.0)), _wall("Lantern", "W", 0.7),
        _wall("Lantern", "W", 0.2)])
    p.link("hut", "shed")
    p.link("hut", "yard")
    p.link("shed", "yard")
    p.entrance("hut", 0.5)
    return p.finish(_u(key, "mirror") < 0.5)


# THE LIGHTHOUSE TOWER (the look spike, S7, 2026-10-05). The first plan stacked three square rooms, and drawn
# from outside it was a box of rooms (the user: "a lighthouse that was stacked rooms"). It is a ROUND, TAPERING
# stone tower now, and every room is a rect INSCRIBED in the drum at its own storey: the drum's inner radius at
# the head of storey z is LIGHTHOUSE_TOWER's radius there less its wall, and each rect's far corners keep
# inside it (validate_plan's `inscribed` check, landmark_probe). A spiral stair climbs a shaft on the west side
# (the same rect on every storey, as validate_plan's stair rule needs), and the top storey is the LAMP GALLERY:
# four OPEN pieces (style kind 'courtyard', no walls -- the balcony round the lantern) and the stair head, round
# the glazed lantern on the tower's axis, which holds the Great Lamp. The client's storey pitch is 3.4 m
# (InteriorTier LEVEL_HEIGHT; a lighthouse is no tall castle), so the gallery's deck stands at 4 x 3.4 m.
# (Spike review, 2026-10-05: at r 5.4 -> 4.2 over four storeys it read as a squat drum, height ~1.8x its
# width; a lighthouse reads at 3x and more. Slimmer and two storeys taller: ~26.6 m to the cap on an 8.8 m base.)
# (ROUND ROOMS, 2026-10-05: the user, "the inside isn't really reflective of this circular tower". The rects are
# gone: every storey's rooms are the DRUM itself, a 20-gon (_drum) of the storey's inner radius cut by one SECTOR
# on the west -- an inner flat face at x = -0.95 and radial sides at 180 +- 32 degrees. The room is drum - SECTOR,
# the stair drum ^ SECTOR (it always reaches the wall), and every storey's stair contains one identical CORE,
# SECTOR ^ drum_5, where the client stands the spiral (the vertical link's point). At the deck the lantern is
# disc(1.6) - SECTOR, the stair head is the core, and the open gallery the rest of the deck, cut north and south.
# The tower's radii are the approved exterior's and are not changed for the rooms.)
LIGHTHOUSE_TOWER = {"r_base": 4.4, "r_top": 3.5, "wall": 0.5, "deck_z": 6, "storey": 3.4,
                    "deck_r": 4.2, "parapet": 1.1, "lantern_r": 1.6, "lantern_h": 3.4, "cap_h": 2.8}


def tower_inner_radius(z, tower=LIGHTHOUSE_TOWER):
    """The drum's inner radius at the HEAD of storey z (the narrowest point of that storey's walls)."""
    shaft = tower["deck_z"] * tower["storey"]
    h = min(shaft, (z + 1) * tower["storey"])
    return tower["r_base"] + (tower["r_top"] - tower["r_base"]) * (h / shaft) - tower["wall"]


def _drum(r, n=20):
    """A regular n-gon of circumradius r with a FACET centred due south (for n = 20 its vertices stand at
    -81 + 18k degrees): a round storey's floor, as a ring [(x, y)]. Every vertex is ON the radius, so a drum
    of the storey's inner radius keeps inside the tower's wall."""
    step = 360.0 / n
    a0 = -90.0 + step / 2.0
    return [(r * math.cos(math.radians(a0 + step * k)), r * math.sin(math.radians(a0 + step * k)))
            for k in range(n)]


# THE STAIR SECTOR: the west wedge of the drum the spiral stair takes on every storey. Its inner flat face stands
# at x = -0.95, its radial sides at 180 +- 32 degrees, and it runs out far past the deck (12 m) so that a drum cut
# by it always loses the whole wedge to its wall.
SECTOR_X = -0.95
SECTOR_HALF = 32.0


def _sector_ring(far=12.0):
    y0 = -SECTOR_X * math.tan(math.radians(SECTOR_HALF))      # where the radial sides meet the inner face
    a1, a2 = math.radians(180.0 - SECTOR_HALF), math.radians(180.0 + SECTOR_HALF)
    return [(SECTOR_X, -y0), (SECTOR_X, y0), (far * math.cos(a1), far * math.sin(a1)),
            (far * math.cos(a2), far * math.sin(a2))]


SECTOR = _sector_ring()


def _ring_of(g):
    """A shapely polygon's outer ring as [(x, y)] (no closing point). A cut that leaves a sliver beside the
    room (a MultiPolygon) keeps its largest piece."""
    if g.geom_type != "Polygon":
        parts = [q for q in getattr(g, "geoms", []) if q.geom_type == "Polygon"]
        g = max(parts, key=lambda q: q.area)
    return [(float(x), float(y)) for x, y in list(g.exterior.coords)[:-1]]


_LH_RINGS = {}


def _lighthouse_rings():
    """The lighthouse's rings in the tower's own frame (the axis on (0, 0)): key-independent, so computed once.
    room{z} = drum_z - SECTOR, stairs{z} = drum_z ^ SECTOR, core = drum_5 ^ SECTOR (the stair every storey
    shares), lantern = disc(lantern_r) - SECTOR, gallery_n / gallery_s = the deck less the lantern and the core,
    cut along y = 0."""
    if _LH_RINGS:
        return _LH_RINGS
    from shapely.geometry import Polygon, box
    t = LIGHTHOUSE_TOWER
    top = t["deck_z"]
    sector = Polygon(SECTOR)
    drums = {z: Polygon(_drum(tower_inner_radius(z))) for z in range(top)}
    out = {}
    for z in range(top):
        out[f"room{z}"] = _ring_of(drums[z].difference(sector))
        out[f"stairs{z}"] = _ring_of(drums[z].intersection(sector))
    core_g = drums[top - 1].intersection(sector)       # the same call as stairs5: the core IS the top stair
    out["core"] = _ring_of(core_g)
    lantern_g = Polygon(_drum(t["lantern_r"], 24)).difference(sector)
    out["lantern"] = _ring_of(lantern_g)
    # deck - (lantern u core), as two differences so the gallery's ring takes the lantern's and core's vertices
    gallery = Polygon(_drum(t["deck_r"], 24)).difference(lantern_g).difference(core_g)
    out["gallery_n"] = _ring_of(gallery.intersection(box(-50.0, 0.0, 50.0, 50.0)))
    out["gallery_s"] = _ring_of(gallery.intersection(box(-50.0, -50.0, 50.0, 0.0)))
    _LH_RINGS.update(out)
    return _LH_RINGS


def _lighthouse(key, headcount, bearing):
    p = _P("Lighthouse", key, headcount)
    n = _nbeds(headcount, 0)
    # The drum narrows to 3.0 m inside at the watch room: the stair (the planner's 1.9 m minimum a side) hugs the
    # west wall, and the rooms fill the east. The oil lives in the loft; the ground floor is the keeper's.
    # (Round rooms: the stair is the west SECTOR of each storey's drum, the room the rest of it; see above.)
    g = _lighthouse_rings()
    top = LIGHTHOUSE_TOWER["deck_z"]

    def stairs(z):
        # the spiral stair of storey z: the drum's west sector, carrying the core every storey shares
        p.room(f"stairs{z}", "Stairs", None, z=z, kind="stair", floor="stone", wall="stone", windows=False,
               poly=g[f"stairs{z}"], core=g["core"], stair_kind="spiral")

    p.room("keeper", "Keeper's Room", None, kind="hall", floor="stone", wall="stone", poly=g["room0"], dress=[
        _wall("Hearth", "E", 0.5, must=True), *_table_set(0.45, 0.4, benches=False),
        _near("Stool", "Table", 0.0, 0.8), _wall("Shelf", "N", 0.6), _wall("Lantern", "S", 0.8),
        _wall("Rushlight Holder", "E", 0.15), _scatter(("Chest", "Basket", "Cauldron", "Oil Cask"), 2)])
    stairs(0)
    p.room("chamber", "Keeper's Chamber", None, z=1, kind="bedroom", floor="planks",
           wall="stone", poly=g["room1"], dress=[_beds("Bed", n), _scatter(("Chest", "Washbasin", "Basket"), 2),
                                                 _free("Stool", 0.5, 0.5), _wall("Rushlight Holder", "S", 0.5)])
    stairs(1)
    p.room("store", "Store Room", None, z=2, kind="storage", floor="planks", wall="stone",
           light_role=DARK_ROLE, poly=g["room2"], dress=[
        _wall("Oil Cask", "E", 0.3), _wall("Oil Cask", "E", 0.7), _wall("Cask Rack", "N", 0.5),
        _wall("Tool Rack", "S", 0.6), _scatter(("Crate", "Barrel", "Sack"), 2), _wall("Lantern", "N", 0.15)])
    stairs(2)
    p.room("upper", "Upper Chamber", None, z=3, kind="storage", floor="planks", wall="stone",
           light_role=DARK_ROLE, poly=g["room3"],
           dress=[_wall("Chest", "E", 0.5), _scatter(("Crate", "Sack", "Basket"), 2)])
    stairs(3)
    p.room("loft", "Oil Loft", None, z=4, kind="storage", floor="planks", wall="stone",
           light_role=DARK_ROLE, poly=g["room4"], dress=[_wall("Oil Cask", "E", 0.3), _wall("Oil Cask", "E", 0.7)])
    stairs(4)
    p.room("watch", "Watch Room", None, z=5, kind="hall", floor="planks", wall="stone", poly=g["room5"],
           dress=[_free("Stool", 0.5, 0.45), _wall("Chest", "E", 0.5), _wall("Rushlight Holder", "S", 0.5)])
    stairs(5)
    # ---- the lamp gallery: the open balcony round the lantern -------------------------------------
    # (the stair head is the core itself; the lantern is clipped by the sector; the gallery is the rest of the
    # deck in two open pieces, north and south of the axis)
    p.room("stairs6", "Stair Head", None, z=top, kind="courtyard", floor="stone", wall="stone", windows=False,
           poly=g["core"], core=g["core"], stair_kind="spiral")
    p.room("lantern", "Lantern", None, z=top, kind="guard", floor="stone", wall="stone",
           windows="all", light_role=WATCH_ROLE, poly=g["lantern"],
           dress=[_free("Great Lamp", 0.5, 0.5, must=True)])
    p.room("gallery_s", "Lamp Gallery", None, z=top, kind="courtyard", floor="stone",
           wall="stone", windows=False, light_role=WATCH_ROLE, poly=g["gallery_s"],
           dress=[_free("Cresset", 0.85, 0.4)])
    p.room("gallery_n", "Lamp Gallery", None, z=top, kind="courtyard", floor="stone",
           wall="stone", windows=False, light_role=WATCH_ROLE, poly=g["gallery_n"],
           dress=[_free("Cresset", 0.15, 0.6)])
    for a, b in (("keeper", "stairs0"), ("stairs0", "stairs1"), ("stairs1", "chamber"),
                 ("stairs1", "stairs2"), ("stairs2", "store"), ("stairs2", "stairs3"), ("stairs3", "upper"),
                 ("stairs3", "stairs4"), ("stairs4", "loft"), ("stairs4", "stairs5"), ("stairs5", "watch"),
                 ("stairs5", "stairs6"), ("stairs6", "gallery_s"), ("stairs6", "gallery_n"), ("stairs6", "lantern"),
                 ("gallery_n", "gallery_s"), ("gallery_s", "lantern")):
        p.link(a, b)
    # the front door at x = 0, on the keeper's room's south facet (exterior_of puts the drum's door at the same x)
    p.entrance("keeper", 0.5, x=0.0)
    return p.finish(_u(key, "mirror") < 0.5)


def _mine_shaft(key, headcount, bearing):
    p = _P("Mine Shaft", key, headcount)
    stairs = (-2, 4.5, 1, 7.5)
    p.room("pithead", "Pithead", (-6, -5, 2, 0.5), kind="workshop", floor="dirt", wall="timber", dress=[
        _free("Winch", 0.45, 0.5, must=True), _wall("Tool Rack", "N", 0.2), _wall("Tool Rack", "W", 0.5),
        _wall("Ore Barrow", "W", 0.2), _wall("Ore Barrow", "S", 0.8), _wall("Crate Stack", "S", 0.15),
        _wall("Barrel", "E", 0.2), _wall("Lantern", "S", 0.4), _wall("Lantern", "N", 0.8),
        _free("Bench", 0.82, 0.8, face=(0.0, -1.0)), _scatter(("Sack Pile", "Chest"), 2)])
    p.room("bothy", "Miners' Bothy", (2, -5, 6, 0.5), kind="bedroom", floor="planks", wall="timber", dress=[
        _wall("Hearth", "E", 0.5, must=True), _beds("Bunk Bed", max(1, (headcount + 1) // 2)),
        _beds("Bedroll", 1), _free("Stool", 0.45, 0.5), _wall("Chest", "N", 0.3),
        _wall("Rushlight Holder", "W", 0.85)])
    p.room("adit", "Adit", (-2, 0.5, 1, 4.5), kind="passage", floor="dirt", wall="stone", windows=False,
           light_role=DARK_ROLE, dress=[_wall("Torch Bracket", "W", 0.3), _wall("Torch Bracket", "E", 0.7),
                                        _free("Ore Barrow", 0.5, 0.55)])
    p.room("stairs0", "Stairs Down", stairs, kind="stair", floor="stone", wall="stone", windows=False,
           light_role=DARK_ROLE)
    p.room("stairs1", "Stairs Down", stairs, z=-1, kind="stair", floor="stone", wall="stone", windows=False,
           light_role=DARK_ROLE)
    p.room("gallery", "Gallery", (-6, 0.5, -2, 7.5), z=-1, kind="passage", floor="dirt", wall="stone",
           windows=False, light_role=DARK_ROLE, dress=[
        _wall("Torch Bracket", "W", 0.3), _wall("Torch Bracket", "W", 0.8),
        _free("Pit Prop", 0.3, 0.25), _free("Pit Prop", 0.7, 0.25), _free("Pit Prop", 0.3, 0.75),
        _free("Pit Prop", 0.7, 0.75), _wall("Tool Rack", "N", 0.4), _free("Ore Barrow", 0.5, 0.5),
        _free("Stones", 0.5, 0.15), _wall("Boulder", "W", 0.55)])
    p.room("face", "Ore Face", (1, 0.5, 6, 7.5), z=-1, kind="passage", floor="dirt", wall="stone",
           windows=False, light_role=DARK_ROLE, dress=[
        _wall("Torch Bracket", "E", 0.3), _wall("Torch Bracket", "N", 0.5), _free("Pit Prop", 0.3, 0.3),
        _free("Pit Prop", 0.3, 0.7), _wall("Boulder", "E", 0.6), _wall("Boulder", "E", 0.85),
        _free("Stones", 0.6, 0.25), _free("Stones", 0.65, 0.55), _free("Stones", 0.55, 0.85),
        _wall("Ore Barrow", "N", 0.8)])
    for a, b in (("pithead", "bothy"), ("pithead", "adit"), ("adit", "stairs0"), ("stairs0", "stairs1"),
                 ("stairs1", "gallery"), ("stairs1", "face")):
        p.link(a, b)
    p.entrance("pithead", 0.4)
    return p.finish(_u(key, "mirror") < 0.5)


def _rangers_outpost(key, headcount, bearing):
    p = _P("Ranger's Outpost", key, headcount)
    n = _nbeds(headcount)
    stairs = (1.5, 0.5, 5, 4)
    p.room("lodge", "Lodge", (-5, -4, 1.5, 4), kind="hall", floor=_pick(("planks", "rushes"), key, "lodgefloor"),
           dress=[_wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), *_table_set(0.55, 0.42),
                  _wall("Weapon Rack", "N", 0.35), _wall("Weapon Rack", "N", 0.7), _wall("Shelf", "E", 0.8),
                  _wall("Cauldron", "W", 0.15), _wall("Lantern", "S", 0.75), _wall("Rushlight Holder", "W", 0.85),
                  _scatter(("Chest", "Barrel", "Basket"), 3)])
    p.room("stable", "Stable Bay", (1.5, -4, 5, 0.5), kind="workshop", floor="dirt", dress=[
        _wall("Horse Stall", "E", 0.5, must=True), _wall("Hay Rack", "S", 0.3), _free("Hay Pile", 0.4, 0.55),
        _wall("Tool Rack", "N", 0.4), _wall("Rushlight Holder", "S", 0.8)])
    p.room("stairs0", "Stairs", stairs, kind="stair", floor="stone", windows=False)
    p.room("stairs1", "Stairs", stairs, z=1, kind="stair", floor="planks", windows=False)
    p.room("platform", "Watch Platform", (-5, -4, 1.5, 4), z=1, kind="guard", floor="planks", wall="timber",
           windows="all", light_role=WATCH_ROLE, dress=[
        _wall("Watch Post", "N", 0.3), _wall("Watch Post", "S", 0.7), _wall("Lantern", "W", 0.3),
        _wall("Lantern", "E", 0.7), _wall("Barrel", "W", 0.75), _free("Bench", 0.5, 0.5)])
    for a, b in (("lodge", "stairs0"), ("lodge", "stable"), ("stairs0", "stairs1"), ("stairs1", "platform")):
        p.link(a, b)
    p.entrance("lodge", 0.3)
    return p.finish(_u(key, "mirror") < 0.5)


def _swamp_witchs_hut(key, headcount, bearing):
    p = _P("Swamp Witch's Hut", key, 0)
    p.room("hut", "Hut", (-3.5, -3, 3.5, 3), kind="hall", floor="dirt", wall="timber", dress=[
        _wall("Hearth", "W", 0.5, must=True), _free("Cauldron", 0.3, 0.5, must=True), _wall("Still", "E", 0.3),
        _beds("Bed", 1), _beds("Straw Pallet", 1), *_table_set(0.62, 0.62, benches=False),
        _near("Stool", "Table", 0.0, -0.8), _wall("Hanging Herbs", "N", 0.2), _wall("Hanging Herbs", "N", 0.4),
        _wall("Hanging Herbs", "N", 0.6), _wall("Hanging Herbs", "N", 0.8), _wall("Shelf", "E", 0.7),
        _wall("Cupboard", "S", 0.8), _wall("Broom", "S", 0.35), _wall("Rushlight Holder", "W", 0.85),
        _wall("Rushlight Holder", "E", 0.5), _scatter(("Basket", "Basket", "Barrel", "Chest"), 4)])
    p.entrance("hut", 0.5)
    return p.finish(_u(key, "mirror") < 0.5)


def _smugglers_cove(key, headcount, bearing):
    p = _P("Smuggler's Cove", key, 0)
    p.room("landing", "Cave Landing", (-6, -6, 6, 0), kind="workshop", floor="stone", wall="stone", windows=False,
           dress=[_free("Rowing Boat", 0.3, 0.5), _free("Rowing Boat", 0.72, 0.55), _free("Rope Coil", 0.5, 0.3),
                  _wall("Crate Stack", "N", 0.85), _wall("Barrel", "N", 0.1), _wall("Lantern", "W", 0.5),
                  _wall("Lantern", "E", 0.5), _wall("Torch Bracket", "N", 0.5)])
    p.room("store", "Smugglers' Store", (-6, 0, 2, 6), kind="storage", floor="dirt", wall="stone", windows=False,
           light_role=DARK_ROLE, dress=[
        _wall("Cask Rack", "W", 0.5), _wall("Crate Stack", "N", 0.25), _wall("Crate Stack", "N", 0.6),
        _wall("Barrel", "S", 0.2), _wall("Barrel", "S", 0.7), _wall("Torch Bracket", "W", 0.2),
        _wall("Torch Bracket", "N", 0.85), _scatter(("Crate", "Barrel", "Sack Pile", "Chest"), 4)])
    p.room("chamber", "Hidden Chamber", (2, 0, 6, 6), kind="storage", floor="dirt", wall="stone", windows=False,
           light_role=DARK_ROLE, dress=[
        _wall("Chest", "E", 0.3), _wall("Chest", "E", 0.7), _wall("Crate Stack", "N", 0.5),
        _wall("Weapon Rack", "S", 0.6), _beds("Bedroll", 2), _wall("Torch Bracket", "E", 0.5)])
    p.link("landing", "store")
    # the chamber is the one thing a cove keeps behind a barred door
    p.link("store", "chamber", locked=True, dc=15, door="small")
    p.entrance("landing", 0.5)
    return p.finish(_u(key, "mirror") < 0.5)


def _bandit_hideout(key, headcount, bearing):
    p = _P("Bandit Hideout", key, 0)
    p.room("den", "Den", (-5, -3.5, 5, 3.5), kind="hall", floor="dirt", wall="stone", windows=False, dress=[
        _free("Campfire", 0.5, 0.45, must=True), _near("Log Bench", "Campfire", 0.0, -1.5, face=(0.0, 1.0)),
        _near("Log Bench", "Campfire", 0.0, 1.5, face=(0.0, -1.0)), _beds("Bedroll", 4, ("N", "W", "E", "S")),
        _wall("Chest", "E", 0.5), _wall("Chest", "W", 0.5), _wall("Crate Stack", "N", 0.5),
        _wall("Barrel", "N", 0.85), _wall("Sack Pile", "E", 0.15), _wall("Weapon Rack", "S", 0.7),
        _wall("Torch Bracket", "N", 0.2), _wall("Torch Bracket", "S", 0.4)])
    p.room("lookout", "Lookout", (-2, 3.5, 2, 6.5), kind="courtyard", floor="dirt", wall="stone", windows=False,
           dress=[_wall("Watch Post", "N", 0.5), _wall("Boulder", "W", 0.5), _wall("Boulder", "E", 0.5),
                  _wall("Lantern", "W", 0.2)])
    p.link("den", "lookout")
    p.entrance("den", 0.5)
    return p.finish(_u(key, "mirror") < 0.5)


# THE FROZEN v1 (POI interiors P1, 2026-11-01). The twelve planners above are what every landmark minted BEFORE P1 was
# laid out by; a landmark with `plan_key` rooms and no `landmark_plan` stamp of version 2 is served THESE, its exterior
# and rooms, forever (plan_landmark(..., opts={"version": 1}); landmark_v2_probe proves it byte for byte against
# landmark_v1_golden.json). NEVER edit them or any helper they call (`_P`, `_beds`, `_nbeds`'s default, `_table_set`,
# the tables above): a new mint is laid out by the v2 planners below (`_v2_planner`), which build on these rects.
_V1_PLANNERS = {
    "Hunter's Cabin": _hunters_cabin, "Shepherd's Hut": _shepherds_hut, "Alpine Cabin": _alpine_cabin,
    "Fishing Shack": _fishing_shack, "Ferry Crossing": _ferry_crossing, "Charcoal Burner's Kiln": _charcoal_kiln,
    "Lighthouse": _lighthouse, "Mine Shaft": _mine_shaft, "Ranger's Outpost": _rangers_outpost,
    "Swamp Witch's Hut": _swamp_witchs_hut, "Smuggler's Cove": _smugglers_cove, "Bandit Hideout": _bandit_hideout,
}


# ---------------------------------------------------------------------------
# THE MILLS (the machine slice, 2026-11-01): the Watermill and the Windmill, each planned from ONE plan that
# feeds both the inside (rooms, furniture) and the outside (exterior_of), with the gear train described in
# `plan["machine_parts"]` (CONTRACT section 2): positions in the plan's frame, no AssetPoint for a part, and the
# furnisher told to keep the machine's floor clear (`keep` circles on the rooms).
#
# WHAT A RE-PLAN MUST REPRODUCE. plan_landmark is pure and is re-run (open_country.ensure_landmark_host,
# wild_map._landmark_local) to match the minted rooms by `plan_key` and storey. Everything the world decides at
# MINT time -- the kit (county wealth), the pairs of stones (the county's mill level), which side the stream is on
# (water bearing + the lot's angle), the angle itself -- is therefore written into the Structure's `landmark_plan`
# stamp and handed back as `opts`; a re-plan from the stamp is exact. No room key or storey ever depends on them.
# ---------------------------------------------------------------------------
MILL_KINDS = ("Watermill", "Windmill")
MILL_KITS = ("plank", "timber_frame", "stone_timber")
MILL_PLAN_VERSION = 2
MILL_BUCKET_DEPTH = 0.42        # the wheel's lowest bucket below the race's water (works.ts layWheel: hub = level + R - 0.42)
# THE WHEEL'S HUB is fixed LOW (about 1.05-1.2 m above the gear floor = the pad, y = 0): the client hangs the outside
# wheel at the descriptor's hub height, and the gear train only fits a 3.4 m storey when the hub is that low. The
# RACE's water surface then follows the wheel -- level = hub - R + 0.42, below the pad -- so the lowest buckets sit
# 0.42 m under it (the user: "Wheel isn't in the water"). Same frame as the layout's y: the pad is 0.


def mill_opts_of(blob, kind):
    """The planner opts a STAMPED mill was minted with (its blob's `landmark_plan`), or None for a mill that
    carries no stamp (an old world's, minted by poi_generator): everything new routes on this."""
    stamp = blob.get("landmark_plan") if isinstance(blob, dict) else None
    if not isinstance(stamp, dict) or stamp.get("kind") != kind:
        return None
    try:
        if int(stamp.get("version") or 0) < MILL_PLAN_VERSION:
            return None
    except (TypeError, ValueError):
        return None
    return {k: stamp[k] for k in ("kit", "pairs", "mirror", "angle") if k in stamp}


def is_stamped_mill(blob, kind):
    return kind in MILL_KINDS and mill_opts_of(blob, kind) is not None


def _mill_kit(key, wealth):
    """plank | timber_frame | stone_timber: the county's wealth (0..1, None = middling) plus a keyed draw."""
    w = 0.35 if wealth is None else max(0.0, min(1.0, float(wealth)))
    score = w + 0.7 * (_u(key, "mill|kit") - 0.5)
    return "stone_timber" if score >= 0.72 else ("timber_frame" if score >= 0.30 else "plank")


def _mill_opts(key, bearing, o):
    """(kit, pairs, mirror, angle) from the stamp's values when given, else from the world's (wealth, level)."""
    o = o or {}
    kit = o.get("kit") if o.get("kit") in MILL_KITS else _mill_kit(key, o.get("wealth"))
    if o.get("pairs") in (1, 2):
        pairs = int(o["pairs"])
    else:
        try:
            pairs = 2 if int(o.get("level") or 1) >= 2 else 1
        except (TypeError, ValueError):
            pairs = 1
    angle = float(o.get("angle") or 0.0)
    return kit, pairs, o.get("mirror"), angle


def _stream_mirror(key, bearing, angle):
    """True when the wheel's stream side is the plan's -x (the raw watermill plan puts it on +x). The plan's +x
    axis in the world's (east, south) frame is (cos angle, sin angle) (wild_map's to_local); the river lies along
    `bearing` (0 = north, clockwise; wild_map._dir). No river bearing, or one square to the axis: the key decides."""
    if bearing is not None:
        th = math.radians(float(angle or 0.0))
        b = math.radians(float(bearing))
        p = math.sin(b) * math.cos(th) + (-math.cos(b)) * math.sin(th)
        if p >= 0.2:
            return False
        if p <= -0.2:
            return True
    return _u(key, "mill|mirror") < 0.5


def _watermill(key, headcount, bearing, opts=None):
    """THE WATERMILL. Two storeys over one footprint (the wheel stands outside the stream-side wall, x = W raw):
      z0  Mill Floor (the gear floor: pit wheel, wallower, the upright shaft's foot, the meal bins, sacks, and the
          miller's corner -- hearth, bed, table, stood by zones), Stairs, Meal Store
      z1  Stone Floor (the great spur, the stone nuts, the stones on their hurst, hoppers, the sack hoist), Stairs,
          Grain Bins
    The machine is described in `machine_parts` (CONTRACT section 2), not dressed as props."""
    kit, pairs, mirror, angle = _mill_opts(key, bearing, opts)
    if mirror is None:
        mirror = _stream_mirror(key, bearing, angle)
    mirror = bool(mirror)

    def u(tag):
        return _u(key, f"wm|{tag}")

    W = round(9.0 + 2.0 * u("w"), 1)
    L = round(9.8 + 1.8 * u("l"), 1)
    sl = round(2.9 + 0.4 * u("sl"), 1)
    sw = round(2.3 + 0.4 * u("sw"), 1)
    dep = round(L - sl, 2)                          # the front rooms' depth (the stair + store block is behind)
    floor0 = {"plank": "dirt", "timber_frame": "planks", "stone_timber": "stone"}[kit]
    wall = "stone" if kit == "stone_timber" else "timber"
    n = _nbeds(headcount)

    p = _P("Watermill", key, headcount)
    p.room("mill", "Mill Floor", (0, 0, W, dep), kind="workshop", floor=floor0, wall=wall, kit=kit, dress=[
        _wall("Hearth", "W", 0.78, must=True), _beds("Bed", n, ("W",)),
        *_table_set(0.3, 0.55, benches=False),
        _near("Stool", "Table", 0.0, -0.85), _near("Stool", "Table", 0.0, 0.85),
        _wall("Shelf", "S", 0.1), _wall("Tool Rack", "N", 0.45), _wall("Lantern", "S", 0.62),
        _scatter(("Sack", "Sack Pile", "Barrel", "Crate"), 3, ("S", "N"))])
    p.room("stairs0", "Stairs", (0, dep, sw, L), kind="stair", floor="stone", wall=wall, windows=False, kit=kit)
    p.room("bins", "Meal Store", (sw, dep, W, L), kind="workshop", floor=floor0, wall=wall, kit=kit, dress=[
        _wall("Sack Pile", "N", 0.2), _wall("Sack Pile", "N", 0.6), _wall("Barrel", "E", 0.5),
        _wall("Crate Stack", "N", 0.9), _wall("Shelf", "S", 0.8), _scatter(("Sack", "Basket", "Barrel"), 2)])
    p.room("stones", "Stone Floor", (0, 0, W, dep), z=1, kind="workshop", floor="planks", wall=wall, kit=kit, dress=[
        _wall("Tool Rack", "N", 0.5), _wall("Shelf", "W", 0.45), _wall("Chest", "S", 0.2),
        _wall("Sack Pile", "W", 0.85), _wall("Lantern", "S", 0.7),
        _scatter(("Sack", "Basket", "Barrel"), 2, ("S", "N"))])
    p.room("stairs1", "Stairs", (0, dep, sw, L), z=1, kind="stair", floor="planks", wall=wall, windows=False, kit=kit)
    p.room("grain", "Grain Bins", (sw, dep, W, L), z=1, kind="workshop", floor="planks", wall=wall, kit=kit, dress=[
        _wall("Barrel", "N", 0.25), _wall("Barrel", "N", 0.55), _wall("Crate Stack", "E", 0.5),
        _wall("Sack Pile", "N", 0.9), _scatter(("Sack", "Basket", "Crate"), 3)])
    for a, b in (("mill", "stairs0"), ("mill", "bins"), ("stairs0", "bins"), ("stairs0", "stairs1"),
                 ("stairs1", "stones"), ("stairs1", "grain"), ("stones", "grain")):
        p.link(a, b)
    fx = 0.34
    p.entrance("mill", fx)

    # ---- the machine (raw frame: the stream on +x) ---------------------------------------------------
    R = round(2.15 + 0.45 * u("wheel_r"), 2)              # the wheel's radius
    ww = round(0.85 + 0.30 * u("wheel_w"), 2)             # its width along the axle
    hub = round(1.05 + 0.15 * u("hub"), 2)                # the hub above the gear floor / the pad (<= 1.2)
    level = round(hub - R + MILL_BUCKET_DEPTH, 2)         # the race's water surface the wheel dips into (y, pad = 0)
    yp = round(dep / 2.0, 2)
    xw = round(W + ww / 2.0 + 0.1, 2)                     # the wheel's centre, just outside the stream wall
    xp = round(W - 0.85, 2)
    rp = round(max(0.55, min(1.2, 2.85 - hub, hub - 0.15)), 2)   # the pit wheel clears the floor and the slab above
    rwl = 0.42
    xu = round(xp - rwl - 0.24, 2)                        # the upright shaft, just inboard of the pit wheel's face
    hwl = round(min(2.45, hub + 0.5 * rp), 2)
    r_spur, r_nut, r_stone = 1.0, 0.26, 0.72
    up_len = round(STOREY + 1.1, 2)
    UP = (0.0, 0.0, 1.0)
    x0 = round(xp - 0.25, 2)
    p.part("wheel", "waterwheel", xw, yp, 0, hub, (1.0, 0.0, 0.0), R, 0.0, 0, None)
    p.part("wheel_shaft", "wheel_shaft", (xw + x0) / 2.0, yp, 0, hub, (1.0, 0.0, 0.0), 0.17, xw - x0, 0, "wheel")
    p.part("pit_wheel", "pit_wheel", xp, yp, 0, hub, (1.0, 0.0, 0.0), rp, 0.0, 48, "wheel_shaft")
    p.part("wallower", "wallower", xu, yp, 0, hwl, UP, rwl, 0.0, 16, "pit_wheel")
    p.part("upright_shaft", "upright_shaft", xu, yp, 0, up_len / 2.0, UP, 0.17, up_len, 0, "wallower")
    p.part("great_spur", "great_spur", xu, yp, 1, 0.4, UP, r_spur, 0.0, 64, "upright_shaft")
    if pairs == 1:
        dirs = [(-1.0, 0.0)]
    else:
        a = math.radians(125.0)
        dirs = [(math.cos(a), math.sin(a)), (math.cos(a), -math.sin(a))]
    for k, (dx, dy) in enumerate(dirs, 1):
        nx_, ny_ = xu + (r_spur + r_nut) * dx, yp + (r_spur + r_nut) * dy
        p.part(f"stone_nut_{k}", "stone_nut", nx_, ny_, 1, 0.4, UP, r_nut, 0.0, 16, "great_spur")
        p.part(f"bed_stone_{k}", "bed_stone", nx_, ny_, 1, 0.9, UP, r_stone, 0.0, 0, None)
        p.part(f"runner_stone_{k}", "runner_stone", nx_, ny_, 1, 1.15, UP, r_stone, 0.0, 0, f"stone_nut_{k}")
        p.part(f"hopper_{k}", "hopper", nx_, ny_, 1, 1.95, UP, 0.5, 0.0, 0, None)
        bx_, by_ = nx_ + dx * 1.12, ny_ + dy * 1.12
        # the spout comes down from the ground floor's ceiling into its bin (z0, like the bin)
        p.part(f"meal_spout_{k}", "meal_spout", nx_ + dx * 0.78, ny_ + dy * 0.78, 0, round(STOREY - 0.35, 2), UP,
               0.12, 0.0, 0, None)
        p.part(f"meal_bin_{k}", "meal_bin", bx_, by_, 0, 0.45, UP, 0.5, 0.0, 0, None)
        p.keep("stones", nx_, ny_, r_stone + 0.25)
        p.keep("mill", bx_, by_, 0.8)
    hx = round(W * fx, 2)
    p.part("sack_hoist", "sack_hoist", hx, 0.9, 1, 2.55, (1.0, 0.0, 0.0), 0.35, 1.0, 0, None)
    # the floor the machine takes
    steps = int((rp + 0.2) / 0.6)
    for i in range(-steps, steps + 1):
        p.keep("mill", xp, yp + 0.6 * i, 0.45)                 # the pit wheel's disc
    xs = xp
    while xs < W + 0.2:
        p.keep("mill", xs, yp, 0.35)                           # the wheel shaft, out through the wall
        xs += 0.5
    p.keep("mill", W, yp, 0.35)
    # NO WINDOW BEHIND THE WHEEL (review 2026-11-01): the outside wheel is solid and spans yp +- R along the stream
    # wall, up through the stone floor; a window cut there would throw sun-shafts through it. A wall span, apart
    # from the floor's `keep` discs so the floor is not starved of furniture.
    for rk in ("mill", "stones"):
        p.nowin(rk, W, yp - R - 0.6, yp + R + 0.6)
    p.keep("mill", xu, yp, 0.65)                               # the wallower and the upright
    p.keep("stones", xu, yp, r_spur + 0.2)                     # the great spur
    p.keep("stones", hx, 0.9, 0.85)                            # the sack hoist's trap

    plan = p.finish(mirror)
    wx, wy = p.tx(xw, yp)
    plan["mill"] = {"kit": kit, "pairs": pairs, "mirror": mirror, "angle": angle,
                    "material": "stone" if kit == "stone_timber" else "timber",
                    "roof": "thatch" if kit == "plank" else "slate",
                    "wheel": {"x": round(wx, 2), "y": round(wy, 2), "yaw": 0.0, "r": R, "w": ww, "hub": hub,
                              "level": level}}
    return plan


WINDMILL_STOREYS = 3
WINDMILL_YAW_MAX = 75.0        # the sails' raw facing stays within this of +x: never toward the stair on the west
WINDMILL_AX = 0.55             # the gear train's axis, east of the tower's: the great spur (r 1.0 with its cogs) must
                               # clear the stair partition at x = -0.95


def _tower(key):
    """The tapering tower the round rooms are inscribed in (outer radii at the ground and at the cap, the shaft
    to the cap, the wall): the old exterior's numbers (r_top = 0.78 r_base, 8.2-11.8 m), the shaft raised to take
    three STOREY-pitch storeys (3 x 3.4 = 10.2 m)."""
    r_base = round(5.0 + 0.6 * _u(key, "wi|rb"), 2)
    return {"r_base": r_base, "r_top": round(r_base * 0.78, 2), "h": round(10.8 + 0.8 * _u(key, "wi|h"), 2),
            "wall": 0.5}


def mill_inner_radius(t, z):
    """The windmill drum's inner radius at the HEAD of storey z (tower_inner_radius's counterpart)."""
    head = min(t["h"], (z + 1) * STOREY)
    return t["r_base"] + (t["r_top"] - t["r_base"]) * (head / t["h"]) - t["wall"]


def _windmill_rings(t):
    """room{z} = drum_z - SECTOR, stairs{z} = drum_z ^ SECTOR, core = the narrowest storey's stair (the one ring
    every storey's spiral shares), all in the tower's own frame (the axis on (0, 0))."""
    from shapely.geometry import Polygon
    sector = Polygon(SECTOR)
    drums = {z: Polygon(_drum(mill_inner_radius(t, z))) for z in range(WINDMILL_STOREYS)}
    out = {}
    for z in range(WINDMILL_STOREYS):
        out[f"room{z}"] = _ring_of(drums[z].difference(sector))
        out[f"stairs{z}"] = _ring_of(drums[z].intersection(sector))
    out["core"] = _ring_of(drums[WINDMILL_STOREYS - 1].intersection(sector))
    return out


def _windmill(key, headcount, bearing, opts=None):
    """THE WINDMILL: a round tower mill, exactly three storeys (CONTRACT v2 D): meal (z0), stone (z1), bin and
    cap frame (z2, open to the cap), the rooms the drum's own shape (as the lighthouse's) cut by the stair
    sector on the west. The sails turn on the windward face (exterior_of); inside, the windshaft crosses the wall
    at the cap frame to the brake wheel, the wallower and the upright shaft that carries the great spur to the
    stones. (Per-building storey height: not supported by the client; the default pitch is used.)"""
    kit, pairs, mirror, angle = _mill_opts(key, bearing, opts)
    if mirror is None:
        mirror = _u(key, "mill|mirror") < 0.5
    mirror = bool(mirror)
    t = _tower(key)
    g = _windmill_rings(t)
    n = _nbeds(headcount)
    wall = "stone" if kit == "stone_timber" else "timber"
    floor0 = {"plank": "dirt", "timber_frame": "planks", "stone_timber": "stone"}[kit]
    p = _P("Windmill", key, headcount)

    def stairs(z):
        p.room(f"stairs{z}", "Stairs", None, z=z, kind="stair", floor="stone" if z == 0 else "planks", wall=wall,
               windows=False, poly=g[f"stairs{z}"], core=g["core"], stair_kind="spiral", kit=kit)

    p.room("meal", "Meal Floor", None, kind="workshop", floor=floor0, wall=wall, kit=kit, poly=g["room0"], dress=[
        _wall("Hearth", "E", 0.5, must=True), _beds("Bed", n, ("N", "S")), *_table_set(0.62, 0.4, benches=False),
        _near("Stool", "Table", 0.0, 0.85), _wall("Shelf", "S", 0.5), _wall("Tool Rack", "S", 0.8),
        _scatter(("Sack", "Sack Pile", "Barrel", "Crate"), 3, ("S", "E", "N"))])
    stairs(0)
    p.room("stones", "Stone Floor", None, z=1, kind="workshop", floor="planks", wall=wall, kit=kit, poly=g["room1"],
           dress=[_wall("Tool Rack", "S", 0.5), _wall("Shelf", "S", 0.8), _wall("Chest", "E", 0.5),
                  _scatter(("Sack", "Basket", "Barrel"), 2, ("S", "N", "E"))])
    stairs(1)
    p.room("bins", "Bin Floor", None, z=2, kind="workshop", floor="planks", wall=wall, kit=kit, poly=g["room2"],
           dress=[_wall("Barrel", "S", 0.3), _wall("Barrel", "S", 0.7), _wall("Crate Stack", "N", 0.4),
                  _scatter(("Sack Pile", "Basket", "Sack"), 3, ("N", "E", "S"))])
    stairs(2)
    for a, b in (("meal", "stairs0"), ("stairs0", "stairs1"), ("stairs1", "stones"), ("stairs1", "stairs2"),
                 ("stairs2", "bins")):
        p.link(a, b)
    p.entrance("meal", 0.5, x=0.0)

    # ---- the machine (raw frame: the stair sector on the west; the stones on the east) ---------------------
    UP = (0.0, 0.0, 1.0)
    wind_yaw = round(_u(key, "wi|wind_yaw") * 360.0, 2)
    rel_yaw = round((wind_yaw - angle) % 360.0, 2)         # the sails' facing in the FINISHED plan frame
    dfx, dfy = math.sin(math.radians(rel_yaw)), -math.cos(math.radians(rel_yaw))
    dx, dy = (-dfx if mirror else dfx), dfy                # the same direction in the raw frame
    # THE SAILS NEVER FACE THE STAIR (review 2026-11-01): the windshaft and the brake wheel (r 1.1, across the
    # shaft) would slice through the stair partition on the west. The raw direction is held within 75 degrees of
    # +x (the stones' side), and the sails' yaw follows it, so the outside and the inside still agree.
    a_raw = math.degrees(math.atan2(dy, dx))
    if abs(a_raw) > WINDMILL_YAW_MAX:
        a_raw = math.copysign(WINDMILL_YAW_MAX, a_raw)
        dx, dy = math.cos(math.radians(a_raw)), math.sin(math.radians(a_raw))
        dfx, dfy = (-dx if mirror else dx), dy
        rel_yaw = round(math.degrees(math.atan2(dfx, -dfy)) % 360.0, 2)
    hub_h = round(t["h"] - 1.6, 2)
    hb = round(max(1.8, hub_h - 2 * STOREY), 2)            # the windshaft above the cap frame's floor
    sail_r = round(min(6.3 + 1.7 * _u(key, "wi|sail_r"), hub_h - 1.2), 2)
    reach = round(t["r_top"] + 0.35, 2)                    # the hub, out on the windward face (the old exterior's)
    hx_, hy_ = dx * reach, dy * reach
    MX = WINDMILL_AX
    bx_, by_ = MX + dx * 0.8, dy * 0.8                     # the brake wheel, just off the upright
    hwl = round(max(1.2, hb - 0.9), 2)
    up_len = round(2 * STOREY + hwl + 0.3, 2)
    p.part("sails", "sails", hx_, hy_, 0, hub_h, (dx, dy, 0.0), sail_r, 0.0, 0, None)
    p.part("windshaft", "windshaft", (bx_ + hx_) / 2.0, (by_ + hy_) / 2.0, 2, hb, (dx, dy, 0.0), 0.2,
           math.hypot(hx_ - bx_, hy_ - by_), 0, "sails")
    p.part("brake_wheel", "brake_wheel", bx_, by_, 2, hb, (dx, dy, 0.0), 1.1, 0.0, 60, "windshaft")
    p.part("wallower", "wallower", MX, 0.0, 2, hwl, UP, 0.5, 0.0, 18, "brake_wheel")
    p.part("upright_shaft", "upright_shaft", MX, 0.0, 0, up_len / 2.0, UP, 0.2, up_len, 0, "wallower")
    r_spur, r_nut, r_stone = 0.85, 0.22, 0.62
    p.part("great_spur", "great_spur", MX, 0.0, 1, 0.4, UP, r_spur, 0.0, 56, "upright_shaft")
    if pairs == 1:
        dirs = [(1.0, 0.0)]
    else:
        a = math.radians(40.0)
        dirs = [(math.cos(a), math.sin(a)), (math.cos(a), -math.sin(a))]
    for k, (ex, ey) in enumerate(dirs, 1):
        nx_, ny_ = MX + (r_spur + r_nut) * ex, (r_spur + r_nut) * ey
        p.part(f"stone_nut_{k}", "stone_nut", nx_, ny_, 1, 0.4, UP, r_nut, 0.0, 16, "great_spur")
        p.part(f"bed_stone_{k}", "bed_stone", nx_, ny_, 1, 0.9, UP, r_stone, 0.0, 0, None)
        p.part(f"runner_stone_{k}", "runner_stone", nx_, ny_, 1, 1.15, UP, r_stone, 0.0, 0, f"stone_nut_{k}")
        p.part(f"hopper_{k}", "hopper", nx_, ny_, 1, 1.95, UP, 0.42, 0.0, 0, None)
        mbx, mby = nx_ + ex * 1.0, ny_ + ey * 1.0
        # the spout comes down from the ground floor's ceiling into its bin (z0, like the bin: the client pairs a
        # spout with a bin of its own storey)
        p.part(f"meal_spout_{k}", "meal_spout", nx_ + ex * 0.7, ny_ + ey * 0.7, 0, round(STOREY - 0.35, 2), UP,
               0.12, 0.0, 0, None)
        p.part(f"meal_bin_{k}", "meal_bin", mbx, mby, 0, 0.45, UP, 0.5, 0.0, 0, None)
        p.keep("stones", nx_, ny_, r_stone + 0.25)
        p.keep("meal", mbx, mby, 0.8)
    # the sack hoist hangs in the cap frame (the top floor, over the trap): a free drum across x, driven by no part
    p.part("sack_hoist", "sack_hoist", 0.0, 2.5, 2, 2.5, (1.0, 0.0, 0.0), 0.35, 1.0, 0, None)
    p.keep("meal", MX, 0.0, 0.6)
    p.keep("stones", MX, 0.0, r_spur + 0.2)
    p.keep("bins", 0.0, 2.5, 0.85)
    p.keep("bins", MX, 0.0, 0.75)
    lx, ly = -dy, dx
    for k in (-1, 0, 1):
        p.keep("bins", bx_ + lx * 0.6 * k, by_ + ly * 0.6 * k, 0.45)    # the brake wheel's disc
    s = 0.0
    r_in2 = mill_inner_radius(t, WINDMILL_STOREYS - 1)
    while s <= r_in2 + 0.3:
        p.keep("bins", dx * s, dy * s, 0.35)                            # the windshaft, out through the wall
        s += 0.7

    plan = p.finish(mirror)
    sx, sy = p.tx(hx_, hy_)
    plan["mill"] = {"kit": kit, "pairs": pairs, "mirror": mirror, "angle": angle,
                    "material": "stone" if kit == "stone_timber" else "timber",
                    "tower": {k: t[k] for k in ("r_base", "r_top", "h", "wall")},
                    "sails": {"x": round(sx, 2), "y": round(sy, 2), "yaw": rel_yaw, "r": sail_r, "hub_h": hub_h}}
    return plan


# ---------------------------------------------------------------------------
# THE EXTERIORS (the look spike, S7, 2026-10-05): what a landmark looks like from OUTSIDE, so the outdoor
# renderer can stand the building in its place and the rooms are found inside it. All in the PLAN frame (the
# plan's own, after finish(): centred, front door on -y, mirrored when the plan is); db/wild_map turns it into
# the host's local frame by the same rotation and translation emit_landmark_interior gave the rooms.
#
#   material   "timber" | "stone" | "rubble"
#   massing    [{shape "box"|"tower"|"lean_to", x, y (the block's centre), w (across, plan x), d (deep, plan y),
#                h (eaves; a tower's shaft to its deck), roof "thatch"|"slate"|"turf"|"none"|"gallery", ...}]
#              a tower adds r_base, r_top, deck_y, deck_r, parapet, lantern_r, lantern_h, cap_h, h_total;
#              a lean_to adds h_low and low_dir (the unit direction its roof falls toward, away from the wall)
#   door       (x, y): the front door on the OUTER face (a tower's is on its drum, not the keeper's room wall)
#   footprint  [(x, y), ...]: the outer outline on the ground (a polygon; a tower's is its drum, 24-gon)
#   pens       [{"rect": (x1, y1, x2, y2), "gate": (x, y)}]: an outdoor pen of hurdles (the shepherd's fold)
#   props      [(name, x, y, facing)]: the GAME props of the open ground about the building (the wild room's)
#   trail      (x, y) | None: where the kind's worn path from the door leads (the fold's gate, the woods)
# Only the three spike kinds have bespoke exteriors; every other kind gets a box over its storeys (L2 shapes it).
# ---------------------------------------------------------------------------
STOREY = 3.4            # the client's storey pitch for a landmark (InteriorTier LEVEL_HEIGHT)
MATERIAL = {"Lighthouse": "stone", "Alpine Cabin": "stone", "Shepherd's Hut": "rubble", "Smuggler's Cove": "rubble",
            "Bandit Hideout": "rubble", "Mine Shaft": "timber", "Charcoal Burner's Kiln": "timber",
            "Ranger's Outpost": "timber", "Windmill": "stone", "Watermill": "stone",
            "Isolated Monastery": "stone", "Farmstead": "timber", "Iron Bog": "timber", "Hermitage": "stone",
            "Vineyard": "stone", "Toll House": "timber", "Mountain Pass Tollgate": "stone"}
ROOF = {"Hunter's Cabin": "thatch", "Shepherd's Hut": "turf", "Alpine Cabin": "slate", "Lighthouse": "gallery",
        "Smuggler's Cove": "turf", "Bandit Hideout": "turf", "Charcoal Burner's Kiln": "thatch",
        "Ranger's Outpost": "slate", "Windmill": "slate", "Watermill": "slate",
        "Isolated Monastery": "slate", "Farmstead": "thatch", "Iron Bog": "turf", "Hermitage": "turf",
        "Vineyard": "slate", "Toll House": "slate", "Mountain Pass Tollgate": "slate"}


def _bbox(rects):
    return (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))


def _box_block(rect, h, roof, **extra):
    x1, y1, x2, y2 = rect
    out = {"shape": "box", "x": (x1 + x2) / 2.0, "y": (y1 + y2) / 2.0, "w": x2 - x1, "d": y2 - y1,
           "h": float(h), "roof": roof}
    out.update(extra)
    return out


def _circle(r, n=24):
    return [(r * math.cos(2.0 * math.pi * i / n), r * math.sin(2.0 * math.pi * i / n)) for i in range(n)]


def _hurdles(rect, gate_side, gate_t, panel=2.2):
    """The Hurdle Pen panels round a fold's rect, one every `panel` metres, each facing out of the pen; the
    panel nearest `gate_t` along `gate_side` is left out (the gate). Returns ([(name, x, y, facing)], gate)."""
    x1, y1, x2, y2 = rect
    out, gate, best = [], None, None
    for side in ("S", "N", "W", "E"):
        horizontal = side in ("S", "N")
        lo, hi = (x1, x2) if horizontal else (y1, y2)
        n = max(1, int(round((hi - lo) / panel)))
        step = (hi - lo) / n
        for i in range(n):
            c = lo + step * (i + 0.5)
            if side == "S":
                x, y, f = c, y1, (0.0, -1.0)
            elif side == "N":
                x, y, f = c, y2, (0.0, 1.0)
            elif side == "W":
                x, y, f = x1, c, (-1.0, 0.0)
            else:
                x, y, f = x2, c, (1.0, 0.0)
            if side == gate_side:
                d = abs((i + 0.5) / n - gate_t)
                if best is None or d < best[0]:
                    best = (d, len(out))
            out.append(("Hurdle Pen", x, y, f))
    if best is not None:
        g = out.pop(best[1])
        gate = (g[1], g[2])
    return out, gate


def exterior_of(plan):
    """The plan's exterior (see EXTERIORS above), in the plan frame. Pure and deterministic."""
    key = plan["key"]
    kind = plan["kind"]
    rooms = {r["key"]: r for r in plan["rooms"]}
    ent = plan["entrance"]
    side = -1.0 if plan.get("mirrored") else 1.0      # the plan's own +x, before any mirror
    material = MATERIAL.get(kind, "timber")
    out = {"material": material, "pens": [], "props": [], "trail": None}
    ground = [r["rect"] for r in plan["rooms"] if r["z"] == 0]
    gx1, gy1, gx2, gy2 = _bbox(ground)
    if kind == "Lighthouse":
        t = LIGHTHOUSE_TOWER
        deck_y = t["deck_z"] * t["storey"]
        out["massing"] = [{
            "shape": "tower", "x": 0.0, "y": 0.0, "w": 2 * t["r_base"], "d": 2 * t["r_base"], "h": deck_y,
            "roof": "gallery", "r_base": t["r_base"], "r_top": t["r_top"], "deck_y": deck_y, "deck_r": t["deck_r"],
            "parapet": t["parapet"], "lantern_r": t["lantern_r"], "lantern_h": t["lantern_h"], "cap_h": t["cap_h"],
            "h_total": deck_y + t["lantern_h"] + t["cap_h"]}]
        dx = ent["x"]
        out["door"] = (dx, -math.sqrt(max(0.0, t["r_base"] ** 2 - dx * dx)))
        out["footprint"] = _circle(t["r_base"])
        return out
    if kind == "Watermill":
        # the gabled mill with its wheel on the stream-side wall: the same massing kinds as the old exterior
        # (wild_map._branch_landmark_local), sized to the plan; the wheel's position, yaw and radius are the
        # plan's, so the gear train inside lines up with the wheel that turns outside
        m = plan["mill"]
        wh = m["wheel"]
        top = max([r["z"] for r in plan["rooms"]] + [0])
        out["material"] = m["material"]
        out["massing"] = [
            _box_block((gx1, gy1, gx2, gy2), STOREY * (top + 1) - 0.4, m["roof"], ridge="d"),
            {"shape": "wheel", "x": wh["x"], "y": wh["y"], "yaw": wh["yaw"], "r": wh["r"], "w": wh["w"],
             "hub": wh["hub"], "level": wh["level"]}]
        ex = float(ent["x"])
        out["props"] = [("Sack Pile", round(ex + 1.7, 2), round(gy1 - 1.0, 2), (0.0, -1.0)),
                        ("Barrel", round(ex - 1.7, 2), round(gy1 - 1.0, 2), (0.0, -1.0))]
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(gx1, gy1), (gx2, gy1), (gx2, gy2), (gx1, gy2)]
        return out
    if kind == "Windmill":
        # the round stone (or timber) tower with its cap and the sails on the windward face: the old
        # exterior's massing (its rooms' boxes stood inside it and were not drawn), sized to the plan
        m = plan["mill"]
        t, sl = m["tower"], m["sails"]
        out["material"] = m["material"]
        out["massing"] = [
            {"shape": "tower", "x": 0.0, "y": 0.0, "w": round(2.0 * t["r_base"], 2), "d": round(2.0 * t["r_base"], 2),
             "h": t["h"], "r_base": t["r_base"], "r_top": t["r_top"], "roof": "slate", "material": m["material"]},
            {"shape": "sails", "x": sl["x"], "y": sl["y"], "yaw": sl["yaw"], "r": sl["r"], "hub_h": sl["hub_h"]}]
        dx = float(ent["x"])
        out["door"] = (dx, -math.sqrt(max(0.0, t["r_base"] ** 2 - dx * dx)))
        out["footprint"] = _circle(t["r_base"])
        out["props"] = [("Sack Pile", round(dx + 1.9, 2), round(-t["r_base"] - 0.9, 2), (0.0, -1.0)),
                        ("Barrel", round(dx - 1.9, 2), round(-t["r_base"] - 0.9, 2), (0.0, -1.0))]
        return out
    if kind == "Hunter's Cabin":
        main = _bbox([rooms[k]["rect"] for k in ("hall", "stairs0", "larder")])
        shed = rooms["shed"]["rect"]
        low = 1.0 if shed[0] >= main[2] - 1e-6 else -1.0      # the shed stands on the main block's +x or -x
        out["massing"] = [
            _box_block(main, 4.6, "thatch", ridge="d"),
            dict(_box_block(shed, 3.5, "thatch"), shape="lean_to", h_low=2.3, low_dir=(low, 0.0))]
        wx = shed[2] if low > 0 else shed[0]
        out["props"] = [("Woodpile", wx + low * 1.0, shed[1] + 1.6, (low, 0.0)),
                        ("Log Stack", wx + low * 1.1, shed[3] - 2.0, (low, 0.0))]
        out["trail"] = (0.0, gy2 + 70.0)                     # out the back, into the woods
    elif kind == "Shepherd's Hut":
        hut = rooms["hut"]["rect"]
        out["massing"] = [_box_block(hut, 2.5, "turf", ridge="d")]
        # the fold: a pen of hurdles beside the hut, its gate on the front, toward the door
        fx1 = hut[2] + 2.5 if side > 0 else hut[0] - 2.5 - 10.0
        rect = (fx1, hut[1] - 1.0, fx1 + 10.0, hut[1] + 7.0)
        panels, gate = _hurdles(rect, "S", 0.2 if side > 0 else 0.8)
        out["pens"] = [{"rect": rect, "gate": gate}]
        out["props"] = panels + [("Hay Rack", (rect[0] + rect[2]) / 2.0, rect[3] - 0.5, (0.0, -1.0))]
        out["trail"] = gate
    elif kind == "Hermitage":
        cell = rooms["cell"]["rect"]
        out["massing"] = [_box_block(cell, 2.6, "turf", ridge="d")]
        wx = cell[2] if side > 0 else cell[0]
        out["props"] = [("Woodpile", round(wx + side * 1.1, 2), round(cell[1] + 1.4, 2), (side, 0.0)),
                        ("Stones", round(-side * 1.8, 2), round(gy1 - 1.2, 2), (0.0, -1.0))]
    elif kind == "Ferry Crossing":
        house_r = rooms["house"]["rect"]
        land_r = rooms["landing"]["rect"]
        low = 1.0 if land_r[0] >= house_r[2] - 1e-6 else -1.0
        jw = round(2.2 + 0.6 * _u(key, "jetty_w"), 2)
        jd = round(9.5 + 3.5 * _u(key, "jetty_d"), 2)
        deck_y = round(0.55 + 0.30 * _u(key, "jetty_y"), 2)
        pile_step = round(2.0 + 0.5 * _u(key, "pile_step"), 2)
        jx = round(float(ent["x"]), 2)
        jy = round(gy1 - 5.0 - jd * 0.5, 2)
        rw = round(3.2 + 0.7 * _u(key, "raft_w"), 2)
        rd = round(5.2 + 1.6 * _u(key, "raft_d"), 2)
        ry = round(gy1 - 5.0 - jd - rd * 0.5, 2)
        out["massing"] = [
            _box_block(house_r, 3.2, "thatch", ridge="w"),
            dict(_box_block(land_r, 3.0, "thatch"), shape="lean_to", h_low=2.1, low_dir=(low, 0.0)),
            {"shape": "jetty", "x": jx, "y": jy, "w": jw, "d": jd, "h": deck_y, "roof": "none",
             "deck_y": deck_y, "pile_step": pile_step},
            {"shape": "raft", "x": jx, "y": ry, "w": rw, "d": rd, "h": 0.2, "roof": "none", "deck_y": 0.2},
        ]
        out["props"] = [("Rope Coil", round(jx + low * (jw * 0.5 + 0.8), 2), round(gy1 - 4.5, 2), (0.0, -1.0)),
                        ("Barrel", round(jx - low * 2.2, 2), round(gy1 - 1.0, 2), (0.0, -1.0))]
    elif kind == "Fishing Shack":
        shack_r = rooms["shack"]["rect"]
        nets_r = rooms["nets"]["rect"]
        low = 1.0 if nets_r[0] >= shack_r[2] - 1e-6 else -1.0
        jw = round(2.1 + 0.7 * _u(key, "jetty_w"), 2)
        jd = round(9.0 + 4.0 * _u(key, "jetty_d"), 2)
        deck_y = round(0.55 + 0.30 * _u(key, "jetty_y"), 2)
        pile_step = round(2.0 + 0.5 * _u(key, "pile_step"), 2)
        jx = round(float(ent["x"]), 2)
        jy = round(gy1 - 6.0 - jd * 0.5, 2)
        out["massing"] = [
            _box_block(shack_r, 2.9, "thatch", ridge="w"),
            dict(_box_block(nets_r, 2.6, "thatch"), shape="lean_to", h_low=1.9, low_dir=(low, 0.0)),
            {"shape": "jetty", "x": jx, "y": jy, "w": jw, "d": jd, "h": deck_y, "roof": "none",
             "deck_y": deck_y, "pile_step": pile_step},
        ]
        nx_out = nets_r[2] if low > 0 else nets_r[0]
        out["props"] = [("Rowing Boat", round(jx + low * 3.2, 2), round(gy1 - 4.2, 2), (0.0, -1.0)),
                        ("Net Rack", round(nx_out + low * 1.2, 2), 0.0, (low, 0.0)),
                        ("Drying Rack", round(nx_out + low * 1.2, 2), -1.8, (low, 0.0))]
    elif kind == "Swamp Witch's Hut":
        hut_r = rooms["hut"]["rect"]
        stilts_h = round(1.25 + 0.70 * _u(key, "stilts_h"), 2)
        jw = round(2.0 + 0.6 * _u(key, "walk_w"), 2)
        jd = round(8.5 + 3.5 * _u(key, "walk_d"), 2)
        deck_y = round(0.32 + 0.24 * _u(key, "walk_y"), 2)
        pile_step = round(1.8 + 0.5 * _u(key, "walk_step"), 2)
        jx = round(float(ent["x"]), 2)
        jy = round(gy1 - 0.5 - jd * 0.5, 2)
        out["massing"] = [
            _box_block(hut_r, 2.7, "thatch", ridge="w", stilts_h=stilts_h),
            {"shape": "jetty", "x": jx, "y": jy, "w": jw, "d": jd, "h": deck_y, "roof": "none",
             "deck_y": deck_y, "pile_step": pile_step},
        ]
        out["props"] = [("Cauldron", round(side * 2.4, 2), round(gy1 - 1.2, 2), (0.0, -1.0)),
                        ("Basket", round(-side * 2.2, 2), round(gy1 - 1.0, 2), (0.0, -1.0))]
    elif kind == "Smuggler's Cove":
        cw = round(4.6 + 2.0 * _u(key, "cove_w"), 2)
        ch = round(3.3 + 1.4 * _u(key, "cove_h"), 2)
        cdepth = round(6.5 + 3.0 * _u(key, "cove_d"), 2)
        lx = round(side * (cw * 0.5 + 2.0), 2)
        ly = round(gy1 - 1.4, 2)
        out["massing"] = [
            {"shape": "cave_mouth", "x": float(ent["x"]), "y": float(gy1), "w": cw, "d": cdepth, "h": ch,
             "depth": cdepth, "roof": "none"},
            {"shape": "lean_to", "x": lx, "y": ly, "w": 3.2, "d": 2.6, "h": 2.5, "h_low": 1.8,
             "low_dir": (0.0, -1.0), "roof": "thatch"},
        ]
        out["props"] = [("Rowing Boat", round(-side * 3.6, 2), round(gy1 - 3.5, 2), (0.0, -1.0)),
                        ("Barrel", round(side * 2.8, 2), round(gy1 - 3.2, 2), (0.0, -1.0)),
                        ("Crate Stack", round(side * 3.8, 2), round(gy1 - 3.2, 2), (-side, 0.0))]
    elif kind == "Mine Shaft":
        house_r = _bbox([rooms["pithead"]["rect"], rooms["bothy"]["rect"]])
        hw = round(3.7 + 1.1 * _u(key, "hf_w"), 2)
        hh = round(8.4 + 3.2 * _u(key, "hf_h"), 2)
        hx = round(-side * 3.0, 2)
        hy = round(house_r[3] + hw * 0.5 + 1.0, 2)
        aw = round(2.6 + 0.8 * _u(key, "adit_w"), 2)
        ah = round(2.6 + 0.5 * _u(key, "adit_h"), 2)
        adepth = round(6.4 + 3.2 * _u(key, "adit_d"), 2)
        ax = round(side * (house_r[2] + aw * 0.5 + 1.6), 2)
        ay = round(float(gy1), 2)
        out["massing"] = [
            _box_block(house_r, 3.2, "slate", ridge="w"),
            {"shape": "headframe", "x": hx, "y": hy, "w": hw, "d": hw, "h": hh, "roof": "none"},
            {"shape": "adit", "x": ax, "y": ay, "w": aw, "d": adepth, "h": ah, "depth": adepth, "roof": "none"},
        ]
        out["props"] = [("Ore Barrow", round(ax - side * 1.2, 2), round(gy1 - 1.5, 2), (0.0, -1.0)),
                        ("Crate Stack", round(-side * 4.2, 2), round(gy1 - 1.2, 2), (0.0, -1.0))]
        fx1 = min(gx1, ax - aw * 0.5 - 0.5)
        fx2 = max(gx2, ax + aw * 0.5 + 0.5)
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(fx1, gy1), (fx2, gy1), (fx2, gy2), (fx1, gy2)]
        return out
    elif kind == "Alpine Cabin":
        roof_pitch = round(50.0 + 6.0 * _u(key, "pitch"), 1)
        lw = round(4.0 + 1.2 * _u(key, "lt_w"), 2)
        ld = round(1.8 + 0.4 * _u(key, "lt_d"), 2)
        lx = round(side * 1.0, 2)
        ly = round(gy2 + ld * 0.5, 2)
        out["massing"] = [
            _box_block((gx1, gy1, gx2, gy2), 5.6, "slate", ridge="w", material_upper="timber", roof_pitch=roof_pitch),
            {"shape": "lean_to", "x": lx, "y": ly, "w": lw, "d": ld, "h": 2.8, "h_low": 1.9,
             "low_dir": (0.0, 1.0), "roof": "slate"},
        ]
        out["props"] = [("Woodpile", round(lx - 0.9, 2), round(gy2 + 0.8, 2), (0.0, 1.0)),
                        ("Log Stack", round(lx + 0.9, 2), round(gy2 + 0.8, 2), (0.0, 1.0))]
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(gx1, gy1), (gx2, gy1), (gx2, gy2 + ld), (gx1, gy2 + ld)]
        return out
    elif kind == "Charcoal Burner's Kiln":
        hut_r = _bbox([rooms["hut"]["rect"], rooms["shed"]["rect"]])
        r1 = round(2.7 + 1.1 * _u(key, "clamp_r1"), 2)
        h1 = round(1.7 + 0.6 * _u(key, "clamp_h1"), 2)
        cx1 = round(side * (r1 + 0.6), 2)
        cy1 = round(-1.2 + 0.8 * _u(key, "clamp_y1"), 2)
        r2 = round(2.6 + 1.0 * _u(key, "clamp_r2"), 2)
        cx2 = round(side * (r2 + 1.2), 2)
        cy2 = round(cy1 + r1 + r2 + 1.0, 2)
        out["massing"] = [
            _box_block(hut_r, 2.9, "thatch", ridge="d"),
            {"shape": "clamp", "x": cx1, "y": cy1, "r": r1, "w": round(2.0 * r1, 2), "d": round(2.0 * r1, 2),
             "h": h1, "roof": "turf", "smoking": True},
            {"shape": "clamp", "x": cx2, "y": cy2, "r": r2, "w": round(2.0 * r2, 2), "d": round(2.0 * r2, 2),
             "h": 0.3, "roof": "turf", "smoking": False},
        ]
        out["props"] = [("Woodpile", round(-side * 7.2, 2), -1.5, (-side, 0.0)),
                        ("Sack Pile", round(float(ent["x"]) - side * 1.6, 2), round(gy1 - 1.2, 2), (0.0, -1.0))]
        fx1 = round(min(gx1, cx1 - r1, cx2 - r2), 2)
        fx2 = round(max(gx2, cx1 + r1, cx2 + r2), 2)
        fy1 = round(min(gy1, cy1 - r1), 2)
        fy2 = round(max(gy2, cy2 + r2), 2)
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(fx1, fy1), (fx2, fy1), (fx2, fy2), (fx1, fy2)]
        return out
    elif kind == "Iron Bog":
        # THE WORKS OF A BOG (2026-11-15), all seeded on the key, nothing on a grid: on the dry ground by the
        # ore shed the clay BLOOMERY and the ore heaped to weather beside it; behind the hut the CHARCOAL stack
        # and its wood; out on the far flank the bog margin -- the PITS dug for the ore, each with its spoil, a
        # barrow -- and a PLANK WALK from the door out to them, its boards turning a little at each length.
        hut_r, shed_r = rooms["hut"]["rect"], rooms["shed"]["rect"]
        dry_x = max(abs(shed_r[0]), abs(shed_r[2]))           # the shed's outer wall, on the +side
        wet_x = max(abs(hut_r[0]), abs(hut_r[2]))             # the hut's outer wall, on the -side
        r_c = round(2.5 + 0.4 * _u(key, "bog_clamp_r"), 2)
        cx = round(-side * (0.6 + 1.8 * _u(key, "bog_clamp_x")), 2)
        cy = round(gy2 + r_c + 1.2 + 1.4 * _u(key, "bog_clamp_y"), 2)
        out["massing"] = [
            _box_block(hut_r, round(2.3 + 0.3 * _u(key, "bog_eave"), 2), "turf",
                       ridge="d" if _u(key, "bog_ridge") < 0.5 else "w"),
            dict(_box_block(shed_r, 2.3, "turf"), shape="lean_to", h_low=1.6, low_dir=(side, 0.0)),
            {"shape": "clamp", "x": cx, "y": cy, "r": r_c, "w": round(2.0 * r_c, 2), "d": round(2.0 * r_c, 2),
             "h": round(1.6 + 0.3 * _u(key, "bog_clamp_h"), 2), "roof": "turf", "smoking": True}]
        bx = round(side * (dry_x + 2.6 + 1.6 * _u(key, "bog_bl_x")), 2)
        by = round(gy1 - 0.6 - 2.2 * _u(key, "bog_bl_y"), 2)
        props = [("Bloomery", bx, by, (-side, 0.0)),
                 ("Log Stack", round(cx - side * (r_c + 1.4), 2), round(cy - 0.6, 2), (side, 0.0))]
        for i in range(8):
            if sum(1 for q in props if q[0] == "Ore Heap") >= 2 + int(_u(key, "bog_heaps") * 2):
                break
            a = math.radians(-60.0 + 150.0 * _u(key, f"bog_heap{i}|a") + i * 40.0)
            d = 2.6 + 1.6 * _u(key, f"bog_heap{i}|d")
            hx_, hy_ = round(bx + side * d * math.cos(a), 2), round(by + d * math.sin(a), 2)
            if all(math.hypot(hx_ - q[1], hy_ - q[2]) > 1.8 for q in props if q[0] == "Ore Heap"):
                props.append(("Ore Heap", hx_, hy_, (round(math.cos(a + i), 3), round(math.sin(a + i), 3))))
        # the bog margin: a band of pits on the far flank, round a bearing between the front corner and the back
        phi0 = -35.0 + 90.0 * _u(key, "bog_band")
        reach = wet_x + 5.0 + 2.0 * _u(key, "bog_reach")
        pits = []
        for i in range(40):
            if len(pits) >= 3 + int(_u(key, "bog_pits") * 2):
                break
            phi = math.radians(phi0 + (80.0 + 3.0 * i) * (_u(key, f"bog_pit{i}|a") - 0.5))
            d = reach + 7.0 * _u(key, f"bog_pit{i}|d")
            px, py = -side * d * math.cos(phi), d * math.sin(phi)
            if all(math.hypot(px - qx, py - qy) > 5.0 for qx, qy in pits):
                pits.append((round(px, 2), round(py, 2)))
        for i, (px, py) in enumerate(pits):
            a = 2.0 * math.pi * _u(key, f"bog_pit{i}|yaw")
            props.append(("Bog Pit", px, py, (round(math.cos(a), 3), round(math.sin(a), 3))))
        mx, my = sum(q[0] for q in pits) / len(pits), sum(q[1] for q in pits) / len(pits)
        # the walk: from beside the hut's front corner, lengths of planks turning out to the nearest pit's edge
        wx, wy = -side * (wet_x + 0.9), gy1 + 0.4
        nx_, ny_ = min(pits, key=lambda q: math.hypot(q[0] - wx, q[1] - wy))
        hx, hy = -side, -0.1
        last = float("inf")
        for i in range(5):
            tx, ty = nx_ - wx, ny_ - wy
            if i > 0 and (math.hypot(tx, ty) < 4.0 or math.hypot(tx, ty) > last - 1.0):
                break                    # at the pit's edge, or no longer closing on it
            last = math.hypot(tx, ty)
            ang = math.atan2(hy, hx)
            turn = (math.atan2(ty, tx) - ang + math.pi) % (2.0 * math.pi) - math.pi
            ang += max(-0.45, min(0.45, turn)) + 0.12 * (_u(key, f"bog_walk{i}") - 0.5)
            hx, hy = math.cos(ang), math.sin(ang)
            props.append(("Plank Walk", round(wx + hx * 2.1, 2), round(wy + hy * 2.1, 2),
                          (round(hx, 3), round(hy, 3))))
            wx, wy = wx + hx * 4.3, wy + hy * 4.3
        # the barrow the ore is wheeled in, left at the walk's end beside it
        props.append(("Ore Barrow", round(wx - hx * 1.2 - hy * 1.3, 2), round(wy - hy * 1.2 + hx * 1.3, 2),
                      (round(hx, 3), round(hy, 3))))
        out["props"] = props
        out["trail"] = (round(mx, 2), round(my, 2))
        fx1 = round(min(gx1, cx - r_c, bx - 1.2), 2)
        fx2 = round(max(gx2, cx + r_c, bx + 1.2), 2)
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(fx1, round(min(gy1, by - 1.2), 2)), (fx2, round(min(gy1, by - 1.2), 2)),
                            (fx2, round(cy + r_c, 2)), (fx1, round(cy + r_c, 2))]
        return out
    elif kind == "Ranger's Outpost":
        tw_r = round(1.8 + 0.35 * _u(key, "tw_r"), 2)
        tw_h = round(6.0 + 1.2 * _u(key, "tw_h"), 2)
        tw_par = round(0.95 + 0.25 * _u(key, "tw_par"), 2)
        tx = round(side * (gx2 + tw_r + 0.6), 2)
        ty = round(gy2 + tw_r + 0.4, 2)
        pal_h = round(2.3 + 0.6 * _u(key, "pal_h"), 2)
        px1 = round(-abs(tx) - tw_r - 0.6, 2)
        px2 = round(abs(tx) + tw_r + 0.6, 2)
        py1 = round(gy1 - 6.0, 2)
        py2 = round(ty + tw_r + 0.6, 2)
        pal_ring = [(px1, py1), (px2, py1), (px2, py2), (px1, py2), (px1, py1)]
        pal_gate = (round(float(ent["x"]), 2), py1)
        out["massing"] = [
            _box_block((gx1, gy1, gx2, gy2), 5.6, "slate", ridge="w"),
            {"shape": "palisade", "x": round((px1 + px2) * 0.5, 2), "y": round((py1 + py2) * 0.5, 2),
             "w": round(px2 - px1, 2), "d": round(py2 - py1, 2), "h": pal_h, "roof": "none",
             "ring": pal_ring, "gate": pal_gate, "material": "timber"},
            {"shape": "tower", "x": tx, "y": ty, "w": round(2.0 * tw_r, 2), "d": round(2.0 * tw_r, 2), "h": tw_h,
             "roof": "none", "r_base": tw_r, "r_top": tw_r, "deck_y": tw_h, "deck_r": round(tw_r + 0.15, 2),
             "parapet": tw_par, "lantern_r": 0.0, "lantern_h": 0.0, "cap_h": 0.0,
             "h_total": round(tw_h + tw_par, 2), "material": "timber"},
        ]
        out["props"] = [("Woodpile", round(-side * 6.4, 2), -1.0, (-side, 0.0)),
                        ("Barrel", round(float(ent["x"]) + side * 2.0, 2), round(gy1 - 1.2, 2), (0.0, -1.0))]
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(px1, gy1), (px2, gy1), (px2, py2), (px1, py2)]
        return out
    elif kind == "Bandit Hideout":
        den_r = rooms["den"]["rect"]
        lw1 = round(2.2 + 0.4 * _u(key, "lt1_w"), 2)
        ld1 = round(3.8 + 0.8 * _u(key, "lt1_d"), 2)
        lx1 = round(den_r[0] - lw1 * 0.5, 2)
        lw2 = round(2.2 + 0.4 * _u(key, "lt2_w"), 2)
        ld2 = round(3.4 + 0.8 * _u(key, "lt2_d"), 2)
        lx2 = round(den_r[2] + lw2 * 0.5, 2)
        pal_h = round(2.3 + 0.6 * _u(key, "pal_h"), 2)
        rx = round(12.0 + 1.5 * _u(key, "pal_rx"), 2)
        ry1 = round(gy1 - 7.5, 2)
        ry2 = round(gy2 + 6.5, 2)
        cx_cut = round(rx * 0.62, 2)
        cy_s = round(ry1 + 3.5, 2)
        cy_n = round(ry2 - 3.5, 2)
        pal_ring = [(-cx_cut, ry1), (cx_cut, ry1), (rx, cy_s), (rx, cy_n),
                    (cx_cut, ry2), (-cx_cut, ry2), (-rx, cy_n), (-rx, cy_s), (-cx_cut, ry1)]
        pal_gate = (round(float(ent["x"]), 2), ry1)
        out["massing"] = [
            _box_block(den_r, 2.8, "turf", ridge="w"),
            {"shape": "palisade", "x": 0.0, "y": round((ry1 + ry2) * 0.5, 2), "w": round(2.0 * rx, 2),
             "d": round(ry2 - ry1, 2), "h": pal_h, "roof": "none", "ring": pal_ring, "gate": pal_gate,
             "material": "timber"},
            {"shape": "lean_to", "x": lx1, "y": 0.2, "w": lw1, "d": ld1, "h": 2.4, "h_low": 1.6,
             "low_dir": (-1.0, 0.0), "roof": "thatch"},
            {"shape": "lean_to", "x": lx2, "y": -0.2, "w": lw2, "d": ld2, "h": 2.4, "h_low": 1.6,
             "low_dir": (1.0, 0.0), "roof": "thatch"},
        ]
        out["props"] = [("Barrel", round(-side * 2.6, 2), round(gy1 - 1.4, 2), (0.0, -1.0)),
                        ("Crate Stack", round(side * 2.8, 2), round(gy1 - 1.4, 2), (-side, 0.0))]
        fx1 = round(lx1 - lw1 * 0.5, 2)
        fx2 = round(lx2 + lw2 * 0.5, 2)
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(fx1, gy1), (fx2, gy1), (fx2, gy2), (fx1, gy2)]
        return out
    elif kind == "Vineyard":
        main = _bbox([rooms["cottage"]["rect"], rooms["press"]["rect"]])
        cel = rooms["cellar"]["rect"]
        low = 1.0 if cel[0] >= main[2] - 1e-6 else -1.0
        tx1, tx2 = round(gx1 - 3.5, 2), round(gx2 + 3.5, 2)
        ty1, ty2 = round(gy1 - 4.5, 2), round(gy2 + 5.5, 2)
        pal_ring = [(tx1, ty1), (tx2, ty1), (tx2, ty2), (tx1, ty2), (tx1, ty1)]
        pal_gate = (round(float(ent["x"]), 2), ty1)
        out["massing"] = [
            _box_block(main, 3.2, "slate", ridge="w"),
            dict(_box_block(cel, 2.7, "slate"), shape="lean_to", h_low=1.9, low_dir=(low, 0.0)),
            {"shape": "palisade", "x": round((tx1 + tx2) * 0.5, 2), "y": round((ty1 + ty2) * 0.5, 2),
             "w": round(tx2 - tx1, 2), "d": round(ty2 - ty1, 2),
             "h": round(1.25 + 0.2 * _u(key, "ter_h"), 2), "roof": "none",
             "ring": pal_ring, "gate": pal_gate, "material": "stone"},
        ]
        out["props"] = [("Barrel", round(float(ent["x"]) + side * 2.0, 2), round(gy1 - 1.2, 2), (0.0, -1.0)),
                        ("Crate Stack", round(float(ent["x"]) - side * 2.2, 2), round(gy1 - 1.2, 2), (0.0, -1.0))]
        out["door"] = (ent["x"], ent["y"])
        out["footprint"] = [(tx1, gy1), (tx2, gy1), (tx2, ty2), (tx1, ty2)]
        return out
    else:
        top = max([r["z"] for r in plan["rooms"]] + [0])
        out["massing"] = [_box_block((gx1, gy1, gx2, gy2), STOREY * (top + 1) - 0.4, ROOF.get(kind, "thatch"))]
    out["door"] = (ent["x"], ent["y"])
    out["footprint"] = [(gx1, gy1), (gx2, gy1), (gx2, gy2), (gx1, gy2)]
    return out


def _water_mirror(key, bearing):
    """Mirror the plan (x -> -x) so the room that stands by the water is on the water's side. The plans put
    it on +x (east); a water bearing in the west half turns it, one due north or south is left to the key."""
    if bearing is not None:
        s = math.sin(math.radians(bearing))
        if s <= -0.38:
            return True
        if s >= 0.38:
            return False
    return _u(key, "mirror") < 0.5


# ---------------------------------------------------------------------------
# THE v2 PLANNERS (POI interiors P1, 2026-11-01): a NEW mint of one of the twelve built kinds. They build on the frozen
# v1 plans (_V1_PLANNERS): the same rooms, rects and doors (so exterior_of and every pinned massing array are
# unchanged), now with a wall KIT in each habitable room's style (beside the legacy floor/wall tokens, which stay valid),
# `plan_version` 2 (emit_landmark_interior writes it on every Room blob: it is what tells a v2 mint whose stamp write
# was lost from a legacy one) and, for the furnishing, a `zones` program per room that db/landmark_zones.py lays out.
# The ONE geometry change is the Alpine Cabin's z1 log loft and stair pair (_alpine_cabin_v2), inside the same footprint.
# A stamped landmark re-plans from its stamp {kit, mirror, angle}; a landmark minted by v1 is never re-planned as v2.
# ---------------------------------------------------------------------------
PLAN_VERSION = 2
KITS = ("log", "wattle", "drystone", "turf", "cob", "plank", "timber_frame")
# the legacy wall token each kit keeps beside it (interiorStyles discards a style whose tokens are invalid)
KIT_WALL = {"log": "timber", "wattle": "timber", "plank": "timber", "timber_frame": "timber", "drystone": "stone",
            "turf": "stone", "cob": "plaster"}
NO_KIT_KINDS = ("Lighthouse", "Smuggler's Cove")      # stone tower / natural rock: no wall kit
_UPLAND = ("Hills", "Foothills", "Mountainside", "Highland Pass")
_COLD = ("Mountainside", "Highland Pass", "Cliffs")   # the backend has no latitude: the cold land stands in for "north"
_LOWLAND = ("Plains", "Scrubland", "Riverbank", "Wetlands", "Beach", "Coastline")


def _landmark_kit(kind, key, wealth=None, biome=None):
    """The wall kit of a NEW landmark's habitable rooms (CONTRACT section 1): the kind's archetype, the county's wealth
    (0..1, None = middling) and the point's biome decide among the kit names listed for the kind, seeded on the
    structure id. None for the stone tower and the cove."""
    if kind in NO_KIT_KINDS:
        return None
    w = 0.35 if wealth is None else max(0.0, min(1.0, float(wealth)))
    rich = (w + 0.6 * (_u(key, "lk|rich") - 0.5)) >= 0.55
    upland = biome in _UPLAND
    cold = biome in _COLD
    # COB is the lowland southern variant of any wattle kind (seeded, about a quarter of them)
    wattle = "cob" if (biome in _LOWLAND and _u(key, "lk|cob") < 0.25) else "wattle"
    if kind == "Hunter's Cabin":
        return "timber_frame" if rich else "log"
    if kind == "Ranger's Outpost":
        return "log"
    if kind == "Alpine Cabin":
        return "drystone"
    if kind == "Shepherd's Hut":
        if cold or (not upland and _u(key, "lk|turf") < 0.15):
            return "turf"
        return "drystone" if upland else wattle
    if kind == "Fishing Shack":
        return "plank" if rich else wattle
    if kind == "Ferry Crossing":
        return "timber_frame" if rich else "plank"
    if kind == "Charcoal Burner's Kiln" or kind == "Swamp Witch's Hut":
        return wattle
    if kind == "Iron Bog":
        # the bog-iron man's hut: sods cut from the bog itself, or wattle on the drier margin
        return "turf" if (cold or _u(key, "lk|bogturf") < 0.45) else wattle
    if kind == "Hermitage":
        return "turf" if (cold or _u(key, "lk|hermit_turf") < 0.35) else "drystone"
    if kind == "Vineyard":
        return "drystone" if (upland or _u(key, "lk|vine") < 0.5) else "cob"
    if kind == "Toll House":
        return "drystone" if upland else ("timber_frame" if rich else "plank")
    if kind == "Mountain Pass Tollgate":
        return "drystone"
    if kind == "Mine Shaft":
        return "drystone" if (upland or _u(key, "lk|bothy") < 0.4) else "plank"
    if kind == "Bandit Hideout":
        return "turf" if (cold or _u(key, "lk|den") < 0.5) else wattle
    return "plank"


def _flip_plan(plan):
    """The plan turned over x -> -x, exactly as `_P.finish(mirror)` turns it: finish(True) is the flip of finish(False)
    (the plan is centred first), so a re-plan from a stamp whose mirror differs from the key's own is exact."""
    rooms = []
    for r in plan["rooms"]:
        x1, y1, x2, y2 = r["rect"]
        nr = dict(r, rect=(-x2, y1, -x1, y2), dress=[_mirrored_dress(d) for d in r["dress"]], style=dict(r["style"]))
        for g in ("poly", "core"):
            if g in r:
                nr[g] = [(-x, y) for x, y in reversed(r[g])]
        rooms.append(nr)
    ent = dict(plan["entrance"])
    ent["x"] = -ent["x"]
    return dict(plan, rooms=rooms, entrance=ent, mirrored=not plan["mirrored"])


def _alpine_cabin_v2(key, headcount, bearing):
    """The Alpine Cabin's v2 rooms (F14): the same 10 x 6.5 m footprint (so exterior_of, which reads only the ground
    floor's bounding box, is unchanged), now a drystone ground floor -- the cabin, a stair passage and the byre -- under
    a LOG LOFT where the household sleeps (and the hay lies), reached by a stair pair. 2 -> 5 rooms."""
    p = _P("Alpine Cabin", key, headcount)
    p.room("cabin", "Cabin", (-5, -3.25, -0.5, 3.25), kind="hall", floor="stone", wall="stone")
    p.room("stairs0", "Stairs", (-0.5, -3.25, 1.5, 3.25), kind="stair", floor="stone", wall="stone", windows=False)
    p.room("byre", "Byre", (1.5, -3.25, 5, 3.25), kind="workshop", floor="dirt", wall="stone")
    p.room("loft", "Loft", (-5, -3.25, -0.5, 3.25), z=1, kind="bedroom", floor="planks", wall="timber")
    p.room("stairs1", "Stairs", (-0.5, -3.25, 1.5, 3.25), z=1, kind="stair", floor="planks", wall="timber",
           windows=False)
    for a, b in (("cabin", "stairs0"), ("stairs0", "byre"), ("stairs0", "stairs1"), ("stairs1", "loft")):
        p.link(a, b)
    p.entrance("cabin", 0.4)
    return p.finish(_u(key, "mirror") < 0.5)


def _lighthouse_v2(key, headcount, bearing):
    """The Lighthouse keeps its v1 rooms (round, stone: no kit); the keeper gets his log desk. The ring furnisher is
    the round rooms' still (P1 leaves it, and the mills' with it, as it was)."""
    plan = _lighthouse(key, headcount, bearing)
    rooms = []
    for r in plan["rooms"]:
        if r["key"] == "keeper":
            extra = _wall("Log Desk", "N", 0.3)
            r = dict(r, dress=list(r["dress"]) + [_mirrored_dress(extra) if plan["mirrored"] else extra])
        rooms.append(r)
    return dict(plan, rooms=rooms)


# THE IRON BOG (bog iron, 2026-11-15): a forged site (poi_generator stamps it; sites.py, site_rarity) and the
# thirteenth built kind. It never had a v1 plan, so its base planner lives here, not in the frozen _V1_PLANNERS.
# The bog-iron man's low hut and an ore shed against it; the WORKS are outside (exterior_of): the clay bloomery
# and its ore heaps on the dry ground, the pits dug in the bog margin and a plank walk out to them, a charcoal stack.
def _iron_bog(key, headcount, bearing):
    p = _P("Iron Bog", key, headcount)
    n = _nbeds(headcount)
    hw = round(4.8 + 1.0 * _u(key, "hut_w"), 2)
    hd = round(4.6 + 1.0 * _u(key, "hut_d"), 2)
    sw = round(2.6 + 0.8 * _u(key, "shed_w"), 2)
    sd = round(3.0 + (hd - 3.0) * _u(key, "shed_d"), 2)
    sy1 = round(-hd / 2.0 + (hd - sd) * _u(key, "shed_y"), 2)
    p.room("hut", "Bog-Iron Man's Hut", (-hw, -hd / 2.0, 0.0, hd / 2.0), kind="hall", floor="dirt", dress=[
        _wall("Hearth", "W", 0.5, must=True), _beds("Bed", n), *_table_set(0.6, 0.5, benches=False),
        _near("Stool", "Table", 0.0, -0.8), _wall("Shelf", "N", 0.7), _wall("Lantern", "S", 0.8),
        _scatter(("Chest", "Sack", "Basket", "Water Bucket"), 3)])
    p.room("shed", "Ore Shed", (0.0, sy1, sw, sy1 + sd), kind="storage", floor="dirt", dress=[
        _wall("Sack Pile", "E", 0.4), _wall("Charcoal Bin", "N", 0.5), _wall("Tool Rack", "E", 0.85),
        _wall("Rushlight Holder", "N", 0.15)])
    p.link("hut", "shed")
    p.entrance("hut", round(0.35 + 0.3 * _u(key, "door"), 2))
    return p.finish(_u(key, "mirror") < 0.5)


def _hermitage(key, headcount, bearing):
    p = _P("Hermitage", key, headcount)
    w = round(5.0 + 1.0 * _u(key, "cell_w"), 2)
    d = round(5.8 + 1.0 * _u(key, "cell_d"), 2)
    p.room("cell", "Hermit's Cell", (-w / 2.0, -d / 2.0, w / 2.0, d / 2.0), kind="hall",
           floor=_pick(("stone", "dirt"), key, "cellfloor"), wall="stone")
    p.entrance("cell", round(0.35 + 0.3 * _u(key, "door"), 2))
    return p.finish(_u(key, "mirror") < 0.5)


def _vineyard(key, headcount, bearing):
    p = _P("Vineyard", key, headcount)
    p.room("cottage", "Vintner's Cottage", (-5.0, -3.2, 0.0, 2.8), kind="hall",
           floor=_pick(("planks", "stone"), key, "vfloor"), wall="stone")
    p.room("press", "Press House", (0.0, -3.2, 4.5, 2.8), kind="workshop", floor="stone", wall="stone")
    p.room("cellar", "Wine Cellar", (4.5, -2.2, 7.7, 2.8), kind="storage", floor="stone", wall="stone",
           windows=False, light_role=DARK_ROLE)
    p.link("cottage", "press")
    p.link("press", "cellar")
    p.entrance("cottage", round(0.35 + 0.3 * _u(key, "door"), 2))
    return p.finish(_u(key, "mirror") < 0.5)


def _toll_house(key, headcount, bearing):
    p = _P("Toll House", key, headcount)
    p.room("toll", "Toll Chamber", (-5.0, -3.6, 0.5, 3.6), kind="hall",
           floor=_pick(("stone", "planks"), key, "thfloor"), wall="timber")
    p.room("quarters", "Keeper's Quarters", (0.5, -3.6, 4.0, 3.6), kind="bedroom", floor="planks", wall="timber")
    p.link("toll", "quarters")
    p.entrance("toll", round(0.24 + 0.10 * _u(key, "door"), 2))
    return p.finish(_u(key, "mirror") < 0.5)


def _mountain_pass_tollgate(key, headcount, bearing):
    p = _P("Mountain Pass Tollgate", key, headcount)
    p.room("gate", "Stone Gatehouse", (-5.0, -3.5, 0.5, 3.5), kind="hall", floor="stone", wall="stone",
           light_role=WATCH_ROLE)
    p.room("toll", "Toll Room", (0.5, -3.5, 5.0, 0.5), kind="workshop", floor="stone", wall="stone")
    p.room("quarters", "Keeper's Quarters", (0.5, 0.5, 5.0, 3.5), kind="bedroom", floor="planks", wall="stone")
    p.link("gate", "toll")
    p.link("toll", "quarters")
    p.entrance("gate", round(0.35 + 0.3 * _u(key, "door"), 2))
    return p.finish(_u(key, "mirror") < 0.5)


_V2_BASE = {"Alpine Cabin": _alpine_cabin_v2, "Lighthouse": _lighthouse_v2,
            "Iron Bog": _iron_bog, "Hermitage": _hermitage, "Vineyard": _vineyard,
            "Toll House": _toll_house, "Mountain Pass Tollgate": _mountain_pass_tollgate}


# THE LOFTS OVER A SINGLE-STOREY WING (P1 F2). The exterior of the three two-storey cabins is ONE tall `box` over the
# whole footprint, but the v1 plans left a ground-floor wing under it with nothing above (the Hunter's larder, the Alpine
# byre, the Ranger's stable): seen from inside it got a 3 m mini-gable of its own against its neighbours' two-storey
# roof, and (cut away at the upper storey) no roof at all, while the outside is roofed. The client seats every roof at
# its own storey's wall head (it does not read the entry's eave_h), so the wing cannot be roofed at the box's eave
# plane from the backend; instead the building IS two storeys the whole way along, as the exterior says: a loft over
# the wing (the store loft over the larder, the hay lofts over the byre and the stable), reached from the stair head
# beside it. Every top-storey room under the box then shares the box's roof (landmark_roofs).
V2_LOFTS = {"Hunter's Cabin": ("larder", "storeloft", "Store Loft"),
            "Alpine Cabin": ("byre", "hayloft", "Hay Loft"),
            "Ranger's Outpost": ("stable", "hayloft", "Hay Loft")}


def _with_lofts(kind, plan):
    """`plan` with its single-storey wing's loft (V2_LOFTS) added: a z=1 room over the same rect, linked to the stair
    head that stands beside it. A plan of any other kind is returned as it is."""
    spec = V2_LOFTS.get(kind)
    if not spec:
        return plan
    below_key, key, name = spec
    by = {r["key"]: r for r in plan["rooms"]}
    below = by.get(below_key)
    head = by.get("stairs1")
    if below is None or head is None or key in by:
        return plan
    loft = dict(below, key=key, name=name, z=1, kind="workshop", role=None, reserved=False, windows=True,
                light_role=None, dress=[], style=_style("workshop", "planks", "timber"))
    loft.pop("keep", None)
    loft.pop("nowin", None)
    return dict(plan, rooms=list(plan["rooms"]) + [loft], links=list(plan["links"]) + [("stairs1", key)])


def _v2_plan(kind, key, headcount, bearing, opts=None):
    from db import landmark_zones as lz
    o = opts or {}
    plan = (_V2_BASE[kind] if kind in _V2_BASE else _V1_PLANNERS[kind])(key, headcount, bearing)
    if kind == "Swamp Witch's Hut":
        plan = dict(plan, headcount=max(0, int(headcount)))
    if o.get("mirror") is not None and bool(o["mirror"]) != bool(plan["mirrored"]):
        plan = _flip_plan(plan)
    plan = _with_lofts(kind, plan)
    kit = o.get("kit") if o.get("kit") in KITS else _landmark_kit(kind, key, o.get("wealth"), o.get("biome"))
    rooms, capacity = [], 0
    for r in plan["rooms"]:
        r = dict(r, style=dict(r["style"]))
        rkit = kit
        if kind == "Alpine Cabin" and r["z"] >= 1:
            rkit = "log"                  # the loft is timber over the drystone ground floor
        # (a room that is DARK_ROLE by its v1 plan -- the Mine Shaft's stair going down under the rock-cut adit -- is
        # underground: it stays stone, never a wooden shaft between two stone rooms)
        if rkit and r["z"] >= 0 and r["kind"] not in ("courtyard", "passage") and r.get("light_role") != DARK_ROLE:
            r["style"]["kit"] = rkit
            r["style"]["wall"] = KIT_WALL[rkit]
        if kind == "Bandit Hideout" and r["key"] == "den":
            r["light_role"] = DARK_ROLE   # no window and no daylight: its torches burn by day (light_state)
        if not r.get("poly"):
            # the furnishing: an authored program (written for the unmirrored plan, so turned with a mirrored one), or
            # the room's v1 dress converted (already mirrored), laid by the zones engine -- never forced
            ops = lz.program_for(kind, r["key"], headcount)
            if ops is not None:
                if kind == "Swamp Witch's Hut" and int(headcount) > 0:
                    kept, rem = [], int(headcount)
                    for op in ops:
                        if op["op"] == "sleep":
                            if rem <= 0:
                                continue
                            take = min(int(op["n"]), rem)
                            kept.append(dict(op, n=take))
                            rem -= take
                        else:
                            kept.append(op)
                    if rem > 0:
                        kept.append(lz.sleep("Bed", rem))
                    ops = kept
                ops = [lz.mirror_op(op) for op in ops] if plan["mirrored"] else ops
            else:
                ops = lz.ops_from_dress(r["dress"])
            r["zones"] = {"ops": ops}
            r["dress"] = []
            capacity += sum(op["n"] for op in ops if op["op"] == "sleep")
        else:
            for d in r["dress"]:
                if d["op"] == "beds":
                    capacity += BED_CAPACITY.get(d["name"], 1) * d["n"]
        rooms.append(r)
    return dict(plan, rooms=rooms, plan_version=PLAN_VERSION, kit=kit, capacity=capacity)


def _v2_planner(kind):
    def planner(key, headcount, bearing, opts=None):
        return _v2_plan(kind, key, headcount, bearing, opts)
    return planner


PLANNERS = {k: _v2_planner(k) for k in _V1_PLANNERS}
PLANNERS.update({"Watermill": _watermill, "Windmill": _windmill})
PLANNERS["Iron Bog"] = _v2_planner("Iron Bog")       # v2 only: it has no frozen v1 plan
PLANNERS["Hermitage"] = _v2_planner("Hermitage")     # v2 only: it has no frozen v1 plan
PLANNERS["Vineyard"] = _v2_planner("Vineyard")       # v2 only: it has no frozen v1 plan

TOLL_PLANNERS = {
    "Toll House": _v2_planner("Toll House"),
    "Mountain Pass Tollgate": _v2_planner("Mountain Pass Tollgate"),
}


def plan_toll(kind, key, headcount=1, opts=None):
    """V2-only plan for a Toll House or Mountain Pass Tollgate (kept outside PLANNERS)."""
    return TOLL_PLANNERS[kind](str(key), max(1, int(headcount or 1)), None, opts)


def plan_landmark(kind, key, headcount=None, water_bearing=None, opts=None):
    """The plan of a "built" landmark: {"rooms", "links", ...} (see the module docstring). `key` is the
    structure id (crc32-keyed variation); `headcount` the souls who sleep there (default: the trade's
    headcount, 0 for an unpeopled kind); `water_bearing` (open_country's, degrees, 0 = map north) turns the
    plans that have a room by the water. KeyError for a kind with no planner.

    `opts` is the world's say in a plan. A mill's (the machine slice): {kit, pairs, mirror, angle} from a stamped
    Structure's `landmark_plan`, or {wealth, level, angle} at the mint. For the twelve built kinds (P1): {kit, mirror,
    angle} from the stamp, or {wealth, biome, angle} at the mint, and `version`: 1 serves the FROZEN v1 plan (a
    landmark minted before P1: see _V1_PLANNERS), anything else (the default) the v2 plan."""
    planner = PLANNERS[kind]
    if headcount is None:
        from db import open_country
        headcount = 0 if open_country.KINDS.get(kind, {}).get("unpeopled") else open_country.headcount_for(kind)
    if kind in MILL_KINDS:
        return planner(str(key), int(headcount), water_bearing, opts)
    if int((opts or {}).get("version") or PLAN_VERSION) < 2:
        return _V1_PLANNERS[kind](str(key), int(headcount), water_bearing)
    return planner(str(key), int(headcount), water_bearing, opts)


def landmark_opts_of(blob, kind):
    """The planner opts a STAMPED landmark of any planned kind was minted with (its blob's `landmark_plan`, version 2
    or more), or None for one that carries no stamp (a v1 landmark's, or a mint whose stamp write was lost):
    {kit, pairs, mirror, angle} for a mill, {kit, mirror, angle} for the rest."""
    if kind in MILL_KINDS:
        return mill_opts_of(blob, kind)
    stamp = blob.get("landmark_plan") if isinstance(blob, dict) else None
    if not isinstance(stamp, dict) or stamp.get("kind") != kind:
        return None
    try:
        if int(stamp.get("version") or 0) < PLAN_VERSION:
            return None
    except (TypeError, ValueError):
        return None
    return {k: stamp[k] for k in ("kit", "mirror", "angle") if k in stamp}


def replan(kind, key, headcount, bearing, blob, minted):
    """THE plan a landmark's exterior and host step are made from, in EVERY path (open_country.ensure_landmark_host,
    wild_map._landmark_local, the roofs): a stamped landmark re-plans from its stamp; one with `plan_key` rooms and no
    stamp is served the frozen v1 plan unless a room says it was minted v2 (its stamp write was lost: the repair
    restores it, and until then v2 is the plan its rooms are); nothing minted yet is v2 (the plan it will be minted by).
    `minted` is {plan_key: (z, plan_version)} of the Structure's rooms ({} when it has none)."""
    if kind in MILL_KINDS:
        return plan_landmark(kind, key, headcount, bearing, mill_opts_of(blob, kind))
    opts = landmark_opts_of(blob, kind)
    if opts is None and minted and not any(int(v or 0) >= 2 for _z, v in minted.values()):
        opts = {"version": 1}
    return plan_landmark(kind, key, headcount, bearing, opts)


# ---------------------------------------------------------------------------
# Validation (pure): the probe and the emitter both stand on it
# ---------------------------------------------------------------------------
def _shared_edge(ra, rb):
    """(x, y, span) of the wall two same-floor rects share, or None: the middle of the stretch they have in
    common."""
    ax1, ay1, ax2, ay2 = ra
    bx1, by1, bx2, by2 = rb
    eps = 1e-6
    for ya, yb in ((ay2, by1), (ay1, by2)):
        if abs(ya - yb) < eps:
            lo, hi = max(ax1, bx1), min(ax2, bx2)
            if hi - lo > eps:
                return (lo + hi) / 2.0, ya, hi - lo
    for xa, xb in ((ax2, bx1), (ax1, bx2)):
        if abs(xa - xb) < eps:
            lo, hi = max(ay1, by1), min(ay2, by2)
            if hi - lo > eps:
                return xa, (lo + hi) / 2.0, hi - lo
    return None


def _shape(r):
    """A plan room's shapely polygon (local frame): its ring when it is round, else its rect."""
    from shapely.geometry import Polygon, box
    return Polygon(r["poly"]) if r.get("poly") else box(*r["rect"])


def _lines_of(g):
    """The LineStrings in a shapely geometry (an intersection's points dropped)."""
    from shapely.geometry import LineString
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "LinearRing":
        return [LineString(g.coords)]
    return [q for part in getattr(g, "geoms", []) for q in _lines_of(part)]


def _straight_runs(coords):
    """[(p, q, length)]: a polyline's straight runs, consecutive collinear pieces merged into one wall."""
    runs = []
    for a, b in zip(coords, coords[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg < 1e-9:
            continue
        if runs:
            p, q = runs[-1]
            ux, uy = q[0] - p[0], q[1] - p[1]
            cross = ux * (b[1] - a[1]) - uy * (b[0] - a[0])
            dot = ux * (b[0] - a[0]) + uy * (b[1] - a[1])
            if dot > 0 and abs(cross) <= 1e-6 * math.hypot(ux, uy) * seg:
                runs[-1] = (p, b)
                continue
        runs.append((a, b))
    return [(p, q, math.hypot(q[0] - p[0], q[1] - p[1])) for p, q in runs]


def _shared_wall(ra, rb):
    """(x, y, span) of the wall two same-floor ROOMS share, or None. Two rects: _shared_edge, unchanged. A round
    room (a `poly`): the two boundaries intersected (a's fattened by 1e-6), `span` the whole shared length; the
    door at the middle of the longest STRAIGHT run when that is a metre or more, else on the vertex of the shared
    polyline nearest its middle (the client cuts both facets that meet at a door on a vertex)."""
    if not ra.get("poly") and not rb.get("poly"):
        return _shared_edge(ra["rect"], rb["rect"])
    from shapely.geometry import MultiLineString
    from shapely.ops import linemerge
    a, b = _shape(ra), _shape(rb)
    parts = [q for q in _lines_of(a.boundary.buffer(1e-6).intersection(b.boundary)) if q.length > 1e-3]
    if not parts:
        return None
    # (the ring's start can split one shared wall in two: merge the pieces that meet)
    merged = linemerge(MultiLineString(parts)) if len(parts) > 1 else parts[0]
    lines = [q for q in _lines_of(merged) if q.length > 1e-3]
    if not lines:
        return None
    span = sum(q.length for q in lines)
    runs = [run for q in lines for run in _straight_runs(list(q.coords))]
    # (rounded keys: the drum is symmetric, and a tie must go to the same run every time)
    best = max(runs, key=lambda s: round(s[2], 6))
    if best[2] >= 1.0:
        (px, py), (qx, qy), _len = best
        return (px + qx) / 2.0, (py + qy) / 2.0, span
    line = max(lines, key=lambda q: round(q.length, 6))
    mid = line.interpolate(0.5, normalized=True)
    verts = list(line.coords)[1:-1] or [(mid.x, mid.y)]
    vx, vy = min(verts, key=lambda v: (v[0] - mid.x) ** 2 + (v[1] - mid.y) ** 2)
    return float(vx), float(vy), span


def _cores_match(ra, rb):
    """Two spiral stairs' rule: each carries the same CORE (identical rings), each contains it, and the core
    keeps a 0.9 m clear heart for the spiral."""
    from shapely.geometry import Polygon
    ca, cb = ra.get("core"), rb.get("core")
    if not ca or not cb or len(ca) != len(cb):
        return False
    if any(abs(u[0] - v[0]) > 1e-6 or abs(u[1] - v[1]) > 1e-6 for u, v in zip(ca, cb)):
        return False
    core = Polygon(ca)
    if core.buffer(-0.9).is_empty:
        return False
    return all(_shape(r).buffer(1e-6).contains(core) for r in (ra, rb))


def validate_plan(plan):
    """A list of what is wrong with a plan (empty when it is sound): bad or overlapping rects, a link with no
    wall (or no shared rect, for a stair), an unreachable room, an entrance off the front face or off the
    ground floor, bed capacity under the headcount."""
    issues = []
    rooms = plan["rooms"]
    by = {r["key"]: r for r in rooms}
    if len(by) != len(rooms):
        issues.append("duplicate room keys")
    for r in rooms:
        if r.get("poly"):
            # a round room: its smallest enclosing rotated rect keeps the 1.9 m minimum a side
            mrr = _shape(r).minimum_rotated_rectangle
            cs = list(mrr.exterior.coords) if mrr.geom_type == "Polygon" else []
            sides = [math.hypot(cs[i + 1][0] - cs[i][0], cs[i + 1][1] - cs[i][1]) for i in range(2)] if cs else [0.0]
            if min(sides) < 1.9:
                issues.append(f"{r['key']}: its ring is under 1.9 m a side ({min(sides):.2f})")
            continue
        x1, y1, x2, y2 = r["rect"]
        if x2 - x1 < 1.9 or y2 - y1 < 1.9:
            issues.append(f"{r['key']}: rect {r['rect']} is under 1.9 m a side")
    for i, a in enumerate(rooms):
        for b in rooms[i + 1:]:
            if a["z"] != b["z"]:
                continue
            if a.get("poly") or b.get("poly"):
                # a round room overlaps by area (two rings only ever touch along their shared walls)
                if _shape(a).intersection(_shape(b)).area > 0.01:
                    issues.append(f"{a['key']} overlaps {b['key']}")
                continue
            ox = min(a["rect"][2], b["rect"][2]) - max(a["rect"][0], b["rect"][0])
            oy = min(a["rect"][3], b["rect"][3]) - max(a["rect"][1], b["rect"][1])
            if ox > 1e-6 and oy > 1e-6:
                issues.append(f"{a['key']} overlaps {b['key']}")
    adj = {k: set() for k in by}
    for a, b in plan["links"]:
        if a not in by or b not in by:
            issues.append(f"link {a}-{b} names a missing room")
            continue
        ra, rb = by[a], by[b]
        if ra["z"] == rb["z"]:
            edge = _shared_wall(ra, rb)
            if edge is None or edge[2] < 1.0:
                issues.append(f"link {a}-{b}: no wall of a metre to put the door on")
        elif ra.get("poly") or rb.get("poly"):
            # a spiral stair: the two storeys contain one identical core (not one rect)
            if abs(ra["z"] - rb["z"]) != 1 or not _cores_match(ra, rb):
                issues.append(f"stair {a}-{b}: the two storeys must be adjacent and contain one identical core")
        else:
            same = all(abs(u - v) < 1e-6 for u, v in zip(ra["rect"], rb["rect"]))
            if abs(ra["z"] - rb["z"]) != 1 or not same:
                issues.append(f"stair {a}-{b}: the two storeys must be adjacent and share one rect")
        adj[a].add(b)
        adj[b].add(a)
    ent = plan["entrance"]
    er = by.get(ent["room"])
    if er is None:
        issues.append("entrance room missing")
    else:
        front = min(r["rect"][1] for r in rooms if r["z"] == 0)
        if er["z"] != 0 or abs(er["rect"][1] - front) > 1e-6:
            issues.append("entrance room is not on the ground floor's front face")
        if er.get("poly"):
            # a round room's front door: on its ring, at its southernmost (its min y, the south facet)
            from shapely.geometry import Point
            if _shape(er).boundary.distance(Point(ent["x"], ent["y"])) >= 1e-3 or abs(ent["y"] - er["rect"][1]) >= 1e-3:
                issues.append("entrance point is off its room's front wall")
        elif not (er["rect"][0] - 1e-6 <= ent["x"] <= er["rect"][2] + 1e-6) or abs(ent["y"] - er["rect"][1]) > 1e-6:
            issues.append("entrance point is off its room's front wall")
        seen, frontier = set(), [ent["room"]]
        while frontier:
            k = frontier.pop()
            if k in seen:
                continue
            seen.add(k)
            frontier.extend(adj[k] - seen)
        if set(by) - seen:
            issues.append(f"unreachable: {sorted(set(by) - seen)}")
    if plan["capacity"] < plan["headcount"]:
        issues.append(f"{plan['capacity']} beds for {plan['headcount']} souls")
    if plan.get("kind") == "Lighthouse":
        # every room inscribed in the drum at its storey (the gallery's in the deck), the tower on (0, 0)
        t = LIGHTHOUSE_TOWER
        for r in rooms:
            lim = t["deck_r"] if r["z"] >= t["deck_z"] else tower_inner_radius(r["z"])
            if r.get("poly"):
                # a round room: every vertex of its ring
                far = max(math.hypot(x, y) for x, y in r["poly"])
            else:
                x1, y1, x2, y2 = r["rect"]
                far = max(math.hypot(x, y) for x in (x1, x2) for y in (y1, y2))
            if far > lim + 1e-6:
                issues.append(f"{r['key']}: a corner {far:.2f} m out, past the tower's {lim:.2f} m at storey {r['z']}")
    if plan.get("kind") == "Windmill" and plan.get("mill"):
        # every room inscribed in the tapering tower at its storey, the tower on (0, 0)
        t = plan["mill"]["tower"]
        for r in rooms:
            lim = mill_inner_radius(t, r["z"])
            far = max(math.hypot(x, y) for x, y in r["poly"])
            if far > lim + 1e-6:
                issues.append(f"{r['key']}: a corner {far:.2f} m out, past the tower's {lim:.2f} m at storey {r['z']}")
    return issues


def used_asset_names(kinds=None, keys=("probe_a", "probe_b")):
    """Every AssetPoint name the plans ask for (the dress ops, not the auto lights): {name}."""
    names = set()
    for kind in (kinds or PLANNERS):
        for key in keys:
            for r in plan_landmark(kind, key)["rooms"]:
                for d in r["dress"]:
                    names.update(d["names"] if d["op"] == "scatter" else (d["name"],))
                if r.get("zones"):
                    # a v2 room's program: its ops and the vignettes they name (landmark_zones.names_in)
                    from db import landmark_zones
                    names.update(landmark_zones.names_in(r["zones"]["ops"]))
    return names


# ---------------------------------------------------------------------------
# The furnisher: one room, in its own local frame
# ---------------------------------------------------------------------------
_SPIRAL = [(0.0, 0.0), (0.5, 0.0), (-0.5, 0.0), (0.0, 0.5), (0.0, -0.5), (0.5, 0.5), (-0.5, 0.5), (0.5, -0.5),
           (-0.5, -0.5), (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), (1.0, 1.0), (-1.0, 1.0), (1.0, -1.0),
           (-1.0, -1.0), (1.5, 0.0), (-1.5, 0.0), (0.0, 1.5), (0.0, -1.5), (1.5, 1.5), (-1.5, -1.5)]
_SLOT_TS = (0.18, 0.32, 0.68, 0.84, 0.5)


class _Furnisher:
    def __init__(self, key, rect, doors, keep=()):
        self.key = key
        self.rect = rect
        self.x1, self.y1, self.x2, self.y2 = rect
        self.doors = list(doors)          # [(x, y)] every doorway of the room, the front door too
        # [(x, y, r)] a machine's reserved floor (a mill's pit wheel, shafts, stones): nothing is stood through it
        self.keep = [tuple(k) for k in (keep or ())]
        self.placed = []                  # [(name, x, y, r)]
        self.out = []                     # [(name, x, y, facing | None)]
        self.missed = []                  # the dressing ops that found no place

    def fits(self, name, x, y, ignore=()):
        r = _r(name)
        hung = name in HUNG
        for dx, dy in self.doors:
            if math.hypot(x - dx, y - dy) < (0.8 if hung else 0.9 + 0.6 * r):
                return False
        for kx, ky, kr in self.keep:
            if math.hypot(x - kx, y - ky) < kr + (0.3 if hung else 0.6 * r):
                return False
        for pn, px, py, pr in self.placed:
            if pn in ignore:
                continue
            d = math.hypot(x - px, y - py)
            if hung:
                # on the wall: conflicts only with what rises to its height, and other hangings
                if (pn in rc.TALL_PIECES and d < pr * 0.8 + 0.3) or (pn in HUNG and d < 1.0):
                    return False
            elif pn in HUNG:
                if name in rc.TALL_PIECES and d < r * 0.8 + 0.3:
                    return False
            elif d < (r + pr) * 0.8:
                return False
        return True

    def put(self, name, x, y, facing=None):
        # a forced piece never leaves the room, however small the room
        x = min(max(x, self.x1 + 0.2), self.x2 - 0.2)
        y = min(max(y, self.y1 + 0.2), self.y2 - 0.2)
        self.placed.append((name, x, y, _r(name)))
        self.out.append((name, x, y, facing))
        return (x, y)

    def wall(self, name, side, t, must=False):
        off = rc.WALL_CLEAR + _depth(name)
        first = None
        for s in (rc.wall_order(side) if must else [side]):
            for tc in rc._t_ladder(self.rect, s, t):
                x, y, face = rc._wall_spot(self.rect, s, tc, off)
                if first is None:
                    first = (x, y, face)
                if self.fits(name, x, y):
                    return self.put(name, x, y, face)
        if must and first is not None:
            return self.put(name, *first)
        return None

    def free(self, name, fx, fy, must=False, face=None):
        cx = self.x1 + (self.x2 - self.x1) * fx
        cy = self.y1 + (self.y2 - self.y1) * fy
        m = rc.WALL_CLEAR + 0.12 + min(_r(name), 1.2) * 0.6
        # (a room narrower than the margins twice over keeps the piece on its middle line)
        lox, hix = (self.x1 + m, self.x2 - m) if self.x2 - self.x1 > 2 * m else (cx, cx)
        loy, hiy = (self.y1 + m, self.y2 - m) if self.y2 - self.y1 > 2 * m else (cy, cy)
        for ox, oy in _SPIRAL:
            x = min(max(cx + ox, lox), hix)
            y = min(max(cy + oy, loy), hiy)
            if self.fits(name, x, y):
                return self.put(name, x, y, face)
        if must:
            return self.put(name, cx, cy, face)
        return None

    def near(self, name, ref, dx, dy, must=False, face=None):
        at = next(((x, y) for n, x, y, _r2 in self.placed if n == ref), None)
        if at is None:
            return None
        for ox, oy in _SPIRAL[:9]:
            x, y = at[0] + dx + ox * 0.3, at[1] + dy + oy * 0.3
            if self.x1 + 0.2 <= x <= self.x2 - 0.2 and self.y1 + 0.2 <= y <= self.y2 - 0.2 \
                    and self.fits(name, x, y, ignore=(ref,)):
                return self.put(name, x, y, face)
        if must:
            return self.put(name, at[0] + dx, at[1] + dy, face)
        return None

    def beds(self, name, n, sides):
        got = 0
        for s in sides:
            for t in (0.22, 0.5, 0.78, 0.36, 0.64, 0.1, 0.9):
                if got >= n:
                    return got
                if self.wall(name, s, t):
                    got += 1
        # the room is too crowded for a wall: the bed still stands, on the floor, however it must
        while got < n:
            if self.free(name, 0.5, 0.5, must=False) is None:
                self.put(name, (self.x1 + self.x2) / 2.0 + 0.4 * got, (self.y1 + self.y2) / 2.0)
            got += 1
        return got

    def scatter(self, names, n, sides):
        slots = [(s, t) for s in sides for t in _SLOT_TS]
        slots.sort(key=lambda st: _u(self.key, f"slot|{st[0]}|{st[1]}"))
        picks = sorted(names, key=lambda nm: _u(self.key, f"pick|{nm}|{names.index(nm)}"))
        got = 0
        for name in picks:
            if got >= n:
                break
            for i, (s, t) in enumerate(slots):
                if self.wall(name, s, t):
                    slots.pop(i)
                    got += 1
                    break
        return got

    def run(self, dress):
        """Run the ops; `self.missed` collects the names of the ones that found no place (a `must` piece
        never does: it is forced)."""
        for d in dress:
            op = d["op"]
            if op == "wall":
                ok = self.wall(d["name"], d["side"], d["t"], d["must"]) is not None
            elif op == "free":
                ok = self.free(d["name"], d["fx"], d["fy"], d["must"], d["face"]) is not None
            elif op == "near":
                ok = self.near(d["name"], d["ref"], d["dx"], d["dy"], d["must"], d["face"]) is not None
            elif op == "beds":
                ok = self.beds(d["name"], d["n"], d["sides"]) >= d["n"]
            else:
                ok = self.scatter(d["names"], d["n"], d["sides"]) >= d["n"]
            if not ok:
                self.missed.append(d["names"] if op == "scatter" else d["name"])

    def has_light(self):
        return any(_LIGHTABLE.search(n) for n, _x, _y, _f in self.out)

    def ensure_light(self, name):
        """Every room has a light of its own (a hearth is a kept fire, not a fitting; the wall is the lit
        room's way of being found in the dark): a fitting on the first clear wall slot, else one in the
        middle."""
        if self.has_light():
            return
        for s in ("S", "N", "W", "E"):
            for t in (0.5, 0.25, 0.75, 0.15, 0.85):
                if self.wall(name, s, t):
                    return
        self.free(name, 0.5, 0.5, must=True)


def _coords_of(g):
    """Every coordinate of a shapely geometry (a ray's crossings: points, or a run where it lies along an edge)."""
    if g.is_empty:
        return []
    if hasattr(g, "geoms"):
        return [c for part in g.geoms for c in _coords_of(part)]
    return [(float(x), float(y)) for x, y in g.coords]


class _RoundFurnisher(_Furnisher):
    """The furnisher of a ROUND room (a `poly` ring: the lighthouse's), used ONLY when the room has one -- every
    rect room keeps _Furnisher, unchanged. The same dressing ops, read round the ring: wall `side` at t is an
    ANGLE about the tower's axis (E 0, N 90, W 180, S 270 degrees, t sweeping a quarter turn across the side the
    way it runs along a rect's wall), and the piece stands where the ray from the axis meets the ring (the
    farthest crossing: the outer wall, or the stair's partition where the ray runs into it), stepped in by its
    wall clearance and facing the axis. Every spot is kept inside the polygon, not its bounding box."""

    AXIS = (0.0, 0.0)        # the tower's axis: the plan is centred on it

    def __init__(self, key, rect, doors, ring, keep=()):
        from shapely.geometry import Polygon
        super().__init__(key, rect, doors, keep)
        self.poly = Polygon(ring)
        self._fit = self.poly.buffer(-0.15)       # a wall piece's footprint corners keep inside this
        self._keep = self.poly.buffer(-0.2)       # a centre inside this stands where it was put
        self._clamp = self.poly.buffer(-0.3)      # a forced piece outside _keep is pulled onto this
        ax, ay = self.AXIS
        far = max(math.hypot(x - ax, y - ay) for x, y in ring)
        self._reach = far + 1.0                   # a ray this long always runs past the ring
        self._arc_r = max(far, 0.5)               # the wall's radius, for the ladder's 0.35 m of arc

    @staticmethod
    def _angle(side, t):
        d = (t - 0.5) * 90.0
        if side == "E":
            return d
        if side == "N":
            return 90.0 - d
        if side == "W":
            return 180.0 - d
        return 270.0 + d

    def _ladder(self, deg):
        # the angle itself, then out from it in alternating steps of 0.35 m of arc (as rc._t_ladder slides along
        # a straight wall), never more than a quarter turn's half either way
        step = math.degrees(0.35 / self._arc_r)
        out = [deg]
        for k in range(1, 7):
            if step * k > 45.0:
                break
            out += [deg + step * k, deg - step * k]
        return out

    def _ray_hit(self, deg):
        # where the ray from the axis at `deg` last crosses the ring: (x, y, ux, uy), or None when it misses
        from shapely.geometry import LineString
        ax, ay = self.AXIS
        ux, uy = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        ray = LineString([(ax, ay), (ax + ux * self._reach, ay + uy * self._reach)])
        pts = _coords_of(ray.intersection(self.poly.exterior))
        if not pts:
            return None
        hx, hy = max(pts, key=lambda c: (c[0] - ax) * ux + (c[1] - ay) * uy)
        return hx, hy, ux, uy

    def _footprint_in(self, name, x, y, face):
        # the four corners of the piece's footprint, turned to its facing, all inside the ring less 0.15 m
        from shapely.geometry import Point
        if self._fit.is_empty:
            return False
        hw, hd = SIZE.get(name, rc.FOOTPRINT_DEFAULT)
        fx, fy = face
        px, py = -fy, fx
        return all(self._fit.contains(Point(x + px * sw * hw + fx * sd * hd, y + py * sw * hw + fy * sd * hd))
                   for sw in (-1.0, 1.0) for sd in (-1.0, 1.0))

    def _wall_spot(self, name, deg, off):
        # (x, y, face, ok): `off` in from the ring along the ray, slid further in (0.1 m at a time, at most 0.4 m)
        # until the footprint keeps inside the curve; ok False (and the unslid spot) when it never does
        hit = self._ray_hit(deg)
        if hit is None:
            return None
        hx, hy, ux, uy = hit
        face = (-ux, -uy)
        for k in range(5):
            d = off + 0.1 * k
            x, y = hx - ux * d, hy - uy * d
            if self._footprint_in(name, x, y, face):
                return x, y, face, True
        return hx - ux * off, hy - uy * off, face, False

    def wall(self, name, side, t, must=False):
        off = rc.WALL_CLEAR + _depth(name)
        first = None
        for s in (rc.wall_order(side) if must else [side]):
            for deg in self._ladder(self._angle(s, t)):
                spot = self._wall_spot(name, deg, off)
                if spot is None:
                    continue
                x, y, face, ok = spot
                if first is None:
                    first = (x, y, face)
                if ok and self.fits(name, x, y):
                    return self.put(name, x, y, face)
        if must:
            # a signature piece still stands: at the first wall spot, or (no ray met the ring) on the floor
            if first is not None:
                return self.put(name, *first)
            return self.free(name, 0.5, 0.5, must=True)
        return None

    def put(self, name, x, y, facing=None):
        # a forced piece never leaves the room: one not well inside the ring is pulled onto the nearest point
        # 0.3 m in from it
        from shapely.geometry import Point
        from shapely.ops import nearest_points
        p = Point(x, y)
        if not self._keep.contains(p):
            q = self.poly.representative_point() if self._clamp.is_empty else nearest_points(self._clamp, p)[0]
            x, y = float(q.x), float(q.y)
        self.placed.append((name, x, y, _r(name)))
        self.out.append((name, x, y, facing))
        return (x, y)

    def free(self, name, fx, fy, must=False, face=None):
        # (fx, fy) of the bounding box, nudged round the spiral; each try kept inside the ring's margin
        from shapely.geometry import Point
        from shapely.ops import nearest_points
        cx = self.x1 + (self.x2 - self.x1) * fx
        cy = self.y1 + (self.y2 - self.y1) * fy
        m = rc.WALL_CLEAR + 0.12 + min(_r(name), 1.2) * 0.6
        inner = self.poly.buffer(-m)
        if inner.is_empty:
            inner = self._keep
        if not inner.is_empty:
            for ox, oy in _SPIRAL:
                p = Point(cx + ox, cy + oy)
                if not inner.contains(p):
                    # (as the rect furnisher clamps into its margins: onto the nearest point inside the ring's)
                    p = nearest_points(inner, p)[0]
                x, y = float(p.x), float(p.y)
                if self.fits(name, x, y):
                    return self.put(name, x, y, face)
        if must:
            return self.put(name, cx, cy, face)
        return None

    def near(self, name, ref, dx, dy, must=False, face=None):
        # as _Furnisher.near, but kept inside the ring rather than the bounding box
        from shapely.geometry import Point
        at = next(((x, y) for n, x, y, _r2 in self.placed if n == ref), None)
        if at is None:
            return None
        for ox, oy in _SPIRAL[:9]:
            x, y = at[0] + dx + ox * 0.3, at[1] + dy + oy * 0.3
            if self._keep.contains(Point(x, y)) and self.fits(name, x, y, ignore=(ref,)):
                return self.put(name, x, y, face)
        if must:
            return self.put(name, at[0] + dx, at[1] + dy, face)
        return None


# ---------------------------------------------------------------------------
# The emitter
# ---------------------------------------------------------------------------
def _light_name(room):
    if room.get("light_name"):
        # the planner's own (the town shops, 2026-11-12: a house that is not poor never falls back on a rushlight --
        # the room-lighting law -- but on a lantern hung on the wall); no other plan sets it
        return room["light_name"]
    if room["light_role"] == DARK_ROLE or room["z"] < 0:
        return "Torch Bracket"
    if room["kind"] == "courtyard":
        return "Lantern"
    if room.get("stair_kind") == "spiral":
        # a spiral stair's light hangs on its wall (a floor rushlight would stand on the spiral itself)
        return "Torch Bracket"
    return "Rushlight Holder"


def _window_spots(room, rooms, entrance, key, items, keep=()):
    """[(side, c)] of the windows on a room's exterior faces (local frame; c is the window's centre along the
    face). A face is exterior when no room of the same storey stands against it. Each takes one window (two on
    a long face), at the first spot that is clear of the partitions meeting the face, of the front door, and
    of every tall or hung piece in `items` [(name, x, y)]: a window is never cut behind a hearth, a shelf or a
    hung light. The room is furnished FIRST, so a signature piece stands where it was asked and the window
    finds its place round it. `windows == "all"` never skips one (the lamp room, the watch platform);
    `windows == False` has none (the sea cave, the mine)."""
    mode = room["windows"]
    if not mode:
        return []
    x1, y1, x2, y2 = room["rect"]
    same = [r for r in rooms if r is not room and r["z"] == room["z"]]
    eps = 1e-6
    high = [(n, px, py) for n, px, py in items if n in HUNG or n in rc.TALL_PIECES]

    def covered(x, y):
        return any(r["rect"][0] - eps <= x <= r["rect"][2] + eps and r["rect"][1] - eps <= y <= r["rect"][3] + eps
                   for r in same)

    out = []
    for side in ("S", "N", "W", "E"):
        horizontal = side in ("S", "N")
        lo, hi = (x1, x2) if horizontal else (y1, y2)
        line = {"S": y1, "N": y2, "W": x1, "E": x2}[side]
        length = hi - lo
        if length < 2.4:
            continue
        step = -0.15 if side in ("S", "W") else 0.15
        if any(covered(*((lo + length * f, line + step) if horizontal else (line + step, lo + length * f)))
               for f in (0.15, 0.5, 0.85)):
            continue
        # where the partitions of this storey meet the face, as coordinates along it
        meets = []
        for r in same:
            rx1, ry1, rx2, ry2 = r["rect"]
            if horizontal and ry1 - eps <= line <= ry2 + eps:
                meets += [rx1, rx2]
            elif not horizontal and rx1 - eps <= line <= rx2 + eps:
                meets += [ry1, ry2]
        def clear(c):
            if any(abs(c - m) < 0.9 for m in meets):
                return False
            if side == "S" and entrance["room"] == room["key"] and abs(c - entrance["x"]) < 1.5:
                return False
            wx, wy = (c, line) if horizontal else (line, c)
            # (the outside wheel stands against this stretch of wall: no window behind it)
            if any(abs(wx - nx) < 0.3 and y0 <= wy <= y1 for nx, y0, y1 in room.get("nowin", ())):
                return False
            # (a mill's shaft crosses its wall: no window is cut by the machine's reserved floor)
            if any(math.hypot(kx - wx, ky - wy) < kr + 0.9 for kx, ky, kr in keep):
                return False
            return all(math.hypot(px - wx, py - wy) >= _r(n) + 0.8 for n, px, py in high)

        tries_by_slot = ((0.3, 0.2, 0.4), (0.7, 0.8, 0.6)) if length >= 6.0 else ((0.5, 0.35, 0.65, 0.25, 0.75),)
        taken = []
        for i, tries in enumerate(tries_by_slot):
            if mode is True and _u(key, f"win|{room['key']}|{side}|{i}") >= 0.85:
                continue
            for f in tries:
                c = lo + length * f
                if clear(c) and all(abs(c - t) >= 2.0 for t in taken):
                    taken.append(c)
                    out.append((side, c))
                    break
    return out


def _adist(a, b):
    """The angle between two bearings in degrees, 0..180."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _window_spots_poly(room, rooms, entrance, key, items, doors, keep=()):
    """[ring] of the window quads of a ROUND room (local frame), the counterpart of _window_spots. A facet of the
    ring is EXTERIOR when its midpoint, 0.15 m outward, lies in no room of the same storey; each such facet may
    take one window at its midpoint, aligned to it, min(1.5, 0.8 x facet) long and 0.24 deep. A facet under
    0.5 m (the sliver where a partition meets the drum), by a doorway, by the front door or behind a tall or hung
    piece in `items` [(name, x, y)] is never cut. `windows == "all"` takes every facet left; True takes 3 or 4
    (keyed), spread by angle round the room from a keyed start; False none."""
    from shapely.geometry import Point, Polygon
    mode = room["windows"]
    if not mode:
        return []
    ring = room["poly"]
    me = Polygon(ring)
    same = [_shape(r) for r in rooms if r is not room and r["z"] == room["z"]]
    high = [(n, px, py) for n, px, py in items if n in HUNG or n in rc.TALL_PIECES]
    ent_here = entrance["room"] == room["key"]
    cands = []
    for i in range(len(ring)):
        (ax, ay), (bx, by) = ring[i], ring[(i + 1) % len(ring)]
        flen = math.hypot(bx - ax, by - ay)
        if flen < 0.5:
            continue
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        ux, uy = (bx - ax) / flen, (by - ay) / flen
        nx, ny = uy, -ux
        if me.contains(Point(mx + nx * 0.15, my + ny * 0.15)):
            nx, ny = -nx, -ny                      # the outward normal, whichever way the ring winds
        if any(s.contains(Point(mx + nx * 0.15, my + ny * 0.15)) for s in same):
            continue                               # an inner wall: another room stands behind it
        if any(math.hypot(mx - dx, my - dy) < 1.0 for dx, dy in doors):
            continue
        if ent_here and math.hypot(mx - entrance["x"], my - entrance["y"]) < 1.5:
            continue
        if not all(math.hypot(px - mx, py - my) >= _r(n) + 0.8 for n, px, py in high):
            continue
        if any(math.hypot(kx - mx, ky - my) < kr + 0.9 for kx, ky, kr in keep):
            continue
        cands.append((i, mx, my, ux, uy, nx, ny, flen))
    if mode is True and cands:
        # 3 or 4 windows (keyed), at bearings spread evenly round the room from a keyed start: each takes the
        # nearest clear facet not already taken and not crowding one that is
        cx, cy = me.centroid.x, me.centroid.y
        ang = {c[0]: math.degrees(math.atan2(c[2] - cy, c[1] - cx)) % 360.0 for c in cands}
        want = 4 if _u(key, f"wincount|{room['key']}") < 0.5 else 3
        start = _u(key, f"winstart|{room['key']}") * 360.0
        gap = 360.0 / (2 * want)
        chosen = []
        for j in range(want):
            target = (start + 360.0 * j / want) % 360.0
            best = None
            for c in cands:
                if any(c[0] == k[0] or _adist(ang[c[0]], ang[k[0]]) < gap for k in chosen):
                    continue
                d = _adist(ang[c[0]], target)
                if best is None or d < best[0]:
                    best = (d, c)
            if best is not None:
                chosen.append(best[1])
        cands = sorted(chosen, key=lambda c: c[0])
    out = []
    for _i, mx, my, ux, uy, nx, ny, flen in cands:
        hl, hd = min(1.5, 0.8 * flen) / 2.0, 0.12
        out.append([(mx - ux * hl - nx * hd, my - uy * hl - ny * hd), (mx + ux * hl - nx * hd, my + uy * hl - ny * hd),
                    (mx + ux * hl + nx * hd, my + uy * hl + ny * hd), (mx - ux * hl + nx * hd, my - uy * hl + ny * hd)])
    return out


def _door_kind(ra, rb, span, opts):
    if opts and opts.get("kind"):
        return opts["kind"]
    if span < 2.0 or ra["kind"] in ("stair", "passage") or rb["kind"] in ("stair", "passage"):
        return "small"
    return "normal"


def _machine_of(plan, to_layout, angle):
    """The machine descriptor (CONTRACT section 2) for a plan with a gear train, or None: every part's position
    taken through the SAME transform emit_landmark_interior gives an AssetPoint (rotate by the lot's angle, then
    translate), its axis through the rotation alone (the `up` component untouched). Floats are rounded: it rides
    on the Structure's blob."""
    parts = plan.get("machine_parts")
    if not parts:
        return None
    th = math.radians(angle)
    c, s = math.cos(th), math.sin(th)
    out = []
    for pt in parts:
        x, y = to_layout(pt["x"], pt["y"])
        ax = pt["axis"]
        out.append({"id": pt["id"], "part": pt["part"], "x": round(x, 3), "y": round(y, 3),
                    "z_level": pt["z_level"], "h": round(pt["h"], 3),
                    "axis": [round(ax[0] * c - ax[1] * s, 4), round(ax[0] * s + ax[1] * c, 4), round(ax[2], 4)],
                    "r": round(pt["r"], 3), "len": round(pt["len"], 3), "teeth": pt["teeth"], "from": pt["from"]})
    return {"kind": str(plan["kind"]).lower(), "version": 1, "parts": out}


def emit_landmark_interior(plan, new_nodes, new_edges, structure_id, local_x, local_y, angle, elevation,
                           parent_id=None, occupant=None, wealth=None, seed_key=None):
    """The plan as nodes and edges (see the module docstring). Returns {"entrance": room id, "rooms", "assets",
    "windows", "missed": [(room key, name)]} -- `missed` the dressing that found no place on a clear wall (a v1
    signature piece is forced, never missed; a v2 piece with no place is missed, named, never forced).

    A v2 room (one that carries `zones`) is furnished by db/landmark_zones.py with the keeper's marks (`occupant`
    {"traits": [...], "faith": id}, or None) and the county's wealth tier ("poor" | "middling" | "rich", or None); a v1
    room, the lighthouse's rings included, by the furnisher below exactly as before."""
    from shapely import affinity
    from shapely.geometry import Point, Polygon, box

    rooms = plan["rooms"]
    by = {r["key"]: r for r in rooms}
    ent = plan["entrance"]

    def poly_of(rect, ring=None):
        # (a round room, or a window on one, passes its ring; a rect room its rect, exactly as before)
        b = Polygon(ring) if ring is not None else box(*rect)
        return affinity.translate(affinity.rotate(b, angle, origin=(0, 0), use_radians=False),
                                  xoff=local_x, yoff=local_y)

    def to_layout(px, py):
        p = affinity.translate(affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
                               xoff=local_x, yoff=local_y)
        return [float(p.x), float(p.y)]

    rid = {r["key"]: f"{structure_id}_{r['key']}" for r in rooms}

    # ---- the doors, in the local frame (door points, kinds, the keep-clear lists) -----------------
    doors = {r["key"]: [] for r in rooms}
    door_k = {r["key"]: [] for r in rooms}          # the same doorways with their kind, for the zones engine
    door_rows = []
    for a, b in plan["links"]:
        ra, rb = by[a], by[b]
        opts = plan["door_opts"].get((a, b)) or {}
        if ra["z"] != rb["z"]:
            at = None
            if ra.get("core") and rb.get("core"):
                # a SPIRAL stair: the link carries the point the client stands the spiral at -- the centroid of
                # the core every storey shares, so it is one point on every storey -- and both stairs keep it
                # clear of their furniture
                c = Polygon(ra["core"]).centroid
                at = (float(c.x), float(c.y))
                doors[a].append(at)
                doors[b].append(at)
            door_rows.append((a, b, at, "normal", False, 0))
            continue
        edge = _shared_wall(ra, rb)
        if edge is None:
            print(f"[landmark_plans] {structure_id}: link {a}-{b} has no shared wall; skipped")
            continue
        x, y, span = edge
        doors[a].append((x, y))
        doors[b].append((x, y))
        kind_d = _door_kind(ra, rb, span, opts)
        door_k[a].append((x, y, kind_d))
        door_k[b].append((x, y, kind_d))
        door_rows.append((a, b, (x, y), kind_d, bool(opts.get("locked")), int(opts.get("lock_dc", 0))))
    doors[ent["room"]].append((ent["x"], ent["y"]))
    door_k[ent["room"]].append((ent["x"], ent["y"], "normal"))

    n_assets = 0
    n_windows = 0
    missed = []
    essential = []                  # a v2 room's signature pieces that found no place (never forced)
    for r in rooms:
        key = r["key"]
        blob = {"style": dict(r["style"]), "plan_key": key}
        if plan.get("plan_version") == PLAN_VERSION:
            # a P1 mint: what tells it from a legacy v1 landmark when its stamp write was lost (repair_landmark_stamp)
            blob["plan_version"] = PLAN_VERSION
        if r["role"]:
            blob["room_role"] = r["role"]
        if r.get("reserved"):
            # a room kept for a guest (the town hall's guest chamber): sleep_assign's round-robin never fills it
            blob["reserved"] = True
        if r["light_role"]:
            blob["light_role"] = r["light_role"]
        if r.get("stair_kind"):
            # the client draws a spiral stair in a room that says so
            blob["stair_kind"] = r["stair_kind"]
        poly = poly_of(r["rect"], r.get("poly"))
        new_nodes.append({
            "id": rid[key], "name": r["name"], "type": "Room",
            "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
            "local_x": float(poly.centroid.x), "local_y": float(poly.centroid.y),
            "width": 0.0, "height": 0.0, "z_level": r["z"],
            "polygon": json.dumps([list(poly.exterior.coords)]), "blob": blob})
        new_edges.append({"type": "CONTAINS", "from": structure_id, "to": rid[key]})

        # ---- its furniture, then its light, THEN its windows (they find their place round the pieces) -----
        wpolys = []
        if r.get("zones") is not None and not r.get("poly"):
            # a v2 room: the zones engine (hearth on an exterior wall, windows, table under the best window, beds away
            # from the doors, ...), its windows chosen in its own order -- not cut round the finished furniture
            from db import landmark_zones
            # (`seed_key`: what the furnishing's draws are keyed on, the structure's id unless the caller names a
            # key that outlives it -- a town hall's town and lot: the same hall however often the town is raised)
            zr = landmark_zones.furnish(r, rooms, ent, door_k[key], f"{seed_key or structure_id}|{plan['kind']}|{key}",
                                        wealth=wealth, occupant=occupant, light_name=_light_name(r))
            out = [(p["name"], p["x"], p["y"], p["facing"], p["hang"], p.get("scale")) for p in zr["pieces"]]
            missed += [(key, m) for m in zr["missed"]]
            essential += [(key, m) for m in zr["essential"]]
            win_spots = zr["windows"]
        else:
            if r.get("poly"):
                # a ROUND room: the ring furnisher (a rect room keeps the rect one, unchanged)
                fur = _RoundFurnisher(f"{structure_id}|{key}", r["rect"], doors[key], r["poly"], r.get("keep"))
            else:
                fur = _Furnisher(f"{structure_id}|{key}", r["rect"], doors[key], r.get("keep"))
            fur.run(r["dress"])
            fur.ensure_light(_light_name(r))
            missed += [(key, m) for m in fur.missed]
            out = [(n, px, py, f, False, None) for n, px, py, f in fur.out]
            win_spots = []
            if r.get("poly"):
                # a round room's windows: one per clear exterior facet, aligned to it
                wpolys = [poly_of(None, ring) for ring in _window_spots_poly(
                    r, rooms, ent, f"{structure_id}|{plan['kind']}", [(n, px, py) for n, px, py, _f in fur.out],
                    doors[key], r.get("keep") or ())]
            else:
                win_spots = _window_spots(r, rooms, ent, f"{structure_id}|{plan['kind']}",
                                          [(n, px, py) for n, px, py, _f in fur.out], r.get("keep") or ())
        for side, c in win_spots:
            x1, y1, x2, y2 = r["rect"]
            if side == "S":
                quad, at = (c - 0.75, y1 - 0.12, c + 0.75, y1 + 0.12), (c, y1)
            elif side == "N":
                quad, at = (c - 0.75, y2 - 0.12, c + 0.75, y2 + 0.12), (c, y2)
            elif side == "W":
                quad, at = (x1 - 0.12, c - 0.75, x1 + 0.12, c + 0.75), (x1, c)
            else:
                quad, at = (x2 - 0.12, c - 0.75, x2 + 0.12, c + 0.75), (x2, c)
            wpolys.append(poly_of(quad))
        for wpoly in wpolys:
            wid = f"{structure_id}_w{n_windows:03d}"
            n_windows += 1
            new_nodes.append({
                "id": wid, "name": "Window", "type": "Window",
                "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
                "local_x": float(wpoly.centroid.x), "local_y": float(wpoly.centroid.y),
                "width": 0.0, "height": 0.0, "z_level": r["z"],
                "polygon": json.dumps([list(wpoly.exterior.coords)])})
            new_edges.append({"type": "CONTAINS", "from": structure_id, "to": wid})

        for i, (name, x, y, facing, hung, scale) in enumerate(out):
            lx, ly = to_layout(x, y)
            node = {"id": f"{rid[key]}_a{i:03d}", "name": name, "type": "AssetPoint",
                    "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
                    "local_x": lx, "local_y": ly, "width": 0.0, "height": 0.0, "z_level": r["z"],
                    "polygon": json.dumps([])}
            if facing is not None:
                # a local-frame direction, stored as the layout-frame yaw the client applies verbatim
                th = math.radians(angle)
                fdx = facing[0] * math.cos(th) - facing[1] * math.sin(th)
                fdy = facing[0] * math.sin(th) + facing[1] * math.cos(th)
                node["blob"] = {"yaw": math.atan2(fdx, fdy)}
            if hung:
                # hung from the roof frame (CONTRACT section 3): the client reads it off the asset payload (`hang`)
                node.setdefault("blob", {})["hang"] = True
            if scale:
                # drawn smaller than its spec (landmark_zones.PIECE_SCALE): the blob's `scale` is served beside `tint`
                node.setdefault("blob", {})["scale"] = float(scale)
            new_nodes.append(node)
            new_edges.append({"type": "CONTAINS", "from": rid[key], "to": node["id"]})
            n_assets += 1

    # ---- the doors and the stairs --------------------------------------------------------------
    for a, b, at, kind, locked, dc in door_rows:
        path = json.dumps([to_layout(*at)]) if at is not None else None
        new_edges.append({"type": "CONNECTS_TO", "from": rid[a], "to": rid[b], "locked": locked,
                          "lock_dc": dc, "path": path, "kind": kind})
        new_edges.append({"type": "CONNECTS_TO", "from": rid[b], "to": rid[a], "locked": False,
                          "lock_dc": 0, "path": path, "kind": kind})

    # ---- the front door: the parent <-> the entrance room, at the entrance point -----------------
    if parent_id is not None:
        path = json.dumps([to_layout(ent["x"], ent["y"])])
        new_edges.append({"type": "CONNECTS_TO", "from": parent_id, "to": rid[ent["room"]], "locked": False,
                          "lock_dc": 0, "path": path})
        new_edges.append({"type": "CONNECTS_TO", "from": rid[ent["room"]], "to": parent_id, "locked": False,
                          "lock_dc": 0, "path": path})
    return {"entrance": rid[ent["room"]], "rooms": len(rooms), "assets": n_assets, "windows": n_windows,
            "missed": missed, "essential": essential, "machine": _machine_of(plan, to_layout, angle)}


# ---------------------------------------------------------------------------
# What the world says about a mill at its mint (needs a conn)
# ---------------------------------------------------------------------------
def mill_world_inputs(conn, structure_id):
    """{"wealth": 0..1 | absent, "level": 1..3} for a mill Structure: the county's folk purse per head against the
    seed (db.econ.FOLK_D_PER_HEAD) as its wealth, and the county's `mill` industry level (the row bound to this
    Structure, else the best built mill of the county; 1 when none is readable). Read from the saved econ state
    alone (no econ.load: it backfills). Never raises: a world that cannot say gives {} and the planner's middling
    defaults."""
    out = {}
    try:
        res = conn.execute(
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->"
            "(s:LocationNode {id: $id}) RETURN c.id ORDER BY c.id", {"id": structure_id})
        cid = res.get_next()[0] if res.has_next() else None
        if not cid:
            return out
        res = conn.execute("MATCH (g:GameState) RETURN g.econ_state ORDER BY g.id")
        raw = res.get_next()[0] if res.has_next() else ""
        st = json.loads(raw) if raw else {}
        cty = ((st.get("counties") or {}).get(cid)) if isinstance(st, dict) else None
        if not isinstance(cty, dict):
            return out
        people = int(cty.get("folk_people") or 0)
        if cty.get("folk_d") is not None and people > 0:
            try:
                from db import econ
                per_seed = float(econ.FOLK_D_PER_HEAD)
            except Exception:
                per_seed = 2.0
            ratio = (float(cty["folk_d"]) / people) / max(per_seed, 1e-6)
            out["wealth"] = max(0.0, min(1.0, (ratio - 0.5) / 3.5))
        mills = [i for i in (cty.get("industries") or []) if isinstance(i, dict) and i.get("kind") == "mill"]
        mine = [i for i in mills if i.get("structure_id") == structure_id]
        built = [int(i.get("level") or 0) for i in (mine or mills)]
        out["level"] = max(1, min(3, max(built))) if built else 1
    except Exception as exc:
        print(f"[landmark_plans] no world inputs for the mill {structure_id}: {exc}")
    return out


# ---------------------------------------------------------------------------
# The call ensure_structure_interior makes (needs a conn)
# ---------------------------------------------------------------------------
def _water_bearing(conn, structure_id, blob, kind, parent_id):
    """The bearing to the water the landmark's scene has (open_country.scene_meta), or None."""
    from db import open_country
    bearing = None
    try:
        res = conn.execute("MATCH (p:LocationNode {id: $id}) RETURN p.type, p.blob", {"id": parent_id})
        if res.has_next():
            ptype, praw = res.get_next()
            if ptype in open_country.BIOMES:
                try:
                    pblob = json.loads(praw) if isinstance(praw, str) and praw else (praw or {})
                except (TypeError, ValueError):
                    pblob = {}
                meta = blob.get("scene") if isinstance(blob.get("scene"), dict) else open_country.scene_meta(
                    ptype, parent_id, pblob if isinstance(pblob, dict) else {}, kind)
                bearing = meta.get("water_bearing")
    except Exception as exc:
        print(f"[landmark_plans] no water bearing for {structure_id}: {exc}")
    return bearing


def _occupant_marks(conn, structure_id):
    """The keeper of a peopled landmark, as the zones engine reads him: {"traits": [visible traits], "faith": the
    ReligionNode id he follows | None}, or None when nobody lives there yet. The MASTER of the house is the one whose
    role is not an apprentice's or a hand's; the lowest id breaks a tie. Never raises."""
    try:
        res = conn.execute("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $id}) "
                           "RETURN c.id, c.roles, c.visible_traits ORDER BY c.id", {"id": structure_id})
        got = []
        while res.has_next():
            got.append(res.get_next())
        if not got:
            return None
        masters = [g for g in got if not any(("Apprentice" in str(r)) or ("'s Hand" in str(r)) for r in (g[1] or []))]
        cid, _roles, vis = (masters or got)[0]
        res = conn.execute("MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                           "RETURN r.id ORDER BY r.id LIMIT 1", {"c": cid})
        faith = res.get_next()[0] if res.has_next() else None
        return {"traits": [str(t) for t in (vis or [])], "faith": faith}
    except Exception as exc:
        print(f"[landmark_plans] no keeper for {structure_id}: {exc}")
        return None


def _biome_of(conn, parent_id):
    """The wilderness point's biome (its node type), or None: part of what a new landmark's kit is chosen by."""
    from db import open_country
    try:
        res = conn.execute("MATCH (p:LocationNode {id: $id}) RETURN p.type", {"id": parent_id})
        ptype = res.get_next()[0] if res.has_next() else None
        return ptype if ptype in open_country.BIOMES else None
    except Exception as exc:
        print(f"[landmark_plans] no biome for {parent_id}: {exc}")
        return None


def _unstamped_mill(conn, structure_id):
    """What a STAMP REPAIR needs of a wilderness mill whose rooms were minted by the new planner (their blobs carry
    `plan_key`) but whose Structure blob lacks the `landmark_plan` stamp or the `machine`: {name, blob, kind,
    parent_id, lx, ly, rooms: [(id, z, plan_key, local_x, local_y)]}, else None (not a mill, not in the wild,
    already whole, no rooms, or rooms that are poi_generator's -- an old world's mill is left as it is)."""
    from db import open_country
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob, s.local_x, s.local_y",
                       {"id": structure_id})
    if not res.has_next():
        return None
    name, ltype, raw, lx, ly = res.get_next()
    if ltype != "Structure":
        return None
    try:
        blob = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return None
    blob = blob if isinstance(blob, dict) else {}
    kind = open_country.kind_of(blob, name)
    if kind not in MILL_KINDS:
        return None
    if mill_opts_of(blob, kind) is not None and blob.get("machine"):
        return None
    res = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) RETURN p.id, p.type "
                       "ORDER BY p.id LIMIT 1", {"id": structure_id})
    if not res.has_next():
        return None
    parent_id, ptype = res.get_next()
    if ptype not in open_country.BIOMES:
        return None
    rooms = []
    res = conn.execute("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                       "RETURN r.id, r.z_level, r.blob, r.local_x, r.local_y ORDER BY r.id", {"id": structure_id})
    while res.has_next():
        rid, z, rraw, rx, ry = res.get_next()
        try:
            rblob = json.loads(rraw) if rraw else {}
        except (TypeError, ValueError):
            rblob = {}
        rblob = rblob if isinstance(rblob, dict) else {}
        if not rblob.get("plan_key"):
            if rblob.get("room_role") == "wild":
                continue              # the open ground the host step wired before the door (open_country)
            return None               # a room of poi_generator's: an old world's mill, left as it is
        rooms.append((rid, int(z or 0), rblob.get("plan_key"), rx, ry, (rblob.get("style") or {}).get("kit")))
    if not rooms:
        return None
    return {"name": name, "blob": blob, "kind": kind, "parent_id": parent_id, "lx": lx, "ly": ly, "rooms": rooms}


def mill_stamp_wanted(conn, structure_id):
    """True when `repair_mill_stamp` has something to do (one cheap read; False for everything but a wilderness mill
    minted by the new planner whose stamp or machine is missing)."""
    try:
        return _unstamped_mill(conn, structure_id) is not None
    except Exception:
        return False


def repair_mill_stamp(conn, structure_id):
    """STAMP REPAIR (review 2026-11-01). ensure_landmark_interior commits a mill's rooms first and writes the
    `landmark_plan` stamp and the `machine` to the Structure's blob AFTER the commit; if that second write was lost
    the mill is left with its new rooms and no stamp -- never re-minted (it has rooms), re-planned by the host step
    with the wrong mirror, and drawn as boxes. This puts the stamp and the machine back, from what the world still
    knows: the kit from the rooms' style, the mirror from the minted rooms' places (the plan, laid out at the lot's
    angle, whose rooms stand where the minted ones do), the pairs of stones from the county's mill level, the angle
    from the blob. Idempotent (a whole mill is left alone, so a second call writes nothing). The write is one blob
    UPDATE after any transaction, never inside one (Kuzu: a rolled-back >1.5 KB string update wedges the row).
    Never raises. True when it wrote."""
    from shapely import affinity
    from shapely.geometry import Point
    from db import open_country
    try:
        info = _unstamped_mill(conn, structure_id)
        if info is None:
            return False
        blob, kind = info["blob"], info["kind"]
        angle = float(blob.get("angle", 0.0) or 0.0)
        lx, ly = float(info["lx"] or 50.0), float(info["ly"] or 50.0)
        bearing = _water_bearing(conn, structure_id, blob, kind, info["parent_id"])
        headcount = 0 if open_country.is_unpeopled(blob, info["name"]) else open_country.headcount_for(kind)
        inputs = mill_world_inputs(conn, structure_id)
        kits = {r[5] for r in info["rooms"] if r[5] in MILL_KITS}
        base = dict(inputs, angle=angle)
        if len(kits) == 1:
            base["kit"] = next(iter(kits))
        minted = {r[2]: r[1] for r in info["rooms"]}
        at = {r[2]: (float(r[3]), float(r[4])) for r in info["rooms"] if r[3] is not None and r[4] is not None}

        def to_layout(px, py):
            q = affinity.translate(affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
                                   xoff=lx, yoff=ly)
            return [float(q.x), float(q.y)]

        best = None
        for mirror in (True, False):
            plan = plan_landmark(kind, structure_id, headcount, bearing, dict(base, mirror=mirror))
            if minted != {r["key"]: r["z"] for r in plan["rooms"]}:
                continue
            err = 0.0
            for r in plan["rooms"]:
                if r["key"] not in at:
                    continue
                c = _shape(r).centroid          # (the Room's local_x / local_y are its polygon's centroid)
                gx, gy = to_layout(c.x, c.y)
                err = max(err, math.hypot(gx - at[r["key"]][0], gy - at[r["key"]][1]))
            if best is None or err < best[0] - 1e-9:
                best = (err, mirror, plan)
        if best is None:
            print(f"[landmark_plans] {structure_id}: the mill's stamp cannot be repaired (its rooms match no plan)")
            return False
        err, mirror, plan = best
        if err > 0.5:
            print(f"[landmark_plans] {structure_id}: the mill's stamp cannot be repaired (rooms {err:.1f} m off the plan)")
            return False
        machine = _machine_of(plan, to_layout, angle)
        if machine is None:
            return False
        # the blob is re-read: the caller's copy may predate another write
        res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
        raw = res.get_next()[0] if res.has_next() else ""
        cur = json.loads(raw) if raw else {}
        cur = cur if isinstance(cur, dict) else {}
        m = plan["mill"]
        cur["landmark_plan"] = {"kind": kind, "version": MILL_PLAN_VERSION, "kit": m["kit"], "pairs": m["pairs"],
                                "mirror": bool(m["mirror"]), "angle": m["angle"]}
        cur["machine"] = machine
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": structure_id, "b": json.dumps(cur)})
        print(f"[landmark_plans] {info['name']} ({structure_id}): the {kind}'s lost stamp and machine are back")
        return True
    except Exception as exc:
        print(f"[landmark_plans] WARNING {structure_id}: mill stamp repair failed: {exc}")
        return False


# ---------------------------------------------------------------------------
# THE ROOFS SEEN FROM INSIDE (POI interiors P1, CONTRACT section 2): `payload.building.landmark_roofs`, one entry per
# enclosed TOP-storey room under a roof, derived from the SAME exterior block that draws the outside roof, so inside and
# outside agree. The pitch mirrors game/src/world/wild/landmark.ts roofSpec() (slate 40, thatch 50, turf 30 degrees; the
# Alpine Cabin's 52, or the block's own `roof_pitch`).
# ---------------------------------------------------------------------------
ROOF_PITCH = {"slate": 40.0, "thatch": 50.0, "turf": 30.0}
EAVE_H = 3.0                    # the client's WALL_HEIGHT: the wall head above the storey floor
# (a STAIR is no longer here: the enclosed stair head under a tall box is roofed like any room under it -- it was open
# to the sky inside the two-storey box -- but a stair going down, the Mine Shaft's DARK_ROLE one, never is)
ROOF_NONE_KINDS = ("courtyard", "passage")
# The ridge stands this far (a quarter of the room's span across, at least this many metres) inside a room for the roof
# over it to be a gable; a ridge nearer an edge, or outside the room, leaves the part of the box's roof the room has as
# one plane falling away from it (a lean-to) -- the client's gable runs the shorter slope down to the eaves.
RIDGE_MARGIN = 0.45
RIDGE_FRACTION = 0.25


def _block_roof_height(c_r, half, tan, a):
    """The height above the eaves of a gable block's roof (ridge across-coordinate `c_r`, half-span `half`) at `a`."""
    return max(0.0, half - abs(a - c_r)) * tan


def landmark_roofs(plan, ext, to_layout):
    """[{room_key, mode, ring, ridge, high_edge, eave_h, rise, material}] for a v2 plan of a non-mill, non-lighthouse
    kind (else []), in the frame `to_layout` maps the plan into (the Room polygons' own: rotated by the lot's angle,
    then moved to its place). A room's roof is the roof of the exterior `box` block (its OWN ridge axis, ridge line and
    half-span: a gable where the ridge stands inside the room, else a lean-to falling away from the ridge) or `lean_to`
    block (falling toward its low_dir) whose footprint holds the room's middle, so every room under one box shares
    its one continuous roof; a room with no such block (the cove's cave, an outdoor lean-to the wild map moves) has
    none. An enclosed stair head under a box is roofed like any room; a stair going down (DARK_ROLE) never is."""
    kind = plan.get("kind")
    if plan.get("plan_version") != PLAN_VERSION or kind in MILL_KINDS or kind == "Lighthouse":
        return []
    blocks = [b for b in ext.get("massing", ()) if b.get("shape") in ("box", "lean_to")
              and b.get("roof") in ROOF_PITCH]
    rooms = [r for r in plan["rooms"] if not r.get("poly")]
    out = []
    for r in rooms:
        if r["z"] < 0 or r["kind"] in ROOF_NONE_KINDS or (r["kind"] == "stair" and r.get("light_role") == DARK_ROLE):
            continue
        x1, y1, x2, y2 = r["rect"]
        if any(o["z"] > r["z"] and min(x2, o["rect"][2]) - max(x1, o["rect"][0]) > 0.01
               and min(y2, o["rect"][3]) - max(y1, o["rect"][1]) > 0.01 for o in rooms):
            continue                                       # a room stands above it: no roof of its own
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        hit = None
        for b in sorted(blocks, key=lambda b: 0 if b["shape"] == "lean_to" else 1):
            if abs(cx - b["x"]) <= b["w"] / 2.0 + 1e-6 and abs(cy - b["y"]) <= b["d"] / 2.0 + 1e-6:
                hit = b
                break
        if hit is None:
            continue
        ring = [list(map(lambda v: round(v, 3), to_layout(px, py))) for px, py in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]
        spec = {"room_key": r["key"], "ring": ring, "ridge": None, "high_edge": None, "eave_h": EAVE_H,
                "material": hit["roof"]}
        if hit["shape"] == "lean_to":
            ldx, ldy = hit.get("low_dir", (1.0, 0.0))
            if abs(ldx) >= abs(ldy):
                edge = ((x1, y1), (x1, y2)) if ldx > 0 else ((x2, y1), (x2, y2))
            else:
                edge = ((x1, y1), (x2, y1)) if ldy > 0 else ((x1, y2), (x2, y2))
            h_low = hit.get("h_low")
            run = (hit["w"] if abs(ldx) >= abs(ldy) else hit["d"])
            h_low = max(1.8, hit["h"] - run * 0.45) if h_low is None else h_low
            spec.update(mode="lean_to", high_edge=[[round(v, 3) for v in to_layout(*p)] for p in edge],
                        rise=round(max(0.2, hit["h"] - h_low), 3))
        else:
            ridge = hit.get("ridge") or ("w" if hit["w"] >= hit["d"] else "d")
            pitch = hit.get("roof_pitch")
            if not isinstance(pitch, (int, float)) or not 10 < pitch < 75:
                pitch = 52.0 if kind == "Alpine Cabin" else ROOF_PITCH[hit["roof"]]
            tan = math.tan(math.radians(pitch))
            # THE ENCLOSING BLOCK'S ROOF, not the room's own (P1 F2): the ridge stands where the block's does and the
            # rise is the block's half-span's, so every room under one box shares one continuous roof (a loft, the
            # stair head beside it, the loft over the wing) instead of each carrying a mini-gable of its own width
            if ridge == "w":
                c_r, half, a0, a1 = hit["y"], hit["d"] / 2.0, y1, y2
            else:
                c_r, half, a0, a1 = hit["x"], hit["w"] / 2.0, x1, x2
            if min(c_r - a0, a1 - c_r) >= max(RIDGE_MARGIN, RIDGE_FRACTION * (a1 - a0)):
                ends = ((x1, c_r), (x2, c_r)) if ridge == "w" else ((c_r, y1), (c_r, y2))
                spec.update(mode="gable", ridge=[[round(v, 3) for v in to_layout(*p)] for p in ends],
                            rise=round(half * tan, 3))
            else:
                # the ridge is outside the room (a stair head on the eaves side) or hard against its edge: the part of
                # the block's roof over the room is one plane, high on the edge nearer the ridge, falling to the other
                hi_a, lo_a = (a0, a1) if abs(c_r - a0) <= abs(c_r - a1) else (a1, a0)
                edge = ((x1, hi_a), (x2, hi_a)) if ridge == "w" else ((hi_a, y1), (hi_a, y2))
                rise = _block_roof_height(c_r, half, tan, hi_a) - _block_roof_height(c_r, half, tan, lo_a)
                spec.update(mode="lean_to", high_edge=[[round(v, 3) for v in to_layout(*p)] for p in edge],
                            rise=round(max(0.2, rise), 3))
        out.append(spec)
    return out


def exterior_kits(plan):
    """The wall kits the OUTSIDE of a v2 plan should wear to match the rooms (P1 F8): {"kit": the dominant above-ground
    kit (by floor area of the ground storey's rooms), "kit_upper": the upper storeys' dominant kit, present only where
    it differs} -- the Alpine Cabin's drystone below and log above. {} for a plan with no kit (the lighthouse, the
    cove, a v1 plan): the exterior then paints from `exterior_of`'s material, as it always did."""
    if plan.get("plan_version") != PLAN_VERSION:
        return {}

    def modal(rooms):
        area = {}
        for r in rooms:
            kit = (r.get("style") or {}).get("kit")
            if kit and r["z"] >= 0 and not r.get("poly"):
                x1, y1, x2, y2 = r["rect"]
                area[kit] = area.get(kit, 0.0) + (x2 - x1) * (y2 - y1)
        return max(sorted(area), key=lambda k: area[k]) if area else None

    ground = modal([r for r in plan["rooms"] if r["z"] == 0])
    upper = modal([r for r in plan["rooms"] if r["z"] >= 1])
    out = {}
    if ground or upper:
        out["kit"] = ground or upper
    if ground and upper and upper != ground:
        out["kit_upper"] = upper
    return out


def landmark_roofs_for(conn, structure_id):
    """`landmark_roofs` of a STAMPED v2 landmark of the twelve (re-planned from its stamp, exterior_of, laid out at the
    lot's angle and place), or [] for anything else: a legacy v1 landmark, a mill, a town building. Never raises."""
    from shapely import affinity
    from shapely.geometry import Point
    from db import open_country
    try:
        res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob, s.local_x, s.local_y",
                           {"id": structure_id})
        if not res.has_next():
            return []
        name, ltype, raw, lx, ly = res.get_next()
        blob = json.loads(raw) if raw else {}
        blob = blob if isinstance(blob, dict) else {}
        stamp = blob.get("landmark_plan") if isinstance(blob.get("landmark_plan"), dict) else None
        if ltype != "Structure" or not stamp:
            return []
        kind = open_country.kind_of(blob, name)
        if kind is None and stamp.get("kind") in TOLL_PLANNERS:
            kind = stamp["kind"]
        parent = open_country._biome_parent(conn, structure_id) if kind not in TOLL_PLANNERS else None
        if kind is None and parent is not None and stamp.get("kind") in PLANNERS:
            kind = stamp["kind"]
        is_toll = kind in TOLL_PLANNERS
        opts = landmark_opts_of(blob, kind) if (kind in PLANNERS or is_toll) else None
        if opts is None or kind in MILL_KINDS or kind == "Lighthouse" or (not is_toll and parent is None):
            return []
        if is_toll:
            plan = plan_toll(kind, structure_id, 1, opts)
        else:
            bearing = _water_bearing(conn, structure_id, blob, kind, parent["id"])
            headcount = 0 if open_country.is_unpeopled(blob, name) else open_country.headcount_for(kind)
            plan = plan_landmark(kind, structure_id, headcount, bearing, opts)
        angle = float(blob.get("angle", 0.0) or 0.0)
        lx, ly = float(lx if lx is not None else 50.0), float(ly if ly is not None else 50.0)

        def to_layout(px, py):
            q = affinity.translate(affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
                                   xoff=lx, yoff=ly)
            return [float(q.x), float(q.y)]

        return landmark_roofs(plan, exterior_of(plan), to_layout)
    except Exception as exc:
        print(f"[landmark_plans] no roofs for {structure_id}: {exc}")
        return []


def _unstamped_landmark(conn, structure_id):
    """What a STAMP REPAIR needs of a wilderness landmark of a planned kind other than a mill whose rooms were minted
    by the v2 planner (EVERY plan_key room carries `plan_version` 2) but whose Structure blob lacks the `landmark_plan`
    stamp: {name, blob, kind, parent_id, lx, ly, rooms: [(id, z, plan_key, local_x, local_y, kit)]}, else None (not a
    planned kind, not in the wild, stamped, no rooms, rooms that are poi_generator's -- and ABOVE ALL a legacy v1
    landmark, whose rooms carry no plan_version: it is never stamped, never served v2)."""
    from db import open_country
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob, s.local_x, s.local_y",
                       {"id": structure_id})
    if not res.has_next():
        return None
    name, ltype, raw, lx, ly = res.get_next()
    if ltype != "Structure":
        return None
    try:
        blob = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return None
    blob = blob if isinstance(blob, dict) else {}
    kind = open_country.kind_of(blob, name)
    if kind not in PLANNERS or kind in MILL_KINDS:
        return None
    if landmark_opts_of(blob, kind) is not None:
        return None
    res = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) RETURN p.id, p.type "
                       "ORDER BY p.id LIMIT 1", {"id": structure_id})
    if not res.has_next():
        return None
    parent_id, ptype = res.get_next()
    if ptype not in open_country.BIOMES:
        return None
    rooms = []
    res = conn.execute("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                       "RETURN r.id, r.z_level, r.blob, r.local_x, r.local_y ORDER BY r.id", {"id": structure_id})
    while res.has_next():
        rid, z, rraw, rx, ry = res.get_next()
        try:
            rblob = json.loads(rraw) if rraw else {}
        except (TypeError, ValueError):
            rblob = {}
        rblob = rblob if isinstance(rblob, dict) else {}
        if not rblob.get("plan_key"):
            if rblob.get("room_role") == "wild":
                continue              # the open ground the host step wired before the door (open_country)
            return None               # a room of poi_generator's
        if int(rblob.get("plan_version") or 0) < PLAN_VERSION:
            return None               # a legacy v1 room: the whole landmark is v1, whatever its other rooms say
        rooms.append((rid, int(z or 0), rblob.get("plan_key"), rx, ry, (rblob.get("style") or {}).get("kit")))
    if not rooms:
        return None
    return {"name": name, "blob": blob, "kind": kind, "parent_id": parent_id, "lx": lx, "ly": ly, "rooms": rooms}


def landmark_stamp_wanted(conn, structure_id):
    """True when `repair_landmark_stamp` has something to do (one cheap read): a wilderness MILL minted by the new
    planner whose stamp or machine is missing, or a landmark of the twelve minted by the v2 planner whose stamp is
    missing. False for everything else, a legacy v1 landmark included."""
    try:
        return mill_stamp_wanted(conn, structure_id) or _unstamped_landmark(conn, structure_id) is not None
    except Exception:
        return False


def repair_landmark_stamp(conn, structure_id):
    """STAMP REPAIR for every planned kind. A mill goes to repair_mill_stamp. A landmark of the twelve whose rooms
    were minted v2 (`plan_version` 2) but whose `landmark_plan` stamp write was lost gets the stamp back: the kit
    from its lowest storey's style, the mirror from the minted rooms' places (the plan laid out at the lot's angle,
    whose rooms stand where the minted ones do; a tie keeps the key's own mirror, which is what the mint used). The
    write is one small blob UPDATE after any transaction. Idempotent; never raises. True when it wrote."""
    from shapely import affinity
    from shapely.geometry import Point
    from db import open_country
    try:
        if repair_mill_stamp(conn, structure_id):
            return True
        info = _unstamped_landmark(conn, structure_id)
        if info is None:
            return False
        blob, kind = info["blob"], info["kind"]
        angle = float(blob.get("angle", 0.0) or 0.0)
        lx, ly = float(info["lx"] or 50.0), float(info["ly"] or 50.0)
        bearing = _water_bearing(conn, structure_id, blob, kind, info["parent_id"])
        headcount = 0 if open_country.is_unpeopled(blob, info["name"]) else open_country.headcount_for(kind)
        kit = next((r[5] for r in sorted(info["rooms"], key=lambda r: (r[1], r[0])) if r[5] in KITS), None)
        minted = {r[2]: r[1] for r in info["rooms"]}
        at = {r[2]: (float(r[3]), float(r[4])) for r in info["rooms"] if r[3] is not None and r[4] is not None}

        def to_layout(px, py):
            q = affinity.translate(affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
                                   xoff=lx, yoff=ly)
            return [float(q.x), float(q.y)]

        first = plan_landmark(kind, structure_id, headcount, bearing, {"kit": kit})
        best = None
        for mirror in (bool(first["mirrored"]), not bool(first["mirrored"])):
            plan = first if mirror == bool(first["mirrored"]) else plan_landmark(
                kind, structure_id, headcount, bearing, {"kit": kit, "mirror": mirror})
            if minted != {r["key"]: r["z"] for r in plan["rooms"]}:
                continue
            err = 0.0
            for r in plan["rooms"]:
                if r["key"] not in at:
                    continue
                c = _shape(r).centroid
                gx, gy = to_layout(c.x, c.y)
                err = max(err, math.hypot(gx - at[r["key"]][0], gy - at[r["key"]][1]))
            if best is None or err < best[0] - 1e-9:
                best = (err, mirror, plan)
        if best is None or best[0] > 0.5:
            print(f"[landmark_plans] {structure_id}: the {kind}'s stamp cannot be repaired (its rooms match no plan)")
            return False
        _err, mirror, plan = best
        _write_stamp(conn, structure_id, {"kind": kind, "version": PLAN_VERSION, "kit": plan.get("kit"),
                                          "mirror": bool(mirror), "angle": angle})
        print(f"[landmark_plans] {info['name']} ({structure_id}): the {kind}'s lost stamp is back")
        return True
    except Exception as exc:
        print(f"[landmark_plans] WARNING {structure_id}: landmark stamp repair failed: {exc}")
        return False


def _write_stamp(conn, structure_id, stamp, machine=None):
    """`landmark_plan` (and a mill's `machine`) onto the Structure's blob as ONE UPDATE, the blob re-read first (the
    caller's copy may predate the write that matters). Never inside a transaction: a rolled-back big-string UPDATE
    wedges the Kuzu row. Raises on failure (the callers log)."""
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
    raw = res.get_next()[0] if res.has_next() else ""
    cur = json.loads(raw) if raw else {}
    cur = cur if isinstance(cur, dict) else {}
    cur["landmark_plan"] = stamp
    if machine is not None:
        cur["machine"] = machine
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": structure_id, "b": json.dumps(cur)})


def ensure_landmark_interior(conn, structure_id, name, blob, parent_id, local_x, local_y, elevation):
    """Give a hollow "built" wilderness landmark its purpose-built interior: plan, emit, persist (one
    transaction), the Structure's width and height set to the plan's footprint. True when it built; None when
    the structure's kind has no planner here (the caller carries on down its cascade, as it always did).

    The caller has already established that nothing stands here (no Room under the structure) and that the
    structure's parent is a wilderness point."""
    from db import open_country
    from db.generate_on_demand import _insert_nodes_edges

    blob = blob if isinstance(blob, dict) else {}
    kind = open_country.kind_of(blob, name)
    if kind not in PLANNERS:
        return None

    bearing = _water_bearing(conn, structure_id, blob, kind, parent_id)
    headcount = 0 if open_country.is_unpeopled(blob, name) else open_country.headcount_for(kind)
    angle = float(blob.get("angle", 0.0) or 0.0)
    opts = None
    if kind in MILL_KINDS:
        # a mill's say from the world (kit by county wealth, pairs of stones by its level, the stream side by the
        # water bearing and the lot's angle); a mill already stamped is re-planned from its stamp
        opts = mill_opts_of(blob, kind) or dict(mill_world_inputs(conn, structure_id), angle=angle)
    else:
        # the other twelve (P1): a NEW mint is laid out by the v2 planner -- the kit from the county's wealth and the
        # point's biome, seeded on the structure id; one already stamped is re-planned from its stamp
        opts = landmark_opts_of(blob, kind) or dict(
            mill_world_inputs(conn, structure_id), angle=angle, biome=_biome_of(conn, parent_id))
    plan = plan_landmark(kind, structure_id, headcount, bearing, opts)
    issues = validate_plan(plan)
    if issues:
        # a plan that fails its own rules is a bug in the table, not a reason to leave the player a hollow
        print(f"[landmark_plans] WARNING {kind} ({structure_id}): {'; '.join(issues)}")

    new_nodes, new_edges = [], []
    # P1 furnishing: the county's wealth tier and the real keeper's marks (he is backfilled BEFORE this interior, by
    # generate_on_demand's built-kind branch; an unpeopled kind has none: archetype marks only)
    w = (opts or {}).get("wealth")
    tier = None if w is None else ("poor" if float(w) < 0.3 else ("rich" if float(w) > 0.65 else "middling"))
    occupant = None if headcount <= 0 else _occupant_marks(conn, structure_id)
    made = emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x or 50.0),
                                  float(local_y or 50.0), angle, float(elevation or 0.0), parent_id,
                                  occupant=occupant, wealth=tier)
    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, new_nodes, new_edges)
        # the Structure's footprint is the building's: its rooms are laid out in it
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.width = $w, s.height = $l",
                     {"id": structure_id, "w": float(plan["w"]), "l": float(plan["l"])})
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    if made.get("machine") is not None:
        # THE STAMP and the machine, on the Structure's blob, AFTER the commit and as ONE statement: the descriptor
        # is several KB, and Kuzu wedges a row whose big-string UPDATE is rolled back (kuzu-rollback-wedges-big-
        # string), so it never rides in the transaction above. The blob is re-read first: the caller's copy
        # predates the commit. A failure here leaves a mill with the new rooms and no stamp: wild_map then draws
        # it by the old path (a box over its rooms) and the client draws no machinery -- logged, never raised.
        try:
            res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
            raw = res.get_next()[0] if res.has_next() else ""
            cur = json.loads(raw) if raw else {}
            cur = cur if isinstance(cur, dict) else {}
            m = plan["mill"]
            cur["landmark_plan"] = {"kind": kind, "version": MILL_PLAN_VERSION, "kit": m["kit"], "pairs": m["pairs"],
                                    "mirror": bool(m["mirror"]), "angle": m["angle"]}
            cur["machine"] = made["machine"]
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                         {"id": structure_id, "b": json.dumps(cur)})
        except Exception as exc:
            print(f"[landmark_plans] WARNING {structure_id}: the mill's stamp and machine were not written: {exc}")
    elif plan.get("plan_version") == PLAN_VERSION:
        # THE v2 STAMP (P1), after the commit, one small blob UPDATE: what routes this landmark to the v2 plan in every
        # path from now on. A failure leaves rooms that say `plan_version` 2 and no stamp: repair_landmark_stamp
        # puts it back on the next host step / payload, and until then replan() serves v2 on the strength of the rooms.
        try:
            _write_stamp(conn, structure_id, {"kind": kind, "version": PLAN_VERSION, "kit": plan.get("kit"),
                                              "mirror": bool(plan["mirrored"]), "angle": angle})
        except Exception as exc:
            print(f"[landmark_plans] WARNING {structure_id}: the landmark's stamp was not written: {exc}")
    print(f"[landmark_plans] {name} ({structure_id}): {kind}, {made['rooms']} rooms, {made['assets']} props, "
          f"{made['windows']} windows")
    return True


def ensure_toll_interior(conn, structure_id, name, blob, parent_id, local_x, local_y, elevation, kind):
    """Purpose-built v2 interior for a Toll House or Mountain Pass Tollgate (TOLL_PLANNERS)."""
    from db.generate_on_demand import _insert_nodes_edges
    if kind not in TOLL_PLANNERS:
        return None
    blob = blob if isinstance(blob, dict) else {}
    angle = float(blob.get("angle", 0.0) or 0.0)
    biome = "Highland Pass" if kind == "Mountain Pass Tollgate" else None
    opts = landmark_opts_of(blob, kind) or {"angle": angle, "biome": biome}
    plan = plan_toll(kind, structure_id, headcount=1, opts=opts)
    new_nodes, new_edges = [], []
    made = emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x or 50.0),
                                  float(local_y or 50.0), angle, float(elevation or 0.0), parent_id)
    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, new_nodes, new_edges)
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.width = $w, s.height = $l",
                     {"id": structure_id, "w": float(plan["w"]), "l": float(plan["l"])})
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    try:
        _write_stamp(conn, structure_id, {"kind": kind, "version": PLAN_VERSION, "kit": plan.get("kit"),
                                          "mirror": bool(plan["mirrored"]), "angle": angle})
    except Exception as exc:
        print(f"[landmark_plans] WARNING {structure_id}: toll stamp was not written: {exc}")
    print(f"[landmark_plans] {name} ({structure_id}): {kind}, {made['rooms']} rooms, {made['assets']} props, "
          f"{made['windows']} windows")
    return True
