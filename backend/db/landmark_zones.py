"""LANDMARK ZONES (POI interiors P1, 2026-11-01): the furnishing of a v2 landmark room, as zones and vignettes.

The v1 furnisher (landmark_plans._Furnisher) tested a piece's CENTRE against a door's DISC, force-dropped a piece it
could not place onto the floor wherever it fell (`must`, `beds`) and furnished BEFORE the windows were cut, knowing
nothing of which wall was a partition. This module is the engine a v2 room is furnished by instead, on
room_catalog.Fitter (the castle's fourth, footprint-law attempt): every piece is its oriented rectangle, every doorway a
keep-out box 1.35 m deep, nothing is ever force-dropped (a piece with no place is MISSED, named, and the probe says
so), and the order is the room's own:

    wall kinds (exterior | partition | stair, from the sibling rooms of the storey)
      -> the HEARTH on an exterior wall (never a partition or the stair's)
      -> the WINDOWS (>= 1 in every above-ground habitable room; no random drop when it would leave none)
      -> the TABLE under the best window
      -> SLEEP (wall farthest from the doors; bed -> cot -> straw pallet -> bedroll so the capacity is the headcount)
      -> ENTRY (pegs, water butt, broom by the front door, nothing in its swing)
      -> the trade GROUPS (vignettes) and the store -> single pieces -> the keeper's MARKS -> scatter -> lights.

A room carries `zones = {"ops": [...]}`, a plain-data program (the constructors below); a room the planner did not
author one for gets its v1 `dress` converted (ops_from_dress), so no v2 room is furnished by the old furnisher. PURE:
`furnish(...)` takes the room, its siblings, its doors and the keeper, and returns the pieces and the windows; nothing
here touches the database.

A vignette is a list of items in the frame of the wall slot it is stamped on: (kind, name, along, depth, facing):
kind f = a floor piece (it takes room), w = a floor piece that keeps to its WALL (a shelf, a cupboard: shed, it slides
along that wall flush or is dropped, never stood on the open floor; the town shops, 2026-11-12), h = a flat hanging on the
wall (a net, a hide, the pegs: the wall ledger),
r = hung from the rafters (carries `hang`); `along` is metres along the wall from the anchor, `depth` the distance of its
centre off the wall's outline (None = flush against it), `facing` in | out | l | r | None (a disc). The group slides
along its wall to where it fits; a piece that will not is shed, the first items being the ones it cannot do without.
"""
import math

from db import room_catalog as rc
from db.castle_grammar import doors as castle_doors
from db.siting import unit as _unit
from db.sleep_assign import BED_CAPACITY

EPS = 1e-6
SIDES = ("S", "N", "W", "E")
# (the wall's tangent w, its inward normal n)
FRAME = {"S": ((1.0, 0.0), (0.0, 1.0)), "N": ((1.0, 0.0), (0.0, -1.0)),
         "W": ((0.0, 1.0), (1.0, 0.0)), "E": ((0.0, 1.0), (-1.0, 0.0))}
SWAP = {"W": "E", "E": "W", "N": "N", "S": "S"}
HEARTH_PLUME = 0.75        # nothing hangs from the rafters within this of the hearth (its smoke rises there)
WINDOW_HALF = 0.85         # half a window's width, with its reveal
WINDOW_BAND = 0.75         # how far off its wall a window keeps tall things out
WINDOW_OPEN = 0.75         # half the window's own opening (landmark_plans cuts it 1.5 m wide)
HANG_GAP = 0.3             # a wall hanging stands at least this far from a door's or a window's OPENING (P1 round 2)
WINDOW_HANG = WINDOW_OPEN + HANG_GAP   # a window's centre keeps this far from a hanging's edge (and the reverse)
HEARTH_SHY = 0.6           # a rack stands at least this far from the hearth and its pot
DOOR_KEEPOUT_MARGIN = 0.3  # castle_plan.DOOR_KEEPOUT_MARGIN: a door's keep-out is its opening plus this a side
APPROACH_SIDE = 0.35       # a RACK (this engine's own rule, past the castle's) keeps this much further than a door's keep-out to each side ...
APPROACH_DEEP = 0.45       # ... and this much further into the room (a door's approach, not just its swing)
SLOT_TS = (0.18, 0.32, 0.68, 0.84, 0.5)

# a vignette item's kinds that take floor (see the module docstring)
FLOOR_KINDS = ("f", "w")

# The ten NEW prop names (CONTRACT section 3): the client draws each from a SPEC of its own.
NEW_PROPS = ("Hung Ham", "Hung Pelts", "Hung Traps", "Stretched Pelt Frame", "Cheese Rack", "Butter Churn",
             "Grindstone", "Cloak Pegs", "Tally Board", "Water Butt")
# Hung from the roof frame (the AssetPoint blob carries `hang`); Hanging Herbs is the existing name that joins them.
RAFTER_HUNG = frozenset({"Hung Ham", "Hung Pelts", "Hung Traps", "Hanging Herbs"})
# Flat on a wall at height (the wall ledger, not the floor): they drop with their host wall in the cutaway.
WALL_FLAT = frozenset({"Fishing Net", "Stretched Hide", "Antler Trophy", "Stretched Pelt Frame", "Cloak Pegs",
                       "Tally Board", "Cheese Rack", "Lantern", "Torch Bracket", "Wall Sconce", "Herb Bundle",
                       "Sanctuary Lamp", "Hanging Lamp", "Eternal Lamp"})
# What a rafter-hung piece becomes in a room with a STOREY ABOVE it (it has a ceiling, not a roof to hang from, and the
# cutaway shows nothing for a cord to hang from): the herbs a bundle hung flat on a wall (the client's own herbs spec
# draws either name), the rest are not placed at all.
UNDER_CEILING = {"Hanging Herbs": "Herb Bundle", "Hung Ham": None, "Hung Pelts": None, "Hung Traps": None}
# A piece drawn smaller than its spec (the AssetPoint blob carries `scale`; the client clamps it): the hay pile is the
# spec's 1.5 m heap, a byre's is a forkful by the rack.
PIECE_SCALE = {"Hay Pile": 0.62}
# RACKS AND FRAMES (P1 round 2, user 11-01: "what is that random gate or grate doing in the middle of the room", "a grate
# in the way of the door again"): a slatted rack, hurdle or stall frame reads as a gate when it stands free. Each is laid
# BACKED against a wall (its back flush to the wall, facing the room), clear of every door's swing AND approach, or it
# is dropped (never essential): never mid-room, never across a doorway, never shed to wherever the floor happens to be free.
BACKED = frozenset({"Weapon Rack", "Tool Rack", "Crook Rack", "Drying Rack", "Net Rack", "Hurdle Pen", "Hay Rack",
                    "Cask Rack", "Cattle Stall", "Iron Rack"})
# What rises to a window's height or a hanging's, so keeps off a window span and off what hangs behind it.
WALL_TALL = frozenset(rc.TALL_PIECES) | {"Tool Rack", "Net Rack", "Crook Rack", "Cask Rack", "Cheese Rack",
                                          "Drying Rack", "Hay Rack", "Cupboard", "Weapon Rack", "Cattle Stall",
                                          # the town shops' (2026-11-12): a loom, an iron rack, a drug cabinet, a furnace
                                          "Loom", "Iron Rack", "Apothecary Cabinet", "Furnace"}
# THE FIRES a room is built round (the town shops, 2026-11-12): a forge and a baker's oven are laid by the hearth op as
# the hearth is (on an exterior wall, before the windows, which then keep clear of it), and keep the racks and the
# rafter hangings off them as it does. Only "Hearth" stands in any plan made before the shops.
FIRES = ("Hearth", "Forge Hearth", "Bread Oven", "Furnace")
# Sizes (half across the facing, half along it) of the names the castle's FOOTPRINT table has no entry for.
NEW_SIZE = {
    "Hung Ham": (0.2, 0.2), "Hung Pelts": (0.4, 0.3), "Hung Traps": (0.4, 0.3), "Stretched Pelt Frame": (0.6, 0.08),
    "Cheese Rack": (0.6, 0.25), "Butter Churn": (0.25, 0.25), "Grindstone": (0.45, 0.35), "Cloak Pegs": (0.5, 0.08),
    "Tally Board": (0.5, 0.06), "Water Butt": (0.35, 0.35), "Skinning Bench": (0.9, 0.4),
    "Herb Bundle": (0.65, 0.1), "Hay Pile": (0.5, 0.5), "Salting Tub": (0.5, 0.5),
    "Fletching Bench": (0.8, 0.35), "Log Desk": (0.6, 0.38), "Idol Post": (0.3, 0.3), "Prayer Niche": (0.6, 0.3),
    # THE TOWN SHOPS (db/town_shop_plan.py, 2026-11-12): the trade pieces the castle's table has no entry for, read off
    # the client's parts (interiorProps SPECS anvil, tub, loom, spinwheel, rack, shelf, table, workbench)
    "Forge Hearth": (0.85, 0.5), "Anvil": (0.65, 0.32), "Quench Tub": (0.53, 0.53), "Iron Rack": (0.7, 0.16),
    "Loom": (0.8, 0.2), "Spinning Wheel": (0.75, 0.3), "Apothecary Cabinet": (0.6, 0.22),
    "Apothecary Table": (0.75, 0.48), "Steam Box": (0.9, 0.43),
    "Furnace": (0.75, 0.65), "Grooming Chair": (0.35, 0.35), "Operating Table": (0.75, 0.48),
    "Altar": (0.8, 0.45),
}
LADDER = {"Bunk Bed": ("Bunk Bed", "Bed", "Cot", "Straw Pallet", "Bedroll"),
          "Bed": ("Bed", "Cot", "Straw Pallet", "Bedroll"),
          "Cot": ("Cot", "Straw Pallet", "Bedroll"),
          "Straw Pallet": ("Straw Pallet", "Bedroll"),
          "Bedroll": ("Bedroll",)}
HABITABLE_KINDS = ("hall", "bedroom", "workshop")


def _lp():
    from db import landmark_plans
    return landmark_plans


def size_of(name):
    if name in NEW_SIZE:
        return NEW_SIZE[name]
    return _lp().SIZE.get(name, rc.FOOTPRINT_DEFAULT)


def depth_of(name):
    if name in NEW_SIZE:
        return NEW_SIZE[name][1]
    return _lp()._depth(name)


def floor_depth(name):
    """How far a FLOOR piece's centre stands off the wall it is laid against: landmark_plans' own depth (a Barrel 0.38)
    but never less than the piece's own half-depth (its footprint 0.42), or its back would stand inside the wall."""
    return max(depth_of(name), size_of(name)[1])


def foot(name, x, y, facing=None):
    """The Shape piece `name` covers standing at (x, y) facing `facing` (an unfaced piece: a disc)."""
    hw, hd = size_of(name)
    if facing is None:
        return rc.Shape(name, x, y, r=max(hw, hd))
    fx, fy = float(facing[0]), float(facing[1])
    fl = math.hypot(fx, fy) or 1.0
    return rc.Shape(name, x, y, fx / fl, fy / fl, hw, hd)


# ON THE DAIS (the town hall, 2026-11-11): the reeve's chair and his table stand ON the dais at the hall's high end. The
# dais is the 0.22 m platform the client draws with no footprint of its own (interiorProps.propFootprint skips parts under
# 0.25 m, so the de-clip never pushes a piece off it); the ledger lets these two pieces, and the throne the castle's
# FOOTPRINT LAW already allows, overlap it. Only this engine's ledger: room_catalog's table is the castle's and unchanged.
_ON_DAIS = frozenset(frozenset(("Dais", n)) for n in ("Chair", "Table", "Throne"))


class _Ledger(rc.Fitter):
    """room_catalog.Fitter with THIS module's sizes (the landmark pieces the castle's table lacks)."""

    def clear_of(self, s, others):
        for o in others:
            if frozenset((s.name, o.name)) in _ON_DAIS:
                continue
            if rc.penetration(s, o) > rc.overlap_allowance(s.name, o.name):
                return False
        return True

    def fits(self, name, x, y, facing=None, extra=()):
        return self.ok(foot(name, x, y, facing), extra)

    def add(self, name, x, y, facing=None):
        s = foot(name, x, y, facing)
        self.placed.append(s)
        return s

    def group_fits(self, items, ox=0.0, oy=0.0):
        acc = []
        for name, x, y, fc in items:
            s = foot(name, x + ox, y + oy, fc)
            if not self.ok(s, acc):
                return False
            acc.append(s)
        return True

    def near(self, item, group, ox=0.0, oy=0.0):
        name, x, y, fc = item
        x, y = x + ox, y + oy
        r2 = math.sqrt(0.5)
        cands = [(0.0, 0.0)]
        for k in range(1, int(rc.SHED_REACH / 0.15) + 1):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (r2, r2), (-r2, r2), (r2, -r2), (-r2, -r2)):
                cands.append((dx * 0.15 * k, dy * 0.15 * k))
        for dx, dy in cands:
            s = foot(name, x + dx, y + dy, fc)
            if not self.ok(s):
                continue
            gap = min((max(0.0, -rc.penetration(s, g)) for g in group), default=0.0)
            if gap <= rc.SHED_REACH:
                return x + dx, y + dy
        return None


# ---------------------------------------------------------------------------
# THE VIGNETTES (data). (kind, name, along, depth, facing); see the module docstring.
# ---------------------------------------------------------------------------
VIGNETTES = {
    # a fire with a pot beside it, a bench and a stool to sit at it, a bunch of herbs drying over it. (No log stack:
    # a stack of logs is an OUTDOOR piece, the landmark exterior's props; the client stands a small Firewood pile by
    # every hearth itself, InteriorTier's hearth rule, so a backend one would double it)
    "hearth_corner": [("f", "Hearth", 0.0, None, "in"), ("f", "Cauldron", 1.3, None, "in"),
                      ("f", "Bench", 0.0, 1.55, "out"),
                      ("f", "Stool", 1.3, 1.35, None), ("r", "Hanging Herbs", -0.5, 1.7, None)],
    "hearth_bare": [("f", "Hearth", 0.0, None, "in")],
    "hearth_pot": [("f", "Hearth", 0.0, None, "in"), ("f", "Cauldron", 1.3, None, "in"),
                   ("f", "Stool", 0.0, 1.35, None)],
    # the board under its window, a bench along the room side of it, a stool at each end
    "table_window": [("f", "Table", 0.0, None, "in"), ("f", "Bench", 0.0, 1.45, "out"),
                     ("f", "Stool", -1.15, 0.8, None), ("f", "Stool", 1.15, 0.8, None)],
    "table_window_stools": [("f", "Table", 0.0, None, "in"), ("f", "Stool", -0.5, 1.2, None),
                            ("f", "Stool", 0.5, 1.2, None)],
    "store": [("f", "Barrel", 0.0, None, "in"), ("f", "Barrel", 0.95, None, "in"), ("f", "Sack Pile", 1.9, None, "in"),
              ("f", "Shelf", -1.3, None, "in"), ("r", "Hung Ham", 0.5, 1.2, None)],
    "larder": [("f", "Shelf", 0.0, None, "in"), ("f", "Barrel", 1.2, None, "in"), ("f", "Basket", -1.0, None, "in"),
               ("r", "Hung Ham", 0.2, 1.1, None), ("r", "Hung Ham", 1.0, 1.3, None)],
    # ---- HUNTER ------------------------------------------------------------------------------------
    "skinning": [("f", "Skinning Bench", 0.0, None, "in"), ("f", "Tool Rack", 1.65, None, "in"),
                 ("h", "Stretched Pelt Frame", -1.5, None, "in"), ("r", "Hung Pelts", 0.0, 1.5, None)],
    "smoking": [("f", "Drying Rack", 0.0, None, "in"), ("f", "Drying Rack", 1.0, None, "in"),
                ("r", "Hung Ham", 0.3, 1.2, None), ("r", "Hung Ham", 1.0, 1.4, None)],
    "fletching": [("f", "Fletching Bench", 0.0, None, "in"), ("f", "Weapon Rack", 1.6, None, "in"),
                  ("r", "Hung Traps", 0.0, 1.3, None)],
    "hounds": [("f", "Hay Pile", 0.0, None, "in"), ("f", "Basket", 1.2, None, "in")],
    # ---- SHEPHERD ----------------------------------------------------------------------------------
    "shepherd": [("f", "Crook Rack", 0.0, None, "in"), ("f", "Hurdle Pen", 1.7, None, "in"),
                 ("f", "Sack Pile", -1.05, None, "in"), ("f", "Barrel", -1.95, None, "in")],
    # ---- ALPINE ------------------------------------------------------------------------------------
    "dairy": [("f", "Cheese Press", 0.0, None, "in"), ("h", "Cheese Rack", 1.5, None, "in"),
              ("f", "Butter Churn", -1.0, None, "in"), ("f", "Barrel", -1.7, None, "in"),
              ("r", "Hung Ham", 0.6, 1.3, None)],
    # a byre: the stalls side by side along the wall, the hay rack beside them, and the milker's stool and pail in front
    # of the gap between the two cows
    "stalls": [("f", "Cattle Stall", 0.0, None, "in"), ("f", "Cattle Stall", 2.2, None, "in"),
               ("f", "Hay Rack", -1.5, None, "in"), ("f", "Stool", 1.1, 1.5, None),
               ("f", "Water Bucket", 1.75, 1.45, None)],
    # the hay loft over a byre or a stable: a forkful of hay, the rack, a sack of oats
    "hayloft": [("f", "Hay Pile", 0.0, None, "in"), ("f", "Hay Rack", 1.4, None, "in"),
                ("f", "Sack Pile", -1.2, None, "in")],
    # ---- FISHER ------------------------------------------------------------------------------------
    # the net being mended: the rack of nets, a bench and a stool to sit at the work, the net spread on the wall over
    # it, a coil of line and a creel (basket) by the legs
    "net_mending": [("f", "Net Rack", 0.0, None, "in"), ("f", "Bench", 1.7, None, "in"),
                    ("h", "Fishing Net", 1.7, None, "in"), ("f", "Stool", 1.7, 1.05, None),
                    ("f", "Rope Coil", -1.05, None, None), ("f", "Basket", 2.55, None, None)],
    # the catch: fish boxes, the salting tub, the fish hung to dry
    "fish_store": [("f", "Fish Crate", 0.0, None, "in"), ("f", "Fish Crate", 0.95, None, "in"),
                   ("f", "Salting Tub", -1.15, None, None), ("f", "Drying Rack", 2.1, None, "in"),
                   ("f", "Basket", 0.5, 0.9, None)],
    # the oars and the boat gear by the door
    "oars": [("f", "Tool Rack", 0.0, None, "in"), ("h", "Fishing Net", 1.4, None, "in")],
    # ---- FERRY -------------------------------------------------------------------------------------
    "toll": [("f", "Chest", 0.0, None, "in"), ("h", "Tally Board", 0.0, None, "in"),
             ("f", "Tool Rack", 1.3, None, "in")],
    "lanterns": [("h", "Lantern", 0.0, None, "in"), ("h", "Lantern", 1.2, None, "in")],
    # ---- CHARCOAL ----------------------------------------------------------------------------------
    # (the rack LAST: a rack that finds no flush clear wall is dropped, and must not take the butt and the sacks with it)
    "burner": [("f", "Water Butt", 1.2, None, "in"), ("f", "Sack Pile", -1.0, None, "in"),
               ("f", "Tool Rack", 0.0, None, "in")],
    # ---- RANGER ------------------------------------------------------------------------------------
    "armoury": [("f", "Weapon Rack", 0.0, None, "in"), ("f", "Weapon Rack", 1.5, None, "in"),
                ("h", "Tally Board", -1.5, None, "in")],
    "boots": [("f", "Bench", 0.0, None, "in"), ("h", "Cloak Pegs", 0.0, None, "in")],
    # ---- MINE BOTHY --------------------------------------------------------------------------------
    "grinding": [("f", "Grindstone", 0.0, None, None), ("f", "Tool Rack", 1.2, None, "in")],
    "tally": [("h", "Tally Board", 0.0, None, "in"), ("f", "Chest", 0.0, None, "in"),
              ("f", "Crate", 1.1, None, "in")],
    "drying": [("f", "Drying Rack", 0.0, None, "in"), ("f", "Drying Rack", 1.0, None, "in")],
    # ---- LIGHTHOUSE KEEPER (a rect desk; the round tower keeps its ring furnisher) ------------------
    "log_desk": [("f", "Log Desk", 0.0, None, "in"), ("f", "Stool", 0.0, 1.0, None)],
    # ---- the keeper's MARKS -------------------------------------------------------------------------
    "shrine_christian": [("f", "Shelf", 0.0, None, "in"), ("f", "Candle Stand", 1.0, None, None)],
    "shrine_idol": [("f", "Idol Post", 0.0, None, None)],
    "shrine_niche": [("f", "Prayer Niche", 0.0, None, "in")],
    "jugs": [("f", "Beer Barrel", 0.0, None, "in"), ("f", "Barrel", 0.95, None, "in")],
    "tidy": [("f", "Tool Rack", 0.0, None, "in"), ("f", "Broom", 1.0, None, "in")],
    "mess": [("f", "Sack", 0.0, None, None), ("f", "Basket", 0.8, None, None)],
    # ---- THE TOWN HALL (db/town_hall_plan.py, 2026-11-11) -------------------------------------------
    # the high end: the dais against the end wall, the reeve's chair on it with its back to the wall and his table at the
    # dais's front edge (both ON the dais: _ON_DAIS), the town's banner hung on the wall behind him
    "dais": [("f", "Dais", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 0.35, "in"),
             ("f", "Table", 0.0, rc.WALL_CLEAR + 1.37, "in"), ("h", "Banner", 0.0, None, "in")],
    # THE DAIS STYLES (town hall variety, 2026-11-11: user "does every town's hall look the same?"): town_hall_plan
    # deals each town one of these, stable per town. Catalogue pieces only. The clerk's: a lectern on the floor at the
    # dais's one hand (the clerk stands at it to read the roll) and the strongbox at the other
    "dais_clerk": [("f", "Dais", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 0.35, "in"),
                   ("f", "Table", 0.0, rc.WALL_CLEAR + 1.37, "in"), ("f", "Lectern", 1.95, None, "in"),
                   ("f", "Chest", -2.0, None, "in"), ("h", "Banner", 0.0, None, "in")],
    # the hung dais: the banner between two hangings (never a poor town's)
    "dais_hung": [("f", "Dais", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 0.35, "in"),
                  ("f", "Table", 0.0, rc.WALL_CLEAR + 1.37, "in"), ("h", "Banner", 0.0, None, "in"),
                  ("h", "Tapestry", 2.25, None, "in"), ("h", "Tapestry", -2.25, None, "in")],
    # the aldermen's dais (a City Hall's): their benches either side of the dais against the end wall, facing the hall
    "dais_aldermen": [("f", "Dais", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 0.35, "in"),
                      ("f", "Table", 0.0, rc.WALL_CLEAR + 1.37, "in"), ("f", "Bench", 2.35, None, "in"),
                      ("f", "Bench", -2.35, None, "in"), ("h", "Banner", 0.0, None, "in")],
    # the clerk's board under the window, his chair on the room side facing it
    "counting": [("f", "Counting Table", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 1.12, "out")],
    # the rolls: two shelves and the strongbox beside them
    "rolls": [("f", "Shelf", 0.0, None, "in"), ("f", "Shelf", 1.35, None, "in"), ("f", "Chest", -1.25, None, "in")],
    "cook": [("f", "Cook's Table", 0.0, None, "in"), ("f", "Stool", 0.0, rc.WALL_CLEAR + 1.3, None)],
    "desk": [("f", "Writing Desk", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 1.1, "out")],
    # a chamber's fire with a chair turned to it
    "hearth_seat": [("f", "Hearth", 0.0, None, "in"), ("f", "Chair", 1.35, 1.25, "l")],
    # ---- THE TOWN SHOPS (db/town_shop_plan.py, 2026-11-12) -----------------------------------------
    # ("w": a piece that keeps to its wall -- a shelf, a chest, a barrel: shed, it slides along the wall or is dropped,
    # never stood on the open floor; look bench round 2 found a tailor's second shelf of bolts mid-room)
    # THE COUNTER (what the trade path clicks: InteriorTier's "See the wares" is offered on the shop's counter): stood a
    # keeper's width off its wall, its closed front to the room, the wares on a shelf behind it and the keeper's stool
    "counter": [("f", "Counter", 0.0, rc.WALL_CLEAR + 1.0, "in"), ("w", "Shelf", -0.75, None, "in"),
                ("f", "Stool", 0.75, rc.WALL_CLEAR + 0.3, None)],
    "counter_bare": [("f", "Counter", 0.0, rc.WALL_CLEAR + 1.0, "in"), ("f", "Stool", 0.7, rc.WALL_CLEAR + 0.3, None)],
    "counter_cabinet": [("f", "Counter", 0.0, rc.WALL_CLEAR + 1.0, "in"), ("w", "Apothecary Cabinet", -0.75, None, "in"),
                        ("f", "Stool", 0.75, rc.WALL_CLEAR + 0.3, None)],
    "counter_rack": [("f", "Counter", 0.0, rc.WALL_CLEAR + 1.0, "in"), ("f", "Tool Rack", -0.8, None, "in"),
                     ("f", "Stool", 0.75, rc.WALL_CLEAR + 0.3, None)],
    # the smith's: the forge on its outer wall, the anvil before it, the quench tub at its hand and the coal bin
    "forge": [("f", "Forge Hearth", 0.0, None, "in"), ("f", "Anvil", 0.35, rc.WALL_CLEAR + 1.75, "l"),
              ("f", "Quench Tub", 1.6, None, None), ("w", "Charcoal Bin", -1.5, None, "in")],
    "smith_tools": [("f", "Tool Rack", 0.0, None, "in"), ("f", "Grindstone", 1.45, None, "in"),
                    ("w", "Barrel", -1.2, None, "in")],
    "smith_wares": [("f", "Weapon Rack", 0.0, None, "in"), ("f", "Tool Rack", 1.55, None, "in"),
                    ("w", "Crate", -1.25, None, "in")],
    "iron": [("f", "Iron Rack", 0.0, None, "in"), ("w", "Charcoal Bin", 1.3, None, "in"),
             ("w", "Charcoal Bin", 2.2, None, "in"), ("w", "Crate", -1.2, None, "in")],
    # the baker's: the oven on its outer wall with its peel-table before it, the flour by the board
    "oven": [("w", "Bread Oven", 0.0, None, "in"), ("f", "Basket", 1.25, None, None), ("w", "Sack Pile", -1.35, None, "in")],
    "ovens": [("w", "Bread Oven", 0.0, None, "in"), ("w", "Bread Oven", 1.65, None, "in"),
              ("f", "Basket", -1.2, None, None)],
    "dough": [("f", "Dough Table", 0.0, None, "in"), ("f", "Stool", 1.15, 0.9, None)],
    "flour": [("w", "Sack Pile", 0.0, None, "in"), ("w", "Sack Pile", 1.05, None, "in"), ("w", "Barrel", -1.0, None, "in"),
              ("f", "Wash Tub", 2.1, None, None)],
    "bread": [("w", "Shelf", 0.0, None, "in"), ("f", "Basket", 1.0, None, None), ("f", "Basket", -1.0, None, None)],
    # the cloth trades': the bolts on their shelves (the shelf's cloth is the bolt), a chest of linen, the cloaks hung
    "bolts": [("w", "Shelf", 0.0, None, "in"), ("w", "Shelf", 1.3, None, "in"), ("w", "Chest", -1.25, None, "in")],
    "bolts_wide": [("w", "Shelf", 0.0, None, "in"), ("w", "Shelf", 1.3, None, "in"), ("w", "Shelf", -1.3, None, "in")],
    "garments": [("h", "Cloak Pegs", 0.0, None, "in"), ("w", "Chest", 0.0, None, "in")],
    "tailor_board": [("f", "Table", 0.0, None, "in"), ("f", "Stool", -0.5, 1.2, None), ("f", "Stool", 0.5, 1.2, None)],
    "cutting": [("f", "Refectory Table", 0.0, rc.WALL_CLEAR + 1.2, "in"), ("f", "Stool", 0.0, rc.WALL_CLEAR + 0.3, None)],
    # the weaver's: the loom on its wall with the weaver's bench before it; the wheel and a basket of yarn
    "loom": [("f", "Loom", 0.0, None, "in"), ("f", "Bench", 0.0, rc.WALL_CLEAR + 1.05, "out")],
    "spinning": [("f", "Spinning Wheel", 0.0, rc.WALL_CLEAR + 0.75, "in"), ("f", "Basket", 1.2, None, None),
                 ("f", "Stool", -1.0, rc.WALL_CLEAR + 0.7, None)],
    "wool": [("w", "Sack Pile", 0.0, None, "in"), ("f", "Basket", 1.0, None, None), ("w", "Sack Pile", -1.05, None, "in")],
    # the tanner's: the vats, the fleshing beam with its knives, the hides stretched on the wall
    "vats": [("f", "Wash Tub", 0.0, rc.WALL_CLEAR + 0.6, None), ("f", "Wash Tub", 1.15, rc.WALL_CLEAR + 0.6, None),
             ("f", "Salting Tub", -1.15, rc.WALL_CLEAR + 0.6, None), ("w", "Barrel", 2.2, None, "in")],
    "fleshing": [("w", "Skinning Bench", 0.0, None, "in"), ("f", "Tool Rack", 1.65, None, "in"),
                 ("h", "Stretched Hide", -1.5, None, "in")],
    "hides": [("h", "Stretched Hide", 0.0, None, "in"), ("h", "Stretched Pelt Frame", 1.4, None, "in"),
              ("w", "Chest", 0.0, None, "in")],
    # the cooper's: the steam box, staves bent and barrels raised beside it; the casks for sale
    "cooper": [("w", "Steam Box", 0.0, None, "in"), ("w", "Barrel", 1.4, None, "in"), ("w", "Barrel", -1.4, None, "in")],
    "casks": [("w", "Barrel", 0.0, None, "in"), ("w", "Barrel", 0.95, None, "in"), ("w", "Beer Barrel", 1.9, None, "in"),
              ("f", "Cask Rack", -1.55, None, "in")],
    "staves": [("w", "Crate Stack", 0.0, None, "in"), ("f", "Tool Rack", 1.45, None, "in")],
    # the joiner's: the bench, the tools racked over it, the grindstone; the timber
    "joinery": [("w", "Workbench", 0.0, None, "in"), ("f", "Tool Rack", 1.7, None, "in"), ("f", "Stool", 0.0, 1.45, None)],
    "timber": [("w", "Log Stack", 0.0, None, "in"), ("w", "Crate Stack", 1.6, None, "in")],
    # the joiner's goods for sale: a cupboard, a chest and a bench of his making
    "joinery_goods": [("w", "Cupboard", 0.0, None, "in"), ("w", "Chest", 1.3, None, "in"), ("f", "Bench", -1.45, None, "in")],
    # the apothecary's: the still over its brazier, the cabinet of simples, the herbs drying
    "still": [("f", "Still", 0.0, None, "in"), ("f", "Brazier", 1.0, rc.WALL_CLEAR + 0.55, None),
              ("w", "Shelf", -1.15, None, "in")],
    "simples": [("w", "Apothecary Cabinet", 0.0, None, "in"), ("w", "Apothecary Cabinet", 1.25, None, "in"),
                ("h", "Herb Bundle", -1.3, None, "in")],
    "physic": [("f", "Apothecary Table", 0.0, None, "in"), ("f", "Stool", 0.0, 1.25, None)],
    # the goldsmith's: the bench under the window, his small fire beside it, the strongbox
    "goldsmith": [("w", "Workbench", 0.0, None, "in"), ("f", "Stool", 0.0, 1.4, None),
                  ("f", "Brazier", 1.4, rc.WALL_CLEAR + 0.5, None)],
    "strongbox": [("w", "Chest", 0.0, None, "in"), ("w", "Chest", 1.05, None, "in"), ("w", "Cupboard", -1.3, None, "in")],
    # the barber-surgeon, scribe, fletcher, potter, glassblower, brewer (2026-12-06)
    "barber_chair": [("f", "Grooming Chair", 0.0, rc.WALL_CLEAR + 0.55, "in"), ("w", "Washbasin", 0.95, None, "in")],
    "surgery": [("f", "Operating Table", 0.0, None, "in"), ("w", "Apothecary Cabinet", 1.35, None, "in"),
                ("h", "Herb Bundle", -1.2, None, "in")],
    "fletching_shop": [("w", "Fletching Bench", 0.0, None, "in"), ("f", "Weapon Rack", 1.65, None, "in"),
                       ("f", "Stool", 0.0, 1.35, None)],
    "kiln": [("w", "Furnace", 0.0, None, "in"), ("w", "Shelf", 1.35, None, "in"), ("w", "Water Butt", -1.3, None, "in")],
    "glassworks": [("w", "Furnace", 0.0, None, "in"), ("w", "Sack Pile", -1.35, None, "in"),
                   ("w", "Water Butt", 1.3, None, "in")],
    "brewhouse": [("w", "Bread Oven", 0.0, None, "in"), ("f", "Cauldron", 1.25, None, None),
                  ("f", "Salting Tub", -1.25, None, None)],
    "scribery": [("w", "Writing Desk", 0.0, None, "in"), ("f", "Chair", 0.0, rc.WALL_CLEAR + 1.1, "out"),
                 ("w", "Shelf", 1.35, None, "in")],
}
# how many of a vignette's leading FLOOR items it cannot stand without (the rest are shed when they do not fit)
ESSENTIAL = {"hearth_corner": 1, "hearth_bare": 1, "hearth_pot": 1, "table_window": 1, "table_window_stools": 1,
             "skinning": 1, "smoking": 1, "fletching": 1, "hounds": 1, "shepherd": 1, "dairy": 1, "stalls": 1,
             "net_mending": 1, "fish_store": 1, "oars": 1, "toll": 1, "lanterns": 0, "burner": 1, "armoury": 1,
             "boots": 0, "grinding": 1, "tally": 0, "drying": 1, "log_desk": 1, "store": 1, "larder": 1,
             "dais": 2, "dais_clerk": 2, "dais_hung": 2, "dais_aldermen": 2, "counting": 1, "rolls": 1, "cook": 1, "desk": 1, "hearth_seat": 1,
             # the town shops' (2026-11-12): the counter, the forge, the oven, the loom... and nothing past them
             "counter": 1, "counter_bare": 1, "counter_cabinet": 1, "counter_rack": 1, "forge": 1, "smith_tools": 1, "smith_wares": 1, "iron": 1, "oven": 1,
             "ovens": 1, "dough": 1, "flour": 1, "bread": 1, "bolts": 1, "bolts_wide": 1, "garments": 1,
             "tailor_board": 1, "cutting": 1, "loom": 1, "spinning": 1, "wool": 1, "vats": 1, "fleshing": 1, "hides": 1,
             "cooper": 1, "casks": 1, "staves": 1, "joinery": 1, "joinery_goods": 1, "timber": 1, "still": 1, "simples": 1, "physic": 1,
             "goldsmith": 1, "strongbox": 1,
             "barber_chair": 1, "surgery": 1, "fletching_shop": 1, "kiln": 1, "glassworks": 1, "brewhouse": 1, "scribery": 1}
TRAIT_MARKS = {"Zealous": "shrine", "Drunkard": "jugs", "Diligent": "tidy", "Lazy": "mess"}
# A faith's shrine: the catalog group decides (religion_catalog.CATALOG[rel]["group"]) and the id where it cannot.
_NICHE_FAITHS = ("rel_sunni", "rel_jewish")
_IDOL_FAITHS = ("rel_norse", "rel_tengri", "rel_slavic", "rel_matriarchal")


def shrine_for(faith):
    """The vignette a Zealous keeper's shrine is, by faith: a shelf and a candle for the Christian, a niche for the
    Abrahamic others, a post for the old gods; None for no faith (or none that keeps a shrine)."""
    if not faith:
        return None
    if faith in _NICHE_FAITHS:
        return "shrine_niche"
    if faith in _IDOL_FAITHS:
        return "shrine_idol"
    try:
        from db import religion_catalog as cat
        group = (cat.get(faith) or {}).get("group")
    except Exception:
        group = None
    if group == "christian":
        return "shrine_christian"
    if group == "abrahamic":
        return "shrine_niche"
    if faith == "rel_atheism":
        return None
    return "shrine_idol" if group in ("pagan", "tengrist", "slavic", "norse") else "shrine_christian"


# ---------------------------------------------------------------------------
# THE OP CONSTRUCTORS (the zones program: plain data, so a plan is inspectable and deterministic)
# ---------------------------------------------------------------------------
def hearth(sides=("W", "E", "N", "S"), t=0.5, vignette="hearth_corner", now=2):
    """The fire on an exterior wall. `now`: how many of the vignette's floor items are laid with it (the rest wait for
    the beds' floor); a forge lays its anvil, quench tub and coal bin with it (the town shops: they ARE the forge)."""
    op = {"op": "hearth", "sides": tuple(sides), "t": float(t), "vignette": vignette}
    if now != 2:
        op["now"] = int(now)          # (only when it is not the default, so every older plan's op is unchanged)
    return op


def table(prefer=("N", "E", "W", "S"), vignette="table_window"):
    return {"op": "table", "prefer": tuple(prefer), "vignette": vignette}


def sleep(name, n, near_door=False, chest="foot", sides=None):
    return {"op": "sleep", "name": name, "n": int(n), "near_door": bool(near_door), "chest": chest,
            "sides": tuple(sides) if sides else None}


def entry():
    return {"op": "entry"}


def over_door(name):
    return {"op": "over_door", "name": name}


def group(gid, sides=("N", "E", "W", "S"), t=0.5, slide=2.4, slide_step=0.2):
    op = {"op": "group", "id": gid, "sides": tuple(sides), "t": float(t), "slide": float(slide)}
    if abs(float(slide_step) - 0.2) > 1e-6:
        op["slide_step"] = float(slide_step)
    return op


def wall(name, side, t, must=False):
    return {"op": "wall", "name": name, "side": side, "t": float(t), "must": bool(must)}


def hang(name, side, t, must=False):
    """A flat hanging on a wall. `must` lays it with the hearth, BEFORE the windows (a spread net is 1.8 m of wall: laid
    last it finds none clear of the windows and the door, and is missed); the windows then keep clear of it."""
    return {"op": "hang", "name": name, "side": side, "t": float(t), "must": bool(must)}


def rafter(name, fx, fy):
    return {"op": "rafter", "name": name, "fx": float(fx), "fy": float(fy)}


def free(name, fx=0.5, fy=0.5, face=None, must=False):
    return {"op": "free", "name": name, "fx": float(fx), "fy": float(fy), "face": face, "must": bool(must)}


def near(name, ref, dx, dy, face=None):
    return {"op": "near", "name": name, "ref": ref, "dx": float(dx), "dy": float(dy), "face": face}


def scatter(names, n, sides=("N", "E", "W", "S")):
    return {"op": "scatter", "names": tuple(names), "n": int(n), "sides": tuple(sides)}


def light(name, side, t):
    return {"op": "light", "name": name, "side": side, "t": float(t)}


def windows_max(n, prefer=None):
    """At most `n` windows (never fewer than one), on the walls of `prefer` first: a byre keeps its long wall for the
    stalls, which a window's span would otherwise take."""
    return {"op": "windows_max", "n": int(n), "prefer": tuple(prefer or ())}


def marks(which=("Zealous", "Drunkard", "Diligent")):
    return {"op": "marks", "which": tuple(which)}


DAIS_STYLES = ("dais", "dais_clerk", "dais_hung", "dais_aldermen")


def dais(sides=("N",), t=0.5, slide=1.2, vignette="dais"):
    """The town hall's high end (the `dais` vignette, or one of DAIS_STYLES), laid WITH the hearth, before the windows:
    the banner behind the chair is on the wall ledger by then, so no window is cut behind it."""
    return {"op": "dais", "sides": tuple(sides), "t": float(t), "slide": float(slide),
            "vignette": vignette if vignette in DAIS_STYLES else "dais"}


def row(name, sides, t0=0.1, t1=0.9, gap=0.5):
    """As many of `name` as stand flush along each wall of `sides` between t0 and t1, `gap` metres apart: the
    petitioners' benches down a hall's long walls. Each is tried at its own place only (never slid onto the next);
    a doorway's keep-out, the hearth or a window's tall-piece band just leaves that one out."""
    return {"op": "row", "name": name, "sides": tuple(sides), "t0": float(t0), "t1": float(t1), "gap": float(gap)}


PHASE = {"hearth": 0, "dais": 0, "row": 5.5, "windows_max": 0, "table": 2, "sleep": 3, "entry": 4, "over_door": 4, "marks": 4.5, "group": 5, "wall": 6,
         "free": 6, "near": 6, "hang": 6, "rafter": 6, "scatter": 8, "light": 9}


def mirror_op(op):
    """The op turned over x -> -x (a mirrored plan's program is its unmirrored one so turned)."""
    op = dict(op)
    kind = op["op"]
    if "side" in op:
        if op["side"] in ("N", "S") and "t" in op:
            op["t"] = 1.0 - op["t"]
        op["side"] = SWAP[op["side"]]
    if "sides" in op and op["sides"]:
        if "t" in op and all(s in ("N", "S") for s in op["sides"]):
            op["t"] = 1.0 - op["t"]
        if "t0" in op and all(s in ("N", "S") for s in op["sides"]):
            op["t0"], op["t1"] = 1.0 - op["t1"], 1.0 - op["t0"]
        op["sides"] = tuple(SWAP[s] for s in op["sides"])
    if "prefer" in op:
        op["prefer"] = tuple(SWAP[s] for s in op["prefer"])
    if "fx" in op:
        op["fx"] = 1.0 - op["fx"]
    if "dx" in op:
        op["dx"] = -op["dx"]
    if op.get("face") is not None:
        op["face"] = (-op["face"][0], op["face"][1])
    return op


def ops_from_dress(dress):
    """A v1 room's `dress` as a zones program (a room the planner authored no program for): the same pieces, laid by
    THIS engine, so they are never forced. Hearth becomes the hearth op; flat hangings the wall ledger; the herbs the
    rafters."""
    ops = []
    for d in dress:
        k = d["op"]
        if k == "wall":
            nm, side, t = d["name"], d["side"], d["t"]
            if nm == "Hearth":
                ops.append(hearth(sides=tuple(rc.wall_order(side)), t=t, vignette="hearth_pot"))
            elif nm == "Hanging Herbs":
                fx, fy = {"S": (t, 0.2), "N": (t, 0.8), "W": (0.2, t), "E": (0.8, t)}[side]
                ops.append(rafter(nm, fx, fy))
            elif nm in WALL_FLAT:
                ops.append(hang(nm, side, t))
            else:
                ops.append(wall(nm, side, t, d["must"]))
        elif k == "free":
            ops.append(free(d["name"], d["fx"], d["fy"], d["face"], d["must"]))
        elif k == "near":
            ops.append(near(d["name"], d["ref"], d["dx"], d["dy"], d["face"]))
        elif k == "beds":
            ops.append(sleep(d["name"], BED_CAPACITY.get(d["name"], 1) * d["n"], chest=None, sides=d["sides"]))
        else:
            ops.append(scatter(d["names"], d["n"], d["sides"]))
    return ops


def names_in(ops):
    """Every prop name a program can place (its ops and the vignettes they name), for the probe's name check."""
    out = set()
    for op in ops:
        k = op["op"]
        if k in ("wall", "hang", "rafter", "free", "near", "light", "over_door"):
            out.add(op["name"])
        elif k == "scatter":
            out.update(op["names"])
        elif k in ("group", "hearth", "table"):
            gid = op.get("id") or op.get("vignette")
            out.update(it[1] for it in VIGNETTES.get(gid, ()))
        elif k == "dais":
            out.update(it[1] for it in VIGNETTES[op.get("vignette") or "dais"])
        elif k == "row":
            out.add(op["name"])
        elif k == "sleep":
            out.update(LADDER.get(op["name"], (op["name"],)))
            if op.get("chest"):
                out.add("Chest")
        elif k == "entry":
            out.update(("Cloak Pegs", "Water Butt", "Broom"))
        elif k == "marks":
            for tr in op["which"]:
                if tr == "Zealous":
                    for sv in ("shrine_christian", "shrine_idol", "shrine_niche"):
                        out.update(it[1] for it in VIGNETTES[sv])
                elif tr in TRAIT_MARKS:
                    out.update(it[1] for it in VIGNETTES[TRAIT_MARKS[tr]])
    out.update(("Rushlight Holder", "Lantern"))          # the light a room is always given
    return out


# ---------------------------------------------------------------------------
# THE ROOM
# ---------------------------------------------------------------------------
class _Room:
    def __init__(self, room, rooms, entrance, doors, seed, wealth=None, occupant=None):
        self.room = room
        self.rect = tuple(float(v) for v in room["rect"])
        self.x1, self.y1, self.x2, self.y2 = self.rect
        self.seed = seed
        self.wealth = wealth if wealth in ("poor", "rich") else "middling"
        self.occupant = occupant or {}
        self.same = [r for r in rooms if r is not room and r["z"] == room["z"] and not r.get("poly")]
        self.entrance = entrance if entrance and entrance.get("room") == room["key"] else None
        self.door_marks = []          # (side, along-coordinate, half-width)
        self.door_pts = []            # (x, y)
        keepouts = []
        self.approach = []            # a door's swing PLUS its approach: what a rack keeps out of
        for x, y, kind in doors:
            side = self._side_of(x, y)
            nx, ny = FRAME[side][1]
            # THE CASTLE'S RULE (0c74bdce the footprint law, 42bf43f0 the client's keep-outs; castle_plan.
            # _door_keepouts_by_room): the doorway keeps a RECTANGLE clear -- the opening (doors.half_w) plus
            # DOOR_KEEPOUT_MARGIN (0.3 m) a side, the door's own clear radius (doors.clear_r) deep -- and a wall
            # fitting keeps out of the opening itself. Shared, not mirrored: the numbers are castle_grammar.doors'.
            dk = kind if kind in ("small", "normal") else "normal"
            if kind == "grand" and room.get("true_doors"):
                # (a town shop's open ARCH, P8: kept clear at its own width, which the client draws; a castle's grand
                # door keeps the normal keep-out it always had)
                dk = "grand"
            open_hw = castle_doors.half_w(dk)
            hw = open_hw + DOOR_KEEPOUT_MARGIN
            depth = castle_doors.clear_r(dk)
            keepouts.append(rc.keepout_box(x, y, nx, ny, hw, depth, opening_hw=open_hw))
            self.approach.append(rc.keepout_box(x, y, nx, ny, hw + APPROACH_SIDE, depth + APPROACH_DEEP))
            self.door_marks.append((side, x if side in ("S", "N") else y, hw))
            self.door_pts.append((x, y))
        self.fit = _Ledger(self.rect, keepouts)
        self.segs = {s: self._segments(s) for s in SIDES}
        self.pieces = []              # {"name", "x", "y", "facing", "hang"}
        self.hung = []                # the wall ledger: (side, lo, hi)
        self.windows = []             # (side, c)
        self.hearth = None            # (side, c)
        self.pending = []             # vignette extras waiting for the beds' floor (place_group `now`)
        # A STOREY ABOVE this room (a room of a higher storey over any of its floor): it has a ceiling and no roof of
        # its own to hang a ham from (P1 F3), so no rafter-hung piece is placed in it (UNDER_CEILING)
        self.ceiling_above = any(
            r["z"] > room["z"] and not r.get("poly") and r.get("rect")
            and min(self.x2, r["rect"][2]) - max(self.x1, r["rect"][0]) > 0.3
            and min(self.y2, r["rect"][3]) - max(self.y1, r["rect"][1]) > 0.3 for r in rooms)
        self.missed = []
        self.essential = []           # the signature pieces that found no place (a `must` op, the hearth, the table, a bed)
        self.prefer = ("N", "E", "W", "S")
        self.max_windows = None       # windows_max: the most windows this room is cut (None: as many as fit)
        self.keeper_keepouts = []     # reserved standing pocket behind counter_bare

    # ---- geometry --------------------------------------------------------------------------------
    def u(self, tag):
        return _unit(f"{self.seed}|{tag}")

    def _range(self, side):
        return (self.x1, self.x2) if side in ("S", "N") else (self.y1, self.y2)

    def _line(self, side):
        return {"S": self.y1, "N": self.y2, "W": self.x1, "E": self.x2}[side]

    def _side_of(self, x, y):
        d = {"S": abs(y - self.y1), "N": abs(y - self.y2), "W": abs(x - self.x1), "E": abs(x - self.x2)}
        return min(SIDES, key=lambda s: (d[s], SIDES.index(s)))

    def _segments(self, side):
        """[(lo, hi, kind)] along a wall: exterior where no sibling of the storey stands against it, else partition
        (stair when that sibling is the stair)."""
        lo, hi = self._range(side)
        line = self._line(side)
        cover = []
        for r in self.same:
            rx1, ry1, rx2, ry2 = r["rect"]
            if side in ("S", "N"):
                touch = abs((ry2 if side == "S" else ry1) - line) < 1e-5
                a, b = max(lo, rx1), min(hi, rx2)
            else:
                touch = abs((rx2 if side == "W" else rx1) - line) < 1e-5
                a, b = max(lo, ry1), min(hi, ry2)
            if touch and b - a > 1e-5:
                cover.append((a, b, "stair" if r["kind"] == "stair" else "partition"))
        cover.sort()
        segs, cur = [], lo
        for a, b, k in cover:
            if a - cur > 1e-5:
                segs.append((cur, a, "exterior"))
            segs.append((a, b, k))
            cur = max(cur, b)
        if hi - cur > 1e-5:
            segs.append((cur, hi, "exterior"))
        if side in (self.room.get("void") or ()):
            # AN OPEN LOFT WALL (the town shops' stall-house, P8-C): looks down into the open roof over the shop,
            # not out of the house -- neither a window wall nor a fire wall. Only a room that says so (never a castle's).
            segs = [(a, b, "void" if k == "exterior" else k) for a, b, k in segs]
        if side in (self.room.get("party") or ()):
            # A PARTY WALL (the town shops' forms, P8): a row neighbour stands against this outer wall, so it is no
            # exterior -- no window is cut in it (a fire may still stand on it: a row's chimney stacks were the party
            # walls'). Only a room that says so (never a castle's).
            segs = [(a, b, "party" if k == "exterior" else k) for a, b, k in segs]
        return segs

    def exterior_spans(self, side):
        return [(a, b) for a, b, k in self.segs[side] if k == "exterior"]

    def fire_spans(self, side):
        """The walls a fire may stand on: the exterior, and a row neighbour's party wall (never a partition, stair or loft void)."""
        return [(a, b) for a, b, k in self.segs[side] if k in ("exterior", "party")]

    def point(self, side, c, off):
        if side == "S":
            return c, self.y1 + off
        if side == "N":
            return c, self.y2 - off
        if side == "W":
            return self.x1 + off, c
        return self.x2 - off, c

    @staticmethod
    def face_vec(code, side):
        w, n = FRAME[side]
        return {"in": n, "out": (-n[0], -n[1]), "l": (-w[0], -w[1]), "r": w, None: None}[code]

    # ---- the tests -------------------------------------------------------------------------------
    def _bbox_hits_window(self, s):
        ex, ey = s.extent()
        bx1, bx2, by1, by2 = s.cx - ex, s.cx + ex, s.cy - ey, s.cy + ey
        for side, c in self.windows:
            if side in ("S", "N"):
                lo_y, hi_y = (self.y1, self.y1 + WINDOW_BAND) if side == "S" else (self.y2 - WINDOW_BAND, self.y2)
                if bx1 < c + WINDOW_HALF and bx2 > c - WINDOW_HALF and by1 < hi_y and by2 > lo_y:
                    return True
            else:
                lo_x, hi_x = (self.x1, self.x1 + WINDOW_BAND) if side == "W" else (self.x2 - WINDOW_BAND, self.x2)
                if by1 < c + WINDOW_HALF and by2 > c - WINDOW_HALF and bx1 < hi_x and bx2 > lo_x:
                    return True
        return False

    def _covers_hanging(self, s):
        """Does the tall piece `s` stand against a wall over a span the wall ledger already hangs something on (a net,
        the pegs, a lantern)? The mirror image of can_hang's test of a hanging against the tall pieces placed."""
        ex, ey = s.extent()
        for side, lo, hi in self.hung:
            if side == "S":
                near, a, b = s.cy - ey < self.y1 + 0.95, s.cx - ex, s.cx + ex
            elif side == "N":
                near, a, b = s.cy + ey > self.y2 - 0.95, s.cx - ex, s.cx + ex
            elif side == "W":
                near, a, b = s.cx - ex < self.x1 + 0.95, s.cy - ey, s.cy + ey
            else:
                near, a, b = s.cx + ex > self.x2 - 0.95, s.cy - ey, s.cy + ey
            if near and b > lo and a < hi:
                return True
        return False

    def backed_gap(self, s):
        """How far the back of the faced piece `s` stands off the wall it is laid against (None when it is not facing
        into the room square from a wall). A flush piece stands rc.WALL_CLEAR off the outline."""
        if s.r is not None:
            return None
        for side in SIDES:
            nx, ny = FRAME[side][1]
            if s.ux * nx + s.uy * ny < 0.995:
                continue
            line = {"S": self.y1, "N": -self.y2, "W": self.x1, "E": -self.x2}[side]
            return s.cx * nx + s.cy * ny - s.hd - line - rc.side_inset(self.rect, side)
        return None

    def backed_ok(self, s):
        """A rack or frame: flush to a wall (within a hand of WALL_CLEAR), and out of every door's swing and approach."""
        gap = self.backed_gap(s)
        if gap is None or not (rc.WALL_CLEAR - 0.06 <= gap <= rc.WALL_CLEAR + 0.08):
            return False
        if any(rc.penetration(s, k) > rc.FIT_TOL for k in self.approach):
            return False
        # (and not behind the fire: a slatted frame at the hearth's shoulder reads as a rail round it)
        return not any(o.name in FIRES + ("Cauldron",) and rc.penetration(s, o) > -HEARTH_SHY for o in self.fit.placed)

    def shape_ok(self, s, acc=()):
        if not self.fit.ok(s, acc):
            return False
        if s.name in WALL_TALL and (self._bbox_hits_window(s) or self._covers_hanging(s)):
            return False
        if s.name in BACKED and not self.backed_ok(s):
            return False
        if self.keeper_keepouts and s.name not in ("Counter", "Stool") and s.name not in WALL_FLAT and s.name not in rc._WALL_HUNG:
            if any(rc.penetration(s, k) > 0.0 for k in self.keeper_keepouts):
                return False
        return True

    def ok(self, name, x, y, face=None):
        return self.shape_ok(foot(name, x, y, face))

    def group_ok(self, items, ox=0.0, oy=0.0):
        acc = []
        for name, x, y, fc in items:
            s = foot(name, x + ox, y + oy, fc)
            if not self.shape_ok(s, acc):
                return False
            acc.append(s)
        return True

    def shift(self, items, step=0.3, rings=16):
        """The smallest rigid offset that stands a group (name, x, y, facing) where it fits (None when it never does):
        as Fitter.shift, but with the window spans kept clear."""
        if self.group_ok(items):
            return 0.0, 0.0
        step = max(0.12, min(step, 0.1 * min(self.x2 - self.x1, self.y2 - self.y1)))
        r2 = math.sqrt(0.5)
        dirs = [(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), (r2, r2), (-r2, r2), (r2, -r2), (-r2, -r2)]
        reach = max(self.x2 - self.x1, self.y2 - self.y1)
        for k in range(1, rings + 1):
            if step * k > reach:
                break
            for dx, dy in dirs:
                if self.group_ok(items, dx * step * k, dy * step * k):
                    return dx * step * k, dy * step * k
        return None

    # ---- recording -------------------------------------------------------------------------------
    def emit(self, name, x, y, face, hung=False):
        self.pieces.append({"name": name, "x": float(x), "y": float(y),
                            "facing": None if face is None else (float(face[0]), float(face[1])),
                            "hang": bool(hung or name in RAFTER_HUNG), "scale": PIECE_SCALE.get(name)})

    def put(self, name, x, y, face=None):
        self.fit.add(name, x, y, face)
        self.emit(name, x, y, face)

    def have(self, name):
        return next(((p["x"], p["y"]) for p in self.pieces if p["name"] == name), None)

    # ---- the wall ledger (flat hangings) ---------------------------------------------------------
    def can_hang(self, name, side, c):
        """A flat hanging stands on a clear span of wall: HANG_GAP (0.3 m) from every door's and window's OPENING (a trophy
        is never mounted in a doorway, user 11-01; the door mark's half width is the castle's keep-out: the opening,
        castle_grammar.doors.half_w, plus DOOR_KEEPOUT_MARGIN)."""
        hw = size_of(name)[0]
        lo, hi = self._range(side)
        if c - hw < lo + 0.25 or c + hw > hi - 0.25:
            return False
        for s, dc, dhw in self.door_marks:
            if s == side and abs(c - dc) < hw + dhw:
                return False
        for s, wc in self.windows:
            if s == side and abs(c - wc) < hw + WINDOW_HANG:
                return False
        for s, a, b in self.hung:
            if s == side and not (c + hw + 0.08 <= a or c - hw - 0.08 >= b):
                return False
        for sh in self.fit.placed:
            if sh.name not in WALL_TALL:
                continue
            ex, ey = sh.extent()
            if side == "S":
                near_wall, along = sh.cy - ey < self.y1 + 0.95, abs(sh.cx - c) < ex + hw
            elif side == "N":
                near_wall, along = sh.cy + ey > self.y2 - 0.95, abs(sh.cx - c) < ex + hw
            elif side == "W":
                near_wall, along = sh.cx - ex < self.x1 + 0.95, abs(sh.cy - c) < ey + hw
            else:
                near_wall, along = sh.cx + ex > self.x2 - 0.95, abs(sh.cy - c) < ey + hw
            if near_wall and along:
                return False
        return True

    def put_hung(self, name, side, c):
        hw = size_of(name)[0]
        x, y = self.point(side, c, rc.WALL_CLEAR + depth_of(name))
        self.hung.append((side, c - hw, c + hw))
        self.emit(name, x, y, FRAME[side][1])           # (flat on a wall: it drops with its wall; only the rafters `hang`)

    def hang_piece(self, name, side, t, any_side=False):
        order = rc.wall_order(side) if any_side else [side]
        for s in order:
            lo, hi = self._range(s)
            for tc in rc._t_ladder(self.rect, s, t):
                c = lo + (hi - lo) * tc
                if self.can_hang(name, s, c):
                    self.put_hung(name, s, c)
                    return True
        return False

    def can_rafter(self, name, x, y):
        if not (self.x1 + 0.5 <= x <= self.x2 - 0.5 and self.y1 + 0.5 <= y <= self.y2 - 0.5):
            return False
        for px, py in self.door_pts:
            if math.hypot(px - x, py - y) < 0.9:
                return False
        # keep the hearth's smoke plume clear: nothing is hung within 0.75 m (in plan) of the fire
        for fire_name in FIRES:
            fire = self.have(fire_name)
            if fire is not None and math.hypot(fire[0] - x, fire[1] - y) < HEARTH_PLUME:
                return False
        return not any(p["hang"] and math.hypot(p["x"] - x, p["y"] - y) < 0.55 for p in self.pieces)

    def hang_near(self, name, x, y):
        """`name` hung flat on the wall nearest the point (x, y), where the wall ledger has room; True when it hangs."""
        dist = {"S": y - self.y1, "N": self.y2 - y, "W": x - self.x1, "E": self.x2 - x}
        for side in sorted(SIDES, key=lambda s: (dist[s], SIDES.index(s))):
            lo, hi = self._range(side)
            c = x if side in ("S", "N") else y
            if self.hang_piece(name, side, min(max((c - lo) / (hi - lo), 0.1), 0.9)):
                return True
        return False

    def put_rafter(self, name, x, y):
        if self.ceiling_above and name in UNDER_CEILING:
            # a room with a storey over it has no roof to hang from: the herbs go flat on a wall, the rest is left out
            # (True either way: it is not a miss, it is the rule)
            flat = UNDER_CEILING[name]
            return True if flat is None else (self.hang_near(flat, x, y) or True)
        x = min(max(x, self.x1 + 0.5), self.x2 - 0.5)
        y = min(max(y, self.y1 + 0.5), self.y2 - 0.5)
        if self.can_rafter(name, x, y):
            self.emit(name, x, y, None, hung=True)
            return True
        return False

    # ---- single pieces ---------------------------------------------------------------------------
    def wall_piece(self, name, side, t, must=False):
        off = rc.WALL_CLEAR + floor_depth(name)
        for s in (rc.wall_order(side) if must else [side]):
            for tc in rc._t_ladder(self.rect, s, t):
                x, y, fc = rc._wall_spot(self.rect, s, tc, off)
                if self.ok(name, x, y, fc):
                    self.put(name, x, y, fc)
                    return True
        return False

    def free_piece(self, name, x, y, face=None, rings=16):
        sh = self.shift([(name, x, y, face)], rings=rings)
        if sh is None:
            return False
        self.put(name, x + sh[0], y + sh[1], face)
        return True

    # ---- a group in a wall frame -----------------------------------------------------------------
    def world(self, it, side, c):
        kind, name, a, d, fc = it
        if d is None:
            dd = floor_depth(name) if kind in FLOOR_KINDS else depth_of(name)
            if kind in FLOOR_KINDS and fc is None:
                dd = max(dd, *size_of(name))        # an unfaced piece is a DISC: its radius stands off the wall
            d = rc.WALL_CLEAR + dd
        x, y = self.point(side, c + a, d)
        return (name, x, y, self.face_vec(fc, side))

    def place_group(self, items, anchors, essential=1, slide=0.0, now=None, slide_step=0.2):
        """Stamp `items` (a vignette) at the first of `anchors` [(side, c0, constraint)] where its floor items fit,
        sliding along the wall by up to `slide` m. Tries the whole group first, then fewer of its leading floor items
        down to `essential`; the floor items beyond are then tried one by one near it (shed), and the hangings and
        rafter pieces where they fit. True when the group stands. With `now`, only the leading `now` floor items are
        laid at once and the rest of the vignette waits (flush_pending) until the beds and the door's pegs have had
        their floor -- a hearth's bench must not take the bed's wall."""
        floor = [it for it in items if it[0] in FLOOR_KINDS]
        others = [it for it in items if it[0] not in FLOOR_KINDS]
        offs = [0.0]
        if slide > 0:
            step = max(0.05, float(slide_step))
            offs += [s * step * k for k in range(1, int(slide / step) + 1) for s in (1.0, -1.0)]
        top = len(floor) if now is None else min(now, len(floor))
        for k in range(top, essential - 1, -1):
            sub = floor[:k]
            for side, c0, cons in anchors:
                for dc in offs:
                    c = c0 + dc
                    if cons is not None and not cons(c):
                        continue
                    wl = [self.world(it, side, c) for it in sub]
                    if not self.group_ok(wl):
                        continue
                    for name, x, y, fc in wl:
                        self.put(name, x, y, fc)
                    if now is not None:
                        self.pending.append((side, c, floor[k:], others))
                    else:
                        shapes = list(self.fit.placed[-len(wl):]) if wl else []
                        self._finish_group(side, c, floor[k:], others, shapes)
                    return True
        return False

    @staticmethod
    def _backed_off(name):
        """A rack's centre stands this far off its wall line: its back flush (WALL_CLEAR) plus its own depth."""
        return rc.WALL_CLEAR + floor_depth(name)

    def _finish_group(self, side, c, rest, others, shapes):
        for it in rest:
            nm, x, y, fc = self.world(it, side, c)
            if nm in BACKED or it[0] == "w":
                # a rack is never shed onto the open floor (it reads as a gate): along ITS wall, flush, or dropped
                for k in range(0, 21):
                    for sgn in ((1.0,) if k == 0 else (1.0, -1.0)):
                        sx, sy = self.point(side, c + it[2] + sgn * 0.15 * k, self._backed_off(nm))
                        if self.shape_ok(foot(nm, sx, sy, fc)):
                            self.put(nm, sx, sy, fc)
                            break
                    else:
                        continue
                    break
                continue
            at = self.fit.near((nm, x, y, fc), shapes)
            if at is not None and self.shape_ok(foot(nm, at[0], at[1], fc)):
                self.put(nm, at[0], at[1], fc)
        for it in others:
            if it[0] == "h":
                # a flat hanging wants the wall near its place, not that exact span (a window may be cut behind it)
                for dc in (0.0, 0.25, -0.25, 0.5, -0.5, 0.8, -0.8, 1.2, -1.2, 1.7, -1.7, 2.3, -2.3):
                    cc = c + it[2] + dc
                    if self.can_hang(it[1], side, cc):
                        self.put_hung(it[1], side, cc)
                        break
            else:
                nm, x, y, _fc = self.world(it, side, c)
                for dx, dy in ((0.0, 0.0), (0.4, 0.0), (-0.4, 0.0), (0.0, 0.4), (0.0, -0.4), (0.8, 0.0), (-0.8, 0.0)):
                    if self.put_rafter(nm, x + dx, y + dy):
                        break

    def flush_pending(self):
        pend, self.pending = self.pending, []
        for side, c, rest, others in pend:
            self._finish_group(side, c, rest, others, [])

    def wall_anchors(self, sides, t, cons=None):
        out = []
        for s in sides:
            lo, hi = self._range(s)
            if hi - lo >= 1.0:
                out.append((s, lo + (hi - lo) * t, cons))
        return out

    # ---- the program ------------------------------------------------------------------------------
    def do_hearth(self, op):
        items = VIGNETTES.get(op["vignette"]) or VIGNETTES["hearth_bare"]
        order = list(op["sides"]) + [s for s in SIDES if s not in op["sides"]]
        anchors = []
        for side in order:
            lo, hi = self._range(side)
            for slo, shi in self.fire_spans(side):
                if shi - slo < 1.9:
                    continue
                nominal = min(max(lo + (hi - lo) * op["t"], slo + 0.95), shi - 0.95)
                lim = (slo + 0.9, shi - 0.9)
                anchors.append((side, nominal, (lambda c, lim=lim: lim[0] - EPS <= c <= lim[1] + EPS)))
        # (place_group tries the whole corner on every wall before it settles for a bare hearth on the first)
        if self.place_group(items, anchors, essential=1, slide=2.4, now=op.get("now", 2)):
            self.hearth = (self.pieces_hearth_side(), self._hearth_c())
            return True
        self.missed.append("Hearth")
        return False

    def pieces_hearth_side(self):
        for p in self.pieces:
            if p["name"] in FIRES:
                return self._side_of(p["x"], p["y"])
        return "W"

    def _hearth_c(self):
        for p in self.pieces:
            if p["name"] in FIRES:
                side = self._side_of(p["x"], p["y"])
                return p["y"] if side in ("W", "E") else p["x"]
        return 0.0

    def do_windows(self):
        mode = self.room["windows"]
        if not mode or self.room["z"] < 0:
            return
        habitable = self.room["kind"] in HABITABLE_KINDS and mode is True
        if mode == "all":
            self._cut_windows(margin=0.9, door_gap=0.75, hearth_gap=1.75, drop=False)
            return
        self._cut_windows(margin=0.9, door_gap=0.85, hearth_gap=1.75, drop=True)
        if habitable and not self.windows:
            self._cut_windows(margin=0.65, door_gap=0.5, hearth_gap=1.3, drop=False)
        if habitable and not self.windows:
            self._cut_windows(margin=0.5, door_gap=0.3, hearth_gap=1.05, drop=False)

    def _cut_windows(self, margin, door_gap, hearth_gap, drop):
        found = []                                  # (side, c, slot index)
        for side in SIDES:
            lo, hi = self._range(side)
            length = hi - lo
            if length < 2.4:
                continue
            spans = self.exterior_spans(side)
            if not spans:
                continue

            def clear(c):
                if not any(a + margin <= c <= b - margin for a, b in spans):
                    return False
                for s, dc, dhw in self.door_marks:
                    if s == side and abs(c - dc) < dhw + door_gap:
                        return False
                if self.hearth is not None and self.hearth[0] == side and abs(c - self.hearth[1]) < hearth_gap:
                    return False
                # (a hanging laid before the windows -- the must net -- keeps its span: no window is cut behind it)
                if any(s == side and a - WINDOW_HANG < c < b + WINDOW_HANG for s, a, b in self.hung):
                    return False
                return True

            slots = ((0.3, 0.2, 0.4), (0.7, 0.8, 0.6)) if length >= 6.0 else ((0.5, 0.35, 0.65, 0.25, 0.75),)
            taken = []
            for i, tries in enumerate(slots):
                for f in tries:
                    c = lo + length * f
                    if clear(c) and all(abs(c - t) >= 2.0 for t in taken):
                        taken.append(c)
                        found.append((side, c, i))
                        break
        if not found:
            return
        # the primary window (the table's) is never dropped; the rest may be, as the v1 plans did, unless that leaves none
        def rank(w):
            side, c, _i = w
            lo, hi = self._range(side)
            pref = self.prefer.index(side) if side in self.prefer else len(self.prefer)
            return (pref, abs(c - (lo + hi) / 2.0))
        found.sort(key=rank)
        keep = [found[0]]
        for side, c, i in found[1:]:
            if drop and self.u(f"win|{side}|{i}") >= 0.85:
                continue
            keep.append((side, c, i))
        if self.max_windows is not None:
            keep = keep[:max(1, self.max_windows)]
        self.windows = [(s, c) for s, c, _i in keep]

    def do_table(self, op):
        items = VIGNETTES[op["vignette"]]
        self.prefer = op["prefer"]
        anchors = []
        for side, c in self.windows:                        # already ranked best first
            anchors.append((side, c, None))
        if anchors and self.place_group(items, anchors, essential=1, slide=0.4, now=2):
            return True
        # no window to sit under (or none that took it): the board in the middle of the room, long axis along the room
        cx, cy = (self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0
        long_x = (self.x2 - self.x1) >= (self.y2 - self.y1)
        if long_x:
            wl = [("Table", cx, cy, (0.0, 1.0)), ("Bench", cx, cy - 0.85, (0.0, 1.0)), ("Bench", cx, cy + 0.85, (0.0, -1.0))]
        else:
            wl = [("Table", cx, cy, (1.0, 0.0)), ("Bench", cx - 0.85, cy, (1.0, 0.0)), ("Bench", cx + 0.85, cy, (-1.0, 0.0))]
        for keep in (3, 2, 1):
            sh = self.shift(wl[:keep])
            if sh is not None:
                for name, x, y, fc in wl[:keep]:
                    self.put(name, x + sh[0], y + sh[1], fc)
                return True
        self.missed.append("Table")
        return False

    def sleep_sides(self, near_door, pref):
        def score(s):
            lo, hi = self._range(s)
            mx, my = self.point(s, (lo + hi) / 2.0, 0.0)
            return min((math.hypot(mx - px, my - py) for px, py in self.door_pts), default=99.0)
        sides = [s for s in SIDES if (self._range(s)[1] - self._range(s)[0]) >= 2.1]
        sides.sort(key=lambda s: (-score(s) if not near_door else score(s), SIDES.index(s)))
        if pref:
            sides = [s for s in pref if s in sides] + [s for s in sides if s not in pref]
        return sides

    def bed_spot(self, name, sides):
        off = rc.WALL_CLEAR + floor_depth(name)
        for s in sides:
            lo, hi = self._range(s)
            length = hi - lo
            door_cs = [dc for ds, dc, _h in self.door_marks if ds == s]
            far_low = (not door_cs) or (sum(door_cs) / len(door_cs) > (lo + hi) / 2.0)
            cs = [lo + 0.3 + 0.1 * k for k in range(int((length - 0.6) / 0.1) + 1)]
            if not far_low:
                cs.reverse()
            for c in cs:
                x, y, fc = rc._wall_spot(self.rect, s, (c - lo) / length, off)
                if self.ok(name, x, y, fc):
                    return s, c, x, y, fc
        return None

    def bed_spot_free(self, name):
        """A place for a bed ANYWHERE on the floor (a hut whose doors' swings leave no length of wall free): the grid of
        the room in 0.2 m steps, the bed turned either way, the spot nearest a wall (and farthest from the doors) first.
        Never forced -- None when the floor holds no such place."""
        x1, y1, x2, y2 = self.fit.bounds
        best = None
        gx = int((x2 - x1) / 0.2)
        gy = int((y2 - y1) / 0.2)
        for i in range(gx + 1):
            for j in range(gy + 1):
                x, y = x1 + 0.2 * i, y1 + 0.2 * j
                wall_gap = min(x - x1, x2 - x, y - y1, y2 - y)
                door_gap = min((math.hypot(x - px, y - py) for px, py in self.door_pts), default=9.0)
                for fc in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
                    if self.ok(name, x, y, fc):
                        score = (round(wall_gap, 1), -round(door_gap, 1))
                        if best is None or score < best[0]:
                            best = (score, x, y, fc)
        if best is None:
            return None
        _s, x, y, fc = best
        return self._side_of(x, y), 0.0, x, y, fc

    def do_sleep(self, op):
        target = int(op["n"])
        if target <= 0:
            return
        sides = self.sleep_sides(op.get("near_door"), op.get("sides"))
        ladder = LADDER.get(op["name"], (op["name"],))
        rem, beds = target, []
        for _ in range(12):
            if rem <= 0:
                break
            got = False
            # the step-down: the bed, the cot, the straw pallet, the bedroll -- on a free length of wall first, then,
            # in a hut whose doors leave none, anywhere on the floor it stands clear
            for anywhere in (False, True):
                for name in ladder:
                    cap = BED_CAPACITY.get(name, 1)
                    if cap > rem:
                        continue
                    spot = self.bed_spot_free(name) if anywhere else self.bed_spot(name, sides)
                    if spot is None:
                        continue
                    s, c, x, y, fc = spot
                    self.put(name, x, y, fc)
                    beds.append((name, s, c, x, y, fc))
                    rem -= cap
                    got = True
                    break
                if got:
                    break
            if not got:
                break
        if rem > 0:
            self.missed.append(f"bed x{rem}")
        if op.get("chest") and beds:
            # a chest at the foot of the first bed (every bed's, in a rich house), else beside it; none for a poor one
            for name, s, c, x, y, fc in beds[: (len(beds) if self.wealth == "rich" else 1)]:
                if name not in ("Bed", "Bunk Bed", "Cot"):
                    continue
                if self.wealth == "poor" and name == "Cot":
                    continue
                n = (float(fc[0]), float(fc[1]))          # the foot of the bed points where it faces
                w = (-n[1], n[0])
                hd = size_of(name)[1]
                for gap in (0.15, 0.4):
                    cx, cy = x + n[0] * (hd + 0.33 + gap), y + n[1] * (hd + 0.33 + gap)
                    if self.ok("Chest", cx, cy, n):
                        self.put("Chest", cx, cy, n)
                        break
                else:
                    hw = size_of(name)[0]
                    for sgn in (1.0, -1.0):
                        cx, cy = x + w[0] * sgn * (hw + 0.55), y + w[1] * sgn * (hw + 0.55)
                        if self.ok("Chest", cx, cy, n):
                            self.put("Chest", cx, cy, n)
                            break

    def do_entry(self):
        if self.entrance is None:
            return
        dc = float(self.entrance["x"])
        lo, hi = self._range("S")
        room_l, room_r = dc - lo, hi - dc
        for sgn in ((1.0, -1.0) if room_r >= room_l else (-1.0, 1.0)):
            items = [("h", "Cloak Pegs", sgn * 1.5, None, "in"), ("f", "Water Butt", sgn * 1.75, None, "in"),
                     ("f", "Broom", -sgn * 1.3, None, "in")]
            if self.place_group(items, [("S", dc, lambda c, dc=dc: abs(c - dc) <= 0.4)], essential=0, slide=0.4):
                return

    def do_over_door(self, op):
        """The piece that is the door's own sign (the antler trophy of a hunter's cabin). NEVER in the opening (user,
        11-01: "the skull is in the doorway"): it is hung on the front wall on the clear span NEAREST the door, 0.3 m
        or more from its opening (can_hang), else on any wall that has one."""
        if self.entrance is None:
            return
        self.hang_piece(op["name"], "S", (float(self.entrance["x"]) - self.x1) / (self.x2 - self.x1), any_side=True)

    def _reserve_keeper_pocket(self):
        ctr = next((sh for sh in self.fit.placed if sh.name == "Counter"), None)
        if ctr is None:
            return
        hd, ha = size_of("Counter")[1], size_of("Counter")[0]
        others = [sh for sh in self.fit.placed if sh.name not in ("Counter", "Stool")]
        for d in (0.22, 0.3, 0.4, 0.5, 0.6):
            for along in (0.0, 0.3, -0.3, 0.6, -0.6, 0.9, -0.9):
                if abs(along) > ha:
                    continue
                kx = ctr.cx - ctr.ux * (hd + d) - ctr.uy * along
                ky = ctr.cy - ctr.uy * (hd + d) + ctr.ux * along
                if not (self.x1 + 0.2 < kx < self.x2 - 0.2 and self.y1 + 0.2 < ky < self.y2 - 0.2):
                    continue
                probe = rc.Shape("keeper", kx, ky, r=0.18)
                if not any(rc.penetration(sh, probe) > 0.0 for sh in others):
                    self.keeper_keepouts.append(probe)
                    return

    def do_group(self, op):
        items = VIGNETTES[op["id"]]
        anchors = self.wall_anchors(op["sides"], op["t"])
        if not self.place_group(items, anchors, essential=ESSENTIAL.get(op["id"], 1),
                                slide=op["slide"], slide_step=op.get("slide_step", 0.2)):
            self.missed.append(op["id"])
        elif op.get("id") == "counter_bare":
            self._reserve_keeper_pocket()

    def do_dais(self, op):
        """The high end: the dais and the reeve's chair on it (both or nothing: a chair with no dais is just a chair,
        and the room's signature is lost -- `essential`), the table at its front edge and the banner behind."""
        anchors = self.wall_anchors(op["sides"], op["t"])
        vg = op.get("vignette") or "dais"
        if not self.place_group(VIGNETTES[vg], anchors, essential=ESSENTIAL[vg], slide=op["slide"]):
            self.missed.append("dais")
            self.essential.append("Dais")

    def do_row(self, op):
        name = op["name"]
        hw = size_of(name)[0]
        off = rc.WALL_CLEAR + floor_depth(name)
        for side in op["sides"]:
            lo, hi = self._range(side)
            length = hi - lo
            if length < 2.0 * hw + 0.6:
                continue
            c = lo + length * op["t0"] + hw
            end = lo + length * op["t1"] - hw
            while c <= end + EPS:
                x, y, fc = rc._wall_spot(self.rect, side, (c - lo) / length, off)
                if self.ok(name, x, y, fc):
                    self.put(name, x, y, fc)
                    c += 2.0 * hw + op["gap"]
                else:
                    c += 0.25

    def do_marks(self, op):
        occ = self.occupant
        traits = set(occ.get("traits") or ())
        for tr in op["which"]:
            if tr not in traits:
                continue
            gid = TRAIT_MARKS[tr]
            if tr == "Zealous":
                gid = shrine_for(occ.get("faith"))
                if gid is None:
                    continue
            anchors = self.wall_anchors(("N", "E", "W", "S"), 0.82) + self.wall_anchors(("W", "E", "S", "N"), 0.3)
            if not self.place_group(VIGNETTES[gid], anchors, essential=1, slide=3.0):
                self.missed.append(gid)

    def do_scatter(self, op):
        names = list(op["names"])
        n = op["n"] + (1 if self.wealth == "rich" else (-1 if self.wealth == "poor" and op["n"] > 1 else 0))
        slots = [(s, t) for s in op["sides"] for t in SLOT_TS]
        slots.sort(key=lambda st: self.u(f"slot|{st[0]}|{st[1]}"))
        picks = sorted(names, key=lambda nm: self.u(f"pick|{nm}|{names.index(nm)}"))
        got = 0
        for name in picks:
            if got >= n:
                break
            for i, (s, t) in enumerate(slots):
                if self.wall_piece(name, s, t):
                    slots.pop(i)
                    got += 1
                    break

    def do_light(self, op):
        if op["name"] in ("Lantern", "Torch Bracket", "Wall Sconce", "Sanctuary Lamp", "Hanging Lamp", "Eternal Lamp"):
            ok = self.hang_piece(op["name"], op["side"], op["t"], any_side=True)
        else:
            ok = self.wall_piece(op["name"], op["side"], op["t"], must=True)
        if not ok:
            self.missed.append(op["name"])

    def ensure_light(self, name):
        import re
        lit = re.compile(r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset", re.I)
        if any(lit.search(p["name"]) for p in self.pieces):
            return
        for s in ("S", "N", "W", "E"):
            for t in (0.5, 0.25, 0.75, 0.15, 0.85):
                if name in ("Torch Bracket", "Lantern", "Wall Sconce"):
                    if self.hang_piece(name, s, t):
                        return
                elif self.wall_piece(name, s, t):
                    return
        # a room with no free wall: a rushlight stood in the middle wherever it fits
        if not self.free_piece("Rushlight Holder", (self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0):
            self.missed.append("light")

    def run(self, ops, light_name):
        def phase(op):
            # a SIGNATURE piece (`must`: the boat on the landing, the winch, the kiln, the stable's stall) is laid with the
            # hearth, before the windows, which then find their place round it
            if op.get("must") and op["op"] in ("wall", "free", "hang"):
                return 0
            return PHASE.get(op["op"], 6)

        ops = sorted(enumerate(ops), key=lambda io: (phase(io[1]), io[0]))
        windows_done = flushed = False
        for op in (o for _i, o in ops if o["op"] == "table"):
            self.prefer = op["prefer"]
        for op in (o for _i, o in ops if o["op"] == "windows_max"):
            self.max_windows = op["n"]
            if op["prefer"]:
                self.prefer = op["prefer"] + tuple(s for s in self.prefer if s not in op["prefer"])
        for _i, op in ops:
            ph = phase(op)
            if ph >= 1 and not windows_done:
                self.do_windows()
                windows_done = True
            if ph >= 6 and not flushed:
                # (after the trade's groups: a hearth's bench must not take the wall the cheese press is FOR)
                self.flush_pending()
                flushed = True
            k = op["op"]
            if k == "windows_max":
                continue                      # (read before the program runs)
            if k == "hearth":
                self.do_hearth(op)
            elif k == "table":
                self.do_table(op)
            elif k == "sleep":
                self.do_sleep(op)
            elif k == "entry":
                self.do_entry()
            elif k == "over_door":
                self.do_over_door(op)
            elif k == "group":
                self.do_group(op)
            elif k == "dais":
                self.do_dais(op)
            elif k == "row":
                self.do_row(op)
            elif k == "wall":
                if not self.wall_piece(op["name"], op["side"], op["t"], op["must"]):
                    self.missed.append(op["name"])
                    if op["must"]:
                        self.essential.append(op["name"])
            elif k == "hang":
                if not self.hang_piece(op["name"], op["side"], op["t"], any_side=True):
                    self.missed.append(op["name"])
            elif k == "rafter":
                if not self.put_rafter(op["name"], self.x1 + (self.x2 - self.x1) * op["fx"],
                                       self.y1 + (self.y2 - self.y1) * op["fy"]):
                    self.missed.append(op["name"])
            elif k == "free":
                face = tuple(op["face"]) if op.get("face") else None
                cx = self.x1 + (self.x2 - self.x1) * op["fx"]
                cy = self.y1 + (self.y2 - self.y1) * op["fy"]
                if not self.free_piece(op["name"], cx, cy, face):
                    self.missed.append(op["name"])
                    if op["must"]:
                        self.essential.append(op["name"])
            elif k == "near":
                at = self.have(op["ref"])
                face = tuple(op["face"]) if op.get("face") else None
                if at is None or not self.free_piece(op["name"], at[0] + op["dx"], at[1] + op["dy"], face, rings=7):
                    self.missed.append(op["name"])
            elif k == "marks":
                self.do_marks(op)
            elif k == "scatter":
                self.do_scatter(op)
            elif k == "light":
                self.do_light(op)
        if not windows_done:
            self.do_windows()
        if not flushed:
            self.flush_pending()
        self.ensure_light(light_name)


def furnish(room, rooms, entrance, doors, seed, wealth=None, occupant=None, light_name="Rushlight Holder"):
    """One rect room, furnished: {"pieces": [{name, x, y, facing, hang}], "windows": [(side, c)], "missed": [name],
    "capacity": beds' capacity}. `doors` is [(x, y, kind)] of every doorway of the room (the front door's included),
    `seed` a string unique to the room, `occupant` {"traits": [...], "faith": id} or None. Pure and deterministic."""
    r = _Room(room, rooms, entrance, doors, seed, wealth, occupant)
    zones = room.get("zones") or {}
    r.run(list(zones.get("ops") or ()), light_name)
    cap = sum(BED_CAPACITY.get(p["name"], 0) for p in r.pieces)
    essential = list(r.essential) + [m for m in r.missed if m in ("Hearth", "Table") or m.startswith("bed x")]
    return {"pieces": r.pieces, "windows": list(r.windows), "missed": list(r.missed), "essential": essential,
            "capacity": cap, "wall_kinds": {s: list(v) for s, v in r.segs.items()}}


# ---------------------------------------------------------------------------
# THE AUTHORED PROGRAMS (per kind and room key; everything else is ops_from_dress). Written for the UNMIRRORED plan; a
# mirrored plan's are turned by mirror_op. `hc` is the headcount: a sleep op's n is the CAPACITY it must lay (beds ==
# headcount, spare 0). They list what the plan's P1.3 table asks for, in the order of importance.
# ---------------------------------------------------------------------------
ALL_MARKS = ("Zealous", "Drunkard", "Diligent")


def program_for(kind, rkey, hc):
    """The authored ops of room `rkey` of a v2 `kind`, or None (the room's v1 dress is converted instead)."""
    fn = _PROGRAMS.get((kind, rkey))
    return fn(max(0, int(hc))) if fn else None


def _simple_house(hc, sides=("W", "E"), prefer=("S", "N"), extra=(), scat=()):
    """hearth, the table under its window, the beds, the door's pegs, the trade's own groups, a light, the keeper's marks."""
    ops = [hearth(sides), table(prefer), sleep("Bed", hc), entry()]
    ops += list(extra)
    ops += [light("Lantern", "S", 0.3), marks(ALL_MARKS + ("Lazy",))]
    if scat:
        ops.append(scatter(scat, 2))
    return ops


_PROGRAMS = {
    # ---- HUNTER ------------------------------------------------------------------------------------
    ("Hunter's Cabin", "hall"): lambda hc: [
        hearth(("W", "E")), table(("S", "W")), entry(), over_door("Antler Trophy"),
        group("fletching", ("E", "N", "W", "S"), 0.3),
        wall("Shelf", "N", 0.9), rafter("Hung Ham", 0.3, 0.25), rafter("Hung Traps", 0.7, 0.35),
        light("Lantern", "S", 0.72), marks(ALL_MARKS), scatter(("Barrel", "Basket", "Chest", "Sack"), 2)],
    ("Hunter's Cabin", "larder"): lambda hc: [
        group("larder", ("N", "E", "W", "S"), 0.3), wall("Barrel", "N", 0.75),
        scatter(("Sack Pile", "Basket", "Barrel", "Crate"), 2), light("Rushlight Holder", "S", 0.5)],
    ("Hunter's Cabin", "shed"): lambda hc: [
        group("skinning", ("E", "N"), 0.6), group("smoking", ("S", "N"), 0.5), group("hounds", ("N", "W"), 0.8),
        hang("Antler Trophy", "N", 0.5), hang("Stretched Hide", "N", 0.18), hang("Stretched Hide", "N", 0.84),
        free("Butcher Block", 0.42, 0.62), free("Wash Tub", 0.45, 0.3), wall("Barrel", "S", 0.8),
        rafter("Hung Traps", 0.72, 0.42), light("Lantern", "S", 0.75)],
    ("Hunter's Cabin", "loft"): lambda hc: [
        sleep("Bed", hc), rafter("Hanging Herbs", 0.5, 0.5), light("Rushlight Holder", "S", 0.5), marks(("Lazy",)),
        scatter(("Chest", "Basket", "Washbasin"), 2)],
    # ---- SHEPHERD ----------------------------------------------------------------------------------
    ("Shepherd's Hut", "hut"): lambda hc: _simple_house(
        hc, ("W", "E"), ("S", "N"), [group("shepherd", ("N", "E", "W", "S"), 0.7)], ("Chest", "Sack", "Basket")),
    # ---- ALPINE ------------------------------------------------------------------------------------
    ("Alpine Cabin", "cabin"): lambda hc: [
        hearth(("W", "N", "S")), table(("S", "N")), entry(), group("dairy", ("N", "S", "E", "W"), 0.62),
        wall("Shelf", "W", 0.15), rafter("Hanging Herbs", 0.3, 0.4), light("Lantern", "S", 0.3), marks(ALL_MARKS),
        scatter(("Chest", "Barrel", "Sack"), 2)],
    # the byre: the cattle stalls along the wall away from the door (with the hay rack, the milking stool and the pail
    # by them), a second rack and a forkful of hay on the other wall, the feed sacks by the door
    ("Alpine Cabin", "byre"): lambda hc: [
        windows_max(2, ("N", "S")), group("stalls", ("E", "W"), 0.5), wall("Hay Rack", "W", 0.88),
        wall("Hay Pile", "N", 0.72), wall("Sack Pile", "S", 0.8), light("Rushlight Holder", "S", 0.5)],
    ("Alpine Cabin", "hayloft"): lambda hc: [
        group("hayloft", ("N", "S", "E", "W"), 0.5), rafter("Hanging Herbs", 0.5, 0.45),
        light("Rushlight Holder", "S", 0.5)],
    ("Hunter's Cabin", "storeloft"): lambda hc: [
        group("store", ("N", "S", "E", "W"), 0.4), scatter(("Sack Pile", "Basket", "Crate", "Barrel"), 2),
        light("Rushlight Holder", "S", 0.5)],
    ("Ranger's Outpost", "hayloft"): lambda hc: [
        group("hayloft", ("N", "S", "E", "W"), 0.5), scatter(("Sack Pile", "Basket", "Crate"), 1),
        light("Rushlight Holder", "S", 0.5)],
    ("Alpine Cabin", "loft"): lambda hc: [
        sleep("Bed", hc), free("Hay Pile", 0.5, 0.7), rafter("Hanging Herbs", 0.5, 0.3),
        light("Rushlight Holder", "S", 0.5), marks(("Lazy",))],
    # ---- FISHER ------------------------------------------------------------------------------------
    ("Fishing Shack", "shack"): lambda hc: _simple_house(
        hc, ("W", "E"), ("S", "N"), [group("oars", ("N", "W", "E"), 0.5), hang("Fishing Net", "S", 0.8, must=True)],
        ("Fish Crate", "Barrel", "Basket")),
    # the net store: nets mended on the long wall (rack, bench, stool, the net spread over it, line and creel), the
    # catch boxed, salted and hung to dry on the other, a net spread on the end wall (laid first: the windows keep
    # clear of it), a cask, the oars racked by the door
    ("Fishing Shack", "nets"): lambda hc: [
        group("net_mending", ("E", "W"), 0.4), group("fish_store", ("N", "S"), 0.5),
        group("oars", ("S", "N"), 0.75), hang("Fishing Net", "N", 0.5, must=True), wall("Barrel", "N", 0.86),
        scatter(("Basket", "Fish Crate", "Rope Coil"), 2), light("Rushlight Holder", "S", 0.2)],
    # ---- FERRY -------------------------------------------------------------------------------------
    ("Ferry Crossing", "house"): lambda hc: _simple_house(
        hc, ("W", "E"), ("S", "N"), [group("toll", ("N", "E", "S"), 0.7), wall("Shelf", "N", 0.7)],
        ("Basket", "Barrel")),
    ("Ferry Crossing", "landing"): lambda hc: [
        free("Rowing Boat", 0.65, 0.5, (0.0, 1.0), True), group("lanterns", ("N", "S"), 0.62),
        wall("Tool Rack", "N", 0.3), free("Rope Coil", 0.2, 0.2), free("Rope Coil", 0.2, 0.8),
        wall("Barrel", "S", 0.25), wall("Crate", "S", 0.45), light("Rushlight Holder", "N", 0.85)],
    # ---- CHARCOAL ----------------------------------------------------------------------------------
    ("Charcoal Burner's Kiln", "hut"): lambda hc: [
        hearth(("W", "N")), table(("S", "W"), "table_window_stools"), sleep("Cot", hc, near_door=True), entry(),
        group("burner", ("N", "W", "S"), 0.5), light("Lantern", "S", 0.75),
        marks(ALL_MARKS + ("Lazy",)), scatter(("Chest", "Sack", "Basket"), 2)],
    # ---- IRON BOG (the forged site, 2026-11-15): the bog-iron man's hut, as the burner's ------------
    ("Iron Bog", "hut"): lambda hc: [
        hearth(("W", "N")), table(("S", "W"), "table_window_stools"), sleep("Cot", hc, near_door=True), entry(),
        group("burner", ("N", "W", "S"), 0.5), light("Lantern", "S", 0.75),
        marks(ALL_MARKS + ("Lazy",)), scatter(("Chest", "Sack", "Basket"), 2)],
    # ---- HERMITAGE (v2 only): quiet 1-room cell with altar focus, hearth, cot and candle ------------
    ("Hermitage", "cell"): lambda hc: [
        hearth(("W", "E"), vignette="hearth_pot"), wall("Altar", "N", 0.5, must=True),
        sleep("Cot", max(1, hc), sides=("E", "W", "S")), wall("Shelf", "E", 0.75),
        light("Candle Stand", "N", 0.22), marks(("Zealous", "Diligent")),
        scatter(("Stool", "Chest", "Basket"), 2)],
    # ---- VINEYARD (v2 only): cottage + press house + cellar reusing casks vignette -----------------
    ("Vineyard", "cottage"): lambda hc: _simple_house(
        hc, ("W", "N", "S"), ("S", "N"), [wall("Shelf", "E", 0.8)], ("Basket", "Barrel", "Chest")),
    ("Vineyard", "press"): lambda hc: [
        free("Wash Tub", 0.5, 0.5, None, True), wall("Cheese Press", "N", 0.5, must=True),
        group("store", ("S", "N"), 0.5), wall("Crate", "N", 0.18),
        light("Lantern", "S", 0.25), scatter(("Basket", "Barrel", "Crate"), 2)],
    ("Vineyard", "cellar"): lambda hc: [
        group("casks", ("E", "N", "S"), 0.5), wall("Barrel", "N", 0.3), wall("Barrel", "S", 0.7),
        light("Lantern", "N", 0.78), scatter(("Crate", "Barrel", "Basket"), 2)],
    # ---- TOLL HOUSE & MOUNTAIN PASS TOLLGATE (v2 only, OI-4248) ------------------------------------
    ("Toll House", "toll"): lambda hc: [
        hearth(("W",)), table(("S", "N"), "table_window_stools"), entry(),
        group("toll", ("E", "N", "W"), 0.70),
        light("Lantern", "S", 0.72), marks(ALL_MARKS), scatter(("Barrel", "Crate", "Sack"), 2)],
    ("Toll House", "quarters"): lambda hc: [
        sleep("Bunk Bed", max(1, hc), sides=("E", "W", "N")), wall("Chest", "N", 0.75),
        light("Rushlight Holder", "S", 0.3), marks(("Lazy",)),
        scatter(("Basket", "Washbasin"), 2)],
    ("Mountain Pass Tollgate", "gate"): lambda hc: [
        hearth(("W", "N")), free("Watch Post", 0.5, 0.5, (0.0, -1.0), True), entry(),
        group("armoury", ("N", "W", "S"), 0.5), light("Torch Bracket", "S", 0.78),
        scatter(("Crate Stack", "Barrel"), 2)],
    ("Mountain Pass Tollgate", "toll"): lambda hc: [
        table(("S", "E"), "table_window_stools"), group("toll", ("E", "S"), 0.45),
        light("Lantern", "S", 0.25), marks(ALL_MARKS)],
    ("Mountain Pass Tollgate", "quarters"): lambda hc: [
        sleep("Bed", max(1, hc), sides=("N", "E")), wall("Chest", "N", 0.25),
        light("Rushlight Holder", "E", 0.5), marks(("Lazy",))],
    # ---- RANGER ------------------------------------------------------------------------------------
    ("Ranger's Outpost", "lodge"): lambda hc: _simple_house(
        hc, ("W", "N"), ("S", "N"), [group("armoury", ("N", "E"), 0.45), wall("Shelf", "E", 0.8),
                                     group("boots", ("S", "E"), 0.2)], ("Chest", "Barrel", "Basket")),
    # ---- MINE (the surface; the shaft below is P3's) -------------------------------------------------
    ("Mine Shaft", "pithead"): lambda hc: [
        free("Winch", 0.45, 0.5, None, True), group("grinding", ("W", "N"), 0.3), group("tally", ("S",), 0.3),
        wall("Tool Rack", "N", 0.2), wall("Ore Barrow", "W", 0.2), wall("Ore Barrow", "S", 0.8),
        wall("Crate Stack", "S", 0.15), wall("Barrel", "E", 0.2), light("Lantern", "S", 0.4),
        light("Lantern", "N", 0.8), scatter(("Sack Pile", "Chest"), 2)],
    ("Mine Shaft", "bothy"): lambda hc: [
        hearth(("E", "S", "N")), sleep("Bunk Bed", hc), group("drying", ("N", "S"), 0.5),
        group("tally", ("W", "N"), 0.4), free("Stool", 0.45, 0.5), light("Rushlight Holder", "W", 0.85),
        marks(ALL_MARKS + ("Lazy",))],
    # ---- WITCH (unpeopled: archetype marks only) -----------------------------------------------------
    ("Swamp Witch's Hut", "hut"): lambda hc: [
        hearth(("W", "N")), free("Cauldron", 0.3, 0.5, None, True), wall("Still", "E", 0.3),
        table(("S", "N"), "table_window_stools"), sleep("Bed", 1), sleep("Straw Pallet", 1),
        rafter("Hanging Herbs", 0.2, 0.2), rafter("Hanging Herbs", 0.4, 0.3), rafter("Hanging Herbs", 0.6, 0.2),
        rafter("Hanging Herbs", 0.8, 0.3), wall("Shelf", "E", 0.7), wall("Cupboard", "S", 0.8),
        wall("Broom", "S", 0.35), light("Rushlight Holder", "W", 0.85), light("Rushlight Holder", "E", 0.5),
        scatter(("Basket", "Basket", "Barrel", "Chest"), 3)],
    # ---- HIDEOUT (the den is DARK_ROLE: its torches burn by day) ---------------------------------------
    ("Bandit Hideout", "den"): lambda hc: [
        free("Campfire", 0.5, 0.45, None, True), near("Log Bench", "Campfire", 0.0, -1.5, (0.0, 1.0)),
        near("Log Bench", "Campfire", 0.0, 1.5, (0.0, -1.0)), sleep("Bedroll", 4, sides=("N", "W", "E", "S")),
        wall("Chest", "E", 0.5), wall("Chest", "W", 0.5), wall("Crate Stack", "N", 0.5), wall("Barrel", "N", 0.85),
        wall("Sack Pile", "E", 0.15), wall("Weapon Rack", "S", 0.7), light("Torch Bracket", "N", 0.2),
        light("Torch Bracket", "S", 0.4)],
}
